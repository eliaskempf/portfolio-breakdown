"""Market-day coverage for a single delivery of an overnight rate history."""
from dataclasses import replace
from datetime import date, datetime, timedelta

from portfolio_app.market.acquisition import Capability, Failure, Request, Unavailable
from portfolio_app.market.feeds import ADH_EUR, BOE_XML, OFR, SharedDocument
from portfolio_app.market.official_feeds import SOFR_START
from portfolio_app.market.sonia_calendar import check_sonia, sonia_bounds, sonia_opening
from portfolio_app.market.target_calendar import ESTR_START, check_estr, estr_edition, target_day
from portfolio_app.market.us_publications import NEW_YORK, THROUGH, check_sofr, publication_dates, sofr_due


def opening_rate_day(currency: str, opening: date) -> date:
    """Include the effective rate for an opening holiday, never a later rate.

    This only determines the request window. A calendar cannot supply a
    missing observation or extend a benchmark before its inception.
    """
    if currency == 'GBP':
        return sonia_opening(opening)
    if opening < min(ESTR_START, SOFR_START) or (currency == 'USD' and opening.year > THROUGH):
        return opening
    for offset in range(8):
        day = opening - timedelta(days=offset)
        if currency == 'EUR' and day >= ESTR_START and target_day(day):
            return day
        if currency == 'USD' and SOFR_START <= day and day in publication_dates(day.year, repo=True):
            return day
    return opening


def calendar_for(feeds, currency, start, end):
    """The original delivery remains available outside checked alternative scopes."""
    policy = feeds.policies.get((Capability.BENCHMARK, currency))
    if not policy:
        return None
    if currency == 'GBP' and BOE_XML in policy.active:
        return check_sonia
    if currency == 'EUR' and ADH_EUR in policy.active and end >= ESTR_START:
        return check_estr
    if currency == 'USD' and OFR in policy.active:
        local = feeds.gateway.now().astimezone(NEW_YORK)
        # A study's lookback can predate the first effective rate. The
        # published part still needs every due observation from the Fed.
        if max(SOFR_START, start) <= end and end.year <= THROUGH and local.year <= THROUGH:
            return check_sofr
    return None


def _edition(currency, now):
    if currency == 'GBP':
        # A new observation becomes possible at 09:00. The free database
        # deadline at 10:00 is a separate change to the required coverage.
        return sonia_bounds(now)
    if currency == 'EUR':
        return estr_edition(now)
    return sofr_due(now)


def estr_document(edition, coverage, ttl, *, refresh=False):
    """The EA endpoint returns the same complete archive for every horizon."""
    key = ESTR_START, edition[0], edition, 'document'
    return SharedDocument('EUR', key, coverage, lambda rows: 256 * len(rows), ttl, refresh)


def scheduled_rates(feeds, currency, start, end, loaders, *, calendar, commit, coverage, ttl):
    """Coalesce on the actual publication, then check each reader's interval.

    Raw documents may be incomplete. They become evidence only after the
    selected window passes the calendar and consistency checks. Never splice
    deliveries, even when a partial official response agrees with a mirror.
    """
    gateway = feeds.gateway
    now = gateway.now()
    edition = _edition(currency, now)
    key = start, end, edition, 'document'
    basis = 'overnight percent'
    request = Request(Capability.BENCHMARK, (currency, key), basis)
    partial = {}
    documents = {}
    for source, load in loaders.items():
        doc_key = key
        if source == ADH_EUR:
            doc_key = estr_document(edition, coverage, ttl)
        if source == OFR:
            if start < SOFR_START or end >= edition[0]:
                continue  # OFR only covers fully eligible, closed periods.
            # A single validated archive serves every closed interval. Even
            # after midnight its last row still proves the same boundary.
            doc_key = SOFR_START, date.max, None, 'document'
        documents[source] = doc_key, load

    def project(previous, rows):
        variant, window = previous
        if (variant == currency and len(window) == 4 and window[2:] == key[2:]
                and window[0] <= start and window[1] >= end):
            candidate = {d: r for d, r in rows.items() if start <= d <= end}
            if candidate:
                # Missing dates must lead to the exact request. Otherwise a
                # rejected wider document could mask an available smaller one.
                calendar(candidate, start, end, gateway.now())
                return candidate

    def select(source, document):
        rows = document.value
        if source == OFR and max(rows) <= end:
            # Only a later effective observation proves the interval closed.
            raise Unavailable(Failure.INCOMPLETE)
        chosen = {d: r for d, r in rows.items() if start <= d <= end}
        if not chosen:
            raise Unavailable(Failure.INCOMPLETE)
        if any(day in chosen and chosen[day] != value for day, value in partial.items()):
            raise Unavailable(Failure.CONFLICT)
        if not partial.keys() <= chosen.keys():
            # The London database can publish a day before its deadline.
            # Once seen, that observation cannot disappear on fallback.
            raise Unavailable(Failure.INCOMPLETE)
        superseded = None
        validated = False
        try:
            current = gateway.now()
            if currency in {'EUR', 'USD'} and source != OFR:
                # Selection, including a coalesced reader, can cross the
                # first publication after the response has arrived.
                received = datetime.fromisoformat(document.source.retrieved)
                if max(chosen) > _edition(currency, received)[0]:
                    raise Unavailable(Failure.CONFLICT)
                due, revised = _edition(currency, current)
                sent = _edition(currency, datetime.fromisoformat(document.source.started))
                if revised and due in chosen and sent != (due, revised):
                    superseded = due
            # A request sent before the London release cannot contribute
            # that day's rate, even as partial evidence against a fallback.
            if currency == 'GBP' and max(chosen) > sonia_bounds(document.source.as_of(current))[1]:
                raise Unavailable(Failure.CONFLICT)
            calendar(chosen, start, end, current)
            if superseded:
                raise Unavailable(Failure.INCOMPLETE)
            covered = coverage(chosen)
            selected = replace(document, value=chosen, source=replace(document.source, coverage=covered))
            validated = True
            commit(request, source, selected)
        except Unavailable as exc:
            # Already observed early releases can reveal gaps that the
            # publication calendar alone cannot yet require.
            # A concurrent correction on one date cannot hide a second
            # disagreement in a different delivery of this same window.
            if exc.reason == Failure.INCOMPLETE or validated and exc.reason == Failure.CONFLICT:
                # Only the day crossing the revision boundary may have
                # changed. Earlier dates and accepted evidence still apply.
                partial.update((day, value) for day, value in chosen.items() if day != superseded)
            raise
        return chosen, covered

    return feeds.select(Capability.BENCHMARK, currency, basis, documents, validate=coverage, select=select,
                        ttl=ttl, size=lambda rows: 256 * len(rows), project=project,
                        lifetimes={OFR: 86400}, timeout=24.)
