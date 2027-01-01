"""Private, revision-guarded tax inputs and bounded public market observations."""
from dataclasses import asdict
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from functools import partial
from hashlib import sha256
import json
from pathlib import Path
import re

from portfolio_app.market.contracts import Basis, DailyRequest
from portfolio_app.market.currencies import quote_unit
from portfolio_app.market.service import current_market, market_scope
from portfolio_app.market.acquisition import Unavailable, preserves_order, read_source
from portfolio_app.market.fixings import FixingBatch, SavedFixings, dated_fixings, fixing_units, parse_ecb as parse_ecb
from portfolio_app.market.target_calendar import fixing_release, target_day
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.workspace.storage import save_document, revision
from portfolio_app.taxes.tax_fixings import ComparedFixings, WorkspaceFixings, confirmed_fixings, retain_confirmation
from portfolio_app.taxes.vorabpauschale import FundInputs, number, ZERO

FILE = 'tax-inputs.json'


def evidence_key(year, instrument):
    return f'{year}:{instrument}'


def load_inputs(directory):
    path = Path(directory)/FILE
    if not path.exists():
        return {'version': 1, 'funds': {}, 'settings': {}}, None
    content = path.read_bytes()
    try:
        raw = json.loads(content)
        validate_inputs(raw)
    except (ValueError, TypeError, KeyError, ArithmeticError):
        raise DataError('Tax inputs are invalid. Restore or correct the private tax-inputs file.') from None
    return raw, sha256(content).hexdigest()


def validate_inputs(raw):
    if raw['version'] != 1 or not isinstance(raw['funds'], dict) or not isinstance(raw['settings'], dict):
        raise ValueError('Invalid tax input version')
    for value in raw['funds'].values():
        if not isinstance(value, dict):
            raise ValueError('Invalid fund evidence')
        for field in ('start_price', 'end_price', 'distributions', 'payout_override', 'expected_distributions', 'exemption'):
            if value.get(field) not in (None, ''):
                number(value[field], field)
        if not isinstance(value.get('exemption_confirmed', False), bool):
            raise ValueError('Invalid exemption confirmation')
        if value.get('distribution_mode', 'Automatic') not in ('Automatic', 'Unknown', 'Accumulating / no distributions', 'Distributing', 'Market history', 'Manual total'):
            raise ValueError('Invalid distributions')
        if value.get('price_basis', 'Market-price estimate') not in ('Market-price estimate', 'Redemption prices', 'Statutory market-price fallback'):
            raise ValueError('Invalid price basis')
        FundInputs(2026, exemption=value.get('exemption', '0'))
    from portfolio_app.taxes.vorabpauschale import TaxLot
    if not isinstance(raw.get('ownership', {}), dict):
        raise ValueError('Invalid ownership inputs')
    for value in raw.get('ownership', {}).values():
        if not isinstance(value.get('fingerprint'), str) or len(value['fingerprint']) != 64:
            raise ValueError('Invalid ownership revision')
        for lot in value['lots']:
            TaxLot(lot['quantity'], lot['acquired'])
    from portfolio_app.taxes.vorabpauschale import estimate_tax
    estimate_tax(0, church_rate=raw['settings'].get('church_rate', '0'))


def save_inputs(directory, raw, expected_revision):
    validate_inputs(raw)
    save_document(Path(directory)/FILE, json.dumps(raw, ensure_ascii=False, indent=2)+'\n', expected_revision)


def market_key(year, instrument, ticker):
    return ('tax', year, instrument, ticker)


def cache_path(directory, year, instrument, ticker=None):
    # The original instrument-only filename remains a read-only migration source.
    key = evidence_key(year, instrument) if ticker is None else json.dumps(market_key(year, instrument, ticker))
    token = sha256(key.encode()).hexdigest()
    return Path(directory)/'.cache'/'tax'/f'{token}.json'


def _day(value):
    day = date.fromisoformat(value)
    if day.isoformat() != value:
        raise DataError('Invalid tax market date')
    return day


def _price_windows(year, first, last, boundary):
    return first <= f'{year}-01-10', (boundary - date.fromisoformat(last)).days <= 10


def _validate_observations(data, year, ticker, as_of):
    first, last = _day(data['start_date']), _day(data['end_date'])
    if (data['ticker'] != ticker or data['currency'] != 'EUR' or first.year != year or last.year != year
            or first > last or last > as_of):
        raise DataError('Invalid tax market observations')
    for field in ('start_price', 'end_price'):
        if data[field] is not None and number(data[field]) <= 0:
            raise DataError('Invalid tax market price')
    if data['distributions'] is not None:
        number(data['distributions'])
    if price := read_source(data.get('price_source')):
        unit = price.coverage.currency
        if unit and quote_unit(unit)[0] != data.get('original_currency'):
            raise DataError('Invalid tax market currency')
    if 'fixing_source' in data:
        source = read_source(data['fixing_source'])
        if (not source or source.origin != 'ECB' or source.coverage.currency != data['original_currency']
                or not isinstance(data['fixings'], dict) or data['original_currency'] == 'EUR'):
            raise DataError('Invalid tax reference source')
        published = {}
        for day, fixing in data['fixings'].items():
            rate = fixing_units(number(fixing['units_per_eur']))
            if (not first <= _day(day) <= last
                    or not 0 <= (_day(day) - _day(fixing['effective'])).days <= 7
                    or source.coverage.last and not _day(fixing['effective']) <= _day(source.coverage.last) <= as_of
                    or source.coverage.first and _day(source.coverage.first) > _day(fixing['effective'])
                    or published.setdefault(fixing['effective'], rate) != rate):
                raise DataError('Invalid tax reference fixing')
    dates = data['distribution_dates']
    if (not isinstance(dates, list) or not isinstance(data['splits'], list) or len(dates) != data['distribution_count']
            or any(not first <= _day(day) <= last for day in dates)
            or any(not first <= _day(day) <= last or number(ratio) <= 0
                   for day, ratio in data['splits'])):
        raise DataError('Invalid tax market actions')
    if 'fixings' in data or 'fixing_source' in data:
        converted = set(dates)
        converted.update(data[side+'_date'] for side in ('start', 'end') if data[side+'_price'] is not None)
        if not data.get('fixing_source') or set(data['fixings']) != converted:
            raise DataError('Incomplete tax fixing evidence')


def _snapshot(directory, year, instrument, ticker, today, *, keep_future=False):
    if not ticker:
        return {}
    path = cache_path(directory, year, instrument, ticker)
    try:
        try:
            content = path.read_bytes()
        except FileNotFoundError:
            content = cache_path(directory, year, instrument).read_bytes()
        raw = json.loads(content)
        if raw['year'] != year or raw['instrument'] != instrument or raw['ticker'] != ticker:
            return {}
        if raw.get('error'):
            if 'failed_on' not in raw:
                # Legacy failures overwrote fetched_on. The success date is unknown.
                raw['failed_on'] = raw.pop('fetched_on')
            later_failure = _day(raw['failed_on']) > today
            if 'fetched_on' not in raw:
                return {} if later_failure else {k: raw[k] for k in ('year', 'instrument', 'ticker', 'failed_on', 'error')}
            if later_failure:
                # Ignore an impossible retry deadline independently of the
                # verified observations it did not replace.
                raw.pop('failed_on')
                raw.pop('retry_after_fixing', None)
                raw.pop('error')
        fetched = _day(raw['fetched_on'])
        if fetched > today and not keep_future:
            return {}
        _validate_observations(raw, year, ticker, fetched)
        return raw
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def read_market(directory, year, instrument, ticker):
    today = date.today()
    data = _snapshot(directory, year, instrument, ticker, today)
    if not data.get('fetched_on'):
        return data
    # Reapply the same price windows as market_from_frame against today's
    # boundary. Even a 31 December bar retrieved that day can still be live.
    boundary = min(today, date(year, 12, 31))
    start, end = _price_windows(year, data['start_date'], data['end_date'], boundary)
    if not start:
        data['start_price'] = None
    if not end or year < today.year and data['fetched_on'] <= boundary.isoformat():
        data['end_price'] = None
    if data['start_price'] is None or data['end_price'] is None:
        data['distributions'] = None
    for side in ('start', 'end'):
        if data[side + '_price'] is None:
            data.pop(side + '_date')
    return data


def to_eur(amount, currency, day, rates, *, used=None):
    if currency == 'EUR':
        return amount
    # ECB publishes on working days. Use the latest published rate on/before
    # the event (bounded to seven calendar days), never a subsequent rate.
    stamp = date.fromisoformat(day)
    for delta in range(8):
        effective = (stamp-timedelta(days=delta)).isoformat()
        row = rates.get(effective, {})
        if (value := row.get(currency)) is not None:
            rate = fixing_units(value)
            try:
                converted = amount / rate
            except ArithmeticError:
                raise DataError('Invalid tax reference conversion') from None
            if not converted.is_finite() or amount and not converted:
                raise DataError('Invalid tax reference conversion')
            if used is not None:
                used[day] = {'effective': effective, 'units_per_eur': str(rate)}
            return converted
    raise DataError('Dated ECB reference rate missing')


def market_from_frame(frame, currency, year, as_of, rates, *, multiplier=Decimal(1), fixing_loader=None):
    """Restore as-traded units, then normalize to the selected year-end units.

    Yahoo Close/dividends may be split normalized even with auto_adjust=False.
    The request therefore includes actions through today, including later splits.
    """
    required = {'Close', 'Stock Splits', 'Dividends'}
    if frame.empty or not required <= set(frame.columns):
        raise DataError('Price history lacks distribution or split evidence')
    daily, factor = [], Decimal(1)
    for stamp, row in frame.sort_index(ascending=False).iterrows():
        split = number(row['Stock Splits'], 'Split ratio')
        dividend = number(row['Dividends'], 'Distribution')
        close = row['Close']
        day = stamp.date().isoformat()
        if close == close and close > 0:
            daily.append((day, number(close)*factor*multiplier, dividend*factor*multiplier, split))
        elif dividend or split:
            raise DataError('Corporate action has no usable price')
        if split:
            factor *= split
    daily.reverse()
    start, end = f'{year}-01-01', min(f'{year}-12-31', as_of)
    selected = [r for r in daily if start <= r[0] <= end]
    if not selected:
        raise DataError('No observations in the calculation year')
    actions = [(day, ratio) for day, _, _, ratio in selected if ratio and ratio != 1]
    used = {}
    def normal(amount, day):
        for split_day, ratio in actions:
            if split_day > day:
                amount /= ratio
        return to_eur(amount, currency, day, rates, used=used)
    first, last = selected[0], selected[-1]
    has_start, has_end = _price_windows(year, first[0], last[0], date.fromisoformat(end))
    fixing = None
    if fixing_loader is not None and currency != 'EUR':
        required = {day for day, _, dividend, _ in selected if dividend}
        if has_start:
            required.add(first[0])
        if has_end:
            required.add(last[0])
        if required:
            fixing = fixing_loader(required)
            rates = fixing.require()
    distributions = [(day, normal(dividend, day)) for day, _, dividend, _ in selected if dividend]
    return {
        'start_price': str(normal(first[1], first[0])) if has_start else None,
        'end_price': str(normal(last[1], last[0])) if has_end else None,
        'start_date': first[0], 'end_date': last[0],
        # Quote subunits do not establish the provider's dividend currency unit.
        # Keep usable prices while requiring an explicit distribution assumption.
        'distributions': str(sum((value for _, value in distributions), ZERO)) if multiplier == 1 or not distributions else None,
        'distribution_count': len(distributions),
        'distribution_note': 'Distribution currency unit needs review' if multiplier != 1 and distributions else '',
        'distribution_dates': [day for day, _ in distributions],
        'splits': [(day, str(ratio)) for day, ratio in actions],
        'source': 'Split-normalized market history and actions',
        **({'fixing_source': asdict(fixing.source), 'fixings': used} if fixing else {}),
        'currency': 'EUR', 'original_currency': currency,
    }


def _saved_fixings(previous):
    if previous.get('fixings'):
        return SavedFixings(read_source(previous['fixing_source']), tuple(
            (day, row['effective'], number(row['units_per_eur'])) for day, row in previous['fixings'].items()))


def consistent_conversions(markets):
    """Keep simultaneous estimates consistent during a partial refresh or correction."""
    converted = {key: _saved_fixings(row) for key, row in markets.items() if row.get('fixings')}
    if len(converted) < 2:
        return markets
    known = ComparedFixings()
    for key, saved in converted.items():
        if official := confirmed_fixings(markets[key].get('fixing_confirmation'), saved):
            known.add(official)
        known.add(saved)
    result = markets.copy()
    for key, saved in converted.items():
        conflicts = {event for event, _ in known.conflicts(saved)}
        if conflicts:
            row = dict(markets[key], error='Conflicting ECB rates. Refresh market data or enter inputs.')
            for side in ('start', 'end'):
                if row.get(side + '_date') in conflicts:
                    row[side + '_price'] = None
                    row.pop(side + '_date')
            if conflicts.intersection(row['distribution_dates']):
                row['distributions'] = None
            result[key] = row
    return result


def _retained_fixings(directory):
    """Only records that belong to their exact listing, including unshadowed legacy files."""
    folder = directory / '.cache' / 'tax'
    if not folder.exists():
        return
    if folder.is_symlink() or folder.parent.is_symlink():
        raise DataError('Invalid tax market cache')
    for path in folder.iterdir():
        if not re.fullmatch(r'[a-f0-9]{64}\.json', path.name) or path.is_symlink() or not path.is_file():
            continue
        try:
            row = json.loads(path.read_bytes())
            if not isinstance(row, dict) or not row.get('fixings') or not row.get('fetched_on'):
                continue
            year, instrument, ticker = row['year'], row['instrument'], row['ticker']
            if type(year) is not int or not isinstance(instrument, str) or not isinstance(ticker, str) or not ticker:
                continue
            current = cache_path(directory, year, instrument, ticker)
            if path != current and (current.exists() or path != cache_path(directory, year, instrument)):
                continue
            _validate_observations(row, year, ticker, _day(row['fetched_on']))
            saved = _saved_fixings(row)
            if official := confirmed_fixings(row.get('fixing_confirmation'), saved):
                yield official
            yield saved
        except (ValueError, KeyError, TypeError, ArithmeticError):
            continue


def download_market(ticker, year, *, today=None, factory=None, fx_loader=None, fixing_feeds=None,
                    saved=None, compare=None):
    today = today or date.today()
    bars = current_market(factory).daily(DailyRequest(
        ticker, Basis.ACTIONS, f'{year}-01-01', (today + timedelta(days=1)).isoformat(),
        timeout=15, required=('Stock Splits', 'Dividends')))
    frame = bars.frame
    currency, multiplier = quote_unit(bars.currency)
    if saved and saved.source.coverage.currency != currency:
        raise DataError('Inconsistent tax market currency')
    rates = fx_loader(today.isoformat()) if currency != 'EUR' and fx_loader else {}
    result = market_from_frame(frame, currency, year, today.isoformat(), rates, multiplier=Decimal(str(multiplier)),
        fixing_loader=None if fx_loader else lambda days: dated_fixings(
            currency, year, today, days, feeds=fixing_feeds, saved=saved, compare=compare))
    if bars.source:
        result['price_source'] = asdict(bars.source)
        result['source'] = f'{bars.source.origin} · {bars.source.basis}'
    if 'fixing_source' in result:
        result['source'] += ' · ECB reference FX'
    return dict(result, ticker=ticker, fetched_on=today.isoformat())


class _DownloadBatch:
    def __init__(self):
        self.feeds = FixingBatch()
        self.comparisons = WorkspaceFixings(_retained_fixings)

    def __call__(self, ticker, year, **kwargs):
        return download_market(ticker, year, fixing_feeds=self.feeds, **kwargs)


def market_download_batch(*, refresh=True):
    """Share comparisons and deliveries on first load and refresh.

    The job owns forced acquisition. Keep the existing keyword for callers.
    """
    return _DownloadBatch()


def _lost_coverage(previous, data, year, saved, selected):
    if not previous.get('fetched_on'):
        return False
    if previous.get('original_currency') and data.get('original_currency') != previous['original_currency']:
        return True
    # A new conversion is independent of the listing history it converts.
    # Both deliveries have to maintain their own chronology and identity.
    prior = read_source(previous.get('price_source'))
    current = read_source(data.get('price_source'))
    if prior and (not preserves_order(prior, current) or prior.basis != current.basis
                  or prior.coverage.venue and prior.coverage.venue != current.coverage.venue
                  or prior.coverage.zone and prior.coverage.zone != current.coverage.zone
                  or prior.coverage.currency and quote_unit(prior.coverage.currency) != quote_unit(current.coverage.currency)):
        return True
    old_rates, new_rates = previous.get('fixings', {}), data.get('fixings', {})
    if old_rates and not new_rates:
        return True
    # Keep the lookback for each event and the value for each effective
    # fixing date, even if a different event now depends on that rate.
    for event in old_rates.keys() & new_rates.keys():
        if new_rates[event]['effective'] < old_rates[event]['effective']:
            return True
    if saved:
        used = {stamp: rate for _, stamp, rate in selected.uses}
        try:
            saved.check(selected.source, used, full_file=False)
        except Unavailable:
            return True
    # A late provisional bar can disappear from the completed year. Only
    # compare closing dates when both snapshots use the same price basis.
    rollover = previous['fetched_on'] <= f'{year}-12-31' < data['fetched_on']
    return (data['start_date'] > previous['start_date']
            or not rollover and data['end_date'] < previous['end_date']
            or any(previous[field] is not None and data[field] is None for field in ('start_price', 'end_price'))
            or data['distribution_count'] < previous['distribution_count']
            or len(data['splits']) < len(previous['splits']))


def _now():
    return datetime.now(timezone.utc)


def _pending_release(data, today) -> datetime | None:
    """Return the next publication boundary for a pending same-day conversion."""
    stamp = today.isoformat()
    selected = data.get('fixings', {}).get(stamp)
    if not selected or selected['effective'] == stamp or not target_day(today):
        return None
    release = fixing_release(today)
    source = data['fixing_source']
    before_release = datetime.fromisoformat(source.get('started') or source['retrieved']) < release
    return release if before_release else None


def request_market(directory, year, instrument, ticker, *, force=False, download=download_market, jobs=None, cached=None):
    from portfolio_app.market.market_data import Refreshable, coordinator
    if not ticker:
        return False
    jobs = jobs or coordinator
    directory = Path(directory).resolve()
    key = market_key(year, instrument, ticker)
    if jobs.pending(directory, key):
        if force:
            jobs.refresh_pending(directory, key)
        return True

    def attempted(data, today, refresh):
        # A nearby holiday close supports an estimate. These bars have no
        # proof of session completeness, so allow a fresh check each day.
        if (data.get('year') != year or data.get('instrument') != instrument
                or data.get('ticker') != ticker):
            return False
        if (data.get('fetched_on') or '') > today.isoformat():
            return True  # Leave a later validated file intact through a clock rollback.
        if refresh:
            return False
        release = _pending_release(data, today)
        if data.get('failed_on') == today.isoformat():
            return not (release and data.get('retry_after_fixing') == release.isoformat() and release <= _now())
        return data.get('fetched_on') == today.isoformat() and not (release and release <= _now())

    today = date.today()
    initial = cached or _snapshot(directory, year, instrument, ticker, today, keep_future=True)
    if attempted(initial, today, force):
        return False

    def work(refresh):
        path = cache_path(directory, year, instrument, ticker)
        expected = revision(path)
        # Another request can finish after rendering and before this job runs.
        today = date.today()
        previous = _snapshot(directory, year, instrument, ticker, today, keep_future=True)
        if attempted(previous, today, refresh):
            return False
        batch = isinstance(download, _DownloadBatch)
        checks = download.comparisons if batch else WorkspaceFixings(_retained_fixings)
        # A request started before the release cannot verify the new edition,
        # even if it eventually fails on the other side of the boundary.
        release = _pending_release(previous, today)
        retry_at = release.isoformat() if release and _now() < release else None
        try:
            prior = _saved_fixings(previous)
            with market_scope(directory):
                # Only the built-in reader (plain or shared batch) needs the
                # selection constraint. Injected readers keep their contract.
                if download is download_market or batch or isinstance(download, partial) and download.func is download_market:
                    data = download(ticker, year, saved=prior,
                                    compare=partial(checks.check, directory))
                else:
                    data = download(ticker, year)
            _validate_observations(data, year, ticker, today)
            if data['fetched_on'] != today.isoformat() or data.get('error'):
                raise DataError('Invalid tax market refresh')
            selected = _saved_fixings(data)
            if _lost_coverage(previous, data, year, prior, selected):
                raise DataError('Incomplete tax market refresh')
            # A download supplies a quote, never authority over earlier
            # workspace observations. Carry only the local, matching proof.
            data = dict(data)
            data.pop('fixing_confirmation', None)
            if prior and (proof := retain_confirmation(prior, previous.get('fixing_confirmation'), selected)):
                data['fixing_confirmation'] = proof
        except Exception:
            data = selected = None
        with checks.publishing(directory, selected) as accepted:
            if not accepted or data is None:
                data = dict(previous, error='Market evidence unavailable. Retry or enter inputs.', failed_on=today.isoformat())
                data.pop('retry_after_fixing', None)
                if retry_at:
                    data['retry_after_fixing'] = retry_at
            data = dict(data, year=year, instrument=instrument, ticker=ticker)
            save_document(path, json.dumps(data, indent=2)+'\n', expected)
    return jobs.request(directory, key, Refreshable(work, force)) or jobs.pending(directory, key)


def prepare_inputs(year, manual, market, *, forecast=False, current_price=None):
    """Manual overrides win. No distribution records is unknown, not zero."""
    def chosen(field):
        value = manual.get(field)
        return number(value, field) if value not in ('', None) else (
            number(market[field], field) if market.get(field) is not None else None)
    mode = manual.get('distribution_mode', 'Automatic')
    distributions = None
    issues = ()
    policy = market.get('distribution_policy') if mode == 'Automatic' else mode
    # Older editors could leave an unused 'distributions' value in Automatic.
    # Only a deliberate, independent amount override can replace observations.
    if mode == 'Automatic' and manual.get('payout_override') not in ('', None):
        amount = number(manual['payout_override'])
        if policy == 'Accumulating' and (amount or market.get('distribution_count')):
            issues = ('Payout observations conflict with accumulating share class',)
        elif policy != 'Conflict':
            distributions = amount
    elif mode == 'Distributing' and manual.get('distributions') not in ('', None):
        distributions = number(manual['distributions'])
    elif mode in ('Automatic', 'Distributing'):
        if policy == 'Accumulating':
            if market.get('distribution_count', 0):
                issues = ('Payout observations conflict with accumulating share class',)
            else:
                distributions = ZERO
        elif policy != 'Conflict' and market.get('distribution_count', 0) and market.get('distributions') is not None:
            amount = number(market['distributions'])
            if amount > 0:
                distributions = amount
    elif mode == 'Accumulating / no distributions':
        distributions = ZERO
    elif mode == 'Manual total' and manual.get('distributions') not in (None, ''):
        distributions = number(manual['distributions'])
    elif mode == 'Market history' and market.get('distributions') is not None:
        # Explicitly selecting this mode also permits an assumed zero result.
        distributions = number(market['distributions'])
    if forecast and distributions is not None:
        expected = number(manual.get('expected_distributions') or '0')
        if expected and (mode == 'Accumulating / no distributions' or
                         (mode == 'Automatic' and market.get('distribution_policy') == 'Accumulating')):
            issues = ('Set expected payouts to zero or choose a different payout method.',)
        else:
            distributions += expected
    end_price = chosen('end_price')
    if forecast and manual.get('end_price') in ('', None) and current_price is not None:
        end_price = number(current_price)
    explicit_prices = all(manual.get(f) not in (None, '') for f in ('start_price', 'end_price'))
    basis = manual.get('price_basis', 'Market-price estimate') if explicit_prices else 'Market-price estimate'
    # Defer missing-input messages until the calculation requires payouts
    # (zero holdings and nonpositive basis rates need no market evidence).
    if mode == 'Manual total':
        payout_issue = 'Enter gross payouts per share'
    elif mode == 'Unknown':
        payout_issue = 'Choose a payout method'
    elif policy == 'Conflict':
        payout_issue = 'Conflicting payout policies · review share class'
    elif market.get('distribution_note'):
        payout_issue = market['distribution_note']
    elif policy == 'Distributing':
        payout_issue = 'Distributing fund · annual distributions missing'
    elif policy == 'Mixed':
        payout_issue = 'Mixed payout policy · check gross payouts'
    elif mode == 'Market history':
        payout_issue = 'Market history unavailable · choose another payout method'
    else:
        payout_issue = 'Check whether the fund accumulates or distributes'
    return FundInputs(year, chosen('start_price'), end_price, distributions,
                      manual.get('exemption', market.get('exemption', ZERO)), basis, issues, payout_issue)
