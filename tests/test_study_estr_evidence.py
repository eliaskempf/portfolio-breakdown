"""Cross-refresh comparisons use synthetic publication dates and exact percentages."""
from datetime import date, datetime, timezone
from decimal import Decimal
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pandas as pd
import pytest

from portfolio_app.analytics.risk_data import AdjustedHistory
from portfolio_app.derivatives.contract_margin import parse_overnight
from portfolio_app.market import rate_feeds
from portfolio_app.market.acquisition import Capability, Coverage, Failure, Gateway, Provenance
from portfolio_app.market.feeds import ADH_EUR, ECB_ESTR, Feeds, Policy
from portfolio_app.market.target_calendar import target_day
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.studies import futures_history_data as history
from portfolio_app.studies import futures_reference as references
from portfolio_app.studies.study_market import _observations
from test_futures_comparison import synthetic_reference_html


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


def snapshot(monkeypatch, percent, routes=(ADH_EUR,)):
    # First TARGET publication after New Year's Day.
    now = datetime(2026, 1, 2, 10, tzinfo=timezone.utc)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return now.astimezone(tz)

    registry = Feeds(Gateway(now=lambda: now), {(Capability.BENCHMARK, 'snapshot'): Policy(routes)})
    _, ibkr = synthetic_reference_html()
    margin = Mock(return_value=parse_overnight(ibkr, observed=now))
    data = f'KEY,TIME_PERIOD,OBS_VALUE\nEST.B.EU000A2X2A25.WT,{DAYS[-1]},2\n'
    monkeypatch.setattr(references, 'datetime', Clock)
    monkeypatch.setattr(references, 'public_feeds', lambda: registry)
    monkeypatch.setattr(references, 'download_overnight', margin)
    monkeypatch.setattr(rate_feeds, 'estr_history', lambda *_: {DAYS[-1]: Decimal(percent)})
    monkeypatch.setattr(rate_feeds, 'get_bytes', lambda *a, **k: data.encode())
    return margin


@pytest.mark.parametrize('rate', ['3', '2.00000000000000001'])
def test_snapshot_mirror_checks_saved_history_before_requesting_margins(tmp_path, monkeypatch, rate):
    save(tmp_path, monkeypatch, points(), ECB_ESTR)
    saved = (tmp_path / history.HISTORY_FILE).read_bytes()
    margin = snapshot(monkeypatch, rate)
    with pytest.raises(DataError):
        references.refresh_references(tmp_path)
    margin.assert_not_called()
    assert not (tmp_path / references.REFERENCE_FILE).exists()
    assert (tmp_path / history.HISTORY_FILE).read_bytes() == saved
    # Another workspace has no such constraint.
    assert references.refresh_references(tmp_path / 'other')['estr_percent'] == rate


def test_saved_history_constraint_can_select_an_agreeing_snapshot_delivery(tmp_path, monkeypatch):
    save(tmp_path, monkeypatch, points(), ECB_ESTR)
    snapshot(monkeypatch, '3', (ADH_EUR, ECB_ESTR))
    selected = references.refresh_references(tmp_path)
    assert selected['rate_provenance']['provider'] == ECB_ESTR.id
    assert selected['rate_provenance']['fallback'] == Failure.CONFLICT
    assert selected['estr_rate'] == .02


@pytest.mark.parametrize('rate', ['3', '2.00000000000000001'])
def test_history_mirror_checks_the_saved_snapshot(tmp_path, monkeypatch, rate):
    snapshot(monkeypatch, '2', (ECB_ESTR,))
    references.refresh_references(tmp_path)
    saved = (tmp_path / references.REFERENCE_FILE).read_bytes()
    values = points()
    values[DAYS[-1]] = Decimal(rate)
    with pytest.raises(DataError, match='conflict'):
        save(tmp_path, monkeypatch, values, ADH_EUR)
    assert not (tmp_path / history.HISTORY_FILE).exists()
    assert (tmp_path / references.REFERENCE_FILE).read_bytes() == saved
    assert save(tmp_path, monkeypatch, points(), ADH_EUR)['rates'][-1] == .02


def test_history_published_during_margin_download_is_checked_before_saving(tmp_path, monkeypatch):
    margin = snapshot(monkeypatch, '3')

    def concurrent_history(**kwargs):
        save(tmp_path, monkeypatch, points(), ECB_ESTR)
        return margin.return_value

    margin.side_effect = concurrent_history
    with pytest.raises(DataError, match='conflict'):
        references.refresh_references(tmp_path)
    assert not (tmp_path / references.REFERENCE_FILE).exists()
    assert history.load_history(tmp_path)['rates'][-1] == .02


def test_authoritative_correction_does_not_rewrite_or_reuse_an_old_mirror_snapshot(tmp_path, monkeypatch):
    snapshot(monkeypatch, '3')
    earlier = references.refresh_references(tmp_path)
    original = (tmp_path / references.REFERENCE_FILE).read_bytes()
    save(tmp_path, monkeypatch, points(), ECB_ESTR)
    assert (tmp_path / references.REFERENCE_FILE).read_bytes() == original
    with pytest.raises(DataError, match='conflict'):
        references.estr_reference_for_start(tmp_path, earlier, DAYS[-1])
    assert references.estr_reference_for_start(tmp_path, None, DAYS[-1])['estr_percent'] == '2.000'
