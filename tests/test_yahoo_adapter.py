"""Contract checks use synthetic tables and never contact a finance provider."""
import ast
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

from portfolio_app.market.contracts import Basis, DailyBars, DailyRequest, FXPair
from portfolio_app.market.history import YahooHistoryProvider
from portfolio_app.market.prices import YahooProvider
from portfolio_app.market.yahoo import YahooAdapter


def test_sdk_is_imported_only_by_its_adapter():
    package = Path(__file__).parents[1] / 'src/portfolio_app'
    for path in package.rglob('*.py'):
        if path == package / 'market/yahoo.py':
            continue
        tree = ast.parse(path.read_text(encoding='utf-8'))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                assert not any(n.name.split('.')[0] == 'yfinance' for n in node.names), path
            elif isinstance(node, ast.ImportFrom):
                assert (node.module or '').split('.')[0] != 'yfinance', path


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
    pair = basis == Basis.FX
    inst = FXPair('CHF', 'USD') if pair else 'INVENTED'
    frame = table()

    def factory(ticker):
        def history(**kwargs):
            calls.append((ticker, kwargs))
            return frame
        return SimpleNamespace(history=history, history_metadata={'currency': 'GBp'})

    response = YahooAdapter(factory).daily(DailyRequest(inst, basis, '2025-02-13', '2025-02-15'))
    assert response.frame is frame
    assert response.currency == ('USD' if pair else 'GBp')
    (symbol, kwargs), = calls
    assert symbol == ('CHFUSD=X' if pair else 'INVENTED')
    assert kwargs['interval'] == '1d'
    assert kwargs['start'] == '2025-02-13' and kwargs['end'] == '2025-02-15'
    assert kwargs['auto_adjust'] == (basis == Basis.ADJUSTED)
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
    assert bars.price_time is None and bars.frame.equals(table())


def test_adapter_fails_closed_on_conflicting_identity():
    ticker = SimpleNamespace(get_info=lambda: {'symbol': 'ANOTHER', 'currency': 'USD'},
                             option_chain=lambda _: SimpleNamespace(underlying={'symbol': 'ANOTHER'}))
    provider = YahooAdapter(lambda _: ticker)
    with pytest.raises(ValueError, match='different listing'):
        provider.details('ONE')
    with pytest.raises(ValueError, match='wrong underlying'):
        provider.chain('ONE', '2025-01-03')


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

    def send(method, url, *, timeout):
        calls.append(timeout)
        status = 404 if len(calls) == 1 else 429
        return SimpleNamespace(status_code=status, headers={'Retry-After': '1500'})

    def load():
        session = _instrument_session(SimpleNamespace(request=send))
        session.request('GET', 'https://fc.yahoo.com/', timeout=30)
        for _ in range(3):
            try:
                session.request('GET', 'https://example.invalid/', timeout=8)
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
