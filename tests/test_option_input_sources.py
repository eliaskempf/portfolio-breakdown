"""Dated mark evidence, using invented listings and offline market readers."""
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal
import json
from types import SimpleNamespace

import pandas as pd
import pytest

from portfolio_app.interface.views.derivatives import option_analysis_ui as ui
from portfolio_app.market import option_market as options, rate_feeds
from portfolio_app.market.acquisition import Capability, Failure, Gateway, Provenance, Result
from portfolio_app.market.contracts import Basis, DailyBars, OptionChain
from portfolio_app.market.feeds import Feeds, Policy, TREASURY_CSV, TREASURY_XML
from portfolio_app.market.service import Market
from portfolio_app.portfolio.holdings import DataError
from test_official_feeds import TREASURY_ENTRY, treasury_feed
from test_option_market import NOW, SERIES, quote


CONTRACT = SERIES[0]
TIMES = [NOW + timedelta(minutes=m) for m in (1, 2, 3)]
SUMMARY = 'USD Treasury par proxy 2024-12-31 · trailing 365-day yield through 2025-01-07 held constant'


class Provider:
    def __init__(self):
        self.calls = []
        self.offset = timedelta()
        self.rate_provider = 'treasury-xml'
        self.dividend_provider = 'directory'
        self.chain_fallback = Failure.TEMPORARY

    def chain(self, ticker, expiry):
        self.calls.append('chain')
        source = Provenance('alternate', 'Synthetic Exchange', 'chain', (TIMES[0] + self.offset).isoformat(),
                            fallback=self.chain_fallback)
        underlying = dict(symbol=ticker, currency='USD', regularMarketPrice=400,
                          regularMarketTime=(NOW - timedelta(minutes=5)).timestamp())
        return OptionChain(pd.DataFrame([quote(c) for c in SERIES]), None, underlying, expiry, source)

    def curve(self, year):
        self.calls.append(year)
        if year == 2025:
            return Result({date(2025, 1, 8): {'1 Mo': '5'}},
                          Provenance('unused', 'US Treasury', 'nominal par percent', TIMES[1].isoformat()))
        return Result({date(2024, 12, 31): {'1 Mo': '3', '1 Yr': '4'}},
                      Provenance(self.rate_provider, 'US Treasury', 'nominal par percent',
                                 (TIMES[1] + self.offset).isoformat(), fallback=Failure.INCOMPLETE), cached=True)

    def dividends(self, ticker):
        self.calls.append('history')
        index = pd.bdate_range('2023-01-03', '2025-01-06', tz='America/New_York')
        frame = pd.DataFrame({'Dividends': 0.}, index=index)
        frame.iloc[-1, 0] = 2.
        source = Provenance(self.dividend_provider, 'Synthetic Publisher', Basis.DIVIDENDS,
                            (TIMES[2] + self.offset).isoformat(), fallback=Failure.LIMITED)
        return DailyBars(frame, 'USD', instrument=ticker, basis=Basis.DIVIDENDS, source=source)


@pytest.mark.parametrize('cached', [True, False])
def test_mirror_used_for_an_option_cannot_cross_noon_during_enrichment(monkeypatch, cached):
    provider = Provider()
    now = [NOW + timedelta(days=1, seconds=-1)]
    reader = Feeds(Gateway(now=lambda: now[0]))
    monkeypatch.setattr(rate_feeds, 'public_feeds', lambda: reader)
    source = Provenance('yieldwatch', 'US Treasury', 'nominal par percent', now[0].isoformat())
    annual = Result({NOW.date(): {'1 Mo': '3', '1 Yr': '4'}}, source)
    inputs = options.ModelInputs(provider, lambda year: annual)
    premium = options.select_quote(CONTRACT, quote(CONTRACT), 400, NOW, spot_time=NOW)
    if cached:
        assert inputs(CONTRACT, premium).curve.day == str(NOW.date())
        now[0] += timedelta(seconds=1)
    else:
        dividends = provider.dividends

        def delayed(ticker):
            now[0] += timedelta(seconds=1)
            return dividends(ticker)

        monkeypatch.setattr(provider, 'dividends', delayed)
    with pytest.raises(DataError, match='Missing dated Treasury yields'):
        inputs(CONTRACT, premium)
    assert premium.curve is None


def refresh(tmp_path, provider):
    state = SimpleNamespace(options={c.id: SimpleNamespace(contract=c, quantity=1) for c in SERIES})
    errors = options.refresh_quotes(tmp_path, state, provider, TIMES[2] + provider.offset, options.ModelInputs(provider))
    assert not errors
    marks, revision = options.read_quotes(tmp_path)
    return marks[CONTRACT.id], revision


def test_persisted_inputs_follow_exact_year_and_observed_dates(monkeypatch, tmp_path):
    provider = Provider()
    monkeypatch.setattr(rate_feeds, 'treasury', provider.curve)
    saved, _ = refresh(tmp_path, provider)
    assert sorted(map(str, provider.calls)) == ['2024', '2025', 'chain', 'history']
    assert saved.retrieved == TIMES[0].isoformat()
    assert saved.dividend == Decimal('.005')
    assert ui._summary(saved) == SUMMARY + ' · US Treasury XML'
    details = ui._input_help([(CONTRACT, saved)])
    assert 'Saved observations' in details
    assert 'Synthetic Exchange (alternate) · Alternative (temporarily unavailable)' in details
    assert 'Premium · 2025-01-07T12:00:00-05:00' in details
    assert 'Spot · 2025-01-07T11:55:00-05:00' in details
    assert 'Chain estimate without a separate timestamp' in details
    assert 'Rate · 2024-12-31 · US Treasury (treasury-xml) · Alternative (incomplete observations)' in details
    assert 'Dividend history · 2024-01-09 – 2025-01-06 · Synthetic Publisher (directory)' in details
    assert 'Alternative (rate limited)' in details and 'unused' not in details
    for stamp in TIMES:
        assert 'Retrieved ' + stamp.isoformat() in details


@pytest.mark.usefixtures("sparse_curve")
def test_actual_reader_deliveries_reach_the_model_without_reloading(monkeypatch):
    # Enroll XML for this synthetic gateway only. Public policy is unchanged.
    day = NOW + timedelta(days=3)
    gateway = Gateway(now=lambda: day)
    feeds = Feeds(gateway, {(Capability.CURVE, 'USD'): Policy((TREASURY_CSV, TREASURY_XML))})
    wire = []

    def serve(url, **kwargs):
        wire.append(url)
        if '.csv' in url:
            return b'Incomplete'
        return treasury_feed(TREASURY_ENTRY.replace('2024-03-01', '2025-01-08'))

    def daily(request):
        wire.append(request.instrument)
        assert request.basis == Basis.DIVIDENDS
        frame = pd.DataFrame({'Dividends': 0.}, index=pd.bdate_range('2023-01-03', day.date()))
        return DailyBars(frame, 'USD', instrument=request.instrument, basis=request.basis)

    monkeypatch.setattr(rate_feeds, 'public_feeds', lambda: feeds)
    monkeypatch.setattr(rate_feeds, 'get_bytes', serve)
    reader = options.OptionReader(Market(gateway=gateway, adapters={'yahoo': SimpleNamespace(daily=daily)}))
    inputs = options.ModelInputs(reader)
    for contract in SERIES:
        row = quote(contract) | {'lastTradeDate': day}
        q = options.select_quote(contract, row, 400, day, spot_time=day)
        summary = inputs(contract, q).assumptions
        assert 'Rate · 2025-01-08 · US Treasury (treasury-xml) · Alternative' in summary
        assert '2025-01-10 · Yahoo Finance (yahoo) · Retrieved ' + day.isoformat() in summary
    assert len(wire) == 3 and wire[-1] == 'SYN'


@pytest.mark.parametrize(('field', 'value'), [
    ('rate_provider', 'treasury-csv'), ('dividend_provider', 'other'), ('chain_fallback', None),
])
def test_repeat_download_writes_only_when_evidence_changes(monkeypatch, tmp_path, field, value):
    provider = Provider()
    monkeypatch.setattr(rate_feeds, 'treasury', provider.curve)
    previous, first = refresh(tmp_path, provider)
    provider.offset = timedelta(minutes=10)
    with monkeypatch.context() as context:
        # A cache hit reuses the actual observation and request time.
        # A later Treasury confirmation is evidence for subsequent revisions.
        context.setattr(rate_feeds, 'treasury', Provider().curve)
        context.setattr(options, 'write_quotes', lambda *_: pytest.fail('Redundant write'))
        assert refresh(tmp_path, provider) == (previous, first)
    setattr(provider, field, value)
    current, second = refresh(tmp_path, provider)
    assert first != second
    assert current.retrieved == (TIMES[0] + provider.offset).isoformat()
    assert current.delta == previous.delta
    if field == 'rate_provider':
        assert ui._summary(current) == SUMMARY + ' · US Treasury CSV'
    else:
        assert ui._summary(current) == ui._summary(previous)
    assert current.assumptions != previous.assumptions


def test_unknown_sources_and_model_implied_volatility_are_explicit():
    provider = Provider()
    missing_iv = quote(CONTRACT) | {'impliedVolatility': None}
    q = options.select_quote(CONTRACT, missing_iv, 400, NOW, spot_time=NOW)
    uncredited = SimpleNamespace(dividends=lambda ticker: replace(provider.dividends(ticker), source=None))
    result = options.ModelInputs(uncredited, curve=lambda year: provider.curve(year).require())(CONTRACT, q)
    assert result.iv > 0
    details = ui._input_help([(CONTRACT, result)])
    assert details.count('Source not recorded') == 3
    assert 'Yahoo' not in details and 'treasury-xml' not in details
    assert 'Implied by premium' in details


@pytest.mark.parametrize('days_before', [0, 4, 5])
def test_dividend_recency_uses_last_eligible_day_not_later_rows(days_before):
    provider = Provider()
    last = NOW.date() - timedelta(days=days_before)
    index = pd.bdate_range('2023-01-03', last, tz=options.NY)
    frame = pd.DataFrame({'Dividends': 0.}, index=index)
    frame.iloc[-1, 0] = 2.
    frame.loc[pd.Timestamp('2025-01-08', tz=options.NY)] = 100.
    inputs = options.ModelInputs(SimpleNamespace(dividends=lambda ticker: DailyBars(frame, 'USD')), provider.curve)
    mark = options.select_quote(CONTRACT, quote(CONTRACT), 400, NOW, spot_time=NOW)
    if days_before > 4:
        with pytest.raises(DataError, match='Missing dividend history'):
            inputs(CONTRACT, mark)
    else:
        result = inputs(CONTRACT, mark)
        assert result.dividend == Decimal('.005')
        assert f' – {last} · Source not recorded' in result.assumptions


def test_cached_dividends_are_rechecked_for_each_mark_and_never_erase_premium(tmp_path):
    provider = Provider()
    bars = provider.dividends('SYN')
    frame = bars.frame.loc[:'2025-01-02'].copy()
    frame.loc[pd.Timestamp('2025-01-08', tz=options.NY)] = 100.
    calls = []

    def dividends(ticker):
        calls.append(ticker)
        return replace(bars, frame=frame)

    provider.dividends = dividends
    inputs = options.ModelInputs(provider, provider.curve)
    earlier = NOW - timedelta(days=1)
    first = options.select_quote(CONTRACT, quote(CONTRACT) | {'lastTradeDate': earlier}, 400, NOW,
                                 spot_time=earlier)
    assert inputs(CONTRACT, first).dividend == 0
    state = SimpleNamespace(options={CONTRACT.id: SimpleNamespace(contract=CONTRACT, quantity=1)})
    errors = options.refresh_quotes(tmp_path, state, provider, TIMES[2], inputs)
    assert len(errors) == 1 and 'Missing dividend history' in errors[0]
    saved = options.read_quotes(tmp_path)[0][CONTRACT.id]
    assert saved.premium == 18 and saved.spot == 400
    assert saved.dividend is saved.delta is saved.rate is None
    assert 'Dividend history' not in saved.assumptions and calls == ['SYN']


def test_manual_and_legacy_marks_do_not_infer_current_publishers():
    manual = options.Quote(CONTRACT.id, NOW.date().isoformat(), 15, 400, 'Manual', NOW.isoformat(),
                           assumptions='Manual')
    legacy = replace(manual, source='Saved mark', assumptions=SUMMARY)
    assert ui._summary(legacy) == SUMMARY
    assert ui._summary(manual) == 'Manual'
    details = ui._input_help([(CONTRACT, manual)])
    assert 'Manual · Saved ' + NOW.isoformat() in details and 'Retrieved' not in details
    details = ui._input_help([(CONTRACT, legacy)])
    assert 'Some input sources were not recorded.' in details and 'Yahoo' not in details


def _render_inputs(tmp_path, saved, monkeypatch):
    from streamlit.testing.v1 import AppTest

    leg = SimpleNamespace(balance=SimpleNamespace(contract=CONTRACT, quantity=1), mark=saved.mark(CONTRACT),
                          value=None, market_exposure=None, effective_shares=None)
    monkeypatch.setattr(ui, 'tr', lambda text: text)
    app = AppTest.from_string('''
import streamlit as st
from portfolio_app.interface.views.derivatives.option_analysis_ui import analyse, evidence
from portfolio_app.market.option_market import read_quotes
quotes, revision = read_quotes(st.session_state.directory)
analyse(st.session_state.strategy, quotes)
evidence(st.session_state.directory, st.session_state.journal, st.session_state.strategy, quotes, revision)
''')
    app.session_state['directory'] = tmp_path
    app.session_state['journal'] = SimpleNamespace(option_series=(CONTRACT,))
    app.session_state['strategy'] = SimpleNamespace(legs=[leg], transfer_pending=True)
    app.run()
    assert not app.exception
    return app


def test_prices_and_analysis_attach_input_details_to_existing_caption(monkeypatch, tmp_path):
    provider = Provider()
    monkeypatch.setattr(rate_feeds, 'treasury', provider.curve)
    saved, _ = refresh(tmp_path, provider)
    app = _render_inputs(tmp_path, saved, monkeypatch)
    assert app.dataframe[0].value.iloc[0]['Assumptions'] == SUMMARY + ' · US Treasury XML'
    assert SUMMARY in app.caption[1].value
    for caption in app.caption[:2]:
        assert 'treasury-xml' not in caption.value and 'treasury-xml' in caption.proto.help


@pytest.mark.parametrize('trade_offset,provider_id,premium,expected,conflict', [
    (-60, 'alternate', 10, 18, False), (-15, 'other', 22, 18, False),
    (0, 'other', 11, 18, True), (0, 'alternate', 19, 19, False),
    (0, 'other', 18, 18, False), (10, 'other', 11, 11, False),
])
def test_same_day_marks_compare_observation_times_across_restarts(
        tmp_path, trade_offset, provider_id, premium, expected, conflict):
    state = SimpleNamespace(options={CONTRACT.id: SimpleNamespace(contract=CONTRACT, quantity=1)})
    provider = Provider()
    assert options.refresh_quotes(tmp_path, state, provider, TIMES[2]) == []
    old, rev = options.read_quotes(tmp_path)
    assert old[CONTRACT.id].premium_time == NOW
    provider.offset = timedelta(hours=2)
    chain = provider.chain('SYN', CONTRACT.expiry)
    chain.calls['lastPrice'] = premium
    chain.calls['lastTradeDate'] = NOW + timedelta(minutes=trade_offset)
    chain = replace(chain, source=replace(chain.source, provider=provider_id))
    update = SimpleNamespace(chain=lambda *_: chain)
    errors = options.refresh_quotes(tmp_path, state, update, TIMES[2] + provider.offset)
    assert bool(errors) == conflict
    if errors:
        assert 'Conflicting premiums' in errors[0]
    saved, revision = options.read_quotes(tmp_path)
    assert saved[CONTRACT.id].premium == expected
    if conflict or trade_offset < 0:
        assert (saved, revision) == (old, rev)
    else:
        assert revision != rev
        assert provider_id in saved[CONTRACT.id].source


def test_legacy_and_invalid_premium_times_are_distinct():
    q = options.select_quote(CONTRACT, quote(CONTRACT), 400, TIMES[0], spot_time=NOW)
    old = replace(q, assumptions='Legacy', retrieved=NOW.isoformat())
    assert old.premium_time is None and options._can_replace(old, q)
    assert not options._can_replace(q, old)
    for evidence in ['bad', '2025-01-07T12:00:00', '2025-01-06T12:00:00-05:00']:
        with pytest.raises(DataError, match='premium time'):
            options._can_replace(replace(old, assumptions='Manual example\nPremium · ' + evidence), q)


@pytest.mark.parametrize('offset', [0, 1, 5])
def test_january_uses_latest_available_quote_year_curve_first(tmp_path, offset):
    provider = Provider()
    years = []

    def annual(year):
        years.append(year)
        if year == 2024:
            return Result()
        return {NOW.date() - timedelta(days=offset): {'1 Mo': '3', '1 Yr': '4'}}

    state = SimpleNamespace(options={c.id: SimpleNamespace(contract=c, quantity=1) for c in SERIES})
    errors = options.refresh_quotes(tmp_path, state, provider, TIMES[2], options.ModelInputs(provider, annual))
    assert not errors and years == [2025]
    saved, _ = options.read_quotes(tmp_path)
    assert len(saved) == len(SERIES) and all(q.delta is not None for q in saved.values())


@pytest.mark.parametrize('failed', [2024, 2025])
def test_failed_january_annual_file_blocks_all_dependent_contracts_once_per_batch(tmp_path, failed):
    provider = Provider()
    calls = []

    def load(year):
        calls.append(year)
        if year == failed:
            return Result()
        return provider.curve(year)

    state = SimpleNamespace(options={c.id: SimpleNamespace(contract=c, quantity=1) for c in SERIES})
    model = options.ModelInputs(provider, load)
    errors = options.refresh_quotes(tmp_path, state, provider, TIMES[2], model)
    assert len(errors) == len(SERIES) and all('Missing dated Treasury yields' in s for s in errors)
    assert calls.count(failed) == 1 and len(calls) == len(set(calls))
    assert calls == ([2025] if failed == 2025 else [2025, 2024])
    assert 'history' not in provider.calls
    saved, _ = options.read_quotes(tmp_path)
    assert len(saved) == len(SERIES)
    assert all(mark.premium == 18 and mark.rate is None and mark.delta is None for mark in saved.values())
    # A subsequent batch can recover independently, including December lookback.
    assert not options.refresh_quotes(tmp_path, state, provider, TIMES[2], options.ModelInputs(provider, provider.curve))
    assert all(mark.delta is not None for mark in options.read_quotes(tmp_path)[0].values())


@pytest.mark.parametrize('downgrade', ['rate', 'spot'])
def test_preserve_complete_mark_without_splicing_inputs_into_a_new_trade(tmp_path, downgrade):
    state = SimpleNamespace(options={CONTRACT.id: SimpleNamespace(contract=CONTRACT, quantity=1)})
    provider = Provider()
    full = options.ModelInputs(provider, provider.curve)
    assert not options.refresh_quotes(tmp_path, state, provider, TIMES[2], full)
    saved, revision = options.read_quotes(tmp_path)
    assert saved[CONTRACT.id].delta is not None
    chain = provider.chain('SYN', CONTRACT.expiry)
    if downgrade == 'spot':
        chain.underlying.clear()
    partial = SimpleNamespace(chain=lambda *_: chain)
    model = options.ModelInputs(partial, lambda _: Result())
    errors = options.refresh_quotes(tmp_path, state, partial, TIMES[2], model)
    assert bool(errors) == (downgrade == 'rate')
    assert options.read_quotes(tmp_path) == (saved, revision)
    chain.calls['lastTradeDate'] = NOW + timedelta(seconds=1)
    options.refresh_quotes(tmp_path, state, partial, TIMES[2], model)
    records, changed = options.read_quotes(tmp_path)
    assert changed != revision
    assert records[CONTRACT.id].premium_time > saved[CONTRACT.id].premium_time
    assert records[CONTRACT.id].delta is records[CONTRACT.id].rate is None


@pytest.mark.parametrize(('replacement', 'allowed'), [
    ('identical', True), ('correction', True), ('changed', False),
    ('irrelevant', False), ('older', False), ('late', False),
])
@pytest.mark.usefixtures("sparse_curve")
def test_curve_comparison_survives_restart(monkeypatch, tmp_path, replacement, allowed):
    from test_rate_feeds import CURVE, xml_curve

    provider = Provider()
    csv = CURVE.replace(b'03/01/2024', b'01/07/2025')
    replies = [csv]
    later = TIMES[2] + timedelta(hours=1)

    def serve(url, **_):
        return replies.pop(0)

    def restart(clock):
        routes = {(Capability.CURVE, 'USD'): Policy((TREASURY_CSV, TREASURY_XML))}
        registry = Feeds(Gateway(now=lambda: clock), routes)
        monkeypatch.setattr(rate_feeds, 'public_feeds', lambda: registry)

    monkeypatch.setattr(rate_feeds, 'get_bytes', serve)
    restart(TIMES[2])
    saved, revision = refresh(tmp_path, provider)
    assert not replies
    restart(NOW if replacement == 'late' else later)
    provider.offset = timedelta(hours=1)
    if replacement in ('correction', 'late'):
        replies.append(csv.replace(b'2.5,', b'3.2,'))
    else:
        source = xml_curve(date(2025, 1, 6) if replacement == 'older' else NOW.date())
        if replacement == 'changed':
            source = source.replace(b'>2.5<', b'>3.3<')
        if replacement == 'irrelevant':
            source = source.replace(b'>4.1<', b'>4.7<')
        replies.extend([b'Unavailable', source])
    state = SimpleNamespace(options={c.id: SimpleNamespace(contract=c, quantity=1) for c in SERIES})
    errors = options.refresh_quotes(tmp_path, state, provider, later, options.ModelInputs(provider))
    assert not replies
    records, current = options.read_quotes(tmp_path)
    if allowed:
        assert not errors and current != revision
        new = records[CONTRACT.id]
        assert (new.rate == saved.rate) == (replacement == 'identical')
        assert ('treasury-xml' in new.assumptions) == (replacement == 'identical')
    else:
        assert len(errors) == len(SERIES) and all('Treasury' in e for e in errors)
        assert current == revision and records[CONTRACT.id] == saved


@pytest.mark.parametrize('downgrade', ['disagreement', 'no spot', 'no curve'])
def test_newer_bare_trade_does_not_erase_the_last_accepted_rate(tmp_path, downgrade):
    class Venue(Provider):
        tenor = '2.5'
        lose_spot = False

        def chain(self, *args):
            chain = super().chain(*args)
            chain.calls['lastTradeDate'] = NOW + self.offset
            if self.lose_spot:
                chain.underlying.clear()
            return chain

        def curve(self, year):
            if not self.tenor:
                return Result()
            return Result({NOW.date(): {'1 Yr': self.tenor}},
                          Provenance(self.rate_provider, 'US Treasury', 'nominal par percent',
                                     (TIMES[1] + self.offset).isoformat()))

    venue = Venue()
    venue.rate_provider = TREASURY_CSV.id

    def update(contract=CONTRACT):
        state = SimpleNamespace(options={contract.id: SimpleNamespace(contract=contract, quantity=1)})
        return options.refresh_quotes(tmp_path, state, venue, TIMES[2] + venue.offset,
                                      options.ModelInputs(venue, venue.curve))

    assert not update()
    previous = options.read_quotes(tmp_path)[0][CONTRACT.id]
    assert previous.rate is not None
    venue.offset = timedelta(seconds=1)
    venue.rate_provider = TREASURY_XML.id
    venue.lose_spot = downgrade == 'no spot'
    venue.tenor = None if downgrade == 'no curve' else '3.6'
    assert bool(update()) == (downgrade != 'no spot')
    marks, revision = options.read_quotes(tmp_path)
    premium = marks[CONTRACT.id]
    assert premium.premium_time > previous.premium_time
    assert premium.delta is premium.rate is premium.curve is None
    assert 'Treasury' not in premium.assumptions
    raw = json.loads((tmp_path / options.FILE).read_bytes())
    assert 'curve_inputs' not in raw and 'prior_rate' not in raw['quotes'][0]
    assert raw['prior_rates'][CONTRACT.id]['curve']['source']['provider'] == TREASURY_CSV.id
    venue.lose_spot, venue.tenor = False, '3.6'
    assert any('Conflicting Treasury' in e for e in update())
    if downgrade == 'no spot':
        records, revision = options.read_quotes(tmp_path)
        assert records[CONTRACT.id].spot is not None
        assert any('Conflicting Treasury' in e for e in update())
    assert options.read_quotes(tmp_path)[1] == revision
    assert any('Conflicting Treasury' in e for e in update(SERIES[1]))
    venue.tenor = '2.5'
    assert not update()
    recovered = options.read_quotes(tmp_path)[0][CONTRACT.id]
    assert recovered.rate == previous.rate and recovered.curve.source.provider == TREASURY_XML.id
    assert recovered.premium_time == premium.premium_time
    assert recovered.prior_rate is None


@pytest.mark.parametrize('bad', ['source', 'mark', 'orphan', 'date', 'unrelated', 'nonfinite'])
def test_damaged_prior_rate_does_not_weaken_validation(tmp_path, bad):
    provider = Provider()
    state = SimpleNamespace(options={CONTRACT.id: SimpleNamespace(contract=CONTRACT, quantity=1)})
    options.refresh_quotes(tmp_path, state, provider, TIMES[2], options.ModelInputs(provider, provider.curve))
    path = tmp_path / options.FILE
    raw = json.loads(path.read_bytes())
    row, = raw['quotes']
    key = CONTRACT.id
    prior = dict(date=row['date'], rate=row['rate'], curve=raw.pop('curve_inputs')[key])
    raw['prior_rates'] = {key: prior}
    if bad != 'mark':
        row['rate'] = None
    if bad == 'source':
        prior['curve']['source']['origin'] = 'Unrelated'
    if bad == 'orphan':
        raw['prior_rates'] = {'invented': prior}
    if bad == 'date':
        prior['date'] = '2025-01-08'
        prior['curve'] = None
    if bad == 'unrelated':
        prior['other'] = 'unsupported'
    if bad == 'nonfinite':
        prior['rate'] = 'NaN'
    path.write_text(json.dumps(raw))
    original = path.read_bytes()
    with pytest.raises(DataError):
        options.read_quotes(tmp_path)
    assert path.read_bytes() == original


def test_curve_evidence_is_optional_and_v1_quote_rows_remain_readable(monkeypatch, tmp_path):
    provider = Provider()
    monkeypatch.setattr(rate_feeds, 'treasury', provider.curve)
    saved, revision = refresh(tmp_path, provider)
    path = tmp_path / options.FILE
    raw = json.loads(path.read_bytes())
    assert raw['version'] == 1 and all('curve' not in row for row in raw['quotes'])
    # Older automatic rows contain neither the explicit map nor the
    # corresponding evidence line carried through a v1 rewrite.
    for row in raw['quotes']:
        row['assumptions'] = row['assumptions'].partition('\nOption symbol · ')[0]
    legacy = {row['contract_id']: options.Quote(**row) for row in raw['quotes']}
    assert legacy[CONTRACT.id] == replace(saved, curve=None, symbol=None)
    raw.pop('quote_symbols')
    raw.pop('curve_inputs')
    path.write_text(json.dumps(raw))
    assert options.read_quotes(tmp_path)[0] == legacy
    # A legacy mark cannot be silently repriced by an unverified substitute.
    from portfolio_app.market.option_curves import check_curve_input
    with pytest.raises(DataError, match='Conflicting Treasury'):
        check_curve_input(legacy[CONTRACT.id], replace(saved, rate=saved.rate + 1))
    updated, current = refresh(tmp_path, provider)
    assert updated == saved and revision == current


@pytest.mark.parametrize('bad', ['day', 'terms', 'delivery', 'orphan', 'duplicate', 'origin', 'year', 'gap'])
def test_damaged_saved_curve_is_never_an_implicit_missing_mark(monkeypatch, tmp_path, bad):
    provider = Provider()
    monkeypatch.setattr(rate_feeds, 'treasury', provider.curve)
    refresh(tmp_path, provider)
    path = tmp_path / options.FILE
    raw = json.loads(path.read_bytes())
    point = raw['curve_inputs'][CONTRACT.id]
    if bad == 'day':
        point['day'] = '2024-12-30'
    elif bad == 'terms':
        point['terms'].append(point['terms'][0])
    elif bad == 'delivery':
        point['source']['coverage']['currency'] = 'EUR'
    elif bad == 'orphan':
        raw['curve_inputs']['other'] = point
    elif bad == 'origin':
        point['mark_year']['origin'] = 'Unrelated publisher'
    elif bad == 'year':
        point['mark_year']['coverage']['last'] = '2026-01-08'
    elif bad == 'gap':
        point['mark_year']['coverage']['first'] = '2025-01-07'
    else:
        raw['quotes'].append(raw['quotes'][0])
    blob = json.dumps(raw).encode()
    path.write_bytes(blob)
    with pytest.raises(DataError, match='Cannot load option marks'):
        refresh(tmp_path, provider)
    assert path.read_bytes() == blob


def test_new_contract_respects_curve_evidence_from_another_saved_series(monkeypatch, tmp_path):
    provider = Provider()
    monkeypatch.setattr(rate_feeds, 'treasury', provider.curve)
    saved, revision = refresh(tmp_path, provider)
    options.write_quotes(tmp_path, {CONTRACT.id: saved}, revision)
    other = SERIES[1]
    state = SimpleNamespace(options={other.id: SimpleNamespace(contract=other, quantity=1)})

    def inconsistent(year):
        annual = provider.curve(year)
        if year == 2024:
            annual.value[date(2024, 12, 31)]['1 Yr'] = '3'
        return annual

    errors = options.refresh_quotes(tmp_path, state, provider, TIMES[2], options.ModelInputs(provider, inconsistent))
    assert len(errors) == 1 and 'Conflicting Treasury' in errors[0]
    records, _ = options.read_quotes(tmp_path)
    assert records[CONTRACT.id] == saved
    assert records[other.id].premium == 18 and records[other.id].delta is None


@pytest.mark.parametrize('outcome', ['mirror', 'new contract', 'legacy', 'revision', 'same', 'earlier'])
@pytest.mark.usefixtures("sparse_curve")
def test_january_checked_dates_survive_a_prior_year_curve_and_restart(monkeypatch, tmp_path, outcome):
    from test_rate_feeds import CURVE, xml_curve

    provider = Provider()
    csv = CURVE.replace(b'03/01/2024', b'01/08/2025')
    previous_csv = CURVE.replace(b'03/01/2024', b'12/31/2024')
    replies = [csv, previous_csv]
    clock = TIMES[2] + timedelta(days=2)
    later = clock + timedelta(hours=1)
    first, second = SERIES[:2]

    def restart(stamp):
        routes = {(Capability.CURVE, 'USD'): Policy((TREASURY_CSV, TREASURY_XML))}
        registry = Feeds(Gateway(now=lambda: stamp), routes)
        monkeypatch.setattr(rate_feeds, 'public_feeds', lambda: registry)

    def update(contract):
        state = SimpleNamespace(options={contract.id: SimpleNamespace(contract=contract, quantity=1)})
        return options.refresh_quotes(tmp_path, state, provider, later, options.ModelInputs(provider))

    monkeypatch.setattr(rate_feeds, 'get_bytes', lambda *a, **k: replies.pop(0))
    restart(clock)
    assert not update(first) and not replies
    path = tmp_path / options.FILE
    if outcome == 'legacy':
        raw = json.loads(path.read_bytes())
        raw['curve_inputs'][first.id].pop('mark_year', None)
        path.write_text(json.dumps(raw))
    saved, revision = options.read_quotes(tmp_path)
    assert saved[first.id].curve.day == '2024-12-31'
    assert saved[first.id].curve.source.coverage.last == '2024-12-31'
    provider.offset = timedelta(hours=1)
    restart(clock - timedelta(minutes=1) if outcome == 'earlier' else later)
    if outcome == 'same':
        replies.extend([b'Unavailable', xml_curve(date(2025, 1, 8)), previous_csv])
    elif outcome in ('revision', 'earlier'):
        replies.append(csv + csv.splitlines(keepends=True)[1].replace(b'01/08/2025', b'01/07/2025'))
    else:
        replies.extend([b'Unavailable', xml_curve(date(2025, 1, 7), date(2025, 1, 8))])
    errors = update(second if outcome == 'new contract' else first)
    assert not replies
    new, current = options.read_quotes(tmp_path)
    if outcome == 'revision':
        assert not errors and current != revision and new[first.id].curve.day == '2025-01-07'
    elif outcome == 'same':
        assert not errors and new[first.id].curve.day == saved[first.id].curve.day
        assert new[first.id].rate == saved[first.id].rate
    else:
        assert len(errors) == 1 and 'Treasury' in errors[0]
        assert saved[first.id] == new[first.id]
        if outcome == 'new contract':
            assert not new[second.id].rate and new[second.id].premium
        else:
            assert current == revision
    if outcome != 'legacy':
        assert saved[first.id].curve.mark_year.coverage.first == '2025-01-08'


@pytest.mark.usefixtures("sparse_curve")
def test_new_trailing_observation_is_not_a_revision_of_the_preceding_day(tmp_path, monkeypatch):
    from test_rate_feeds import CURVE, xml_curve

    replies = [CURVE.replace(b'03/01/2024', b'01/06/2025'), b'Unavailable',
               xml_curve(date(2025, 1, 6), date(2025, 1, 7))]
    monkeypatch.setattr(rate_feeds, 'get_bytes', lambda *a, **k: replies.pop(0))
    provider = Provider()
    for day in (6, 7):
        routes = {(Capability.CURVE, 'USD'): Policy((TREASURY_CSV, TREASURY_XML))}
        registry = Feeds(Gateway(now=lambda: TIMES[2] + provider.offset), routes)
        monkeypatch.setattr(rate_feeds, 'public_feeds', lambda: registry)
        saved, _ = refresh(tmp_path, provider)
        assert saved.curve.day == f'2025-01-0{day}' and saved.curve.mark_year is None
        provider.offset += timedelta(hours=1)
    assert not replies


@pytest.mark.parametrize('rate,year,expected', [
    ('treasury-csv', 'yieldwatch', 'US Treasury CSV · January coverage · US Treasury via YieldWatch'),
    ('yieldwatch', 'treasury-xml', 'US Treasury via YieldWatch · January coverage · US Treasury XML'),
    ('yieldwatch', 'yieldwatch', 'US Treasury via YieldWatch'),
])
def test_option_credit_follows_both_annual_inputs_through_storage_and_export(
        monkeypatch, tmp_path, rate, year, expected):
    provider = Provider()
    provider.rate_provider = rate
    # Recheck the January 7 trade after publication of the January 8 curve.
    provider.offset = timedelta(days=2, hours=-1)
    checked = TIMES[2] + provider.offset
    reader = Feeds(Gateway(now=lambda: checked))
    monkeypatch.setattr(rate_feeds, 'public_feeds', lambda: reader)

    def annual(requested):
        result = provider.curve(requested)
        source = replace(result.source, provider=year if requested == 2025 else rate,
                         retrieved=(TIMES[1] + provider.offset).isoformat())
        return replace(result, source=source)

    monkeypatch.setattr(ui, 'tr', lambda text: text)
    monkeypatch.setattr(rate_feeds, 'treasury', annual)
    saved, _ = refresh(tmp_path, provider)
    assert saved.curve.source.provider == rate and saved.curve.mark_year.provider == year
    app = _render_inputs(tmp_path, saved, monkeypatch)
    values = app.dataframe[0].value
    assert values.iloc[0]['Assumptions'] == SUMMARY + ' · ' + expected
    assert expected in app.caption[1].value and expected in values.to_csv(index=False)
    assert 'January coverage' in app.caption[1].proto.help
