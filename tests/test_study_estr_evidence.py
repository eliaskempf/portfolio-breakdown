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
from portfolio_app.market.feeds import ADH_EUR, ECB_ESTR, ECB_SNAPSHOT, Feeds, Policy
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


def source(route, when=WHEN):
    return Provenance(route.id, route.origin, 'overnight percent', when,
                      Coverage(currency='EUR', first=str(DAYS[0]), last=str(DAYS[-1])))


def save(directory, monkeypatch, rows, route, when=WHEN):
    prices = pd.Series(100., index=pd.bdate_range('2025-01-02', '2025-12-31'))
    service = SimpleNamespace(get=lambda *a, **k: AdjustedHistory(prices, 'EUR'))
    delivery = _observations('EUR', rows, source(route, when) if route else None, (str(DAYS[0]), str(DAYS[-1])))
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


def snapshot(monkeypatch, percent, routes=(ADH_EUR,), *, minute=0, official='2'):
    # First TARGET publication after New Year's Day.
    now = datetime(2026, 1, 2, 10, minute, tzinfo=timezone.utc)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return now.astimezone(tz)

    registry = Feeds(Gateway(now=lambda: now), {(Capability.BENCHMARK, 'snapshot'): Policy(routes)})
    ecb, ibkr = synthetic_reference_html()
    margin = Mock(return_value=parse_overnight(ibkr, observed=now))
    data = f'KEY,TIME_PERIOD,OBS_VALUE\nEST.B.EU000A2X2A25.WT,{DAYS[-1]},{official}\n'
    page = ecb.replace('02-01-2025', DAYS[-1].strftime('%d-%m-%Y')).replace('1.25', official).encode()
    monkeypatch.setattr(references, 'get_bytes', lambda *a, **k: page)
    monkeypatch.setattr(references, 'datetime', Clock)
    monkeypatch.setattr(references, 'public_feeds', lambda: registry)
    monkeypatch.setattr(references, 'download_overnight', margin)
    monkeypatch.setattr(rate_feeds, 'estr_history', lambda *_: {DAYS[-1]: Decimal(percent)})
    monkeypatch.setattr(rate_feeds, 'get_bytes', lambda *a, **k: data.encode())
    return margin


@pytest.mark.parametrize('second', [ECB_ESTR, ADH_EUR])
def test_matching_older_history_cannot_erase_the_latest_comparison_time(tmp_path, monkeypatch, second):
    save(tmp_path, monkeypatch, points(), ECB_ESTR, '2026-01-02T10:20:00+00:00')
    path = tmp_path / history.HISTORY_FILE
    before = path.read_bytes()
    with pytest.raises(DataError, match='conflict'):
        save(tmp_path, monkeypatch, points(), second, '2026-01-02T10:00:00+00:00')
    changed = points() | {DAY: Decimal('3')}
    with pytest.raises(DataError, match='conflict'):
        save(tmp_path, monkeypatch, changed, ECB_ESTR, '2026-01-02T10:10:00+00:00')
    assert path.read_bytes() == before
    assert save(tmp_path, monkeypatch, changed, ECB_ESTR)['rate_percent'][str(DAY)] == '3'


@pytest.mark.parametrize('first,other', [(ECB_ESTR, ECB_SNAPSHOT), (ECB_SNAPSHOT, ECB_ESTR)])
def test_snapshot_mirror_retains_confirming_source_across_restarts(tmp_path, monkeypatch, first, other):
    snapshot(monkeypatch, '2', (first,), minute=20)
    references.refresh_references(tmp_path)
    margin = snapshot(monkeypatch, '2', minute=10)
    with pytest.raises(DataError):
        references.refresh_references(tmp_path)
    margin.assert_not_called()
    snapshot(monkeypatch, '2', minute=30)
    references.refresh_references(tmp_path)
    stored = references.load_references(tmp_path)
    assert stored['rate_provenance']['provider'] == ADH_EUR.id
    file = tmp_path / references.REFERENCE_FILE
    original = file.read_bytes()
    for candidate, minute in [(first, 25), (other, 40)]:
        margin = snapshot(monkeypatch, '3', (candidate,), minute=minute, official='3')
        with pytest.raises(DataError):
            references.refresh_references(tmp_path)
        margin.assert_not_called()
        assert file.read_bytes() == original
    snapshot(monkeypatch, '3', (first,), minute=45, official='3')
    assert references.refresh_references(tmp_path)['estr_rate'] == .03


def test_saved_history_still_protects_its_official_dates_after_a_mirror_copy(tmp_path, monkeypatch):
    save(tmp_path, monkeypatch, points(), ECB_ESTR, '2026-01-02T09:30:00+00:00')
    save(tmp_path, monkeypatch, points(), ADH_EUR, '2026-01-02T09:35:00+00:00')
    assert history.load_history(tmp_path)['rate_provenance']['provider'] == ADH_EUR.id
    margin = snapshot(monkeypatch, '3', (ECB_SNAPSHOT,), official='3')
    with pytest.raises(DataError):
        references.refresh_references(tmp_path)
    margin.assert_not_called()
    snapshot(monkeypatch, '3', (ECB_ESTR,), official='3')
    assert references.refresh_references(tmp_path)['estr_rate'] == .03


def test_official_confirmations_stop_at_the_last_date_the_publisher_delivered(tmp_path, monkeypatch):
    partial = points()
    del partial[DAYS[-1]]
    save(tmp_path, monkeypatch, partial, ECB_ESTR, '2026-01-02T09:30:00+00:00')
    for when in ('2026-01-02T09:35:00+00:00', '2026-01-02T09:37:00+00:00'):
        record = save(tmp_path, monkeypatch, points(), ADH_EUR, when)
        assert record['rate_confirmations'] == {ECB_ESTR.id: list(map(str, partial))}
    snapshot(monkeypatch, '3', (ECB_SNAPSHOT,), official='3')
    assert references.refresh_references(tmp_path)['estr_rate'] == .03


@pytest.mark.parametrize('bad', [
    {ADH_EUR.id: [str(DAY)]}, {ECB_ESTR.id: [str(DAY), str(DAY)]},
    {ECB_SNAPSHOT.id: [str(DAY)]}, {ECB_ESTR.id: ['1900-01-01']}, None, [str(DAY)],
])
def test_unknown_or_impossible_official_confirmations_are_rejected(tmp_path, monkeypatch, bad):
    record = save(tmp_path, monkeypatch, points(), ADH_EUR)
    record['rate_confirmations'] = bad
    with pytest.raises(DataError):
        history.unpack_history(record)


@pytest.mark.parametrize('correcting', [ECB_ESTR, ECB_SNAPSHOT])
def test_two_matching_publishers_each_retain_authority_only_until_the_next_change(tmp_path, monkeypatch, correcting):
    for minute, publisher in [(0, ECB_ESTR), (10, ECB_SNAPSHOT), (20, ADH_EUR)]:
        snapshot(monkeypatch, '2', (publisher,), minute=minute)
        references.refresh_references(tmp_path)
    before = references.load_references(tmp_path)
    assert set(before['rate_confirmations']) == {ECB_ESTR.id, ECB_SNAPSHOT.id}
    snapshot(monkeypatch, '3', (correcting,), minute=30, official='3')
    revised = references.refresh_references(tmp_path)
    assert revised['estr_rate'] == .03 and 'rate_confirmations' not in revised
    other = ECB_SNAPSHOT if correcting == ECB_ESTR else ECB_ESTR
    margin = snapshot(monkeypatch, '2', (other,), minute=40)
    with pytest.raises(DataError):
        references.refresh_references(tmp_path)
    margin.assert_not_called()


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


@pytest.mark.parametrize('route', [ADH_EUR, ECB_ESTR])
def test_authoritative_correction_does_not_rewrite_or_reuse_an_old_snapshot(tmp_path, monkeypatch, route):
    snapshot(monkeypatch, '3', (route,), official='3')
    earlier = references.refresh_references(tmp_path)
    original = (tmp_path / references.REFERENCE_FILE).read_bytes()
    save(tmp_path, monkeypatch, points(), ECB_ESTR)
    assert (tmp_path / references.REFERENCE_FILE).read_bytes() == original
    assert references.load_references(tmp_path) == earlier
    with pytest.raises(DataError, match='conflict'):
        references.estr_reference_for_start(tmp_path, references.load_references(tmp_path), DAYS[-1])
    assert references.estr_reference_for_start(tmp_path, None, DAYS[-1])['estr_percent'] == '2.000'


@pytest.mark.parametrize('when', [None, WHEN])
def test_unordered_disagreements_never_authorize_both_versions(tmp_path, monkeypatch, when):
    from dataclasses import asdict
    from portfolio_app.studies.estr_evidence import disputed_history_day

    raw = save(tmp_path, monkeypatch, points(), ECB_ESTR if when else None)
    point = dict(estr_rate=.03, estr_reference_date=str(DAYS[-1]))
    if when:
        point['rate_provenance'] = asdict(source(ECB_ESTR, when))
    with pytest.raises(DataError, match='conflict'):
        references.estr_reference_for_start(tmp_path, point, DAYS[-1])
    assert disputed_history_day(raw, point) == str(DAYS[-1])
    assert disputed_history_day(raw, dict(point, estr_rate=.02)) is None


def test_snapshot_cannot_be_ignored_by_a_carry_beyond_the_last_history_row():
    from portfolio_app.studies.estr_evidence import disputed_history_day

    raw = dict(rate_dates=['2026-01-02'])
    assert disputed_history_day(raw, dict(estr_reference_date='2026-01-05')) == '2026-01-05'
    assert disputed_history_day(raw, dict(estr_reference_date='2025-12-31')) is None
