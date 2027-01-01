"""Listed option discovery, dated marks and non-destructive history collection."""

from dataclasses import asdict, dataclass, replace
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from hashlib import sha256
from io import StringIO
import csv
import json
import math
from pathlib import Path
from uuid import uuid4
from zoneinfo import ZoneInfo

from portfolio_app.market.acquisition import Provenance, Result
from portfolio_app.market.contracts import Basis, DailyRequest
from portfolio_app.market.official_feeds import treasury_terms
from portfolio_app.market.option_curves import CurveEvidence, CurveInput, RateCheck, check_curve_input
from portfolio_app.market.option_reuse import ReusedPrices, check_price_times, usable_observations
from portfolio_app.market.option_symbols import (
    automatic_listings, matches_close, matches_contract, series_by_symbol, verified_chain,
)
from portfolio_app.market.provider_json import decode_json
from portfolio_app.market.service import current_market, market_for
from portfolio_app.derivatives.derivative_types import decimal, identifier, iso_date
from portfolio_app.derivatives.option_valuation import OptionMark
from portfolio_app.ledger.account_journal import OptionEvent, effective_events
from portfolio_app.ledger.options import OptionSeries
from portfolio_app.performance.history_observations import (
    Observation, index_observations, load_observations, save_observations,
)
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.workspace.storage import save_document

FILE = 'option-marks.json'
NY = ZoneInfo('America/New_York')
_PREMIUM_TIME = 'Premium · '
_SYMBOL = '\nOption symbol · '


def positive(value):
    try:
        if isinstance(value, bool):
            return None
        value = float(value)
        return value if math.isfinite(value) and value > 0 else None
    except (ValueError, TypeError, OverflowError):
        return None


@dataclass(frozen=True)
class Quote:
    contract_id: str
    date: str
    premium: Decimal | None
    spot: Decimal | None
    source: str
    retrieved: str
    delta: Decimal | None = None
    iv: Decimal | None = None
    rate: Decimal | None = None
    dividend: Decimal | None = None
    bid: Decimal | None = None
    ask: Decimal | None = None
    assumptions: str = ''
    gamma: Decimal | None = None
    theta: Decimal | None = None
    vega: Decimal | None = None
    rho: Decimal | None = None
    curve: CurveInput | None = None
    prior_rate: RateCheck | None = None
    reused: ReusedPrices | None = None
    symbol: str | None = None

    def __post_init__(self):
        identifier(self.contract_id)
        identifier(self.source)
        iso_date(self.date)
        if datetime.fromisoformat(self.retrieved).tzinfo is None:
            raise DataError('Include the quote retrieval time zone.')
        if self.symbol is not None:
            identifier(self.symbol, 'Option quote symbol')
            if len(self.symbol.splitlines()) != 1 or self.source == 'Manual':
                raise DataError('Unexpected automatic symbol for a manual option mark.')
        if self.curve:
            if self.rate is None or self.source == 'Manual':
                raise DataError('Unexpected Treasury evidence for this mark.')
            self.curve.verify(self.date)
            if self.curve.before_first_release:
                checked = datetime.fromisoformat(self.curve.before_first_release)
                premium = self.premium_time
                if not premium or premium > checked or datetime.fromisoformat(self.retrieved) > checked:
                    raise DataError('Invalid Treasury publication time for this mark.')
        if self.prior_rate and (self.prior_rate.date > self.date
                                or self.rate is not None and self.source != 'Manual'):
            raise DataError('Unexpected Treasury comparison for this mark.')
        for name in (
            'premium',
            'spot',
            'delta',
            'iv',
            'rate',
            'dividend',
            'bid',
            'ask',
            'gamma',
            'theta',
            'vega',
            'rho',
        ):
            v = getattr(self, name)
            if v is not None:
                v = decimal(v, name)
                if (
                    name in ('premium', 'spot', 'iv', 'bid', 'ask')
                    and v <= 0
                    and not (name == 'premium' and v == 0 and self.source == 'Manual')
                ):
                    raise DataError('Enter positive prices and volatility.')
                if name in ('gamma', 'vega') and v < 0:
                    raise DataError('Use positive long-unit gamma and vega.')
                if name == 'delta' and abs(v) > 1:
                    raise DataError('Delta must be between −1 and 1.')
                object.__setattr__(self, name, v)
        if self.reused is not None:
            self.reused.verify(self)

    def mark(self, contract):
        if self.contract_id != contract.id:
            raise DataError('Mismatched option series.')
        return OptionMark(contract, self.date, self.premium, self.spot, self.delta, self.source, self.retrieved,
                          price_inputs=self.reused.description() if self.reused else '')

    @property
    def premium_time(self):
        """Read the recorded observation instant from the v1 evidence lines.

        Older v1 records only carry a trading date. The retrieval timestamp
        cannot establish when a delayed premium traded.
        """
        times = [line[len(_PREMIUM_TIME):] for line in str(self.assumptions).splitlines()[1:]
                 if line.startswith(_PREMIUM_TIME)]
        if not times:
            return None
        try:
            raw, = times
            stamp = datetime.fromisoformat(raw)
            if stamp.tzinfo and stamp.astimezone(NY).date().isoformat() == self.date:
                return stamp
        except (ValueError, OverflowError):
            pass
        raise DataError('Invalid recorded option premium time.')


def read_quotes(directory):
    path = Path(directory) / FILE
    if not path.exists():
        return {}, None
    try:
        raw = path.read_bytes()
        doc = decode_json(raw)
        if doc['version'] != 1:
            raise DataError('Unsupported options file version.')
        curves = doc.get('curve_inputs', {})
        checks = doc.get('prior_rates', {})
        manual_checks = doc.get('manual_rate_checks', {})
        symbols = doc.get('quote_symbols', {})
        reused = doc.get('reused_inputs', {})
        if not isinstance(reused, dict) or not isinstance(symbols, dict):
            raise DataError('Invalid reused option prices.')
        if not all(isinstance(m, dict) for m in (curves, checks, manual_checks)):
            raise DataError('Invalid Treasury evidence.')
        quotes = {}
        for item in doc['quotes']:
            key = item['contract_id']
            if key in quotes:
                raise DataError('Duplicate option mark.')
            curve = CurveInput.read(curves[key]) if key in curves else None
            prior = manual_checks if item['source'] == 'Manual' else checks
            if key in (checks if prior is manual_checks else manual_checks):
                raise DataError('Unexpected Treasury comparison for this mark.')
            check = RateCheck.read(prior[key]) if key in prior else None
            prices = ReusedPrices(**reused[key]) if key in reused else None
            if prices:
                # The original v1 row contains only independent manual values.
                # A legacy edit cannot promote market inputs to explicit prices.
                fields = prices.fields()
                if any(item.get(name) is not None for name in fields):
                    raise DataError('Mismatched reused option prices.')
                item.update(fields)
            symbol = identifier(symbols[key]) if key in symbols else None
            assumptions = item.get('assumptions', '')
            if isinstance(assumptions, str) and _SYMBOL in assumptions:
                text, _, bound = assumptions.partition(_SYMBOL)
                if symbol and symbol != bound:
                    raise DataError('Mismatched option symbol.')
                item['assumptions'], symbol = text, identifier(bound)
            quotes[key] = Quote(**item, curve=curve, prior_rate=check, reused=prices, symbol=symbol)
            if symbol:
                check_price_times(quotes[key])
        if (reused.keys() | symbols.keys()) - quotes.keys():
            raise DataError('Unmatched reused option prices.')
        if (curves.keys() | checks.keys() | manual_checks.keys()) - quotes.keys():
            raise DataError('Unmatched Treasury evidence.')
        return quotes, sha256(raw).hexdigest()
    except (OSError, KeyError, TypeError, ValueError, OverflowError) as exc:
        raise DataError(f'Cannot load option marks: {exc}') from exc


def write_quotes(directory, quotes, revision, *, previous=None):
    # Older v1 readers unpack each quote directly. Keep the optional evidence
    # alongside those rows in the same atomically written document.
    if previous is None and revision is not None and any(q.source == 'Manual' for q in quotes.values()):
        previous, current = read_quotes(directory)
        if current != revision:
            raise DataError('Data changed since this editor was opened. Reload before saving.')
    doc = dict(version=1, quotes=[])
    for q in quotes.values():
        if q.source == 'Manual' and previous:
            # A user can replace every price and assumption. The independent
            # comparison still protects automatic estimates on other strikes.
            check = RateCheck.last(previous.get(q.contract_id))
            if check and check != q.prior_rate:
                q = replace(q, prior_rate=check)
        row = asdict(q)
        if symbol := row.pop('symbol'):
            check_price_times(q)
            doc.setdefault('quote_symbols', {})[q.contract_id] = symbol
            # Original v1 writers preserve evidence lines but drop new maps.
            row['assumptions'] += _SYMBOL + symbol
        if prices := row.pop('reused'):
            doc.setdefault('reused_inputs', {})[q.contract_id] = prices
            row.update(dict.fromkeys(q.reused.fields()))
        if check := row.pop('prior_rate'):
            if check['curve'] and check['curve']['before_first_release'] is None:
                check['curve'].pop('before_first_release')
            # Earlier readers reject any prior_rates entry for a manual row.
            field = 'manual_rate_checks' if q.source == 'Manual' else 'prior_rates'
            doc.setdefault(field, {})[q.contract_id] = check
        if curve := row.pop('curve'):
            if curve['mark_year'] is None:
                curve.pop('mark_year')
            if curve['before_first_release'] is None:
                curve.pop('before_first_release')
            doc.setdefault('curve_inputs', {})[q.contract_id] = curve
        doc['quotes'].append(row)
    content = json.dumps(doc, default=str, indent=2)
    save_document(Path(directory) / FILE, content + '\n', revision)


def usable_quotes(series, quotes):
    """Apply the same contract and symbol checks to saved marks and edits."""
    if not quotes:
        return {}
    series = tuple(series)
    listings = automatic_listings(series)
    usable = {}
    for c in series:
        q = usable_observations(quotes.get(c.id))
        if not q:
            continue
        compatible = listings.get(c.id) == c.provider_symbol and q.symbol in (None, c.provider_symbol)
        if q.reused and (not compatible or q.reused.checked_symbol != c.provider_symbol):
            q = q.reused.without_prices(q)
        if q.source == 'Manual' or compatible:
            usable[c.id] = q
    return usable


def mark_snapshot(journal, quotes, *, today=None):
    """Use one validated view for analysis, valuation and partial edits."""
    usable = usable_quotes(journal.option_series, quotes)
    marks = {
        c.id: q.mark(c)
        for c in journal.option_series
        if (q := usable.get(c.id))
        and (today is None or 0 <= (today - date.fromisoformat(q.date)).days <= 4 and today.isoformat() <= c.expiry)
    }
    return usable, marks


def recorded_marks(journal, quotes, *, today=None):
    return mark_snapshot(journal, quotes, today=today)[1]


def current_marks(directory, journal, today):
    quotes, _ = read_quotes(directory)
    return recorded_marks(journal, quotes, today=today)


def _publisher(source):
    if source.provider == 'yahoo' and source.origin == 'Yahoo Finance':
        return 'Yahoo'
    return f'{source.origin} ({source.provider})'


def _delivery(source):
    """Keep the original publisher distinct from its delivery route."""
    if not isinstance(source, Provenance):
        return 'Source not recorded'
    label = f'{source.origin} ({source.provider})'
    if source.fallback:
        label += f' · Alternative ({source.fallback})'
    return f'{label} · Retrieved {source.retrieved}'


def _same_mark(old, new):
    # Keep the original acquisition times when a repeat download adds no
    # evidence. Changes to any observation, input, route or fallback count.
    def evidence(quote):
        return [line.rsplit(' · Retrieved ', 1)[0] for line in str(quote.assumptions).splitlines()]

    # A new Treasury confirmation advances the time against which a later
    # revision is checked. A repeated cache hit retains the original source.
    if old.date != new.date or evidence(new) != evidence(old):
        return False
    curve = new.curve
    if curve and curve.before_first_release:
        if not old.curve or not old.curve.before_first_release:
            return False
        # Rechecking the calendar alone adds no market evidence.
        curve = replace(curve, before_first_release=old.curve.before_first_release)
        if curve != old.curve:
            return False
    return replace(new, retrieved=old.retrieved, assumptions=old.assumptions, curve=curve) == old


def select_quote(series, row, spot, now, *, quote_time=None, spot_time=None, provenance=None):
    """The last trade timestamp never certifies the age of a two-sided quote."""
    if (
        not matches_contract(series)
        or row['contractSymbol'] != series.provider_symbol
        or row['currency'] != series.currency
        or decimal(row['strike']) != series.strike
        or row.get('contractSize') != 'REGULAR'
    ):
        raise DataError('Provider terms differ from the recorded option.')
    bid, ask = positive(row.get('bid')), positive(row.get('ask'))
    stamp, price = row.get('lastTradeDate'), positive(row.get('lastPrice'))
    through = min(now, datetime.fromisoformat(provenance.retrieved)) if provenance else now
    source = f'{_publisher(provenance)} last trade' if provenance else 'Last trade (source not recorded)'
    midpoint = bool(
        quote_time
        and quote_time.tzinfo
        and quote_time <= through
        and 0 <= (now - quote_time).total_seconds() <= 900
        and bid
        and ask
        and bid <= ask
        and (ask - bid) / ((ask + bid) / 2) <= 0.20
    )
    if midpoint:
        stamp, price = quote_time, (bid + ask) / 2
        source = 'Indicative midpoint' + (f' · {_publisher(provenance)}' if provenance else '')
    if not price or not isinstance(stamp, datetime) or not stamp.tzinfo or stamp > through:
        return None
    day = stamp.astimezone(NY).date()
    if (now.astimezone(NY).date() - day).days > 4 or day.isoformat() > series.expiry:
        return None
    aligned = (
        positive(spot) and spot_time and spot_time.tzinfo and spot_time <= through
        and spot_time.astimezone(NY).date() == day
        and abs((stamp - spot_time).total_seconds()) <= 1800
    )
    iv = positive(row.get('impliedVolatility')) if aligned else None
    iv = iv if iv and 0.0001 < iv < 10 else None
    # The first line remains the compact assumption shown in the table.
    # The chain does not timestamp IV separately from the trade or spot.
    details = ['', f'Option chain · {_delivery(provenance)}', _PREMIUM_TIME + stamp.astimezone(NY).isoformat()]
    if aligned:
        details.append(f'Spot · {spot_time.astimezone(NY).isoformat()}')
    if iv is not None:
        details.append('IV · Chain estimate without a separate timestamp')
    return Quote(
        series.id,
        day.isoformat(),
        price,
        positive(spot) if aligned else None,
        source,
        provenance.retrieved if provenance else now.isoformat(),
        iv=iv,
        bid=bid if midpoint else None,
        ask=ask if midpoint else None,
        symbol=series.provider_symbol,
        assumptions='\n'.join(details),
    )


@dataclass(frozen=True)
class _Closes:
    rows: tuple
    source: Provenance | None

    def __iter__(self):
        return iter(self.rows)


class OptionReader:
    def __init__(self, market=None):
        self.market = market or current_market()

    def expiries(self, ticker):
        return self.market.expiries(ticker)

    def chain(self, ticker, expiry):
        # The workspace reader owns the lifetime and forced refresh of a chain.
        return self.market.chain(ticker, expiry)

    def dividends(self, ticker):
        return self.market.daily(DailyRequest(ticker, Basis.DIVIDENDS, period='2y', timeout=8))

    def spot_before(self, contract, trade):
        """Use completed unadjusted bars only. Yahoo timestamps each bar at its start."""
        try:
            bars = self.market.minute_closes(contract.listing, contract.currency)
        except ValueError:
            # No compatible observation. The trade premium stands on its own.
            return None
        prices = bars.prices
        minute = timedelta(minutes=1)
        index = prices.index.searchsorted(trade - minute, side='right') - 1
        if index < 0:
            return None
        end = prices.index[index].to_pydatetime() + minute
        price = positive(prices.iloc[index])
        if (
            not price
            or trade - end > timedelta(minutes=30)
            or end.astimezone(NY).date() != trade.astimezone(NY).date()
        ):
            return None
        return price, end, bars.source

    def history(self, contract, start, end):
        if not matches_contract(contract):
            raise DataError('Provider terms differ from the recorded option.')
        bars = self.market.daily(DailyRequest(contract.provider_symbol, Basis.PREMIUM, str(start), str(end),
                                              currency=contract.currency))
        data = bars.frame
        if (bars.currency != contract.currency or bars.instrument != contract.provider_symbol
                or bars.basis != Basis.PREMIUM):
            raise DataError('Check historical option series and currency.')
        rows = tuple((stamp.date().isoformat(), v) for stamp, v in data.Close.items() if positive(v))
        return _Closes(rows, bars.source)


# Compatibility for existing provider injection and instrumentation.
YahooOptions = OptionReader


def chain_series(chain, listing, underlying, expiry, right):
    chain = verified_chain(chain, listing, expiry)
    table = chain.calls if right == 'call' else chain.puts
    if table is None:
        return []
    return [
        OptionSeries(
            underlying, listing, 'USD', expiry, row.strike, right, 100, provider_symbol=row.contractSymbol
        )
        for row in table.itertuples()
        if row.currency == 'USD'
        and row.contractSize == 'REGULAR'
        and positive(row.strike)
        and isinstance(row.contractSymbol, str)
    ]


def _can_replace(old, quote):
    if not old or old.date < quote.date:
        return True
    if old.date > quote.date or old.source == 'Manual':
        return False
    if old.symbol and old.symbol != quote.symbol:
        return True
    before, after = old.premium_time, quote.premium_time
    if before is None:
        # A dated legacy mark can gain a precise observation on refresh.
        return datetime.fromisoformat(quote.retrieved) >= datetime.fromisoformat(old.retrieved)
    if after is None or after < before:
        return False
    if after == before:
        if old.premium != quote.premium and old.source != quote.source:
            raise DataError('Conflicting premiums for the same option trade.')
        if datetime.fromisoformat(quote.retrieved) < datetime.fromisoformat(old.retrieved):
            return False
    return True


def _lost_inputs(old, quote):
    """Keep the original complete record whole during a partial repeat read."""
    return (old.symbol in (None, quote.symbol) and old.date == quote.date and old.premium == quote.premium
            and (old.premium_time is None or old.premium_time == quote.premium_time)
            and (old.spot is not None and quote.spot is None or old.delta is not None and quote.delta is None))


@dataclass(frozen=True)
class MarkIssue:
    """Only apply a check to the exact evidence the worker left in place."""
    contract_id: str
    saved: Quote | None
    premium_failed: bool


@dataclass(frozen=True)
class OptionCheck:
    marks: tuple[MarkIssue, ...] = ()
    history_incomplete: bool | None = None  # None when only checking current quotes


def _tracked(state, now):
    day = now.astimezone(NY).date().isoformat()
    return {leg.contract.id: leg.contract for leg in state.options.values()
            if leg.quantity and leg.contract.provider_symbol and leg.contract.expiry >= day}


def _issues(contracts, quotes, verified, incomplete):
    return tuple(MarkIssue(key, saved, key not in verified)
                 for key in contracts if key not in verified or key in incomplete
                 if (saved := quotes.get(key)) is None or saved.source != 'Manual')


def refresh_quotes(directory, state, provider, now, enrich=None):
    errors, _, _ = _refresh_quotes(directory, state, provider, now, enrich, read_quotes(directory))
    return errors


def _refresh_quotes(directory, state, provider, now, enrich, snapshot, *, series=None):
    before, revision = snapshot
    quotes = before.copy()
    retained = CurveEvidence()
    for mark in quotes.values():
        retained.remember(mark)
    errors, groups = [], {}
    if series is None:
        series = (leg.contract for leg in state.options.values())
    listings = automatic_listings(series)
    tracked = _tracked(state, now)
    verified, incomplete = set(), set()
    for c in tracked.values():
        if listings.get(c.id) != c.provider_symbol:
            errors.append(f'{c.label}: Provider terms differ from the recorded option.')
            continue
        groups.setdefault((c.listing, c.expiry), {})[c.provider_symbol] = c
    for (symbol, expiry), contracts in groups.items():
        try:
            chain = verified_chain(provider.chain(symbol, expiry), symbol, expiry)
            underlying = chain.underlying or {}
            stamp = underlying.get('regularMarketTime')
            try:
                spot_time = datetime.fromtimestamp(stamp, timezone.utc) if stamp else None
            except (TypeError, ValueError, OverflowError, OSError):
                spot_time = None  # The premium has its own observation time.
            for right, rows in (('call', chain.calls), ('put', chain.puts)):
                if rows is None:
                    continue
                for row in rows.to_dict('records'):
                    c = contracts.get(row.get('contractSymbol'))
                    if c is None or c.right != right:
                        continue
                    try:
                        unit = underlying.get('currency')
                        same_unit = isinstance(unit, str) and unit == c.currency
                        q = select_quote(c, row, underlying.get('regularMarketPrice'), now,
                                         spot_time=spot_time if same_unit else None, provenance=chain.source)
                        saved = quotes.get(c.id)
                        old = usable_observations(saved)
                        if not q or (saved and saved.date > q.date) or not _can_replace(old, q):
                            continue
                    except (DataError, KeyError, TypeError, ValueError) as exc:
                        errors.append(f'{c.label}: {exc}')
                        continue
                    last = RateCheck.last(saved)
                    quotes[c.id] = q
                    if enrich and (q.spot is not None or isinstance(enrich, ModelInputs)):
                        try:
                            if q.spot is not None:
                                enriched = enrich(c, q)
                            else:
                                enriched = enrich(c, q, trade=q.premium_time,
                                    spot=positive(underlying.get('regularMarketPrice')) if same_unit else None,
                                    spot_time=spot_time)
                            if enriched is not q:
                                check_curve_input(last, enriched, retained)
                            quotes[c.id] = enriched
                        except Exception as exc:
                            errors.append(f'{c.label}: {exc}')
                    if last and quotes[c.id].rate is None:
                        # The premium advanced. The previous rate can still
                        # reject a conflicting delivery, never price this trade.
                        quotes[c.id] = replace(quotes[c.id], prior_rate=last)
                    # Check before restoring a richer earlier model. A repeat
                    # can confirm the premium without confirming its inputs.
                    verified.add(c.id)
                    if enrich and quotes[c.id].delta is None:
                        incomplete.add(c.id)
                    if old and (_same_mark(old, quotes[c.id]) or _lost_inputs(old, quotes[c.id])):
                        quotes[c.id] = old
                    retained.remember(quotes[c.id])
        except Exception as exc:
            errors.append(f'{symbol} {expiry}: {exc}')
    changed = before != quotes
    if changed:
        write_quotes(directory, quotes, revision, previous=before)
    return errors, changed, _issues(tracked, quotes, verified, incomplete)


def save_closes(directory, rows, *, manual=False, expected_revision=None, sources=None):
    """One validated write for the entire import. Preserve prior evidence and manual precedence."""
    store, rev = load_observations(directory)
    if manual and rev != expected_revision:
        raise DataError('Price history changed. Review the import again.')
    rows = tuple(rows)
    listings = {} if manual else automatic_listings(c for c, _, _ in rows)
    known = index_observations(store).closing_prices
    added, pending = [], {}
    for c, stamp, price in rows:
        if not manual and listings.get(c.id) != c.provider_symbol:
            raise DataError('Provider terms differ from the recorded option.')
        iso_date(stamp)
        if stamp > min(date.today().isoformat(), c.expiry):
            raise DataError('Option close after expiry or in the future.')
        old = pending.get((c.id, stamp)) or known.get(c.id, {}).get(stamp)
        if isinstance(old, list):
            raise DataError('Multiple prices for the same option and date.')
        if old:
            if manual:
                # An equal amount can still confirm a different source.
                if old.manual and matches_close(old, c, listings) and old.amount == decimal(price):
                    continue
            elif matches_close(old, c, listings):
                continue  # Including an edit made while a download was in flight.
            elif old.manual or rev != expected_revision:
                # Only correct a rejected automatic row from the snapshot
                # that actually triggered this backfill.
                raise DataError('Price history changed. Review the import again.')
        us = bool(c.provider_symbol and c.currency == 'USD')
        source = (sources or {}).get(c.id)
        label = f'{_publisher(source)} option close {source.retrieved}' if source else 'Option close (source not recorded)'
        obs = Observation(
            uuid4().hex,
            'price',
            c.id,
            stamp,
            decimal(price),
            c.currency,
            listing=c.provider_symbol,
            calendar='XNYS' if us else '',
            exchange_timezone='America/New_York' if us else '',
            source='Manual option close' if manual else label,
            replaces=old.id if old else '',
        )
        added.append(obs)
        pending[c.id, stamp] = obs
    if added:
        save_observations(directory, replace(store, observations=store.observations + tuple(added)), rev)
    return len(added)


def csv_contract_key(contract, series):
    """Offer the compact code only if the importer can unambiguously resolve it."""
    symbol = automatic_listings(series).get(contract.id)
    if symbol and not any(c.id == symbol for c in series):
        return symbol
    return contract.id


def _close_rows(content):
    try:
        reader = csv.DictReader(StringIO(content.lstrip('\ufeff')), strict=True)
        fields = reader.fieldnames or []
        names = {field.strip().casefold() for field in fields}
        if (len(names) != len(fields) or '' in names
                or not {'contract', 'date', 'close', 'currency'} <= set(fields)):
            raise DataError('Check the option close CSV columns.')
        for row in reader:
            if None in row or None in row.values():
                raise DataError('Check the option close CSV columns.')
            yield row
    except csv.Error as exc:
        raise DataError('Check the option close CSV columns.') from exc


def csv_closes(content, series):
    series = tuple(series)
    contracts = {c.id: c for c in series}
    symbols = series_by_symbol(series)
    result, seen = [], set()
    for row in _close_rows(content):
        key = row.get('contract')
        c = contracts.get(key) or symbols.get(key)
        if not c or (key not in contracts and not matches_contract(c)) or row.get('currency') != c.currency:
            raise DataError('Unknown contract or currency in CSV.')
        stamp = iso_date(row.get('date'))
        value = decimal(row.get('close'))
        if (c.id, stamp) in seen or value <= 0 or stamp > min(date.today().isoformat(), c.expiry):
            raise DataError('Invalid or duplicate close.')
        result.append((c, stamp, value))
        seen.add((c.id, stamp))
    if not result:
        raise DataError('No option closes found.')
    return result


def held_intervals(journal, through):
    """Union of active dates for each exact series, excluding flat closing dates."""
    contracts = {c.id: c for c in journal.option_series}
    quantities, starts = {}, {}
    for e in effective_events(journal):
        if not isinstance(e, OptionEvent):
            continue
        for fill in e.fills:
            key = e.strategy_id, fill.contract_id
            quantities[key] = quantities.get(key, 0) + fill.quantity
            if quantities[key]:
                starts.setdefault(key, e.date)
            else:
                start = starts.pop(key)
                if e.date > start:
                    yield contracts[fill.contract_id], start, e.date
    for (_, identity), start in starts.items():
        c = contracts[identity]
        end = min(through, date.fromisoformat(c.expiry)) + timedelta(days=1)
        if start < end.isoformat():
            yield c, start, end.isoformat()


def backfill(directory, journal, provider, through):
    count, errors, _ = _backfill(directory, journal, provider, through)
    return count, errors


def _backfill(directory, journal, provider, through):
    store, revision = load_observations(directory)
    known = index_observations(store).closing_prices
    from portfolio_app.performance.history_valuation import exchange_calendar

    through = min(through, datetime.now(NY).date() - timedelta(days=1))
    needed, errors, rows, sources = {}, [], [], {}
    listings = automatic_listings(journal.option_series)
    conflicts = set()
    for c, start, end in held_intervals(journal, through):
        if not c.provider_symbol:
            continue
        day, stop = date.fromisoformat(start), date.fromisoformat(end)
        existing = known.get(c.id, {})
        while day < stop and day <= through:
            stamp = day.isoformat()
            old = existing.get(stamp)
            if isinstance(old, list) or old and old.manual and not matches_close(old, c, listings):
                conflicts.add(c.label)
            elif day.weekday() < 5 and (not old or not matches_close(old, c, listings)):
                if c.currency != 'USD' or exchange_calendar('XNYS', day.year).is_session(stamp):
                    needed.setdefault(c, set()).add(stamp)
            day += timedelta(days=1)
    errors.extend(f'{label}: Check competing option prices or currencies.' for label in sorted(conflicts))
    incomplete = bool(errors)
    for c, days in needed.items():
        try:
            if listings.get(c.id) != c.provider_symbol:
                raise DataError('Provider terms differ from the recorded option.')
            end = (date.fromisoformat(max(days)) + timedelta(days=1)).isoformat()
            history = provider.history(c, min(days), end)
            sources[c.id] = getattr(history, 'source', None)
            additions = [
                (c, stamp, value)
                for stamp, value in history
                if stamp in days and positive(value)
            ]
            rows.extend(additions)
            if days.difference(stamp for _, stamp, _ in additions):
                incomplete = True
        except Exception as exc:
            incomplete = True
            errors.append(f'{c.label}: {exc}')
    try:
        count = save_closes(directory, rows, sources=sources, expected_revision=revision) if rows else 0
    except DataError as exc:
        return 0, [*errors, str(exc)], True
    return count, errors, incomplete


def _curve_input(year, load=None):
    if load is None:
        from portfolio_app.market.rate_feeds import treasury
        load = treasury

    try:
        result = load(year)
        if isinstance(result, Result):
            return result.require(), result.source
        return result, None  # Legacy injected mappings have no recorded delivery.
    except ValueError as exc:
        raise DataError('Missing dated Treasury yields.') from exc


def treasury_curve(year):
    """Daily USD par yields for callers requiring just the published rows."""
    return _curve_input(year)[0]


def _dated_rate(curve, day, expiry):
    """Interpolate quoted yields by term, clamp tails, approximate continuous rates."""
    import numpy as np

    stamp = max((d for d in curve if 0 <= (day - d).days <= 7), default=None)
    if not stamp:
        raise DataError('Missing dated Treasury yields.')
    row = curve[stamp]
    terms = [(n / 12, f'{n} Mo') for n in (1, 2, 3, 4, 6)] + [(n, f'{n} Yr') for n in (1, 2, 3, 5, 7, 10, 20, 30)]
    available = [(t, float(row[k])) for t, k in terms if row.get(k) not in (None, '', 'N/A')]
    if not available:
        raise DataError('Missing Treasury maturities.')
    t = (expiry - day).days / 365
    y = np.interp(t, *zip(*available))
    extrapolated = ' (flat extrapolation)' if t < available[0][0] or t > available[-1][0] else ''
    return 2 * math.log1p(y / 200), f'USD Treasury par proxy {stamp}{extrapolated}', stamp


def model_rate(curve, day, expiry):
    return _dated_rate(curve, day, expiry)[:2]


class ModelInputs:
    def __init__(self, provider, curve=None):
        self.provider, self.curve = provider, curve
        self.loaded, self.failed = set(), set()
        self.curves, self.curve_sources, self.histories = {}, {}, {}
        self.annual_sources = {}

    def _load_year(self, year):
        if year in self.failed:
            raise DataError('Missing dated Treasury yields.')
        if year in self.loaded:
            return
        try:
            rows, source = _curve_input(year, self.curve)
            if not rows or any(key.year != year for key in rows):
                raise DataError('Missing dated Treasury yields.')
        except Exception:
            # Keep the premium. A failed annual delivery cannot establish
            # that there was no more recent yield in the missing year.
            self.failed.add(year)
            raise
        self.curves.update(rows)
        self.curve_sources.update(dict.fromkeys(rows, source))
        if source:
            coverage = replace(source.coverage, first=min(rows).isoformat(), last=max(rows).isoformat())
            self.annual_sources[year] = replace(source, coverage=coverage)
        self.loaded.add(year)

    def __call__(self, c, q, *, trade=None, spot=None, spot_time=None):
        if c.currency != 'USD' or q.date >= c.expiry:
            return q
        if q.spot:
            return self._estimate(c, q)
        # A later stock price cannot be paired directly with an earlier premium.
        if not (
            trade and spot and spot_time
            and trade < spot_time <= datetime.fromisoformat(q.retrieved)
            and spot_time.astimezone(NY).date().isoformat() == q.date
        ):
            return q
        matched = self.provider.spot_before(c, trade)
        if not matched:
            return q
        from portfolio_app.derivatives.option_model import with_greeks

        price, end, source = matched
        fitted = self._estimate(c, replace(q, spot=price, iv=None))
        if fitted.iv is None:
            return q
        projected = with_greeks(c, replace(fitted, spot=spot, premium=None))
        return replace(
            projected,
            premium=q.premium,
            assumptions=(
                f'{fitted.assumptions}\nSpot · {spot_time.astimezone(NY).isoformat()}\nIV from trade at {trade.astimezone(NY).isoformat()} and 1m close '
                f'{price:g} at {end.isoformat()} · IV held constant · {_delivery(source)}'
            ),
        )

    def _estimate(self, c, q):
        from portfolio_app.derivatives.option_model import with_greeks
        from portfolio_app.market.rate_feeds import curve_eligible, pending_first_curve

        day = date.fromisoformat(q.date)
        first = day - timedelta(days=7)
        pending = None
        if first.year != day.year and day.year not in self.loaded and day.year not in self.failed:
            pending = pending_first_curve(day)
        if not pending:
            self._load_year(day.year)
        if first.year != day.year and not any(d.year == day.year and d <= day for d in self.curves):
            self._load_year(first.year)
        # A January quote may use a December yield. Attribute the exact row
        # selected by the model, never just the most recently fetched file.
        rate, label, observed = _dated_rate(self.curves, day, date.fromisoformat(c.expiry))
        if c.listing not in self.histories:
            self.histories[c.listing] = (None, None)
            bars = self.provider.dividends(c.listing)
            if bars.currency == c.currency and 'Dividends' in bars.frame:
                self.histories[c.listing] = bars.frame.Dividends, getattr(bars, 'source', None)
        dividends, dividend_source = self.histories[c.listing]
        start = day - timedelta(days=365)
        if dividends is None or dividends.empty or dividends.index.min().date() > start:
            raise DataError('Missing dividend history.')
        # A later row in shared history cannot establish coverage on the mark date.
        dates = dividends.index.date
        trailing = dividends[(dates > start) & (dates <= day)]
        if trailing.empty or trailing.index.max().date() < day - timedelta(days=4):
            raise DataError('Missing dividend history.')
        if len(trailing) < 200 or trailing.isna().any():
            raise DataError('Incomplete dividend history.')
        dividend = float(trailing.sum()) / float(q.spot)
        summary = f'{label} · trailing 365-day yield through {day} held constant'
        details = q.assumptions.splitlines()[1:]
        if q.iv is None:
            details.append('IV · Implied by premium')
        origin = self.curve_sources[observed]
        mark_year = self.annual_sources.get(day.year) if observed.year != day.year else None
        if (not curve_eligible(observed.year, self.annual_sources.get(observed.year), mark=day)
                or not curve_eligible(day.year, mark_year, mark=day)):
            raise DataError('Missing dated Treasury yields.')
        if pending:
            # A slow download may have crossed the first possible release.
            pending = pending_first_curve(day)
            if not origin or not pending:
                raise DataError('Missing dated Treasury yields.')
        curve = CurveInput(observed.isoformat(), treasury_terms(self.curves[observed]), origin,
                           mark_year, pending) if origin else None
        details.append(f'Rate · {observed} · {_delivery(origin)}')
        span = f'{trailing.index.min().date()} – {trailing.index.max().date()}'
        details.append(f'Dividend history · {span} · {_delivery(dividend_source)}')
        return with_greeks(
            c,
            replace(
                q,
                rate=rate,
                curve=curve,
                dividend=dividend,
                assumptions='\n'.join([summary, *details]),
            ),
        )


def update_market(directory, journal, state, *, history, provider=None, now=None):
    """Keep pricing, model and history failures separate. Never publish exception text."""
    provider = provider or OptionReader(market_for(directory))
    snapshot = read_quotes(directory)
    now = now or datetime.now(timezone.utc)
    try:
        _, changed, issues = _refresh_quotes(directory, state, provider, now, ModelInputs(provider), snapshot,
                                             series=journal.option_series)
    except Exception:
        # A failed write must not advertise an uncommitted premium. A
        # concurrent replacement will no longer match the earlier snapshot.
        changed = False
        issues = _issues(_tracked(state, now), snapshot[0], set(), set())
    gap = None
    if history:
        try:
            count, _, gap = _backfill(directory, journal, provider, now.astimezone(NY).date())
            changed |= bool(count)
        except Exception:
            gap = True
    return changed, OptionCheck(issues, gap)
