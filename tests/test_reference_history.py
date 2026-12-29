"""Only invented index observations and isolated, temporary cache directories."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
import requests

from portfolio_app.market.history import MSCI_ACCESS_DENIED, HistoryResult
from portfolio_app.market.reference_history import ReferenceHistoryService
from portfolio_app.monitoring.monitoring import MarketSeries, SeriesSpec
from portfolio_app.monitoring.monitoring_market import MonitoringMarket

SYMBOL = 'MSCI:990100:NETR:EUR'
NOW = datetime(2026, 1, 31, tzinfo=timezone.utc)
DATES = ('2019-01-03', '2025-01-31', '2025-12-30', '2026-01-29')


def save_monitoring(root, **changes):
    values = dict(dates=DATES, closes=(11., 12., 13., 14.), complete=(True,)*4,
                  currency='EUR', quality='valid', fetched_at=NOW.isoformat())
    series = MarketSeries(**(values | changes))
    provider = SimpleNamespace(fetch=lambda *a, **kw: series)
    market = MonitoringMarket(root, provider=provider, now=lambda: NOW)
    spec = SeriesSpec(SYMBOL, 'MSCI World', 'EUR', 'close', 'MSCI', 'Net total return')
    market.get(spec, refresh=True)


def test_refusal_shares_exact_series_and_preserves_explicit_retry(tmp_path):
    save_monitoring(tmp_path)
    calls = []

    def history(ticker, period):
        calls.append((ticker, period))
        if len(calls) == 1:
            response = requests.Response()
            response.status_code = 403
            raise requests.HTTPError(response=response)
        return HistoryResult(('2026-01-30',), (15.,), 'EUR', 'fresh')

    service = ReferenceHistoryService(SimpleNamespace(history=history), tmp_path/'.cache/history', now=lambda: NOW)
    service.get(SYMBOL)
    for period, n in [('1M', 1), ('6M', 2), ('1Y', 3), ('5Y', 3), ('Max', 4)]:
        cached, due = service.cached(SYMBOL, period)
        assert not due and cached.status == 'stale' and cached.note == MSCI_ACCESS_DENIED
        assert cached.dates == DATES[-n:] and cached.prices == (11., 12., 13., 14.)[-n:]
    assert len(calls) == 1
    assert not service.cached(SYMBOL, manual=True)[0].prices
    assert not service.cached('MSCI:990100:NETR:USD')[0].prices
    assert not service.cached('MSCI:892400:NETR:EUR')[0].prices
    assert not service.cached('EUNL.DE')[0].prices
    save_monitoring(tmp_path, closes=(11., 12., 13., 14.5))
    assert service.cached(SYMBOL)[0].prices[-1] == 14.5
    service.get(SYMBOL, refresh=True)
    assert service.cached(SYMBOL)[0].prices == (15.,)
    assert len(calls) == 2


@pytest.mark.parametrize('bad', [
    dict(dates=DATES[::-1]), dict(currency='GBP'), dict(dates=DATES[:-1]+('2027-01-01',)),
    dict(closes=(1, 2, 3, 0)), dict(closes=(1, 2, 3, True)), dict(complete=(True, True, True, False)),
    dict(quality='stale'), dict(closes=(1, 2, 3))])
def test_bad_cache_cannot_replace_chart(tmp_path, bad):
    save_monitoring(tmp_path, **bad)
    service = ReferenceHistoryService(None, tmp_path/'.cache/history', now=lambda: NOW)
    assert not service.cached(SYMBOL)[0].dates


def test_newer_saved_chart_wins(tmp_path):
    save_monitoring(tmp_path)
    chart = HistoryResult(('2026-01-30',), (15.,), 'EUR', 'fresh')
    service = ReferenceHistoryService(SimpleNamespace(history=lambda *a: chart), tmp_path/'.cache/history',
                                      now=lambda: NOW)
    service.get(SYMBOL)
    service.now = lambda: NOW + timedelta(hours=2)
    assert service.cached(SYMBOL)[0].prices == chart.prices


def test_longer_period_can_supply_shorter_chart_without_monitoring(tmp_path):
    chart = HistoryResult(DATES, (12., 14., 16., 18.), 'EUR', 'fresh')
    service = ReferenceHistoryService(SimpleNamespace(history=lambda *a: chart), tmp_path/'.cache/history',
                                      now=lambda: NOW)
    service.get(SYMBOL, '5Y')
    result, due = service.cached(SYMBOL, '6M')
    assert result.dates == DATES[-2:] and result.prices == (16., 18.)
    assert due and result.status == 'stale'
    assert not service.cached(SYMBOL, 'Max')[0].prices
