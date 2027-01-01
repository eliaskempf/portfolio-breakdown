"""Narrow public ECB/IBKR adapters; dated observations stay in private storage."""
from dataclasses import asdict
from decimal import Decimal, InvalidOperation
from datetime import datetime, timezone
import json
import math

from portfolio_app.derivatives.contract_margin import IBKR_URL, download_overnight, parse_overnight
from portfolio_app.market.acquisition import Failure, Unavailable, read_source
from portfolio_app.market.feeds import ECB_SNAPSHOT, public_feeds
from portfolio_app.market.html_tables import tables
from portfolio_app.market.rate_evidence import can_supersede
from portfolio_app.market.rate_feeds import as_annual_fraction, estr_publication
from portfolio_app.market.target_calendar import FRANKFURT, estr_edition
from portfolio_app.market.transport import get_bytes
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.studies.estr_evidence import (
    can_revise_estr, check_estr_pair, retain_confirmations, validate_confirmations,
)
from portfolio_app.workspace.storage import revision, save_document
from portfolio_app.workspace.workspace_lock import workspace_lock

ECB_URL = 'https://www.ecb.europa.eu/stats/financial_markets_and_interest_rates/euro_short-term_rate/html/index.en.html'
REFERENCE_FILE = 'futures-reference.json'


def _parse_estr(html):
    fields = {}
    for number, table in enumerate(tables(html)):
        for row in table:
            key = row.cells[0]
            if key in ('Rate', 'Reference date'):
                if not row.regular or key in fields or len(row.cells) != 2:
                    raise DataError('Could not verify the current ECB rate.')
                fields[key] = (number, row.cells[1])
    try:
        table, value = fields['Rate']
        reference, text = fields['Reference date']
        rate = Decimal(value)
        day = datetime.strptime(text, '%d-%m-%Y').date()
        if table != reference or not rate.is_finite() or not -10 < rate < 100:
            raise ValueError
        return {day: rate}
    except (KeyError, ValueError, InvalidOperation) as exc:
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
    day, rate = next(iter(_parse_estr(ecb_html).items()))
    result = _reference((day.isoformat(), float(rate) / 100), parse_overnight(ibkr_html))
    return dict(result, estr_percent=str(rate))


def _origin(source):
    from portfolio_app.studies.study_market import BENCHMARKS

    return ECB_URL if source.provider == ECB_SNAPSHOT.id else BENCHMARKS['EUR'][2]


def _publication(today, previous=None, history=None, *, feeds=None):
    def page():
        raw = get_bytes(ECB_URL, hosts={'www.ecb.europa.eu'}, limit=2*1024**2, timeout=15, redirects=False)
        return _parse_estr(raw.decode('utf-8'))

    def accept(day, rate, source):
        if previous or history:
            candidate = dict(estr_reference_date=day.isoformat(), estr_rate=float(rate) / 100,
                             estr_percent=str(rate), ecb_source=_origin(source), rate_provenance=asdict(source))
            try:
                if previous:
                    _check_rate(previous, candidate)
                check_estr_pair(history, candidate)
            except DataError:
                raise Unavailable(Failure.CONFLICT) from None

    return estr_publication(feeds or public_feeds(), today, page, accept=accept)


def _snapshot(today):
    return as_annual_fraction(_publication(today))


def _check_rate(previous, incoming):
    before = previous['estr_reference_date']
    if incoming['estr_reference_date'] < before:
        raise DataError('The ECB reference date moved backwards.')
    if incoming['estr_reference_date'] > before:
        return
    old = read_source(previous.get('rate_provenance'))
    new = read_source(incoming.get('rate_provenance'))
    if not can_supersede(old, new) or ('estr_percent' in previous and 'estr_percent' not in incoming):
        raise DataError('Conflicting ECB rates for the same reference date.')
    changed = incoming['estr_rate'] != previous['estr_rate']
    if 'estr_percent' in previous:
        changed |= Decimal(incoming['estr_percent']) != Decimal(previous['estr_percent'])
    if not changed:
        return
    if not old and incoming['ecb_source'] == previous.get('ecb_source') and not new:
        return
    if (new and incoming['ecb_source'] == _origin(new)
            and (old or incoming['ecb_source'] == previous.get('ecb_source'))
            and can_revise_estr(previous, before, new)):
        return
    raise DataError('Conflicting ECB rates for the same reference date.')


def _check_replacement(previous, incoming):
    """Keep the saved benchmark and both sides of the margin book together."""
    if not previous:
        return
    _check_rate(previous, incoming)
    if previous.get('ibkr_observed'):
        before = datetime.fromisoformat(previous['ibkr_observed'])
        after = datetime.fromisoformat(incoming['ibkr_observed'])
        fields = ('long_initial', 'long_maintenance', 'short_initial', 'short_maintenance')
        if after < before or after == before and any(previous[k] != incoming[k] for k in fields):
            raise DataError('Earlier or conflicting margin observations.')


def refresh_references(directory, fetch=None):
    from portfolio_app.studies.futures_history_data import HISTORY_FILE, load_history

    path = directory / REFERENCE_FILE
    expected = revision(path)
    previous = load_references(directory)
    history, checked_revision = load_history(directory, with_revision=True)
    if fetch is not None:
        result = parse_references(fetch(ECB_URL), fetch(IBKR_URL))
        check_estr_pair(history, result)
    else:
        feeds = public_feeds()
        today = feeds.gateway.now().astimezone(FRANKFURT).date()
        raw = _publication(today, previous, history, feeds=feeds)
        point = as_annual_fraction(raw)
        if point.value is None:
            raise DataError('Could not verify the current ECB rate.')
        result = _reference(point.require(), download_overnight(refresh=True), _origin(point.source))
        result['estr_percent'] = str(next(iter(raw.value.values())))
        result['rate_provenance'] = asdict(point.source)
    _check_replacement(previous, result)
    if previous:
        retain_confirmations(previous, result)
    # Do not hold the workspace lock during either provider request. A new
    # history may have appeared since the snapshot was selected.
    with workspace_lock(directory):
        if revision(directory / HISTORY_FILE) != checked_revision:
            check_estr_pair(load_history(directory), result)
        if fetch is None:
            # The margin download or a waiting writer can cross the next
            # publication or revision. Never save a stale pair as current.
            received = datetime.fromisoformat(point.source.retrieved)
            now = feeds.gateway.now()
            due = estr_edition(now)
            if (now < received or due != estr_edition(received)
                    or result['estr_reference_date'] != due[0].isoformat()):
                raise DataError('Could not verify the current ECB rate.')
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
        if 'estr_percent' in raw:
            rate = Decimal(raw['estr_percent'])
            if not rate.is_finite() or not -10 < rate < 100 or float(rate) / 100 != raw['estr_rate']:
                raise ValueError('Invalid saved ECB observation.')
        if raw.get('ibkr_observed') and datetime.fromisoformat(raw['ibkr_observed']).tzinfo is None:
            raise ValueError('Missing margin time zone.')
        read_source(raw.get('rate_provenance'))
        validate_confirmations(raw)
        return raw
    except (OSError, ValueError, KeyError, TypeError, InvalidOperation) as exc:
        raise DataError(f'Invalid saved futures reference: {exc}') from exc


def estr_reference_for_start(directory, reference, start):
    """Use a dated snapshot, or saved ECB history if that snapshot is too new.

    Both forward cash and carry must resolve to the same starting observation.
    This reads existing history only; it never downloads or rewrites data.
    """
    from portfolio_app.studies.futures_history_data import load_history, unpack_history
    if reference and reference['estr_reference_date'] <= start.isoformat():
        # A newer official history can also supersede an official snapshot.
        check_estr_pair(load_history(directory), reference)
        return reference
    history = load_history(directory)
    if history is None:
        return None
    _, rates = unpack_history(history)
    known = rates.loc[:start.isoformat()]
    if known.empty or (start-known.index[-1].date()).days > 7:
        return None
    point = dict(estr_rate=float(known.iloc[-1]), estr_reference_date=known.index[-1].date().isoformat())
    if 'rate_percent' in history:
        point['estr_percent'] = history['rate_percent'][point['estr_reference_date']]
    if history.get('rate_provenance'):
        point['rate_provenance'] = history['rate_provenance']
    return point
