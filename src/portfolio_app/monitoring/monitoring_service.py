"""Background evaluation; workers never read or write Streamlit session state."""
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from functools import cache, partial
from threading import RLock
from typing import TYPE_CHECKING
from weakref import WeakValueDictionary

import pandas as pd

from portfolio_app.market.market_data import Refreshable, coordinator
from portfolio_app.monitoring import monitoring
from portfolio_app.monitoring.monitoring import (SeriesSpec, completed_evaluation, evaluate_with_history,
    evaluate_account, unavailable, utc_now)
from portfolio_app.monitoring.monitoring_market import MonitoringMarket, SyntheticMonitoringProvider, select_series
from portfolio_app.monitoring.monitoring_store import EvaluationWriter


if TYPE_CHECKING:
    from portfolio_app.ledger.account_journal import Journal, JournalState
    from portfolio_app.market.prices import PriceResult


@dataclass(frozen=True)
class _AccountSources:
    journal: 'Journal'
    state: 'JournalState'
    holdings: pd.DataFrame
    currency: str
    value_positions: Callable[[frozenset[str]], pd.DataFrame]
    rate_with_sources: Callable[[str], tuple['PriceResult', tuple[dict, ...]]]

    def rate(self, unit):
        return self.rate_with_sources(unit)[0]

    def fx_sources(self, rates, backing):
        # Debt, margin and cash may use currencies that differ from the
        # selected backing assets. Include only legs used by this rule.
        units = set(rates)
        units.update(row.quote_currency for row in backing.itertuples()
                     if row.fx_status in {'fresh', 'identity'})
        return {f'{unit}/{self.currency}': list(self.rate_with_sources(unit)[1]) for unit in sorted(units)}


class MonitoringService:
    _PREVIEW_LIMIT = 32
    _PREVIEW_DAYS = 120_000

    def __init__(self, directory, *, demo=False, now=utc_now):
        self.directory, self.demo, self.now = directory, demo, now
        self.market = MonitoringMarket(directory, provider=SyntheticMonitoringProvider() if demo else None, now=now)
        self.series = {}
        self.browse_attempts = OrderedDict()
        self.last_attempt = None
        self.last_success = ''
        self.error = ''
        self.lock = RLock()

    def _remember(self, key, value=None):
        if self.market.cache.has_unsaved:
            # A background write can fail after this reader has left the
            # recent list. Do not lose that evidence when the worker exits.
            identity = str(self.directory), self.demo
            with _lock:
                if _active.get(identity) is self:
                    _services[identity] = self
        with self.lock:
            now = self.now()
            previous = self.series.get(key)
            if value and previous and previous.fetched_at and value.fetched_at:
                try:
                    old = datetime.fromisoformat(previous.fetched_at)
                    if datetime.fromisoformat(value.fetched_at) < old <= now:
                        return
                except (TypeError, ValueError):
                    pass  # Source validation handles invalid observations.
            if value is not None:
                self.series[key] = value
            self.browse_attempts[key] = now
            self.browse_attempts.move_to_end(key)
            # Keep the latest full Max series intact even if it alone
            # exceeds the sharing budget. Never truncate a rule's input.
            days = sum(len(item.dates) for item in self.series.values())
            while (len(self.browse_attempts) > self._PREVIEW_LIMIT
                   or days > self._PREVIEW_DAYS and len(self.series) > 1):
                oldest, _ = self.browse_attempts.popitem(last=False)
                if saved := self.series.pop(oldest, None):
                    days -= len(saved.dates)

    def browse(self, spec, *, refresh=False, mode='direct'):
        key = (spec, mode)
        with self.lock:
            series = self.series.get(key)
            attempted = self.browse_attempts.get(key)
            if attempted:
                self.browse_attempts.move_to_end(key)
        due = attempted is None or not timedelta() <= self.now()-attempted < timedelta(minutes=5)
        if due or refresh:
            def fetch(force):
                value = select_series(spec, partial(self.market.get, refresh=force), mode=mode)
                self._remember(key, value)
            if coordinator.request(self.directory, ('monitoring-browse', key),
                                   Refreshable(fetch, refresh), channel='monitoring'):
                self._remember(key)
        return series

    def schedule(self, *, refresh=False, rules_changed=False):
        refresh = refresh or rules_changed
        now = self.now()
        with self.lock:
            if not refresh and self.last_attempt and timedelta() <= now-self.last_attempt < timedelta(minutes=5):
                return
            work = Refreshable(lambda force: self.evaluate(refresh=force), refresh)
            if coordinator.request(self.directory, 'monitoring-evaluate', work, channel='monitoring',
                                   inputs_changed=rules_changed):
                self.last_attempt = now

    def evaluate(self, *, refresh=False):
        try:
            writer = EvaluationWriter(self.directory)
            rules = writer.enabled_rules()
            @cache
            def fetch_series(spec):
                return self.market.get(spec, refresh=refresh)

            @cache
            def selected_series(spec, mode):
                key = (spec, mode)
                series = select_series(spec, fetch_series, mode=mode)
                self._remember(key, series)
                return series

            account_sources = None
            if any(rule.kind != 'sma' for rule, _ in rules):
                try:
                    account_sources = self._account_sources(refresh=refresh, fetch_series=fetch_series)
                except Exception:
                    pass  # Record unavailable for each affected rule; instrument checks can proceed.
            frames = {}
            def frame_for(rule, series, *, now):
                # fetch_series fixes one source snapshot per spec for this evaluation pass.
                day = pd.Timestamp(now).tz_convert(series.timezone).date()
                key = (rule.series, series.proxy_ticker, series.source, rule.period,
                       rule.window, rule.comparison_window, rule.cadence, day)
                if key not in frames:
                    frames[key] = monitoring.indicator_frame(rule, series, now=now)
                return frames[key]

            for rule, last_valid in rules:
                previous = last_valid.get('observed_at') if last_valid else None
                try:
                    if rule.kind == 'sma':
                        if rule.retired_index:
                            continue
                        series = selected_series(rule.series, rule.source_mode)
                        latest, frame = evaluate_with_history(rule, series, now=self.now(), frame_for=frame_for)
                        # A new source starts with a strictly newer observation.
                        # Its history cannot fill the previous source's gaps.
                        changed = last_valid is not None and not monitoring.same_series(rule, last_valid, latest)
                        if previous and latest.quality == 'valid':
                            current_stamp, prior_stamp = pd.Timestamp(latest.observed_at), pd.Timestamp(previous)
                            if current_stamp < prior_stamp or (changed and current_stamp == prior_stamp):
                                latest = unavailable('Selected source has no newer observation.', quality='stale')
                        if (not changed and rule.cadence != 'intraday' and latest.quality == 'valid'
                                and previous and previous < latest.observed_at):
                            after = max(str(previous)[:10], rule.created_at[:10])
                            history = frame.loc[(frame.index > pd.Timestamp(after)) & (frame.index < pd.Timestamp(latest.observed_at))]
                            recovered = [
                                completed_evaluation(rule, series, row.Index.date().isoformat(), row,
                                    note='Recovered completed-close observation; recorded after reopening.')
                                for row in history.dropna(subset=['distance']).itertuples()
                            ]
                            if recovered:
                                writer.record(rule, recovered, recovered=True, now=self.now())
                        writer.record(rule, [latest], now=self.now())
                    elif account_sources is None:
                        writer.record(rule, [unavailable('Could not load the account inputs for this check.')], now=self.now())
                    else:
                        journal, holdings, valued, currency, rates, input_stamp, fx_quality = self.account_inputs(
                            [rule], sources=account_sources)
                        evaluation = evaluate_account(rule, journal, holdings, valued, reporting_currency=currency,
                                                      fx_rates=rates, now=self.now(), state=account_sources.state)
                        selected = set(rule.backing)
                        if rule.kind == 'coverage':
                            selected = {r.holding_id for r in account_sources.state.reservations.values()
                                        if r.account_id == rule.account_id and r.holding_id}
                        inputs = valued.loc[valued.position_id.isin(selected)]
                        cutoff = self.now() - timedelta(minutes=rule.max_age_minutes)
                        stale = any(row.price_status in {'stale', 'cached fallback', 'missing'} or row.fx_status in {'stale', 'missing'} or
                                    not row.price_observed_at or datetime.fromisoformat(row.price_observed_at) < cutoff or
                                    (row.fx_status != 'identity' and row.fx_observed_at and
                                     datetime.fromisoformat(row.fx_observed_at) < cutoff)
                                    for row in inputs.itertuples() if row.price_status != 'not_held')
                        if stale or fx_quality:
                            evaluation = unavailable('Backing-asset prices or required FX are stale/unavailable. Last valid condition is retained.', quality='stale')
                        elif evaluation.quality == 'valid':
                            evidence = dict(evaluation.inputs)
                            if valued.attrs.get('price_sources'):
                                evidence['price_sources'] = valued.attrs['price_sources']
                            if rates:
                                evidence['fx_sources'] = account_sources.fx_sources(rates, inputs)
                            evaluation = replace(evaluation, inputs=evidence)
                        evaluation = replace(evaluation, observed_at=input_stamp)
                        writer.record(rule, [evaluation], now=self.now())
                except Exception:
                    writer.record(rule, [unavailable('Evaluation failed. Review the rule inputs or refresh its data.')], now=self.now())
            self.last_success, self.error = self.now().isoformat(), ''
        except Exception:
            self.error = 'Monitoring could not update. Review the saved monitoring document or retry.'

    def _account_sources(self, *, refresh, fetch_series=None):
        from portfolio_app.ledger.account_journal import load_journal, replay
        from portfolio_app.ledger.security_history import cash_postings, effective_holdings, replay_securities
        from portfolio_app.portfolio.positions import read_snapshot
        from portfolio_app.portfolio.portfolio_settings import load_settings
        from portfolio_app.portfolio.physical_assets import METAL_BASIS, METALS_BY_KEY, pricing_key
        from portfolio_app.portfolio.valuation import valuation_sources, value_holdings
        from portfolio_app.market.contracts import Basis
        from portfolio_app.market.service import market_for
        from portfolio_app.market.metal_prices import SpotMetalProvider
        from portfolio_app.market.prices import PriceService, StaticProvider, ListingPrices, Quote, QuoteSnapshot
        from portfolio_app.market.fx import rate_with_sources
        from portfolio_app.workspace.workspace_lock import workspace_lock
        with workspace_lock(self.directory):
            journal, journal_revision = load_journal(self.directory)
            holdings = read_snapshot(self.directory/'holdings.csv').holdings
            currency = load_settings(self.directory).reporting_currency
        securities = replay_securities(journal.securities)
        if journal.securities:
            holdings = effective_holdings(holdings, journal.securities, security_state=securities)
        postings = cash_postings(journal, security_cash=securities.cash)
        account_state = replay(journal, _security_postings=postings)
        if fetch_series is None:
            fetch_series = partial(self.market.get, refresh=refresh)
        self_now = self.now
        class AccountQuotes(ListingPrices):
            def price(self, ticker):
                series = select_series(SeriesSpec(ticker, source=''), fetch_series, mode='direct')
                if (series.quality != 'valid' or series.source and series.source.basis != Basis.ACTIONS):
                    raise ValueError('Account market source unavailable')
                if series.quote is not None and series.quote_at:
                    observed = pd.Timestamp(series.quote_at).to_pydatetime()
                    if observed > self_now()+timedelta(minutes=1):
                        raise ValueError('Account quote timestamp is in the future')
                    return Quote(series.quote, series.currency, observed, source=series.source)
                completed = [(d,p) for d,p,c in zip(series.dates,series.closes,series.complete) if c]
                if not completed:
                    raise ValueError('No completed account asset quote')
                day, price = completed[-1]
                observed = pd.Timestamp(day).tz_localize(series.timezone).to_pydatetime()
                return Quote(price, series.currency, observed, source=series.source)
        provider = (StaticProvider(self.directory/'demo_prices.json') if self.demo
                    else SpotMetalProvider(AccountQuotes(market=market_for(self.directory))))
        # Each rule checks its own permitted age against the observation.
        prices = QuoteSnapshot(PriceService(provider, self.directory/'.cache'/'monitoring-account-prices.json',
                                         now=self.now, ttl=timedelta(minutes=5), observation_limit=None,
                                         price_basis=Basis.ACTIONS))
        @cache
        def value_positions(identities):
            selected = holdings.loc[holdings.position_id.isin(identities)]
            valued = value_holdings(selected, prices, refresh=refresh, reporting_currency=currency)
            valued.attrs['journal_revision'] = journal_revision
            # Use exactly the evidence chosen by valuation, including cache hits.
            evidence = {}
            for row in valued.itertuples():
                if row.price_status == 'manual':
                    origin = 'Imported snapshot' if getattr(row, 'import_source', '') == 'snapshot' else 'Manual'
                    evidence[row.position_id] = dict(provider='manual', origin=origin)
                elif row.price_status in {'fresh', 'cached'}:
                    ticker = pricing_key(row._asdict())
                    source = valuation_sources(valued, row.position_id).price
                    if source:
                        if ticker in METALS_BY_KEY:
                            if source.basis != METAL_BASIS or row.quote_currency != 'USD':
                                raise ValueError('Backing quote does not match the metal unit.')
                        elif source.basis != Basis.ACTIONS or not SeriesSpec(ticker, source='').accepts(source):
                            raise ValueError('Backing quote does not match the selected source.')
                        evidence[row.position_id] = dict(provider=source.provider, origin=source.origin)
            valued.attrs['price_sources'] = evidence
            return valued

        @cache
        def rate(unit):
            return rate_with_sources(prices, unit, currency, refresh=refresh)

        return _AccountSources(journal, account_state, holdings, currency, value_positions, rate)

    def account_inputs(self, rules, *, refresh=False, sources=None):
        """Scope evidence to the requested backing assets, currencies and freshness limits."""
        if sources is None:
            sources = self._account_sources(refresh=refresh)
        journal, state, currency = sources.journal, sources.state, sources.currency
        needed = set().union(*(set(r.backing) for r in rules))
        units = {currency, *(r.currency for r in rules)}
        for rule in rules:
            if rule.kind == 'coverage':
                reservations = [r for r in state.reservations.values() if r.account_id == rule.account_id]
                needed.update(r.holding_id for r in reservations if r.holding_id)
                units.update(r.currency for r in reservations if not r.holding_id)
                units.update(r.currency for r in journal.margin_requirements if r.account_id == rule.account_id)
            else:
                units.update(unit for owner,unit,_ in state.loans if owner == rule.account_id)
                units.update(unit for (owner,unit),amount in state.cash.items() if owner == rule.account_id and amount < 0)
                units.update(rule.cash)
        valued = sources.value_positions(frozenset(needed))
        rates, observations, invalid = {}, [], False
        for unit in units:
            result = sources.rate(unit)
            if result.quote:
                rates[unit] = result.quote.price
                if unit != currency:
                    observations.append(result.quote.observed_at.isoformat())
                    invalid |= result.quote.observed_at > self.now()+timedelta(minutes=1) or result.status == 'stale' or (self.now()-result.quote.observed_at).total_seconds() > min(r.max_age_minutes for r in rules)*60
            else:
                invalid = True
        observations.extend(x for x in valued.price_observed_at if x)
        # Use the latest fact timestamp, with the complete snapshot in evaluation
        # inputs. Journal revision and quantities also change the fingerprint.
        stamp = max(observations, default='') or self.now().date().isoformat()
        return journal, sources.holdings, valued, currency, rates, stamp, invalid


_services = {}
_active = WeakValueDictionary()
_lock = RLock()


def monitoring_for(directory, *, demo=False):
    # Cache identity and background request identity must match UI polling,
    # including temporary roots exposed through short names or symlinks.
    directory = directory.resolve()
    key = (str(directory), demo)
    with _lock:
        service = _services.pop(key, None) or _active.get(key)
        if service is None:
            service = MonitoringService(directory, demo=demo)
            _active[key] = service
        _services[key] = service
        # A writer may have failed to publish the only copy of a series.
        # Retain those exceptional readers until their data is saved.
        if len(_services) > 8:
            for older, reader in tuple(_services.items()):
                if older != key and not reader.market.cache.has_unsaved:
                    del _services[older]
                    if len(_services) <= 8:
                        break
        return service
