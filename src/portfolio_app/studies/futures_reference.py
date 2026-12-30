"""Narrow public ECB/IBKR adapters; dated observations stay in private storage."""
from dataclasses import asdict
from datetime import datetime, timezone, timedelta
import json
import math
from zoneinfo import ZoneInfo

from portfolio_app.derivatives.contract_margin import IBKR_URL, TableRows, download_overnight, parse_overnight
from portfolio_app.market.acquisition import Capability, Coverage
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
    def check(point):
        day, rate = point
        effective = datetime.fromisoformat(day).date()
        if not today - timedelta(days=7) <= effective < today or not -.1 < rate < 1:
            raise DataError('Stale or invalid ECB rate.')
        return Coverage(observed=day, currency='EUR')

    def page():
        raw = get_bytes(ECB_URL, hosts={'www.ecb.europa.eu'}, limit=2*1024**2, timeout=15,
                        headers={'User-Agent': 'Mozilla/5.0'})
        return _parse_estr(raw.decode('utf-8'))

    return public_feeds().read(Capability.BENCHMARK, 'snapshot', today, '€STR annual fraction',
                               {ECB_SNAPSHOT: page, ECB_ESTR: lambda: estr_snapshot(today)},
                               validate=check, ttl=900, refresh=True, size=lambda _: 128)


def refresh_references(directory, fetch=None):
    path = directory / REFERENCE_FILE
    expected = revision(path)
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
    save_document(path, json.dumps(result, indent=2) + '\n', expected)
    return result


def load_references(directory):
    path = directory / REFERENCE_FILE
    if not path.exists():
        return None
    try:
        raw = json.loads(path.read_text())
        for field in ('estr_rate', 'long_initial', 'long_maintenance', 'short_initial', 'short_maintenance'):
            if not math.isfinite(raw[field]):
                raise ValueError('Invalid reference number')
        datetime.fromisoformat(raw['fetched_at'])
        datetime.fromisoformat(raw['estr_reference_date'])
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
