"""Check exact request sequences and units with a fresh public gateway per case."""
from datetime import date, datetime, timezone
from decimal import Decimal
import json
from urllib.parse import parse_qs, urlparse

import pytest

from portfolio_app.market import feeds as f, fixings, rate_feeds
from portfolio_app.market.acquisition import Capability as C, Failure, Gateway, Unavailable
from portfolio_app.studies import futures_reference
from test_agent_data_hub import content as euro_archive
from test_fixing_mirror_baskets import CODES
from test_official_feeds import HEADER, ROW
from test_rate_feeds import CURVE, SONIA, xml_curve

FX = C.FIXING, 'EUR'
EURO = C.BENCHMARK, 'EUR'
SNAPSHOT = C.BENCHMARK, 'snapshot'
LONDON = C.BENCHMARK, 'GBP'
CURVE_US = C.CURVE, 'USD'

# Pin the installed order explicitly. A synthetic experiment never authorizes
# a policy change in the app. Exercise the same entry points for both.
INSTALLED = {
    FX: (f.ECB_XML,), EURO: (f.ECB_ESTR,), SNAPSHOT: (f.ECB_SNAPSHOT,),
    LONDON: (f.BOE_CSV,), CURVE_US: (f.TREASURY_CSV,),
}
TRIAL = {
    FX: (f.ECB_XML, f.ECB_EXR, f.FRANKFURTER, f.FRANKFURTER_BASKET),
    EURO: (f.ECB_ESTR, f.ADH_EUR), SNAPSHOT: (f.ECB_ESTR, f.ECB_SNAPSHOT, f.ADH_EUR),
    LONDON: (f.BOE_CSV, f.BOE_XML), CURVE_US: (f.TREASURY_CSV, f.TREASURY_XML),
}


CASES = [(FX, 'USD'), (FX, 'CAD'), (EURO, ''), (SNAPSHOT, ''), (LONDON, ''), (CURVE_US, '')]
CASE_NAMES = ['tax-single', 'tax-group', 'overnight', 'snapshot', 'sonia', 'par']


def reachable(order, currency):
    """Only the single or the grouped mirror can serve each currency."""
    excluded = {f.FRANKFURTER_BASKET, f.BUNDESBANK_BASKET} if currency == 'USD' else {f.FRANKFURTER, f.BUNDESBANK}
    return tuple(s for s in order if s not in excluded)


def sample(key, currency):
    """Clock, operation and reference answer for a deliberately short publication."""
    if key == FX:
        day = date(2024, 3, 1)
        return (datetime(2024, 3, 1, 17, tzinfo=timezone.utc),
                lambda: fixings.dated_fixings(currency, 2024, day, [str(day)]),
                {str(day): {currency: Decimal('2.50')}})
    if key == CURVE_US:
        return (datetime(2025, 1, 3, 15, tzinfo=timezone.utc),
                lambda: rate_feeds.treasury(2025), Decimal('2.1'))
    if key == LONDON:
        start = date(2024, 3, 1)
        return (datetime(2024, 3, 5, 12, tzinfo=timezone.utc),
                lambda: rate_feeds.overnight('GBP', start, date(2024, 3, 3)), {start: Decimal('1.25')})
    now = datetime(2019, 10, 4, 10, tzinfo=timezone.utc)
    if key == SNAPSHOT:
        return now, lambda: futures_reference._snapshot(now.date()), ('2019-10-03', .01125)
    first, last = date(2019, 10, 1), date(2019, 10, 3)
    return (now, lambda: rate_feeds.overnight('EUR', first, last),
            {first: Decimal('-.25'), date(2019, 10, 2): Decimal('0'), last: Decimal('1.125')})


def bulletin(url, currency):
    address = urlparse(url)
    assert address.scheme == 'https'
    host = address.hostname
    if host == 'www.ecb.europa.eu':
        if address.path.endswith('.xml'):
            return f.ECB_XML, f'<Cube><Cube time="2024-03-01"><Cube currency="{currency}" rate="2.50"/></Cube></Cube>'.encode()
        assert url == futures_reference.ECB_URL
        return f.ECB_SNAPSHOT, (b'<table><tr><td>Rate</td><td>1.125</td></tr>'
                                b'<tr><td>Reference date</td><td>03-10-2019</td></tr></table>')
    if host == 'data-api.ecb.europa.eu':
        if '/EXR/' in address.path:
            return f.ECB_EXR, (HEADER + '\n' + ROW.replace('USD', currency)).encode()
        assert '/EST/' in address.path
        return f.ECB_ESTR, ('KEY,TIME_PERIOD,OBS_VALUE\n' + ''.join(
            f'EST.B.EU000A2X2A25.WT,2019-10-0{i},{v}\n' for i, v in enumerate([-.25, 0, 1.125], 1))).encode()
    if host == 'api.frankfurter.dev':
        route, codes = (f.FRANKFURTER, ('USD',)) if currency == 'USD' else (f.FRANKFURTER_BASKET, CODES)
        query = parse_qs(address.query)
        assert query['providers'] == ['ecb'] and query['quotes'] == [','.join(codes).lower()]
        return route, json.dumps([dict(date='2024-03-01', base='EUR', quote=c, rate=2.5) for c in codes]).encode()
    if host == 'api.agentdatahub.de':
        return f.ADH_EUR, euro_archive()
    if host == 'home.treasury.gov':
        if '.csv/' in address.path:
            return f.TREASURY_CSV, CURVE.replace(b'03/01/2024', b'01/02/2025')
        return f.TREASURY_XML, xml_curve(date(2025, 1, 2))
    if host == 'www.bankofengland.co.uk':
        if 'csv.x=' in address.query:
            return f.BOE_CSV, SONIA
        return f.BOE_XML, b'<root><series SCODE="IUDSOIA"><obs TIME="2024-03-01" OBS_VALUE="1.25"/></series></root>'
    pytest.fail('A route outside the intended policy was attempted.')


def reading(monkeypatch, key, currency, policy, *, trial, missing=(), blocked=None):
    now, operation, expected = sample(key, currency)
    registry = f.Feeds(Gateway(now=lambda: now, pause=lambda _: None))
    if trial:
        registry.policies[key] = f.Policy(policy)
    else:
        assert registry.policies[key].active == policy
    sent = []

    def fetch(url, **settings):
        source, payload = bulletin(url, currency)
        assert not settings['redirects']
        sent.append(source)
        if source in missing:
            raise Unavailable(blocked or Failure.MISSING, 600 if blocked else 0)
        return payload

    for module in (fixings, rate_feeds, futures_reference):
        monkeypatch.setattr(module, 'get_bytes', fetch)
        monkeypatch.setattr(module, 'public_feeds', lambda: registry)
    return operation, expected, sent


@pytest.mark.parametrize('trial,policy', [(False, INSTALLED), (True, TRIAL)], ids=['installed', 'trial'])
@pytest.mark.parametrize('key,currency', CASES, ids=CASE_NAMES)
def test_publication_order_and_result_through_each_reachable_delivery(monkeypatch, tmp_path, trial, policy, key, currency):
    order = reachable(policy[key], currency)
    for failures in range(len(order) + 1):
        monkeypatch.setenv('PORTFOLIO_STATE_DIR', str(tmp_path / str(failures)))
        operation, expected, sent = reading(monkeypatch, key, currency, policy[key], trial=trial, missing=order[:failures])
        result = operation()
        assert sent == list(order[:failures + 1]) and len(sent) <= 3
        assert not result.stale
        assert [x.provider for x in result.failures] == [s.id for s in order[:failures]]
        if failures == len(order):
            assert result.value is result.source is None
            continue
        value = result.require()
        if key == CURVE_US:
            assert set(value) == {date(2025, 1, 2)}
            value = Decimal(value[date(2025, 1, 2)]['3 Mo'])
        assert value == expected
        assert result.source.provider == order[failures].id
        assert result.source.origin == order[0].origin
        assert result.source.retrieved and result.source.started
        assert result.source.fallback == (Failure.MISSING if failures else None)


@pytest.mark.parametrize('reason', [Failure.DENIED, Failure.LIMITED])
@pytest.mark.parametrize('key,currency', CASES, ids=CASE_NAMES)
def test_refusal_suppresses_sibling_formats_and_preserves_independent_backups(monkeypatch, key, currency, reason):
    order = reachable(TRIAL[key], currency)
    operation, _, sent = reading(monkeypatch, key, currency, TRIAL[key], trial=True, missing=order[:1], blocked=reason)
    first = operation()
    backup = next((route for route in order[1:] if route.scope != order[0].scope), None)
    if backup is None:
        assert sent == [order[0]] and first.value is None
        assert first.failures[-1].suppressed
    else:
        assert sent == [order[0], backup] and first.source.provider == backup.id
        assert first.source.fallback == reason
    retry = operation()
    assert sum(source.scope == order[0].scope for source in sent) == 1
    assert retry.failures[0].suppressed
    if backup:
        assert retry.source.provider == backup.id and retry.require() == first.require()
    else:
        assert retry.value is None
