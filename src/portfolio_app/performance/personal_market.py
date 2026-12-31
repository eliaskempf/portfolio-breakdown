"""Opt-in market observations for personal history; never reconstruct trades."""
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from itertools import groupby
from uuid import uuid4

from portfolio_app.market.contracts import Basis, DailyRequest, FXPair
from portfolio_app.market.fx import completed_fx_day
from portfolio_app.market.observation_sources import observation_label
from portfolio_app.market.sessions import first_open_day
from portfolio_app.market.service import current_market, market_scope
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.performance.history_observations import MarketObservation, Observation, active_observations


def as_traded_prices(frame):
    """Undo the provider's split-only Close normalization using its full actions.

    Fetch through the present adjustment anchor, even for a past viewing window.
    Dividend adjustments and provider repair are deliberately disabled.
    """
    if 'Close' not in frame or 'Stock Splits' not in frame:
        raise DataError('Price history lacks its split-adjustment evidence.')
    result, factor = [], Decimal(1)
    for stamp, row in frame.sort_index(ascending=False).iterrows():
        close = Decimal(str(row['Close']))
        split = Decimal(str(row['Stock Splits']))
        if split.is_nan():
            raise DataError('Unknown split adjustment; supply dated prices manually.')
        if close.is_finite() and close > 0:
            result.append((stamp.date().isoformat(), close * factor))
        if split and split != 1:
            if not split.is_finite() or split <= 0:
                raise DataError('Invalid split adjustment.')
            factor *= split
    return tuple(reversed(result))


def _completed_prices(bars, calendar, end):
    from portfolio_app.performance.history_valuation import exchange_calendar

    now = bars.source.as_of(datetime.now(timezone.utc))
    # Reverse all splits through the adjustment anchor before excluding an
    # open session or a date outside the requested historical window.
    prices = as_traded_prices(bars.frame)
    if not calendar:
        # A dated observation needs no calendar to stand on its own. Without
        # a verified closing bell wait for the full labelled day to elapse.
        today = first_open_day(bars, now).isoformat()
        yield from ((stamp, amount) for stamp, amount in prices if stamp <= end and stamp < today)
        return

    # Compare scheduled closes with the start of the actual request. Older
    # holidays and weekends are never evidence of a separate exchange close.
    for year, rows in groupby(prices, key=lambda row: row[0][:4]):
        if year > end[:4]:
            break
        try:
            closes = exchange_calendar(calendar, int(year)).closes.loc[year]
        except (ValueError, KeyError, OverflowError) as exc:
            # Do not publish a partial replacement or assume a session exists
            # when the requested history exceeds calendar coverage.
            raise DataError('Calendar coverage unavailable for historical prices.') from exc
        completed = {day.date().isoformat() for day in closes[closes <= now].index}
        yield from ((stamp, amount) for stamp, amount in rows if stamp <= end and stamp in completed)


def fetch_security_prices(ticker, position_id, start, end, *, factory=None):
    from portfolio_app.market.currencies import quote_unit
    from portfolio_app.performance.history_valuation import listing_calendar

    # Let the provider use the present instant. The app host's tomorrow may
    # already be today's split date at the exchange, and end is exclusive.
    bars = current_market(factory).daily(DailyRequest(ticker, Basis.ACTIONS, start, required=('Stock Splits',)))
    currency, multiplier = quote_unit(bars.currency)
    calendar, zone = listing_calendar(bars)
    label = observation_label('price', bars.source.provider, bars.source.origin)
    confirmed = bars.source.request_time
    return tuple(MarketObservation(uuid4().hex, 'price', position_id, stamp, amount*Decimal(str(multiplier)), currency,
        source=label, listing=ticker, calendar=calendar, exchange_timezone=zone, confirmed=confirmed)
        for stamp, amount in _completed_prices(bars, calendar, end))


def fetch_fx(source, target, start, end, *, factory=None):
    if source == target:
        return ()
    bars = current_market(factory).daily(DailyRequest(
        FXPair(source, target), Basis.FX, start, (date.fromisoformat(end) + timedelta(days=1)).isoformat()))
    frame = bars.frame
    through = min(completed_fx_day(bars), date.fromisoformat(end))
    label = observation_label('fx', bars.source.provider, bars.source.origin)
    confirmed = bars.source.request_time
    result = []
    for stamp, value in frame.Close.items():
        if stamp.date() > through:
            continue
        amount = Decimal(str(value))
        if amount.is_finite() and amount > 0:
            result.append(MarketObservation(uuid4().hex, 'fx', f'{source}/{target}', stamp.date().isoformat(),
                amount, source, target=target, source=label, confirmed=confirmed))
    return tuple(result)


class _DownloadMerge:
    """Stage each source atomically, sharing lookups until the download is published."""
    def __init__(self, store):
        self.store = store
        self.by_id = None
        self.by_key = None
        self.price_days = None
        self.reconfirmed = False

    @staticmethod
    def _price_day(row):
        return row.subject, row.date, row.side, row.boundary

    def add(self, observations):
        additions, changes, price_days, confirmations = {}, {}, {}, {}
        explicit_correction = False
        for observation in observations:
            if self.by_id is None:
                self.by_key = {o.key: o for o in active_observations(self.store)}
                self.by_id = {o.id: o for o in self.store.observations}
            key = observation.key
            previous = changes.get(key) or self.by_key.get(key)
            if observation.kind == 'price' and not previous and not observation.replaces:
                # The durable key includes denomination. A currency change
                # could otherwise introduce a competing close and make a
                # saved manual correction ambiguous.
                if self.price_days is None:
                    self.price_days = {self._price_day(row): row for row in self.by_key.values() if row.kind == 'price'}
                day = self._price_day(observation)
                previous = price_days.get(day) or self.price_days.get(day)
            if previous:
                if previous.manual:
                    continue
                if (previous.currency != observation.currency
                        or previous.listing and previous.listing != observation.listing
                        or previous.calendar and previous.calendar != observation.calendar
                        or previous.exchange_timezone and previous.exchange_timezone != observation.exchange_timezone
                        or previous.basis != observation.basis
                        or previous.amount != observation.amount and previous.source != observation.source):
                    raise DataError('Downloaded history conflicts with previously verified observations.')
                if (previous.amount == observation.amount and previous.listing == observation.listing
                        and previous.calendar == observation.calendar and previous.exchange_timezone == observation.exchange_timezone):
                    if (type(observation) is MarketObservation and type(previous) in (Observation, MarketObservation)
                            and (type(previous) is Observation or observation.confirmed > previous.confirmed)):
                        # Keep the original value, ID, publisher and correction chain.
                        checked = MarketObservation(**(vars(previous) | {'confirmed': observation.confirmed}))
                        confirmations[previous.id] = checked
                        changes[key] = checked
                    continue
                if isinstance(previous, MarketObservation) and (
                        not isinstance(observation, MarketObservation) or observation.confirmed < previous.confirmed):
                    raise DataError('Downloaded history conflicts with previously verified observations.')
                if key in changes:
                    raise DataError('Conflicting observations inside one download.')
                observation = replace(observation, replaces=previous.id)
            existing = additions.get(observation.id) or self.by_id.get(observation.id)
            if existing:
                if existing != observation:
                    raise DataError('Observation ID already has different evidence.')
                continue
            if not isinstance(observation, Observation):
                raise DataError('Invalid or duplicate historical evidence.')
            if previous is None and observation.replaces:
                # A supplied link can move an observation to a different key.
                # Validate the entire chain before committing this source.
                prior = (confirmations.get(observation.replaces) or additions.get(observation.replaces)
                         or self.by_id.get(observation.replaces))
                if prior and prior.manual:
                    continue
                if isinstance(prior, MarketObservation) and (
                        not isinstance(observation, MarketObservation) or observation.confirmed < prior.confirmed
                        or observation.source != prior.source):
                    raise DataError('Downloaded history conflicts with previously verified observations.')
                explicit_correction = True
            additions[observation.id] = observation
            changes[key] = observation
            if observation.kind == 'price':
                price_days[self._price_day(observation)] = observation
        if not additions and not confirmations:
            return
        if explicit_correction:
            verified = replace(self.store, observations=tuple((self.by_id | additions | confirmations).values()))
            self.by_key = {o.key: o for o in active_observations(verified)}
            self.price_days = None
            self.store = verified
        else:
            self.by_key.update(changes)
            if self.price_days is not None:
                self.price_days.update(price_days)
        self.by_id.update(additions)
        if confirmations:
            self.by_id.update(confirmations)
            self.reconfirmed = True

    def active_rows(self):
        return self.by_key.values() if self.by_key is not None else active_observations(self.store)

    def result(self):
        if self.by_id is None or not self.reconfirmed and len(self.by_id) == len(self.store.observations):
            return self.store
        return replace(self.store, observations=tuple(self.by_id.values()))


def merge_download(store, observations):
    batch = _DownloadMerge(store)
    batch.add(observations)
    return batch.result()


def download_scope_observations(directory, journal, scope, store, start, end, target):
    """Fetch evidence through the requested end, independently of valued endpoints.

    Currencies come from saved events and observed prices, never a guessed default.
    Existing manual observations win; downloads do not certify history coverage.
    """
    from portfolio_app.portfolio.positions import read_snapshot
    from portfolio_app.ledger.security_history import selected_events, affected_positions
    from portfolio_app.derivatives.settlement_archive import SettlementArchive
    holdings = read_snapshot(directory / 'holdings.csv').holdings.set_index('position_id')
    batch = _DownloadMerge(store)
    errors, currencies = [], set()
    identities = set(scope.positions) | {b.position_id for b in journal.securities if b.account_id in scope.accounts}
    for identity in sorted(identities):
        if identity not in holdings.index or not holdings.loc[identity].ticker:
            continue
        try:
            with market_scope(directory):
                prices = fetch_security_prices(holdings.loc[identity].ticker, identity, start, end)
            if not prices:
                raise DataError('No historical prices returned.')
            batch.add(prices)
        except Exception as exc:
            errors.append(f'{identity}: {type(exc).__name__}; retry historical prices')
    subjects = set(scope.positions)
    for book in journal.securities:
        if book.position_id in scope.positions or book.account_id in scope.accounts:
            subjects.update((book.position_id, book.instrument_id))
            for event in selected_events(book):
                currencies.add(event.currency)
                currencies.update(c.currency for c in event.charges)
                currencies.update(c['currency'] for c in event.costs)
                currencies.update(c['currency'] for lot in event.lots for c in lot.costs)
    for book in journal.securities:
        for event in selected_events(book):
            if affected_positions(book,event).intersection(identities):
                currencies.add(event.valuation_currency)
    for event in journal.events:
        if event.account_id in scope.accounts or event.other_account_id in scope.accounts:
            currencies.update((event.currency, event.other_currency))
    for contract in journal.contracts:
        if not any(p.account_id in scope.accounts and p.contract_id == contract.id for p in journal.positions):
            continue
        subjects.add(contract.id)
        currencies.add(contract.currency)
        values = [Observation(uuid4().hex, 'price', contract.id, stamp, value.price, contract.currency,
            source='Accepted settlement archive') for stamp, value in SettlementArchive(directory).entries(contract).items()
            if start <= stamp <= end]
        batch.add(values)
    currencies.update(o.currency for o in batch.active_rows()
                      if o.subject in subjects or o.subject == scope.key)
    for currency in sorted(currencies - {'', target}):
        try:
            with market_scope(directory):
                rates = fetch_fx(currency, target, start, end)
            if not rates:
                raise DataError('No historical FX returned.')
            batch.add(rates)
        except Exception as exc:
            errors.append(f'{currency}/{target}: {type(exc).__name__}; retry historical FX')
    return batch.result(), errors
