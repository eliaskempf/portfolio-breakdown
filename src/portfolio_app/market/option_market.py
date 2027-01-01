"""Yahoo option adapter, dated marks and non-destructive history collection."""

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

from portfolio_app.derivatives.derivative_types import decimal, identifier, iso_date
from portfolio_app.derivatives.option_valuation import OptionMark
from portfolio_app.ledger.account_journal import OptionEvent, effective_events
from portfolio_app.ledger.options import OptionSeries
from portfolio_app.performance.history_observations import Observation, load_observations, save_observations
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.workspace.storage import save_document

FILE = 'option-marks.json'
NY = ZoneInfo('America/New_York')


def positive(value):
    try:
        value = float(value)
        return value if math.isfinite(value) and value > 0 else None
    except (ValueError, TypeError):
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

    def __post_init__(self):
        identifier(self.contract_id)
        identifier(self.source)
        iso_date(self.date)
        if datetime.fromisoformat(self.retrieved).tzinfo is None:
            raise DataError('Include the quote retrieval time zone.')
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

    def mark(self, contract):
        if self.contract_id != contract.id:
            raise DataError('Mismatched option series.')
        return OptionMark(contract, self.date, self.premium, self.spot, self.delta, self.source)


def read_quotes(directory):
    path = Path(directory) / FILE
    if not path.exists():
        return {}, None
    try:
        raw = path.read_bytes()
        doc = json.loads(raw)
        if doc['version'] != 1:
            raise DataError('Unsupported options file version.')
        quotes = [Quote(**item) for item in doc['quotes']]
        return {q.contract_id: q for q in quotes}, sha256(raw).hexdigest()
    except (OSError, KeyError, TypeError, ValueError) as exc:
        raise DataError(f'Cannot load option marks: {exc}') from exc


def write_quotes(directory, quotes, revision):
    content = json.dumps(dict(version=1, quotes=[asdict(q) for q in quotes.values()]), default=str, indent=2)
    save_document(Path(directory) / FILE, content + '\n', revision)


def current_marks(directory, journal, today):
    quotes, _ = read_quotes(directory)
    selected = {}
    for c in journal.option_series:
        q = quotes.get(c.id)
        if q and 0 <= (today - date.fromisoformat(q.date)).days <= 4 and today.isoformat() <= c.expiry:
            selected[c.id] = q.mark(c)
    return selected


def select_quote(series, row, spot, now, *, quote_time=None, spot_time=None):
    """The last trade timestamp never certifies the age of a two-sided quote."""
    if (
        row['contractSymbol'] != series.provider_symbol
        or row['currency'] != series.currency
        or decimal(row['strike']) != series.strike
        or row.get('contractSize') != 'REGULAR'
        or series.multiplier != 100
        or series.revision != 'standard'
    ):
        raise DataError('Provider terms differ from the recorded option.')
    bid, ask = positive(row.get('bid')), positive(row.get('ask'))
    stamp, price, source = row.get('lastTradeDate'), positive(row.get('lastPrice')), 'Yahoo last trade'
    if (
        quote_time
        and quote_time.tzinfo
        and 0 <= (now - quote_time).total_seconds() <= 900
        and bid
        and ask
        and bid <= ask
        and (ask - bid) / ((ask + bid) / 2) <= 0.20
    ):
        stamp, price, source = quote_time, (bid + ask) / 2, 'Indicative midpoint'
    if not price or not isinstance(stamp, datetime) or not stamp.tzinfo or stamp > now:
        return None
    day = stamp.astimezone(NY).date()
    if (now.astimezone(NY).date() - day).days > 4 or day.isoformat() > series.expiry:
        return None
    aligned = (
        positive(spot) and spot_time and spot_time.tzinfo and spot_time <= now
        and spot_time.astimezone(NY).date() == day
        and abs((stamp - spot_time).total_seconds()) <= 1800
    )
    iv = positive(row.get('impliedVolatility')) if aligned else None
    return Quote(
        series.id,
        day.isoformat(),
        price,
        positive(spot) if aligned else None,
        source,
        now.isoformat(),
        iv=iv if iv and 0.0001 < iv < 10 else None,
        bid=bid if source == 'Indicative midpoint' else None,
        ask=ask if source == 'Indicative midpoint' else None,
    )


class YahooOptions:
    def __init__(self):
        self.tickers = {}
        self.chains = {}
        self.minutes = {}

    def ticker(self, symbol):
        import yfinance as yf

        if symbol not in self.tickers:
            self.tickers[symbol] = yf.Ticker(symbol)
        return self.tickers[symbol]

    def expiries(self, ticker):
        return self.ticker(ticker).options

    def chain(self, ticker, expiry):
        key = ticker, expiry
        if key not in self.chains:
            self.chains[key] = self.ticker(ticker).option_chain(expiry)
        return self.chains[key]

    def spot_before(self, contract, trade):
        """Use completed unadjusted bars only. Yahoo timestamps each bar at its start."""
        key = contract.listing, contract.currency
        if key not in self.minutes:
            self.minutes[key] = None
            ticker = self.ticker(contract.listing)
            bars = ticker.history(period='5d', interval='1m', auto_adjust=False, actions=False, timeout=8)
            meta = ticker.history_metadata
            if (
                not bars.empty
                and meta.get('currency') == contract.currency
                and meta.get('symbol') == contract.listing
                and meta.get('dataGranularity') == '1m'
                and bars.index.tz is not None
            ):
                self.minutes[key] = bars.Close.dropna().sort_index()
        prices = self.minutes[key]
        if prices is None:
            return None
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
        return price, end

    def history(self, contract, start, end):
        instrument = self.ticker(contract.provider_symbol)
        data = instrument.history(start=start, end=end, auto_adjust=False, actions=False, timeout=10)
        if data.empty:
            return []
        if instrument.history_metadata.get('currency') != contract.currency:
            raise DataError('Check historical quote currency.')
        return [(stamp.date().isoformat(), v) for stamp, v in data.Close.items() if positive(v)]


def chain_series(chain, listing, underlying, expiry, right):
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


def refresh_quotes(directory, state, provider, now, enrich=None):
    quotes, revision = read_quotes(directory)
    errors, groups = [], {}
    for leg in state.options.values():
        c = leg.contract
        if leg.quantity and c.provider_symbol and c.expiry >= now.astimezone(NY).date().isoformat():
            groups.setdefault((c.listing, c.expiry), {})[c.provider_symbol] = c
    before = quotes.copy()
    for (symbol, expiry), contracts in groups.items():
        try:
            chain = provider.chain(symbol, expiry)
            underlying = chain.underlying or {}
            stamp = underlying.get('regularMarketTime')
            try:
                spot_time = datetime.fromtimestamp(stamp, timezone.utc) if stamp else None
            except (TypeError, ValueError, OverflowError, OSError):
                spot_time = None  # The premium has its own timestamp.
            for right, rows in (('call', chain.calls), ('put', chain.puts)):
                if rows is None:
                    continue
                for row in rows.to_dict('records'):
                    c = contracts.get(row.get('contractSymbol'))
                    if c is None or c.right != right:
                        continue
                    try:
                        spot = None
                        if (
                            underlying.get('symbol', symbol) == symbol
                            and underlying.get('currency', c.currency) == c.currency
                        ):
                            spot = positive(underlying.get('regularMarketPrice'))
                        q = select_quote(c, row, spot, now, spot_time=spot_time)
                    except (DataError, KeyError, TypeError, ValueError) as exc:
                        errors.append(f'{c.label}: {exc}')
                        continue
                    old = quotes.get(c.id)
                    if not q or old and (old.date > q.date or old.source == 'Manual' and old.date == q.date):
                        continue
                    quotes[c.id] = q
                    if enrich:
                        try:
                            quotes[c.id] = enrich(
                                c, q, trade=row.get('lastTradeDate'), spot=spot, spot_time=spot_time
                            )
                        except Exception as exc:
                            errors.append(f'{c.label}: {exc}')
                    if old and replace(quotes[c.id], retrieved=old.retrieved) == old:
                        quotes[c.id] = old
        except Exception as exc:
            errors.append(f'{symbol} {expiry}: {exc}')
    if before != quotes:
        write_quotes(directory, quotes, revision)
    return errors


def save_closes(directory, rows, *, manual=False, expected_revision=None):
    """One validated write for the entire import. Preserve prior evidence and manual precedence."""
    store, rev = load_observations(directory)
    if manual and rev != expected_revision:
        raise DataError('Price history changed. Review the import again.')
    known = {(o.subject, o.date): o for o in store.active if o.kind == 'price' and o.side == 'close'}
    added = []
    for c, stamp, price in rows:
        iso_date(stamp)
        if stamp > min(date.today().isoformat(), c.expiry):
            raise DataError('Option close after expiry or in the future.')
        old = known.get((c.id, stamp))
        if old and (not manual or old.amount == decimal(price)):
            continue
        us = bool(c.provider_symbol and c.currency == 'USD')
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
            source='Manual option close'
            if manual
            else 'Yahoo option close ' + datetime.now(timezone.utc).isoformat(),
            replaces=old.id if old else '',
        )
        added.append(obs)
        known[c.id, stamp] = obs
    if added:
        save_observations(directory, replace(store, observations=store.observations + tuple(added)), rev)
    return len(added)


def csv_closes(content, series):
    contracts = {c.id: c for c in series}
    symbols = {c.provider_symbol: c for c in series if c.provider_symbol}
    result, seen = [], set()
    for row in csv.DictReader(StringIO(content.lstrip('\ufeff'))):
        c = contracts.get(row.get('contract')) or symbols.get(row.get('contract'))
        if not c or row.get('currency') != c.currency:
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
    store, _ = load_observations(directory)
    known = {(o.subject, o.date) for o in store.active if o.kind == 'price' and o.side == 'close'}
    from portfolio_app.performance.history_valuation import exchange_calendar

    through = min(through, datetime.now(NY).date() - timedelta(days=1))
    needed, errors, rows = {}, [], []
    for c, start, end in held_intervals(journal, through):
        if not c.provider_symbol:
            continue
        day = date.fromisoformat(start)
        while day < date.fromisoformat(end) and day <= through:
            if day.weekday() < 5 and (c.id, day.isoformat()) not in known:
                if c.currency != 'USD' or exchange_calendar('XNYS', day.year).is_session(day.isoformat()):
                    needed.setdefault(c, set()).add(day.isoformat())
            day += timedelta(days=1)
    for c, days in needed.items():
        try:
            end = (date.fromisoformat(max(days)) + timedelta(days=1)).isoformat()
            rows.extend(
                (c, stamp, value)
                for stamp, value in provider.history(c, min(days), end)
                if stamp in days and positive(value)
            )
        except Exception as exc:
            errors.append(f'{c.label}: {exc}')
    return save_closes(directory, rows), errors


def treasury_curve(year):
    """Daily USD par yields. Read once per year within a refresh batch."""
    from urllib.request import urlopen

    url = (
        'https://home.treasury.gov/resource-center/data-chart-center/interest-rates/'
        f'daily-treasury-rates.csv/{year}/all?type=daily_treasury_yield_curve'
        f'&field_tdr_date_value={year}&page&_format=csv'
    )
    with urlopen(url, timeout=8) as response:
        records = csv.DictReader(StringIO(response.read().decode('utf-8-sig')))
    return {datetime.strptime(row['Date'], '%m/%d/%Y').date(): row for row in records}


def model_rate(curve, day, expiry):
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
    return 2 * math.log1p(y / 200), f'USD Treasury par proxy {stamp}{extrapolated}'


class ModelInputs:
    def __init__(self, provider, curve=treasury_curve):
        self.provider, self.curve = provider, curve
        self.curves, self.histories = {}, {}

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

        price, end = matched
        fitted = self._estimate(c, replace(q, spot=price, iv=None))
        projected = with_greeks(c, replace(fitted, spot=spot, premium=None))
        return replace(
            projected,
            premium=q.premium,
            assumptions=(
                f'{fitted.assumptions} · IV from trade at {trade.astimezone(NY).isoformat()} and 1m close '
                f'{price:g} at {end.isoformat()} · IV held constant to {spot_time.astimezone(NY).isoformat()}'
            ),
        )

    def _estimate(self, c, q):
        from portfolio_app.derivatives.option_model import with_greeks

        day = date.fromisoformat(q.date)
        for year in {day.year, (day - timedelta(days=7)).year}:
            if year not in self.curves:
                self.curves[year] = {}
                self.curves[year] = self.curve(year)
        rate, source = model_rate(
            {d: row for curve in self.curves.values() for d, row in curve.items()},
            day,
            date.fromisoformat(c.expiry),
        )
        if c.listing not in self.histories:
            self.histories[c.listing] = None
            ticker = self.provider.ticker(c.listing)
            data = ticker.history(period='2y', auto_adjust=False, actions=True, timeout=8)
            if ticker.history_metadata.get('currency') == c.currency and 'Dividends' in data:
                self.histories[c.listing] = data.Dividends
        dividends = self.histories[c.listing]
        start = day - timedelta(days=365)
        if (
            dividends is None
            or dividends.empty
            or dividends.index.min().date() > start
            or dividends.index.max().date() < day - timedelta(days=4)
        ):
            raise DataError('Missing dividend history.')
        trailing = dividends[(dividends.index.date > start) & (dividends.index.date <= day)]
        if len(trailing) < 200 or trailing.isna().any():
            raise DataError('Incomplete dividend history.')
        dividend = float(trailing.sum()) / float(q.spot)
        return with_greeks(
            c,
            replace(
                q,
                rate=rate,
                dividend=dividend,
                assumptions=f'{source} · trailing 365-day yield through {day} held constant',
            ),
        )


def update_market(directory, journal, state, *, history, provider=None):
    provider = provider or YahooOptions()
    before = read_quotes(directory)[1]
    now = datetime.now(timezone.utc)
    errors = refresh_quotes(directory, state, provider, now, enrich=ModelInputs(provider))
    count = 0
    if history:
        count, issues = backfill(directory, journal, provider, now.astimezone(NY).date())
        errors.extend(issues)
    return bool(count or read_quotes(directory)[1] != before), errors
