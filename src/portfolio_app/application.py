"""Application preparation and service selection, independent of Streamlit.

The caller owns navigation, refresh requests and recovery presentation. These
functions do not fetch optional fundamentals or historical risk data.
"""
from contextlib import contextmanager
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, NamedTuple

import pandas as pd

from portfolio_app.portfolio.allocation import Allocation, analysis_targets
from portfolio_app.funds.etf import FundSnapshot
from portfolio_app.studies.futures import FuturePosition
from portfolio_app.studies.futures_workspace import load_sandbox
from portfolio_app.funds.leverage_settings import LeverageSettings, load_leverage_settings, requires_leverage
from portfolio_app.portfolio.portfolio import prepare_portfolio
from portfolio_app.exposure.portfolio_exposure import calculate_portfolio_exposure
from portfolio_app.portfolio.positions import HoldingsSnapshot
from portfolio_app.market.prices import PriceService, QuoteSnapshot, StaticProvider, UnavailableProvider

if TYPE_CHECKING:
    from portfolio_app.ledger.account_journal import Journal, JournalState


class PortfolioInputs(NamedTuple):
    snapshot: HoldingsSnapshot
    allocation: Allocation | None
    classifications: dict
    funds: list[FundSnapshot]


@dataclass(frozen=True)
class LeverageContext:
    sandbox: tuple[FuturePosition, str] | None
    settings: LeverageSettings
    supported: bool
    active: bool
    unsupported_records: bool
    journal: object | None = None
    journal_revision: str | None = None

    @property
    def future(self):
        return self.sandbox[0] if self.sandbox and not (self.journal and self.journal.has_broker_workspace) else None

    def exposure_options(self, valued):
        """Only the effective leverage inputs used to calculate exposure."""
        if not self.active:
            return None
        future = self.future
        liabilities = tuple(item for item in self.settings.liabilities
                            if not self.journal or item.id not in self.journal.adopted_liability_ids)
        use_display_currency = (future is None and not self.settings.liabilities) or bool(self.journal and self.journal.has_account_positions)
        return dict(future=future, liabilities=liabilities, fund_factors=self.settings.fund_factors,
                    reporting_currency=valued.attrs.get('reporting_currency', 'EUR') if use_display_currency else None)


def load_leverage_context(directory, reporting_currency):
    sandbox = load_sandbox(directory)
    future = sandbox[0] if sandbox else None
    settings, _ = load_leverage_settings(directory, future=future)
    from portfolio_app.ledger.account_journal import load_journal
    journal, journal_revision = load_journal(directory)
    actual = journal.has_account_positions
    legacy_debt = tuple(x for x in settings.liabilities if x.id not in journal.adopted_liability_ids)
    legacy_required = bool(legacy_debt or (sandbox is not None and not journal.has_broker_workspace))
    supported = reporting_currency == 'EUR' or not legacy_required
    return LeverageContext(sandbox, settings, supported,
        supported and (settings.enabled or sandbox is not None or actual),
        not supported and legacy_required, journal, journal_revision)



def select_price_service(directory, *, offline_demo=False, supplied=None, live_prices=None):
    if supplied is not None:
        return supplied
    if offline_demo:
        try:
            provider = StaticProvider(directory / 'demo_prices.json')
        except (OSError, ValueError):
            provider = UnavailableProvider()
        return PriceService(provider)
    if live_prices is None:
        from portfolio_app.market.market_data import prices_for
        live_prices = prices_for
    return live_prices(directory)


def historical_for(directory, *, demo=False):
    from portfolio_app.market.fx import HistoricalFX
    from portfolio_app.market.market_data import coordinator
    if demo:
        from portfolio_app.market.fx import DatedRate
        class OfflineFX:
            def get(self, source, target, day):
                # Explicitly invented history, never used for live portfolios.
                rates = {'EUR': 1., 'USD': .9, 'GBP': 1.2}
                if source not in rates or target not in rates:
                    return DatedRate(note='No synthetic history for this currency.')
                return DatedRate(rates[source] / rates[target], day, 'Synthetic demo FX')
        return OfflineFX()
    workspace = str(directory.resolve())
    service = HistoricalFX(directory=directory / '.cache' / 'purchase-fx')

    def submit(key, work):
        coordinator.request(workspace, key, work, channel='valuation')
    return BackgroundFX(service, submit)


class BackgroundFX:
    def __init__(self, service, submit, *, collect=False):
        self.service = service
        self.submit = submit
        self._rates = {} if collect else None

    def get(self, source, target, day):
        key = f'purchase-fx-v1:{source}:{target}:{day}'
        if self._rates is not None and key in self._rates:
            return self._rates[key]
        result, due = self.service.cached(source, target, day)
        if due:
            def update():
                current, still_due = self.service.cached(source, target, day)
                if still_due:
                    self.service.get(source, target, day, refresh=True)
                    current, _ = self.service.cached(source, target, day)
                return current != result
            self.submit(key, update)
        displayed = replace(result, pending=True) if due and self._rates is not None else result
        if self._rates is not None:
            self._rates[key] = displayed
        return displayed


@contextmanager
def valuation_requests(prices, historical):
    """Discover current quotes and purchase-date FX before admitting one valuation batch."""
    from portfolio_app.market.market_data import BackgroundPrices
    from portfolio_app.performance.history_observations import ObservationFX
    if not isinstance(prices, BackgroundPrices):
        yield historical
        return
    fallback = historical.fallback if isinstance(historical, ObservationFX) else historical
    if isinstance(fallback, BackgroundFX):
        grouped = BackgroundFX(fallback.service, prices.request_valuation, collect=True)
        historical = ObservationFX(historical.store, grouped) if isinstance(historical, ObservationFX) else grouped
    with prices.collect_requests():
        yield historical


@dataclass(frozen=True)
class ValuationStatus:
    estimated_costs: int
    missing_costs: int
    missing_prices: int
    stale_quotes: int
    problems: pd.DataFrame


@dataclass(frozen=True)
class PreparedPortfolio:
    valued: pd.DataFrame
    status: ValuationStatus


@dataclass(frozen=True)
class AccountInputs:
    journal: 'Journal'
    state: 'JournalState'
    valuations: dict
    fx_rates: dict
    option_marks: dict
    index_proxies: tuple = ()


def prepare_application(inputs, prices, *, refresh=False, reporting_currency='EUR', historical=None,
                        cost_cache=None, accounts: AccountInputs | None = None):
    holdings = inputs.snapshot.holdings
    source = analysis_targets(holdings, inputs.allocation) if inputs.allocation else holdings
    quotes = prices if accounts is None or isinstance(prices, QuoteSnapshot) else QuoteSnapshot(prices)
    ordinary = source
    if accounts is not None and accounts.journal.cash_links:
        # An adopted balance is valued from the journal, with its own manual FX
        # priority. Its opening snapshot is still required to validate the link.
        adopted = {link.position_id for link in accounts.journal.cash_links}
        ordinary = source.loc[~source.position_id.isin(adopted)]
    valued = prepare_portfolio(ordinary, quotes, refresh=refresh,
                               reporting_currency=reporting_currency, historical=historical, cost_cache=cost_cache)
    from portfolio_app.performance.performance import cash_balance_only
    missing_cost = valued.shares.gt(0) & ~cash_balance_only(valued, cost_cache=cost_cache) & valued.unrealized_gain_reporting.isna()
    if accounts is not None:
        from portfolio_app.portfolio.actual_portfolio import journal_positions
        missing_ids = valued.loc[missing_cost, 'position_id']
        valued = journal_positions(valued, accounts.journal, quotes, refresh=refresh,
            source_holdings=source,
            reporting_currency=reporting_currency, valuations=accounts.valuations, fx_rates=accounts.fx_rates,
            state=accounts.state, index_proxies=accounts.index_proxies, option_marks=accounts.option_marks, historical=historical)
        missing_cost = valued.position_id.isin(missing_ids)
        if 'journal_managed' in valued:
            missing_cost &= ~valued.journal_managed.eq(True)
    stale = valued.price_status.isin(['cached fallback', 'stale']) | valued.fx_status.isin(['cached fallback', 'stale'])
    missing = valued.current_value_reporting.isna() | valued.fx_status.eq('unavailable')
    problems = valued.loc[valued.shares.gt(0) & (missing_cost | missing | stale),
                          ['name', 'performance_note', 'valuation_note']].copy()
    problems.attrs = {}
    return PreparedPortfolio(valued, ValuationStatus(int(valued.cost_estimated.sum()),
        int(missing_cost.sum()), int(missing.sum()), int(stale.sum()), problems))


def prepare_exposure(valued, funds, allocation, context):
    """Keep optional EUR exposure behind eligibility and the caller's lifecycle."""
    options = context.exposure_options(valued)
    if options is None:
        return None
    return calculate_portfolio_exposure(valued, funds, allocation=allocation, **options)
