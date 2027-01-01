"""One retained Treasury calendar across option series and process restarts."""
from dataclasses import replace
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from portfolio_app.market import option_market as options, rate_feeds
from portfolio_app.market.acquisition import Capability, Gateway
from portfolio_app.market.feeds import Feeds, Policy, TREASURY_CSV, TREASURY_XML
from test_option_input_sources import Provider, SERIES, TIMES
from test_rate_feeds import CURVE, xml_curve

DAYS = [date(2025, 1, n) for n in (2, 3, 6, 7)]
NOW = datetime.fromisoformat('2025-01-07T21:30:00+00:00')
HEAD, ROW = CURVE.splitlines(keepends=True)
OFFICIAL = HEAD + b''.join(ROW.replace(b'03/01/2024', d.strftime('%m/%d/%Y').encode()) for d in DAYS)
CHANGED = OFFICIAL[:-len(ROW)] + OFFICIAL[-len(ROW):].replace(b'2.5', b'4.5')


def update(directory, monkeypatch, contract, replies, *, minute=0, preloaded=None):
    provider = Provider()
    now = NOW + timedelta(minutes=minute)
    provider.offset = now - TIMES[2]
    state = SimpleNamespace(options={contract.id: SimpleNamespace(contract=contract, quantity=1)})
    when = now if preloaded is None else NOW + timedelta(minutes=preloaded)
    registry = Feeds(Gateway(now=lambda: when), {
        (Capability.CURVE, 'USD'): Policy((TREASURY_CSV, TREASURY_XML))})
    wire = Mock(side_effect=replies)
    monkeypatch.setattr(rate_feeds, 'public_feeds', lambda: registry)
    monkeypatch.setattr(rate_feeds, 'get_bytes', wire)
    if preloaded is not None:
        rate_feeds.treasury(2025).require()
        when = now
    errors = options.refresh_quotes(directory, state, provider, now, options.ModelInputs(provider))
    assert wire.call_count == len(replies)
    records, revision = options.read_quotes(directory)
    return errors, records[contract.id], revision


@pytest.mark.parametrize('premium_only', [False, True])
def test_a_different_contract_cannot_fall_behind_a_known_early_curve(tmp_path, monkeypatch, premium_only):
    first, other = SERIES[:2]
    errors, mark, revision = update(tmp_path, monkeypatch, first, [CHANGED])
    assert not errors and mark.curve.day == '2025-01-07'
    if premium_only:
        mark = replace(mark, prior_rate=options.RateCheck.last(mark), curve=None, delta=None, rate=None)
        options.write_quotes(tmp_path, {first.id: mark}, revision)
    errors, second, _ = update(tmp_path, monkeypatch, other, [b'', xml_curve(*DAYS[:-1])], minute=10)
    assert len(errors) == 1 and 'Treasury' in errors[0]
    assert second.premium == 18 and second.delta is second.rate is second.curve is None
    assert options.read_quotes(tmp_path)[0][first.id] == mark
    errors, complete, _ = update(tmp_path, monkeypatch, other, [CHANGED], minute=15)
    assert not errors and complete.curve.day == '2025-01-07' and complete.delta is not None


@pytest.mark.parametrize('mirror', [False, True])
def test_older_identical_curve_cannot_make_an_intervening_correction_eligible(tmp_path, monkeypatch, mirror):
    contract = SERIES[0]
    _, first, revision = update(tmp_path, monkeypatch, contract, [OFFICIAL])
    replies = [b'', xml_curve(*DAYS)] if mirror else [OFFICIAL]
    errors, second, current = update(tmp_path, monkeypatch, contract, replies, minute=1, preloaded=-6)
    assert len(errors) == 1 and 'Treasury' in errors[0]
    assert (second, current) == (first, revision)
    errors, third, current = update(tmp_path, monkeypatch, contract, [CHANGED], minute=2, preloaded=-3)
    assert errors and (third, current) == (first, revision)
    errors, revised, _ = update(tmp_path, monkeypatch, contract, [CHANGED], minute=3)
    assert not errors and revised.rate != first.rate


def test_newer_identical_confirmation_prevents_correction_by_an_older_gateway(tmp_path, monkeypatch):
    contract = SERIES[0]
    _, initial, _ = update(tmp_path, monkeypatch, contract, [OFFICIAL])
    errors, confirmed, revision = update(tmp_path, monkeypatch, contract, [OFFICIAL], minute=8)
    assert not errors and confirmed.rate == initial.rate
    assert confirmed.curve.source.started > initial.curve.source.started
    errors, rejected, current = update(tmp_path, monkeypatch, contract, [CHANGED], minute=9, preloaded=5)
    assert errors and (rejected, current) == (confirmed, revision)


def test_same_curve_delivery_keeps_original_mark_without_another_write(tmp_path, monkeypatch):
    contract = SERIES[0]
    _, initial, revision = update(tmp_path, monkeypatch, contract, [OFFICIAL])
    errors, repeated, current = update(tmp_path, monkeypatch, contract, [OFFICIAL], minute=5, preloaded=0)
    assert not errors and (repeated, current) == (initial, revision)


@pytest.mark.parametrize('which', ['mark year', 'prior year'])
def test_january_checks_chronology_for_both_publications(tmp_path, monkeypatch, which):
    from test_option_input_sources import refresh

    provider = Provider()
    annual = provider.curve
    before = TIMES[1].isoformat()
    earlier = (TIMES[1] - timedelta(minutes=5)).isoformat()

    def curve(year):
        publication = annual(year)
        stamp = before
        if provider.offset and (year == 2025) == (which == 'mark year'):
            stamp = earlier
        return replace(publication, source=replace(publication.source, started=stamp))

    monkeypatch.setattr(rate_feeds, 'treasury', curve)
    original, revision = refresh(tmp_path, provider)
    assert original.curve.mark_year.started == original.curve.source.started == before
    provider.offset = timedelta(minutes=5)
    contract = SERIES[0]
    state = SimpleNamespace(options={contract.id: SimpleNamespace(contract=contract, quantity=1)})
    errors = options.refresh_quotes(tmp_path, state, provider, TIMES[2] + provider.offset, options.ModelInputs(provider))
    assert len(errors) == 1 and 'Treasury' in errors[0]
    marks, current = options.read_quotes(tmp_path)
    assert (marks[contract.id], current) == (original, revision)

@pytest.mark.parametrize('rate', [None, '.14'])
@pytest.mark.parametrize('premium_only', [False, True])
def test_manual_supersession_keeps_only_the_previous_automatic_rate_for_comparison(
        tmp_path, monkeypatch, rate, premium_only):
    first, other = SERIES[:2]
    errors, mark, revision = update(tmp_path, monkeypatch, first, [CHANGED])
    assert not errors
    original = options.RateCheck.last(mark)
    if premium_only:
        mark = replace(mark, prior_rate=original, curve=None, delta=None, rate=None)
        options.write_quotes(tmp_path, {first.id: mark}, revision)
        _, revision = options.read_quotes(tmp_path)
    for minute in (1, 2):
        edit = options.Quote(first.id, mark.date, 22 + minute, 410, 'Manual',
                             (NOW + timedelta(minutes=minute)).isoformat(), rate=rate, assumptions='Manual')
        assert options.RateCheck.last(edit) is None
        options.write_quotes(tmp_path, {first.id: edit}, revision)
        saved, revision = options.read_quotes(tmp_path)
        manual = saved[first.id]
        assert options.RateCheck.last(manual) == original
        assert replace(manual, prior_rate=None) == edit
        assert manual.curve is None and not options._can_replace(manual, mark)
    errors, second, _ = update(tmp_path, monkeypatch, other, [b'', xml_curve(*DAYS)], minute=10)
    assert len(errors) == 1 and 'Treasury' in errors[0]
    assert second.premium == 18 and second.delta is second.rate is second.curve is None
    assert options.read_quotes(tmp_path)[0][first.id] == manual
    errors, complete, _ = update(tmp_path, monkeypatch, other, [CHANGED], minute=15)
    assert not errors and complete.curve.terms == original.curve.terms and complete.delta is not None
