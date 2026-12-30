"""Whole-history source selection with synthetic observations only."""
from dataclasses import asdict, replace

import pandas as pd
import pytest

from portfolio_app.market.index_sources import index_etf
from portfolio_app.monitoring.monitoring import MarketSeries, Rule, SeriesSpec, evaluate_series
from portfolio_app.monitoring.monitoring_market import select_series, yahoo_series
from portfolio_app.monitoring.monitoring_service import MonitoringService
from portfolio_app.monitoring.monitoring_store import load_monitoring, rule_from_dict, save_rule
from portfolio_app.portfolio.holdings import DataError
from test_monitoring import history, NOW

WORLD = SeriesSpec('MSCI:990100:NETR:EUR', 'MSCI World', 'EUR', 'close', 'MSCI', 'Net total return')


def test_direct_only_legacy_definitions_and_exact_listing_identity():
    raw = asdict(Rule('one', 'Example', series=WORLD))
    del raw['source_mode']
    assert rule_from_dict(raw).source_mode == 'direct'
    assert index_etf('MSCI:990100:STRD:EUR') is None
    assert index_etf('MSCI:891800:NETR:JPY') is None
    for code, tickers in [('990100', ['EUNL.DE', 'IWDA.L', 'SWDA.L']),
                          ('891800', ['EUNM.DE', 'IEMA.L', 'SEMA.L']),
                          ('892400', ['IUSQ.DE', 'ISAC.L', 'SSAC.L'])]:
        assert [index_etf(f'MSCI:{code}:NETR:{c}') for c in ('EUR','USD','GBP')] == tickers
    for spec in (SeriesSpec('INVENTED'), replace(WORLD, currency='USD')):
        with pytest.raises(DataError):
            Rule('one', 'Example', series=spec, source_mode='auto')


@pytest.mark.parametrize('mode,quality,calls', [
    ('direct','stale',[WORLD.symbol]), ('auto','valid',[WORLD.symbol]),
    ('auto','stale',[WORLD.symbol,'EUNL.DE']), ('etf','valid',['EUNL.DE'])])
def test_loads_only_requested_sources(mode, quality, calls):
    requests = []
    def fetch(spec):
        requests.append(spec.symbol)
        return replace(history(),quality=quality) if spec == WORLD else history((9., 8., 7.))
    series = select_series(WORLD, fetch, mode=mode, max_age_minutes=10080, now=NOW)
    assert requests == calls
    assert series.proxy_ticker == ('EUNL.DE' if 'EUNL.DE' in calls else '')


def test_age_and_currency_gate_and_no_stale_alerts(tmp_path):
    rule = Rule('one','Example',series=WORLD,window=3,source_mode='auto')
    service = MonitoringService(tmp_path,now=lambda:NOW)
    save_rule(tmp_path,rule)
    old = history(dates=('2026-09-01','2026-09-02','2026-09-03'))
    etf = history((100.,100.,70.))
    service.market.get = lambda spec, **kw: old if spec == WORLD else replace(etf,currency='USD')
    service.evaluate()
    doc,_ = load_monitoring(tmp_path)
    assert not doc['events'] and doc['states'][rule.id]['quality'] == 'stale'
    service.market.get = lambda spec, **kw: old if spec == WORLD else etf
    service.evaluate()
    doc,_ = load_monitoring(tmp_path)
    event, = doc['events']
    assert event['evaluation']['inputs']['proxy_ticker'] == 'EUNL.DE'
    assert event['evaluation']['reference'] == 90


def test_source_change_never_replays_other_instrument_or_duplicates_alerts(tmp_path):
    rule = Rule('auto','Example',series=WORLD,window=3,source_mode='auto')
    save_rule(tmp_path,rule)
    save_rule(tmp_path,replace(rule,id='pinned',source_mode='etf'))
    service = MonitoringService(tmp_path, now=lambda:NOW)
    data = {WORLD.symbol: MarketSeries(), 'EUNL.DE': history((100.,100.,60.))}
    calls = []
    def get(spec, **kw):
        calls.append(spec.symbol)
        return data[spec.symbol]
    service.market.get = get
    service.evaluate(refresh=True)
    assert calls == [WORLD.symbol, 'EUNL.DE']
    data[WORLD.symbol] = history()
    service.evaluate()
    doc,_ = load_monitoring(tmp_path)
    assert len(doc['events']) == 2 and not any(e['resolved'] for e in doc['events'])
    data[WORLD.symbol] = history((2., 2., 1., 3.), ('2026-10-07','2026-10-08','2026-10-10','2026-10-11'))
    service.evaluate()
    doc,_ = load_monitoring(tmp_path)
    assert not any(o['recovered'] for o in doc['observations'])
    assert doc['states']['auto']['condition'] == 'normal'
    assert doc['states']['pinned']['condition'] == 'triggered'
    assert doc['states']['auto']['last_valid']['reference'] == 2.
    data[WORLD.symbol] = MarketSeries()
    service.evaluate()
    doc,_ = load_monitoring(tmp_path)
    assert doc['states']['auto']['quality'] == 'stale'
    assert len(doc['events']) == 2


@pytest.mark.parametrize('basis', ['close', 'adjusted'])
def test_partial_last_close_keeps_earlier_chart_without_alerts_and_recovers(basis):
    dates = pd.to_datetime(['2026-10-06','2026-10-07','2026-10-08','2026-10-09'])
    frame = pd.DataFrame({'Open':120.,'High':130.,'Low':60.,'Volume':40.,
                          'Close':[110.,120.,80.,None], 'Adj Close':[55.,60.,40.,None]},index=dates)
    meta = dict(currency='EUR',exchangeTimezoneName='Europe/Berlin')
    rule = Rule('one','Example',series=SeriesSpec('INVENTED',basis=basis),window=3)
    stale = yahoo_series(frame,meta,basis,NOW)
    assert stale.closes == (110.,120.,80.) and '2026-10-09' in stale.note
    assert evaluate_series(rule,stale,now=NOW).quality == 'stale'
    frame.loc[dates[-1],['Close','Adj Close']] = [70.,35.]
    restored = yahoo_series(frame,meta,basis,NOW)
    assert restored.quality == 'valid' and restored.closes[-1] == 70.
    assert evaluate_series(rule,restored,now=NOW).condition == 'triggered'
