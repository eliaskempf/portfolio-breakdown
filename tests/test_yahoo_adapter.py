"""Contract checks use synthetic tables and never contact a finance provider."""
from concurrent.futures import ThreadPoolExecutor
import os
from types import SimpleNamespace

import pandas as pd
import pytest

from portfolio_app.market.contracts import Basis, DailyBars, DailyRequest, FXPair
from portfolio_app.market.history import YahooHistoryProvider
from portfolio_app.market.prices import YahooProvider
from portfolio_app.market.yahoo import YahooAdapter


def table():
    return pd.DataFrame({'Close': [124., 137.]}, index=pd.date_range(
        '2025-02-13', periods=2, tz='Europe/London'))


def test_readers_accept_a_second_daily_adapter_without_sdk_or_symbol_conventions():
    calls = []

    class Invented:
        def daily(self, request):
            calls.append(request)
            return DailyBars(table(), 'EUR' if request.basis == Basis.FX else 'GBp')

    market = Invented()
    prices = YahooProvider(market=market)
    assert prices.fx('USD').price == 137
    assert prices.price('INVENTED').price == pytest.approx(1.37)
    history = YahooHistoryProvider(market).history('INVENTED', '1y')
    assert history.currency == 'GBP' and history.prices == pytest.approx((1.24, 1.37))
    assert calls == [DailyRequest(FXPair('USD'), Basis.FX, period='5d'),
                     DailyRequest('INVENTED', period='5d'), DailyRequest('INVENTED', period='1y')]


@pytest.mark.parametrize('basis', list(Basis))
def test_time_boundary_adjustments_and_pairs_are_preserved_by_the_sdk_adapter(basis):
    calls = []
    pair = basis in (Basis.FX, Basis.FX_ADJUSTED)
    inst = FXPair('CHF', 'USD') if pair else 'INVENTED'
    frame = table()

    def factory(ticker):
        def history(**kwargs):
            calls.append((ticker, kwargs))
            return frame
        return SimpleNamespace(history=history, history_metadata={'currency': 'USD' if pair else 'GBp'})

    response = YahooAdapter(factory).daily(DailyRequest(inst, basis, '2025-02-13', '2025-02-15'))
    assert response.frame is frame
    assert response.currency == ('USD' if pair else 'GBp')
    (symbol, kwargs), = calls
    assert symbol == ('CHFUSD=X' if pair else 'INVENTED')
    assert kwargs['interval'] == '1d'
    assert kwargs['start'] == '2025-02-13' and kwargs['end'] == '2025-02-15'
    assert kwargs['auto_adjust'] == (basis in (Basis.ADJUSTED, Basis.FX_ADJUSTED))
    assert kwargs['actions'] == (basis in (Basis.ACTIONS, Basis.DIVIDENDS))
    if basis == Basis.ACTIONS:
        assert not kwargs['repair'] and not kwargs['back_adjust']


def test_unavailable_optional_quote_does_not_discard_closes_or_guess_a_timestamp():
    def unavailable():
        raise TimeoutError

    ticker = SimpleNamespace(history=lambda **_: table(), get_info=unavailable,
                             history_metadata={'currency': 'USD', 'regularMarketPrice': 11.})
    bars = YahooAdapter(lambda _: ticker).daily(DailyRequest(
        'INVENTED', Basis.ACTIONS, period='max', include_session=True))
    assert bars.price is bars.price_time is None and bars.frame.equals(table())


@pytest.mark.parametrize('metadata', [{'currency': 'USD'}, {'symbol': 'EURUSD=X', 'currency': 'EUR'}, {}])
def test_fx_metadata_must_not_relabel_a_different_currency(metadata):
    ticker = SimpleNamespace(history=lambda **_: table(), history_metadata=metadata)
    with pytest.raises(ValueError):
        YahooAdapter(lambda _: ticker).daily(DailyRequest(FXPair('USD'), Basis.FX, period='5d'))


@pytest.mark.parametrize('changes', [
    {'symbol': 'OTHER'}, {'currency': 'EUR'}, {'exchange': 'OTHER'},
    {'regularMarketPrice': None}, {'regularMarketTime': None}, {'regularMarketPrice': float('nan')},
    {'regularMarketTime': 'unknown'}, {'regularMarketPrice': True}, {},
])
def test_optional_quote_uses_a_single_matching_response(changes):
    info = dict(symbol='SYN', currency='USD', exchange='TEST', regularMarketPrice=123., regularMarketTime=42)
    metadata = dict(symbol='SYN', currency='USD', exchangeName='TEST', regularMarketPrice=11.)
    ticker = SimpleNamespace(history=lambda **_: table(), get_info=lambda: {**info, **changes},
                             history_metadata=metadata)
    bars = YahooAdapter(lambda _: ticker).daily(DailyRequest(
        'SYN', Basis.ACTIONS, period='max', include_session=True))
    assert (bars.price, bars.price_time) == ((None, None) if changes else (123., 42))
    assert bars.frame.equals(table())


@pytest.mark.parametrize('unit,price', [('GBp', 241.), ('GBX', 241.), ('GBP', None), ('USD', None)])
def test_same_listing_pence_across_chart_and_optional_quote(unit, price):
    info = dict(symbol='SYN', currency=unit, exchange='LSE', regularMarketPrice=241., regularMarketTime=42)
    metadata = dict(symbol='SYN', currency='GBp', exchangeName='LSE')
    ticker = SimpleNamespace(history=lambda **_: table(), get_info=lambda: info, history_metadata=metadata)
    bars = YahooAdapter(lambda _: ticker).daily(DailyRequest(
        'SYN', Basis.ACTIONS, period='max', include_session=True))
    assert bars.currency == 'GBp' and bars.price == price
    assert bars.price_time == (42 if price else None)


def test_adapter_fails_closed_on_conflicting_identity():
    ticker = SimpleNamespace(get_info=lambda: {'symbol': 'ANOTHER', 'currency': 'USD'},
                             option_chain=lambda _: SimpleNamespace(underlying={'symbol': 'ANOTHER'}))
    provider = YahooAdapter(lambda _: ticker)
    with pytest.raises(ValueError, match='different listing'):
        provider.details('ONE')
    with pytest.raises(ValueError, match='wrong underlying'):
        provider.chain('ONE', '2025-01-03')
    with pytest.raises(ValueError, match='wrong underlying'):
        YahooAdapter(lambda _: SimpleNamespace(options=(), _underlying={'symbol': 'OTHER'})).expiries('ONE')


def test_sdk_configuration_surfaces_failures_without_deprecated_flags(monkeypatch, tmp_path):
    import yfinance as yf
    from portfolio_app.market import yahoo

    seen = []
    monkeypatch.setattr(yahoo, '_configured', None)
    monkeypatch.setattr(yahoo, 'provider_cache', lambda: tmp_path)
    monkeypatch.setattr(yf, 'set_tz_cache_location', seen.append)
    monkeypatch.setattr(yf, 'config', SimpleNamespace(debug=SimpleNamespace(hide_exceptions=True),
                                                       network=SimpleNamespace(retries=2)))

    def history(**kwargs):
        assert 'raise_errors' not in kwargs
        assert yf.config.debug.hide_exceptions is False
        assert yf.config.network.retries == 0
        raise TimeoutError

    monkeypatch.setattr(yf, 'Ticker', lambda symbol: SimpleNamespace(history=history))
    for basis in [Basis.ADJUSTED, Basis.ACTIONS, Basis.CLOSE]:
        with pytest.raises(TimeoutError):
            YahooAdapter().daily(DailyRequest('MADE-UP', basis, period='1mo'))
    assert seen == [str(tmp_path)]


def test_sdk_preflight_budget_and_rate_limit_survive_a_caught_error():
    from portfolio_app.market.acquisition import Capability, Coverage, Failure, Gateway, Request, Route, Source
    from portfolio_app.market.yahoo import _instrument_session

    calls = []

    def send(method, url, *, timeout, **kwargs):
        calls.append(timeout)
        status = 404 if len(calls) == 1 else 429
        return SimpleNamespace(status_code=status, headers={'Retry-After': '1500'})

    def load():
        session = _instrument_session(SimpleNamespace(request=send))
        session.request('GET', 'https://fc.yahoo.com/', timeout=30)
        for _ in range(3):
            try:
                session.request('GET', 'https://query1.finance.yahoo.com/synthetic', timeout=8)
            except ValueError:
                continue
        return 2

    gateway = Gateway()
    result = gateway.acquire(Request(Capability.DAILY, 'SYN'),
                             [Route(Source('test', 'Invented'), load)], ttl=0, validate=lambda _: Coverage())
    assert result.value is None and result.failures[-1].reason == Failure.LIMITED
    assert calls == [15, 8]
    assert gateway.admission.blocked('test', gateway.clock() + 1490) == Failure.LIMITED


def test_sdk_supported_session_is_reused_and_only_opened_on_demand(monkeypatch, tmp_path):
    import yfinance as yf
    from portfolio_app.market import yahoo

    monkeypatch.setattr(yahoo, '_configured', None)
    monkeypatch.setattr(yahoo, 'provider_cache', lambda: tmp_path)
    monkeypatch.setattr(yf, 'set_tz_cache_location', lambda path: None)
    monkeypatch.setattr(yahoo, '_session', None)
    seen = []

    def ticker(symbol, session=None):
        seen.append(session)
        return SimpleNamespace(get_info=lambda: {'currency': 'EUR'})

    monkeypatch.setattr(yf, 'Ticker', ticker)
    reader = YahooAdapter()
    assert not seen
    reader.details('ONE')
    reader.details('TWO')
    assert seen[0] is not None and seen[0] is seen[1]
    seen[0].close()


def test_sdk_raw_cache_cannot_override_forced_gateway_refresh(monkeypatch):
    from yfinance.data import YfData
    from portfolio_app.market import yahoo
    from portfolio_app.market.acquisition import fresh_request
    from portfolio_app.market.service import Market

    calls = []

    def get(self, url, params, timeout):
        calls.append(url)
        quote = dict(symbol='INVENTED', quoteType='EQUITY', shortname=f'Result {len(calls)}')
        return SimpleNamespace(text='{}', json=lambda: {'quotes': [quote]})

    monkeypatch.setattr(YfData, '_instances', {})
    monkeypatch.setattr(YfData, 'get', get)
    monkeypatch.setattr(yahoo, '_configured', os.getpid())
    monkeypatch.setattr(yahoo, '_session', None)
    market = Market()
    try:
        assert market.search('INVENTED')[0].name == 'Result 1'
        assert market.search('INVENTED')[0].name == 'Result 1'
        with fresh_request():
            assert market.search('INVENTED')[0].name == 'Result 2'
        assert len(calls) == 2
    finally:
        if yahoo._session is not None:
            yahoo._session.close()


def test_option_root_is_shared_per_workspace_until_expiry_or_refresh(monkeypatch):
    from yfinance import Ticker
    from portfolio_app.market import yahoo
    from portfolio_app.market.acquisition import fresh_request

    now = [0.]
    monkeypatch.setattr(yahoo, 'monotonic', lambda: now[0])
    roots, chains = [], []
    days = ('2027-01-15', '2027-02-19')
    epochs = [int(pd.Timestamp(day, tz='UTC').timestamp()) for day in days]

    def factory(ticker):
        # Exercise the installed SDK's own expiry discovery and conversion.
        def get(url):
            (chains if '?date=' in url else roots).append(url)
            row = dict(contractSymbol='INVENTED', lastTradeDate=epochs[0])
            result = dict(expirationDates=epochs, quote={'symbol': ticker}, options=[dict(calls=[row], puts=[])])
            return SimpleNamespace(json=lambda: {'optionChain': {'result': [result]}})

        obj = Ticker.__new__(Ticker)
        obj.ticker, obj._expirations, obj._data = ticker, {}, SimpleNamespace(get=get)
        return obj

    reader = YahooAdapter(factory)
    assert reader.expiries('SYN') == days
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda day: reader.chain('SYN', day), days))
    assert [r.expiry for r in results] == list(days) and len(roots) == 1 and len(chains) == 2
    with fresh_request():
        reader.chain('SYN', days[0])
        with fresh_request():
            reader.chain('SYN', days[1])
    assert len(roots) == 2 and len(chains) == 4
    now[0] += 300
    assert reader.expiries('SYN') == days
    assert YahooAdapter(factory).expiries('SYN') == days
    assert len(roots) == 4


def test_sdk_private_cache_is_unique_and_cleaned_on_exit(tmp_path):
    import json
    from pathlib import Path
    import subprocess
    import sys

    # Exercise the real SDK's exit order without making a market request.
    state = tmp_path / 'state'
    old = state / 'provider-cache' / 'invented'
    old.mkdir(parents=True)
    (old / 'keep').write_text('prior')
    temporary = tmp_path / 'scratch'
    temporary.mkdir()
    env = dict(os.environ, PORTFOLIO_STATE_DIR=str(state), TMPDIR=str(temporary),
               TEMP=str(temporary), TMP=str(temporary))
    result = subprocess.run([sys.executable, '-c', """
from pathlib import Path
import json
from portfolio_app.market import yahoo
sdk = yahoo._sdk()
sdk.cache.get_tz_cache().store('INVENTED', 'UTC')
sdk.cache.get_cookie_cache().store('invented', {'example': 'placeholder'})
sdk.cache.get_isin_cache().store('INVENTED', 'INVENTED')
d = Path(sdk.cache._TzDBManager.get_location())
assert d.is_dir() and len(list(d.glob('*.db'))) == 3
assert yahoo._sdk() is sdk and Path(sdk.cache._TzDBManager.get_location()) == d
print(json.dumps([str(d), str(yahoo.provider_cache()), d.stat().st_mode]))
"""], capture_output=True, check=True, env=env, text=True, timeout=30)
    first, second, mode = json.loads(result.stdout.strip().splitlines()[-1])
    assert first != second
    if os.name != 'nt':
        assert mode & 0o077 == 0
    for name in (first, second):
        assert Path(name).parent.resolve() == temporary.resolve()
        assert not Path(name).exists()
    assert (old / 'keep').read_text() == 'prior'
    assert list(old.parent.iterdir()) == [old]


def test_option_root_waits_only_for_same_listing_and_within_budget():
    import gc
    from threading import Event
    from time import monotonic
    from portfolio_app.market.acquisition import Budget, Failure, Unavailable, _budget

    started, release = Event(), Event()

    class Instrument:
        def __init__(self, symbol):
            self.symbol = symbol

        @property
        def options(self):
            if self.symbol == 'SYN':
                started.set()
                assert release.wait(5)
            return ('2027-01-15',)

    reader = YahooAdapter(Instrument)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(reader.expiries, 'SYN')
        try:
            assert started.wait(3)
            other = pool.submit(reader.expiries, 'ALT')
            assert other.result(timeout=1) == ('2027-01-15',)
            token = _budget.set(Budget(monotonic() + 0.06, monotonic, 1))
            try:
                with pytest.raises(Unavailable) as rejected:
                    reader.expiries('syn')
                assert rejected.value.reason == Failure.BUDGET
            finally:
                _budget.reset(token)
        finally:
            release.set()
        assert first.result() == ('2027-01-15',)
    del rejected  # Release the timeout traceback and its local lock reference.
    gc.collect()
    assert not reader._option_pending


@pytest.mark.parametrize('bad', [
    {'regularMarketPrice': True}, {'regularMarketPrice': 10**400},
    {'currency': []}, {'currency': 'too long'}, {'regularMarketTime': {'raw': 1}},
])
def test_unusable_spot_fields_never_enter_a_chain_as_a_pair(bad):
    quote = dict(symbol='SYN', currency='USD', regularMarketPrice=1., regularMarketTime=1000)
    quote.update(bad)
    chain = SimpleNamespace(underlying=quote, calls=table(), puts=None)
    provider = YahooAdapter(lambda _: SimpleNamespace(option_chain=lambda _: chain))
    fields = provider.chain('SYN', '2027-01-15').underlying
    assert fields['symbol'] == 'SYN'
    assert not {'regularMarketTime', 'regularMarketPrice'} <= fields.keys()


@pytest.mark.parametrize('basis', [Basis.FX, Basis.FX_ADJUSTED])
@pytest.mark.parametrize('pair,symbol', [
    (FXPair('USD', 'EUR'), 'EUR=X'),
    (FXPair('EUR', 'USD'), 'EURUSD=X'),
    (FXPair('GBP', 'EUR'), 'GBPEUR=X'),
])
def test_yahoo_fx_symbol_preserves_ordered_pair_and_public_key(basis, pair, symbol):
    requested = []

    def factory(ticker):
        requested.append(ticker)
        return SimpleNamespace(history=lambda **_: table(),
                               history_metadata={'symbol': symbol, 'currency': pair.target})

    bars = YahooAdapter(factory).daily(DailyRequest(pair, basis, period='6mo'))
    assert requested == [symbol]
    assert bars.instrument == pair and bars.currency == pair.target
    assert bars.instrument.key == f'{pair.base}{pair.target}=X'
