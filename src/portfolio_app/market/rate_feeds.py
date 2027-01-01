"""Published overnight rates and nominal Treasury par yields in percent.

Dates identify observations. The consumer controls accrual, permissible
lookback, publication lag and any interpolation between Treasury maturities.
"""
import csv
from dataclasses import replace
from datetime import date, datetime, timedelta
from decimal import Decimal
from io import StringIO
import json
from urllib.parse import urlencode

from portfolio_app.market.acquisition import Attempt, Capability, Coverage, Failure, Provenance, Request, Result, Unavailable
from portfolio_app.market.agent_data_hub import estr_history
from portfolio_app.market.curve_mirror import snapshot_window, yieldwatch
from portfolio_app.market.feeds import (ADH_EUR, BOE_CSV, BOE_XML, ECB_ESTR, ECB_SNAPSHOT, NY_FED, OFR, TREASURY_CSV,
                                        TREASURY_XML, YIELDWATCH, public_feeds)
from portfolio_app.market.official_feeds import (SOFR_START, _MONTHS, _TENORS, _boe_date, _check_range, _daily,
                                                 _percent, check_nominal_curve, check_sonia_metadata, sonia_xml,
                                                 treasury_terms, treasury_xml)
from portfolio_app.market.ofr import historical_sofr
from portfolio_app.market.rate_evidence import can_correct, check_rates
from portfolio_app.market.rate_windows import calendar_for, estr_document, scheduled_rates
from portfolio_app.market.sonia_calendar import SONIA_START
from portfolio_app.market.target_calendar import ESTR_START, FRANKFURT, estr_edition, estr_expected, target_day
from portfolio_app.market.transport import get_bytes
from portfolio_app.market.us_publications import (
    NEW_YORK, THROUGH, before_first_curve, check_curve_dates, curve_cutoff, curve_latest, last_due_curve, publication_dates,
)
from portfolio_app.portfolio.holdings import DataError


_PRIMARY = {'EUR': ECB_ESTR, 'USD': NY_FED, 'GBP': BOE_CSV}
_FIRST_EFFECTIVE = {'EUR': ESTR_START, 'USD': SOFR_START, 'GBP': SONIA_START}
_BOE = 'www.bankofengland.co.uk'
_TREASURY = 'home.treasury.gov'
_TTL = 15 * 60
_ESTR_FIELDS = {
    'FREQ': 'B', 'BENCHMARK_ITEM': 'EU000A2X2A25', 'DATA_TYPE_EST': 'WT',
    'CURRENCY': 'EUR', 'OBS_STATUS': 'A', 'CONF_STATUS': 'F', 'TIME_FORMAT': 'P1D',
    'UNIT_MEASURE': 'PC', 'UNIT': 'PC', 'UNIT_MULT': '0',
}


def _csv(content):
    rows = csv.DictReader(StringIO(content.lstrip('\ufeff')), strict=True)
    rows.fieldnames = [name.strip() for name in rows.fieldnames or ()]
    if not rows.fieldnames or len(set(rows.fieldnames)) != len(rows.fieldnames):
        raise DataError('Missing or duplicate rate columns.')
    for row in rows:
        if None in row or None in row.values():
            raise DataError('Incomplete rate observation.')
        yield row


def _sofr_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise DataError('Duplicate SOFR field.')
    return fields


def _points(currency, content):
    if currency == 'USD':
        rows = json.loads(content, parse_float=Decimal, object_pairs_hook=_sofr_fields)['refRates']
        for row in rows:
            if row['type'] != 'SOFR':
                raise DataError('Unexpected New York Fed series.')
            yield row['effectiveDate'], row['percentRate']
    elif currency == 'EUR':
        for row in _csv(content):
            if (row['KEY'] != 'EST.B.EU000A2X2A25.WT'
                    or any(row.get(field, expected) != expected for field, expected in _ESTR_FIELDS.items())):
                raise DataError('Unexpected ECB rate series or status.')
            yield row['TIME_PERIOD'], row['OBS_VALUE']
    elif currency == 'GBP':
        for row in _csv(content):
            check_sonia_metadata(row)
            fields = {k.upper(): v for k, v in row.items()}
            stamp = fields['DATE'].strip()
            if ' ' in stamp:
                day, month, year = stamp.split()
                stamp = date(int(year), _MONTHS.index(month.title()) + 1, int(day)).isoformat()
            yield stamp, fields['IUDSOIA']
    else:
        raise DataError('Unsupported benchmark currency.')


def parse_overnight(currency, content) -> dict[date, Decimal]:
    """Parse native responses before clipping. Reject duplicate effective dates."""
    try:
        if isinstance(content, bytes):
            content = content.decode('utf-8-sig')
        rows = _daily(_points(currency, content), date.min, date.max)
    except (AttributeError, ArithmeticError, csv.Error, KeyError, TypeError, ValueError) as exc:
        raise DataError('Could not verify overnight observations.') from exc
    # Inception is a property of the benchmark, even with no alternate
    # provider or when parsing a supplied publication.
    if min(rows) < _FIRST_EFFECTIVE[currency]:
        raise Unavailable(Failure.CONFLICT)
    return rows


def _load_overnight(currency, start, end, fetch=None):
    if currency == 'EUR':
        host, path = 'data-api.ecb.europa.eu', '/service/data/EST/B.EU000A2X2A25.WT'
        params = {'startPeriod': start, 'endPeriod': end, 'format': 'csvdata'}
    elif currency == 'USD':
        host, path = 'markets.newyorkfed.org', '/api/rates/secured/sofr/search.json'
        params = {'startDate': start, 'endDate': end}
    else:
        host, path = _BOE, '/boeapps/database/_iadb-fromshowcolumns.asp'
        params = {'csv.x': 'yes', 'Datefrom': _boe_date(start), 'Dateto': _boe_date(end),
                  'SeriesCodes': 'IUDSOIA', 'CSVF': 'TN', 'UsingCodes': 'Y', 'VPD': 'N', 'VFD': 'N'}
    url = f'https://{host}{path}?{urlencode(params)}'
    content = fetch(url) if fetch is not None else get_bytes(
        url, hosts={host}, limit=8 * 1024**2, timeout=20, redirects=False)
    rows = parse_overnight(currency, content)
    clipped = {day: rate for day, rate in rows.items() if start <= day <= end}
    if not clipped:
        raise DataError('No published rates in the requested period.')
    return clipped


def _coverage(currency, rows):
    first, last = min(rows).isoformat(), max(rows).isoformat()
    return Coverage(currency=currency, observed=last, first=first, last=last)


def can_correct_overnight(currency, prior, current):
    """Apply the same revision authority when reopening an attributed schedule."""
    authority = _PRIMARY[currency]
    if not current or current.provider != authority.id or current.origin != authority.origin:
        return False
    return prior is None or can_correct(prior, current, authority)


def _revision(source, primary, started, prior):
    """Only the authoritative feed can correct an earlier overlapping value."""
    if source != primary or prior.source.origin != primary.origin:
        raise Unavailable(Failure.CONFLICT)
    if (source.id == prior.source.provider
            and started < datetime.fromisoformat(prior.source.started or prior.source.retrieved)):
        # A slower response to an earlier request cannot undo a later revision.
        raise Unavailable(Failure.CONFLICT)
    return True


def overnight(currency: str, start: date, end: date, *, fetch=None) -> Result[dict[date, Decimal]]:
    """One public cache for identical and covered subranges across studies."""
    _check_range(start, end)
    if currency not in _PRIMARY:
        raise DataError('Unsupported benchmark currency.')
    if end < _FIRST_EFFECTIVE[currency]:
        return Result(failures=(Attempt('', Failure.UNSUPPORTED, True),))
    if fetch is not None:
        # Caller-supplied observations never enter the public cache.
        return Result(_load_overnight(currency, start, end, fetch))

    feeds = public_feeds()
    calendar = calendar_for(feeds, currency, start, end)
    loaders = {_PRIMARY[currency]: lambda: _load_overnight(currency, start, end)}
    if currency == 'GBP' and calendar:
        loaders[BOE_XML] = lambda: sonia_xml(start, end, lambda url: get_bytes(
            url, hosts={_BOE}, limit=8 * 1024**2, timeout=20, redirects=False))
    if currency == 'EUR' and calendar:
        loaders[ADH_EUR] = lambda: estr_history(get_bytes, feeds.gateway.now)
    if currency == 'USD' and calendar:
        loaders[OFR] = lambda: historical_sofr(start, end, lambda url: get_bytes(
            url, hosts={'data.financialresearch.gov'}, limit=1024**2, timeout=15, redirects=False), now=feeds.gateway.now())
    return _read_rates(feeds, currency, start, end, loaders, calendar=calendar)


def _read_rates(feeds, currency, start, end, loaders, *, snapshot=False, accept=None, calendar=None):
    """Use one series and percent basis for a dated history and the latest release."""
    started = feeds.gateway.now()

    def project(key, rows):
        # A single latest release is never a historical delivery.
        if key[0] == currency and key[1][-1] != 'document' and min(rows) <= start and max(rows) >= end:
            return {day: value for day, value in rows.items() if start <= day <= end} or None

    def span(rows):
        if snapshot:
            return min(rows), max(rows)
        return min(start, min(rows)), max(end, max(rows))

    def compare(source, rows, key, prior):
        variant, window = key
        old = prior.value
        if variant != currency:
            return False
        first, last = window[:2]
        if window[-1] == 'document':
            # Raw documents are not comparison evidence. Retire a superseded
            # one only after check_rates accepts the newer public observations.
            if last == date.max:
                # The last OFR row proves closure. Its value cannot enter
                # the retained study, so a change to it supersedes nothing.
                last = max(old) - timedelta(days=1)
            return any(first <= day <= last and old.get(day) != rate for day, rate in rows.items())
        lo, hi = span(rows)
        left = max(lo, min(first, min(old)))
        right = min(hi, max(last, max(old)))
        if left > right:
            return False
        if any(left <= day <= right and day not in rows for day in old):
            raise Unavailable(Failure.INCOMPLETE)
        previous_end = max(old)
        if any(left <= day <= min(previous_end, right) and value != old.get(day) for day, value in rows.items()):
            # A snapshot cannot overrule a different delivery of the series.
            if snapshot and source.id != prior.source.provider:
                raise Unavailable(Failure.CONFLICT)
            return _revision(source, source if snapshot else _PRIMARY[currency], started, prior)
        return any(left <= day <= right and day > previous_end for day in rows)

    def publish(result):
        rows, source = result.value, result.source
        first, last = span(rows)
        # Do not let a snapshot lag a newer known reference day.
        authority = ECB_SNAPSHOT if snapshot and source.provider == ECB_SNAPSHOT.id else _PRIMARY[currency]
        check_rates(feeds.gateway, Capability.BENCHMARK, currency,
                    {day.isoformat(): rate for day, rate in rows.items()}, source, authority,
                    first=first.isoformat(), last=(end if snapshot else last).isoformat(),
                    same_delivery=snapshot, sequence=result.sequence)

    def commit(request, source, answer):
        def retire(provider, rows, key, saved):
            # A newer raw response might never have passed coverage. An
            # earlier answer cannot retire it. The comparison ledger still
            # protects every correction already accepted from any provider.
            if key[1][-1] == 'document' and saved.order > answer.order:
                return False
            return compare(provider, rows, key, saved)

        feeds.gateway.publish_projection(request, source, answer, compare=retire, publish=publish)

    def due(rows):
        expected = estr_expected(end + timedelta(days=1), feeds.gateway.now())
        day = max(rows)
        if day != expected:
            if day > expected or not target_day(day):
                raise Unavailable(Failure.CONFLICT)
            raise Unavailable(Failure.INCOMPLETE)
        return day

    def validate(rows):
        if snapshot:
            if len(rows) != 1 or not start <= max(rows) <= end or not -10 < rows[max(rows)] < 100:
                raise DataError('Stale or invalid ECB rate.')
            due(rows)
        return _coverage(currency, rows)

    if snapshot:
        # A fresh publication is a shared read. A saved rate constrains
        # selection for one requesting workspace only. Keep the two stages
        # separate so a rejected delivery cannot block future recovery.
        today = end + timedelta(days=1)
        edition = estr_edition(started) if today == started.astimezone(FRANKFURT).date() else None
        key = (start, end, estr_expected(today, started), edition)
        request = Request(Capability.BENCHMARK, ('snapshot', key), 'overnight percent')
        official = set()
        publications = {source: (key, load) for source, load in loaders.items()}
        if ADH_EUR in loaders and edition:
            archive = estr_document(edition, lambda rows: _coverage(currency, rows), _TTL, refresh=True)
            publications[ADH_EUR] = archive, loaders[ADH_EUR]

        def select(source, document):
            # A waiting reader may resume on the other side of 08:00,
            # even if the owner received the page before publication.
            day = due(document.value)
            if source == ADH_EUR:
                latest = {day: document.value[day]}
                document = replace(document, value=latest,
                                   source=replace(document.source, coverage=validate(latest)))
            if edition:
                if day > estr_edition(datetime.fromisoformat(document.source.retrieved))[0]:
                    raise Unavailable(Failure.CONFLICT)
                sent = estr_edition(datetime.fromisoformat(document.source.started))
                if sent != estr_edition(feeds.gateway.now()) and sent[0] == day:
                    raise Unavailable(Failure.INCOMPLETE)
            if source in (ECB_ESTR, ECB_SNAPSHOT):
                official.add((day, document.value[day]))
            elif official and official != {(day, document.value[day])}:
                # A mirror that repeats a saved value cannot conceal a
                # different official observation rejected during this read.
                raise Unavailable(Failure.CONFLICT)
            if accept:
                accept(day, document.value[day], document.source)
            commit(request, source, document)
            return dict(document.value), document.source.coverage

        return feeds.select(Capability.BENCHMARK, 'snapshot', request.basis, publications,
                            validate=validate, select=select, ttl=0, size=None, timeout=24.)
    if calendar:
        return scheduled_rates(feeds, currency, start, end, loaders, calendar=calendar, commit=commit,
                               coverage=lambda rows: _coverage(currency, rows), ttl=_TTL)
    return feeds.read(Capability.BENCHMARK, currency, (start, end), 'overnight percent', loaders,
                      validate=validate, ttl=_TTL, size=lambda rows: 256 * len(rows),
                      copy=dict, project=project, compare=compare, publish=publish)


def estr_publication(feeds, today: date, page, *, accept=None):
    """A freshly selected ECB observation using the history comparison policy."""
    publisher_day = feeds.gateway.now().astimezone(FRANKFURT).date()
    _check_range(today, today, through=publisher_day)
    start, end = today - timedelta(days=7), today - timedelta(days=1)

    def data():
        rows = _load_overnight('EUR', start, end)
        day = max(rows)
        return {day: rows[day]}

    loaders = {ECB_SNAPSHOT: page, ECB_ESTR: data}
    if today == publisher_day:
        loaders[ADH_EUR] = lambda: estr_history(get_bytes, feeds.gateway.now)
    return _read_rates(feeds, 'EUR', start, end, loaders, snapshot=True, accept=accept)


def estr_snapshot(feeds, today: date, page):
    return as_annual_fraction(estr_publication(feeds, today, page))


def as_annual_fraction(result):
    """Convert a single verified €STR observation once for the study."""
    if result.value is None:
        return result
    day, rate = next(iter(result.value.items()))
    return replace(result, value=(day.isoformat(), float(rate) / 100),
                   source=replace(result.source, basis='€STR annual fraction'))


def _treasury_csv(year, *, allow_missing=False):
    url = (f'https://{_TREASURY}/resource-center/data-chart-center/interest-rates/'
           f'daily-treasury-rates.csv/{year}/all?type=daily_treasury_yield_curve'
           f'&field_tdr_date_value={year}&page&_format=csv')
    content = get_bytes(url, hosts={_TREASURY}, limit=1024**2, timeout=8, redirects=False)
    curve = {}
    today = date.today()
    for row in _csv(content.decode('utf-8-sig')):
        day = datetime.strptime(row['Date'], '%m/%d/%Y').date()
        if day in curve or day.year != year or day > today:
            raise DataError('Duplicate or invalid Treasury date.')
        if row.get('CURRENCY', 'USD') != 'USD':
            raise DataError('Unexpected Treasury yield currency.')
        # Keep only recognized nominal terms and bound retained text even
        # when the response contains additional publication metadata.
        points = {'Date': row['Date']}
        for term in _TENORS.values():
            if term in row:
                if len(row[term]) > 32:
                    raise DataError('Invalid Treasury yield.')
                if row[term] not in ('', 'N/A'):
                    _percent(row[term])
                points[term] = row[term]
        curve[day] = points
    check_nominal_curve(curve, allow_missing=allow_missing)
    return curve


def _curve_coverage(rows):
    incomplete = any(row.get(key) in (None, '', 'N/A') for row in rows.values() for key in ('3 Mo', '10 Yr'))
    observed = max((day for day, point in rows.items() if point.get('10 Yr') not in (None, '', 'N/A')), default=None)
    return replace(_coverage('USD', rows), observed=observed.isoformat() if observed else '',
                   complete=False if incomplete else None)


def pending_first_curve(day: date):
    """Use exactly the publication clock that gates the annual files."""
    now = public_feeds().gateway.now()
    return now.isoformat() if before_first_curve(day, now) else None


def curve_eligible(year: int, delivery: Provenance | None, *, now: datetime | None = None,
                   mark: date | None = None) -> bool:
    """Recheck delivery time and due rows after transport, cache reuse and model enrichment."""
    if not delivery:
        return True
    current = now or public_feeds().gateway.now()
    started = delivery.request_time
    if not started <= datetime.fromisoformat(delivery.retrieved) <= current:
        return False
    if mark and year <= THROUGH:
        # The annual projection already checked every row through its
        # delivery. A later deadline matters only up to the mark date.
        due = last_due_curve(year, min(mark, curve_cutoff(current)))
        if due and delivery.coverage.last < due.isoformat():
            return False
    if delivery.provider != YIELDWATCH.id:
        return True
    return (snapshot_window(year, started) and snapshot_window(year, current)
            and last_due_curve(year, curve_cutoff(started)) == last_due_curve(year, curve_cutoff(current)))


def treasury(year: int) -> Result[dict[date, dict[str, str]]]:
    """Project one whole year. Different years may share the same public snapshot."""
    if type(year) is not int or not 1990 <= year <= date.today().year:
        raise DataError('Invalid Treasury curve year.')
    feeds = public_feeds()
    now = feeds.gateway.now()
    scheduled = year <= THROUGH
    if scheduled and curve_latest(now) < min(publication_dates(year)):
        return Result(failures=(Attempt('', Failure.UNSUPPORTED, True),))
    edition = last_due_curve(year, curve_cutoff(now)) if scheduled else None
    key = year, edition
    publications = {TREASURY_CSV: (key, lambda: _treasury_csv(year, allow_missing=True))}
    if scheduled:
        publications[TREASURY_XML] = (key, lambda: treasury_xml(year, lambda url: get_bytes(
            url, hosts={_TREASURY}, limit=2 * 1024**2, timeout=8, redirects=False), allow_missing=True))
    if snapshot_window(year, now):
        path = 'rates/2y.json'

        def snapshot():
            if not snapshot_window(year, feeds.gateway.now()):
                raise Unavailable(Failure.UNSUPPORTED)
            blob = get_bytes('https://yieldwatch.io/api/' + path, hosts={'yieldwatch.io'},
                             limit=8 * 1024**2, timeout=10, redirects=False)
            return yieldwatch(blob, feeds.gateway.now().astimezone(NEW_YORK).date())

        local_year = now.astimezone(NEW_YORK).year
        publications[YIELDWATCH] = ((path, local_year, last_due_curve(local_year, curve_cutoff(now))), snapshot)

    observations = []

    def select(source, document):
        # Only accepted public facts constrain future deliveries. Recheck
        # cached documents too, in case another route extended the series.
        rows = {day: row.copy() for day, row in document.value.items() if day.year == year}
        if not rows:
            raise Unavailable(Failure.INCOMPLETE)
        points = {day.isoformat(): treasury_terms(row) for day, row in rows.items()}
        current = feeds.gateway.now()
        if not curve_eligible(year, document.source, now=current):
            raise Unavailable(Failure.UNSUPPORTED)
        if max(rows) > curve_latest(document.source.as_of(current)):
            raise Unavailable(Failure.CONFLICT)
        dated = False
        try:
            if scheduled:
                check_curve_dates(rows.keys(), year, current)
            dated = True
            try:
                check_nominal_curve(rows)
            except DataError:
                # Dates and reported values have passed their own checks.
                # Missing terms still preclude using this document to price.
                raise Unavailable(Failure.INVALID) from None
            if any(day in points and not set(terms).issubset(points[day])
                   for earlier in observations for day, terms in earlier.items()):
                raise Unavailable(Failure.CONFLICT)
            if any(not earlier.keys() <= points.keys() for earlier in observations):
                raise Unavailable(Failure.INCOMPLETE)
            coverage = _curve_coverage(rows)
            origin = replace(document.source, coverage=coverage)
            check_rates(feeds.gateway, Capability.CURVE, ('USD', year), points, origin, TREASURY_CSV,
                        first=f'{year}-01-01', last=f'{year}-12-31', sequence=document.sequence)
        except Unavailable as exc:
            # Both formats constrain later mirrors, even when a prior
            # selection rejects a revision. Exclude impossible dates.
            if source in (TREASURY_CSV, TREASURY_XML) and (
                    exc.reason == Failure.INCOMPLETE or dated and exc.reason in (Failure.INVALID, Failure.CONFLICT)):
                observations.append(points)
            raise
        return rows, coverage

    return feeds.select(Capability.CURVE, 'USD', 'nominal par percent', publications,
                        validate=_curve_coverage, select=select, ttl=_TTL,
                        size=lambda rows: 3072 * len(rows), timeout=24.)
