"""Cross-refresh comparisons use synthetic publication dates and exact percentages."""
from datetime import date
from decimal import Decimal
import json
from types import SimpleNamespace

import pandas as pd
import pytest

from portfolio_app.analytics.risk_data import AdjustedHistory
from portfolio_app.market.acquisition import Coverage, Provenance
from portfolio_app.market.feeds import ADH_EUR, ECB_ESTR
from portfolio_app.market.target_calendar import target_day
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.studies import futures_history_data as history
from portfolio_app.studies.study_market import _observations


DAYS = tuple(stamp.date() for stamp in pd.date_range('2024-12-23', '2025-12-31') if target_day(stamp.date()))
DAY = DAYS[40]
WHEN = '2026-01-05T10:00:00+00:00'


def points():
    return dict.fromkeys(DAYS, Decimal('2.000'))


def source(route):
    return Provenance(route.id, route.origin, 'overnight percent', WHEN,
                      Coverage(currency='EUR', first=str(DAYS[0]), last=str(DAYS[-1])))


def save(directory, monkeypatch, rows, route):
    prices = pd.Series(100., index=pd.bdate_range('2025-01-02', '2025-12-31'))
    service = SimpleNamespace(get=lambda *a, **k: AdjustedHistory(prices, 'EUR'))
    delivery = _observations('EUR', rows, source(route) if route else None, (str(DAYS[0]), str(DAYS[-1])))
    monkeypatch.setattr(history, 'benchmark_history', lambda *a, **k: delivery)
    return history.refresh_history(directory, str(DAYS[-1]), service=service)


@pytest.mark.parametrize('change', ['legacy', 'gap', 'decimal', 'ordinary'])
def test_mirror_cannot_revise_an_existing_estr_interval_after_restart(tmp_path, monkeypatch, change):
    original, next_delivery = points(), points()
    if change == 'gap':
        del original[DAY]
    elif change == 'decimal':
        original[DAY] = Decimal('2.00000000000000001')
    else:
        next_delivery[DAY] = Decimal('3')
    save(tmp_path, monkeypatch, original, None if change == 'legacy' else ECB_ESTR)
    path = tmp_path / history.HISTORY_FILE
    before = path.read_bytes()
    with pytest.raises(DataError, match='conflict'):
        save(tmp_path, monkeypatch, next_delivery, ADH_EUR)
    assert path.read_bytes() == before
    corrected = save(tmp_path, monkeypatch, next_delivery, ECB_ESTR)
    assert corrected['rate_percent'][str(DAY)] == str(next_delivery[DAY])


def test_agreeing_mirror_can_extend_a_legacy_series_and_retain_exact_percentages(tmp_path, monkeypatch):
    earlier = points()
    del earlier[DAYS[-1]]
    save(tmp_path, monkeypatch, earlier, None)
    delivery = points()
    delivery[DAYS[-1]] = Decimal('2.00000000000000001')
    result = save(tmp_path, monkeypatch, delivery, ADH_EUR)
    assert result['rate_percent'] == {str(day): str(rate) for day, rate in delivery.items()}
    assert history.load_history(tmp_path) == result


@pytest.mark.parametrize('bad', ['absent', 'NaN', '0.1', True, 'Infinity', 'extra'])
def test_saved_percentages_must_identify_the_same_observation(tmp_path, monkeypatch, bad):
    raw = save(tmp_path, monkeypatch, points(), ECB_ESTR)
    percentages = raw['rate_percent']
    if bad == 'absent':
        del percentages[str(DAY)]
    elif bad == 'extra':
        percentages[str(date(2001, 1, 1))] = '2'
    else:
        percentages[str(DAY)] = bad
    (tmp_path / history.HISTORY_FILE).write_text(json.dumps(raw))
    with pytest.raises(DataError):
        history.load_history(tmp_path)
