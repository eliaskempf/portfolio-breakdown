"""Narrow public ECB/IBKR adapters; dated observations stay in private storage."""
from datetime import datetime, timezone
import json
import math
from urllib.request import Request, urlopen

from portfolio_app.derivatives.contract_margin import IBKR_URL, TableRows, parse_overnight
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.workspace.storage import revision, save_document

ECB_URL = 'https://www.ecb.europa.eu/stats/financial_markets_and_interest_rates/euro_short-term_rate/html/index.en.html'
REFERENCE_FILE = 'futures-reference.json'


def parse_references(ecb_html: str, ibkr_html: str) -> dict:
    ecb = TableRows()
    ecb.feed(ecb_html)
    try:
        rate = float(next(row[1] for row in ecb.rows if row[0] == 'Rate')) / 100
        day = datetime.strptime(next(row[1] for row in ecb.rows if row[0] == 'Reference date'), '%d-%m-%Y').date().isoformat()
        book = parse_overnight(ibkr_html)
        long, short = book.rates['FMWN', 1], book.rates['FMWN', -1]
        margins = [float(x) for x in (long.initial, long.maintenance, short.initial, short.maintenance)]
        if not math.isfinite(rate) or not -.1 < rate < 1:
            raise ValueError('Invalid ECB rate')
        return dict(estr_rate=rate, estr_reference_date=day, long_initial=margins[0], long_maintenance=margins[1],
                    short_initial=margins[2], short_maintenance=margins[3], ecb_source=ECB_URL, ibkr_source=IBKR_URL,
                    fetched_at=datetime.now(timezone.utc).isoformat())
    except (StopIteration, IndexError, KeyError, ValueError) as exc:
        raise DataError(f'Could not verify ECB/IBKR reference data: {exc}') from exc


def refresh_references(directory, fetch=None):
    def download(url):
        with urlopen(Request(url, headers={'User-Agent': 'Mozilla/5.0'}), timeout=15) as response:
            return response.read().decode('utf-8')
    fetch = fetch or download
    path = directory / REFERENCE_FILE
    expected = revision(path)
    result = parse_references(fetch(ECB_URL), fetch(IBKR_URL))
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
    return dict(estr_rate=float(known.iloc[-1]), estr_reference_date=known.index[-1].date().isoformat())
