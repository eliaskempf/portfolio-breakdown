"""January market hours and verified prior-year terms, with synthetic quotes only."""
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pandas as pd
import pytest

from portfolio_app.market import option_market as options, rate_feeds
from portfolio_app.market.acquisition import Capability, Gateway
from portfolio_app.market.feeds import Feeds, Policy, TREASURY_CSV, TREASURY_XML
from portfolio_app.market.us_publications import publication_dates
from portfolio_app.portfolio.holdings import DataError
from test_option_input_sources import Provider, SERIES, TIMES, _render_inputs
from test_rate_feeds import CURVE, xml_curve

MORNING = datetime(2025, 1, 2, 15, tzinfo=timezone.utc)
ROLLOVER = datetime(2027, 1, 4, 15, tzinfo=timezone.utc)


def annual(year, *, omit_last=False):
    heading, row = CURVE.splitlines(keepends=True)
    days = sorted(publication_dates(year))
    if omit_last:
        days.pop()
    if year >= 2026:
        row = row.replace(b',N/A,', b',1.7,')
    return heading + b''.join(row.replace(b'03/01/2024', day.strftime('%m/%d/%Y').encode()) for day in days)


def update(path, monkeypatch, now, replies, *, after_dividends=None, repeat=None, series=0):
    clock = [now]
    reader = Feeds(Gateway(now=lambda: clock[0], pause=lambda _: None), {
        (Capability.CURVE, 'USD'): Policy((TREASURY_CSV, TREASURY_XML))})
    wire = Mock(side_effect=replies)
    monkeypatch.setattr(rate_feeds, 'public_feeds', lambda: reader)
    monkeypatch.setattr(rate_feeds, 'get_bytes', wire)

    class OpeningQuotes(Provider):
        def chain(self, ticker, expiry):
            chain = super().chain(ticker, expiry)
            chain.underlying['regularMarketTime'] = (now - timedelta(minutes=5)).timestamp()
            chain.calls['lastTradeDate'] = now
            return replace(chain, source=replace(chain.source, retrieved=now.isoformat()))

        def dividends(self, ticker):
            result = super().dividends(ticker)
            dates = pd.bdate_range(end=now.date(), periods=len(result.frame), tz=options.NY)
            if after_dividends:
                clock[0] = after_dividends
            return replace(result, frame=result.frame.set_axis(dates))

    contract = replace(SERIES[series], expiry=f'{now.year}-12-17')
    provider = OpeningQuotes()
    provider.offset = now - TIMES[2]
    state = SimpleNamespace(options={contract.id: SimpleNamespace(contract=contract, quantity=1)})
    errors = options.refresh_quotes(path, state, provider, now, options.ModelInputs(provider))
    quotes, revision = options.read_quotes(path)
    if repeat:
        clock[0] = repeat
        assert not options.refresh_quotes(path, state, provider, repeat, options.ModelInputs(provider))
        assert options.read_quotes(path) == (quotes, revision)
    return errors, quotes[contract.id], revision, [call.args[0] for call in wire.call_args_list]


@pytest.mark.parametrize('now', [MORNING, ROLLOVER])
def test_first_session_morning_checks_only_the_published_december_archive(tmp_path, monkeypatch, now):
    prior = now.year - 1
    errors, mark, _, urls = update(tmp_path, monkeypatch, now, [annual(prior)])
    assert len(urls) == 1 and str(prior) in urls[0]
    assert not errors and mark.premium == 18 and mark.delta is not None
    assert mark.curve.day == f'{prior}-12-31'
    assert mark.curve.mark_year is None
    assert mark.curve.before_first_release == now.isoformat()
    assert not list(mark.curve.checked_gaps(mark.date))


def test_later_first_xml_publication_can_advance_the_december_model_after_restart(tmp_path, monkeypatch):
    errors, first, rev, _ = update(tmp_path, monkeypatch, MORNING, [annual(2024)])
    assert not errors and first.curve.day == '2024-12-31'
    later = MORNING + timedelta(hours=7)
    errors, mark, revision, urls = update(tmp_path, monkeypatch, later, [b'', xml_curve(later.date())])
    assert len(urls) == 2 and all('2025' in url for url in urls)
    assert not errors and revision != rev
    assert mark.curve.day == '2025-01-02' and mark.curve.source.provider == TREASURY_XML.id
    assert mark.curve.before_first_release is None and mark.delta is not None
    assert 'before_first_release' not in json.loads((tmp_path / options.FILE).read_text())['curve_inputs'][mark.contract_id]


def test_no_calendar_shortcut_at_noon_or_after_a_slow_read(tmp_path, monkeypatch):
    noon = MORNING + timedelta(hours=2)
    errors, mark, _, urls = update(tmp_path, monkeypatch, noon, [b'', b''])
    assert len(urls) == 2 and all('2025' in url for url in urls)
    assert errors and mark.premium == 18 and mark.delta is mark.curve is None
    errors, mark, _, urls = update(tmp_path / 'slow', monkeypatch, MORNING, [annual(2024)], after_dividends=noon)
    assert urls and '2024' in urls[0]
    assert errors and mark.premium == 18 and mark.delta is mark.curve is None


def test_incomplete_december_file_cannot_establish_an_opening_rate(tmp_path, monkeypatch):
    errors, mark, _, urls = update(tmp_path, monkeypatch, MORNING, [annual(2024, omit_last=True), b''])
    assert len(urls) == 2 and all('2024' in url for url in urls)
    assert errors and mark.premium == 18 and mark.delta is mark.curve is None


@pytest.mark.parametrize('stamp', ['2025-01-02T17:00:00Z', '2025-01-02T09:00:00', '2024-12-31T23:59:59Z', False])
def test_invalid_prepublication_receipt_cannot_override_missing_january_evidence(tmp_path, monkeypatch, stamp):
    _, mark, _, _ = update(tmp_path, monkeypatch, MORNING, [annual(2024)])
    file = tmp_path / options.FILE
    raw = json.loads(file.read_text())
    raw['curve_inputs'][mark.contract_id]['before_first_release'] = stamp
    content = json.dumps(raw)
    file.write_text(content)
    with pytest.raises(DataError):
        options.read_quotes(tmp_path)
    assert file.read_text() == content
    with pytest.raises(DataError):
        replace(mark, curve=replace(mark.curve, before_first_release=stamp))


def test_warm_opening_mark_does_not_replace_the_original_receipt(tmp_path, monkeypatch):
    errors, mark, _, urls = update(tmp_path, monkeypatch, MORNING, [annual(2024)],
                                  repeat=MORNING + timedelta(seconds=5))
    assert not errors and len(urls) == 1
    assert mark.curve.before_first_release == MORNING.isoformat()


def test_checked_calendar_is_distinct_from_a_downloaded_january_curve(tmp_path, monkeypatch):
    _, mark, _, _ = update(tmp_path, monkeypatch, MORNING, [annual(2024)])
    monkeypatch.setattr('test_option_input_sources.CONTRACT', replace(SERIES[0], expiry='2025-12-17'))
    app = _render_inputs(tmp_path, mark, monkeypatch)
    label = 'First January curve pending at check'
    assert label in app.dataframe[0].value.to_csv(index=False)
    assert label in app.caption[1].value
    help_text = app.caption[1].proto.help
    assert label in help_text and MORNING.isoformat() in help_text
    assert 'January coverage' not in help_text


@pytest.mark.parametrize('day', [1, 2, 3])
def test_weekend_or_holiday_trade_cannot_use_an_opening_estimate(tmp_path, monkeypatch, day):
    errors, mark, _, _ = update(tmp_path, monkeypatch, ROLLOVER.replace(day=day), [annual(2026)])
    assert errors and mark.delta is mark.curve is None


def test_later_premium_only_trade_preserves_the_calendar_check_for_comparison(tmp_path, monkeypatch):
    _, mark, _, _ = update(tmp_path, monkeypatch, MORNING, [annual(2024)])
    later = MORNING + timedelta(hours=2)
    errors, bare, _, _ = update(tmp_path, monkeypatch, later, [b'', b''])
    assert errors and bare.rate is bare.curve is None
    assert bare.prior_rate.curve == mark.curve
    assert bare.prior_rate.curve.before_first_release == MORNING.isoformat()
    errors, first, _, _ = update(tmp_path, monkeypatch, later + timedelta(hours=5), [b'', xml_curve(later.date())])
    assert not errors and first.curve.day == '2025-01-02' and first.prior_rate is None


def test_retained_january_publication_blocks_a_calendar_rollback_for_a_peer(tmp_path, monkeypatch):
    _, mark, _, _ = update(tmp_path, monkeypatch, MORNING, [annual(2024)])
    coverage = replace(mark.curve.source.coverage, first='2025-01-03', last='2025-01-03')
    receipt = replace(mark.curve.source, coverage=coverage, retrieved='2025-01-03T22:00:00Z',
                      started='2025-01-03T21:59:59Z')
    with pytest.raises(DataError):
        replace(mark, curve=replace(mark.curve, mark_year=receipt))
    peer = replace(mark, contract_id=SERIES[1].id,
                   curve=replace(mark.curve, mark_year=receipt, before_first_release=None))
    evidence = options.CurveEvidence()
    evidence.remember(peer)
    with pytest.raises(DataError, match='Conflicting Treasury'):
        evidence.check(mark)


def test_observed_later_session_precludes_a_calendar_only_opening_estimate(tmp_path, monkeypatch):
    head, row = CURVE.splitlines(keepends=True)
    two = head + b''.join(row.replace(b'03/01/2024', day) for day in (b'01/02/2025', b'01/03/2025'))
    later = MORNING + timedelta(days=1, hours=6)
    errors, last, _, _ = update(tmp_path, monkeypatch, later, [two])
    assert not errors and last.curve.day == '2025-01-03'
    errors, peer, _, _ = update(tmp_path, monkeypatch, MORNING, [annual(2024)], series=1)
    assert errors and peer.premium and peer.curve is peer.delta is None
    assert options.read_quotes(tmp_path)[0][last.contract_id] == last


@pytest.mark.parametrize('bad', ['reversed', 'before_close', 'early_check', 'late_chain', 'terms', 'coverage'])
def test_damaged_january_input_cannot_backdate_an_opening_mark(tmp_path, monkeypatch, bad):
    _, mark, _, _ = update(tmp_path, monkeypatch, MORNING, [annual(2024)])
    file = tmp_path / options.FILE
    raw = json.loads(file.read_text())
    proof = raw['curve_inputs'][mark.contract_id]
    source = proof['source']
    if bad == 'reversed':
        source.update(started='2025-01-02T14:50:00Z', retrieved='2025-01-02T14:48:00Z')
    elif bad == 'before_close':
        source.update(started='2024-12-30T22:00:00Z', retrieved='2024-12-30T22:01:00Z')
    elif bad == 'early_check':
        source.update(started='2024-12-31T22:00:00Z', retrieved='2024-12-31T22:01:00Z')
        proof['before_first_release'] = '2025-01-02T14:59:59Z'
    elif bad == 'late_chain':
        raw['quotes'][0]['retrieved'] = '2025-01-02T15:00:01Z'
    elif bad == 'terms':
        proof['terms'] = proof['terms'][:1]
    else:
        source['coverage']['first'] = '2024-12-31'
    content = json.dumps(raw)
    file.write_text(content)
    with pytest.raises(DataError):
        options.read_quotes(tmp_path)
    assert file.read_text() == content


def test_later_opening_trade_advances_even_if_the_same_previous_curve_is_used(tmp_path, monkeypatch):
    _, earlier, _, _ = update(tmp_path, monkeypatch, MORNING, [annual(2024)])
    later = MORNING + timedelta(minutes=5)
    errors, mark, _, _ = update(tmp_path, monkeypatch, later, [annual(2024)])
    assert not errors and earlier.premium_time < mark.premium_time == later
    assert earlier.curve.terms == mark.curve.terms
    assert mark.curve.before_first_release == later.isoformat()
