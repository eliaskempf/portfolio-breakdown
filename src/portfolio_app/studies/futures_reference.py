"""Narrow public ECB/IBKR adapters; dated observations stay in private storage."""
from dataclasses import asdict
from datetime import datetime, timezone, timedelta
import json
import math
from zoneinfo import ZoneInfo

from portfolio_app.derivatives.contract_margin import IBKR_URL, TableRows, download_overnight, parse_overnight
from portfolio_app.market.acquisition import Capability, Coverage, Failure, Unavailable, read_source
from portfolio_app.market.feeds import ECB_ESTR, ECB_SNAPSHOT, public_feeds
from portfolio_app.market.rate_feeds import estr_snapshot
from portfolio_app.market.transport import get_bytes
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.workspace.storage import revision, save_document

ECB_URL = 'https://www.ecb.europa.eu/stats/financial_markets_and_interest_rates/euro_short-term_rate/html/index.en.html'
REFERENCE_FILE = 'futures-reference.json'


def _parse_estr(html):
    ecb = TableRows()
    ecb.feed(html)
    try:
        rate, = (float(row[1]) / 100 for row in ecb.rows if row and row[0] == 'Rate')
        day, = (datetime.strptime(row[1], '%d-%m-%Y').date() for row in ecb.rows
                if row and row[0] == 'Reference date')
        if not math.isfinite(rate) or not -.1 < rate < 1:
            raise ValueError
        return day.isoformat(), rate
    except (IndexError, ValueError) as exc:
        raise DataError('Could not verify the current ECB rate.') from exc


def _reference(point, book, origin=ECB_URL):
    day, rate = point
    try:
        long, short = book.rates['FMWN', 1], book.rates['FMWN', -1]
        margins = [float(x) for x in (long.initial, long.maintenance, short.initial, short.maintenance)]
        if not all(math.isfinite(x) and x > 0 for x in margins):
            raise ValueError
        return dict(estr_rate=rate, estr_reference_date=day, long_initial=margins[0], long_maintenance=margins[1],
                    short_initial=margins[2], short_maintenance=margins[3], ecb_source=origin, ibkr_source=IBKR_URL,
                    ibkr_observed=book.observed.isoformat(), fetched_at=datetime.now(timezone.utc).isoformat())
    except (KeyError, ValueError, OverflowError) as exc:
        raise DataError('Could not verify the current IBKR margins.') from exc


def parse_references(ecb_html: str, ibkr_html: str) -> dict:
    return _reference(_parse_estr(ecb_html), parse_overnight(ibkr_html))


def _snapshot(today):
    feeds = public_feeds()
    started = feeds.gateway.now()

    def check(point):
        day, rate = point
        effective = datetime.fromisoformat(day).date()
        if not today - timedelta(days=7) <= effective < today or not -.1 < rate < 1:
            raise DataError('Stale or invalid ECB rate.')
        return Coverage(observed=day, currency='EUR')

    def page():
        raw = get_bytes(ECB_URL, hosts={'www.ecb.europa.eu'}, limit=2*1024**2, timeout=15,
                        headers={'User-Agent': 'Mozilla/5.0'}, redirects=False)
        return _parse_estr(raw.decode('utf-8'))

    def compare(source, point, key, earlier):
        if key[0] != 'snapshot':
            return False
        old = earlier.source
        if (point[0] < earlier.value[0]
                or point[0] == earlier.value[0] and point[1] != earlier.value[1]
                and (source.id != old.provider or started < datetime.fromisoformat(old.started or old.retrieved))):
            raise Unavailable(Failure.CONFLICT)
        return earlier.value != point

    return feeds.read(Capability.BENCHMARK, 'snapshot', today, '€STR annual fraction',
                      {ECB_SNAPSHOT: page, ECB_ESTR: lambda: estr_snapshot(today)},
                      validate=check, ttl=900, refresh=True, size=lambda _: 128, compare=compare)


def _check_replacement(previous, incoming):
    """Keep the saved benchmark and both sides of the margin book together."""
    if not previous:
        return
    before = previous['estr_reference_date']
    if incoming['estr_reference_date'] < before:
        raise DataError('The ECB reference date moved backwards.')
    old = read_source(previous.get('rate_provenance'))
    new = read_source(incoming.get('rate_provenance'))
    if incoming['estr_reference_date'] == before and incoming['estr_rate'] != previous['estr_rate']:
        if (incoming['ecb_source'] != previous.get('ecb_source') or old and
                (not new or (old.provider, old.origin) != (new.provider, new.origin) or
                 datetime.fromisoformat(new.started or new.retrieved) < datetime.fromisoformat(old.started or old.retrieved))):
            raise DataError('Conflicting ECB rates for the same reference date.')
    if previous.get('ibkr_observed'):
        before = datetime.fromisoformat(previous['ibkr_observed'])
        after = datetime.fromisoformat(incoming['ibkr_observed'])
        fields = ('long_initial', 'long_maintenance', 'short_initial', 'short_maintenance')
        if after < before or after == before and any(previous[k] != incoming[k] for k in fields):
            raise DataError('Earlier or conflicting margin observations.')


def refresh_references(directory, fetch=None):
    path = directory / REFERENCE_FILE
    expected = revision(path)
    previous = load_references(directory)
    if fetch is not None:
        result = parse_references(fetch(ECB_URL), fetch(IBKR_URL))
    else:
        from portfolio_app.studies.study_market import BENCHMARKS

        point = _snapshot(datetime.now(ZoneInfo('Europe/Berlin')).date())
        if point.value is None:
            raise DataError('Could not verify the current ECB rate.')
        origin = ECB_URL if point.source.provider == ECB_SNAPSHOT.id else BENCHMARKS['EUR'][2]
        result = _reference(point.require(), download_overnight(refresh=True), origin)
        result['rate_provenance'] = asdict(point.source)
    _check_replacement(previous, result)
    save_document(path, json.dumps(result, indent=2) + '\n', expected)
    return result


def load_references(directory):
    path = directory / REFERENCE_FILE
    if not path.exists():
        return None
    try:
        raw = json.loads(path.read_text())
        for field in ('estr_rate', 'long_initial', 'long_maintenance', 'short_initial', 'short_maintenance'):
            if isinstance(raw[field], bool) or not math.isfinite(raw[field]):
                raise ValueError('Invalid reference number')
        datetime.fromisoformat(raw['fetched_at'])
        datetime.fromisoformat(raw['estr_reference_date'])
        if raw.get('ibkr_observed') and datetime.fromisoformat(raw['ibkr_observed']).tzinfo is None:
            raise ValueError('Missing margin time zone.')
        read_source(raw.get('rate_provenance'))
        return raw
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise DataError(f'Invalid saved futures reference: {exc}') from exc


def estr_reference_for_start(directory, reference, start):
    """Use a dated snapshot, or saved ECB history if that snapshot is too new.

    Both forward cash and carry must resolve to the same starting observation.
    This reads existing history only; it never downloads or rewrites data.
    """
    if reference and reference['estr_reference_date'] <= start.isoformat():
        return reference
    from portfolio_app.studies.futures_history_data import load_history, unpack_history
    history = load_history(directory)
    if history is None:
        return None
    _, rates = unpack_history(history)
    known = rates.loc[:start.isoformat()]
    if known.empty or (start-known.index[-1].date()).days > 7:
        return None
    point = dict(estr_rate=float(known.iloc[-1]), estr_reference_date=known.index[-1].date().isoformat())
    if history.get('rate_provenance'):
        point['rate_provenance'] = history['rate_provenance']
    return point
