"""Whole-history source selection with synthetic observations only."""
from dataclasses import asdict, replace

import pandas as pd
import pytest

from portfolio_app.market.index_sources import index_etf
from portfolio_app.monitoring.monitoring import Rule, SeriesSpec, evaluate_series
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


@pytest.mark.parametrize('mode', ['etf', 'auto'])
def test_only_authorized_etf_modes_load_prices_and_identify_alerts(tmp_path, mode):
    rule = Rule('one','Example',series=WORLD,window=3,source_mode=mode)
    service = MonitoringService(tmp_path,now=lambda:NOW)
    save_rule(tmp_path,rule)
    calls = []
    def fetch(spec, **kwargs):
        calls.append(spec.symbol)
        return history((100.,100.,70.))
    service.market.get = fetch
    service.evaluate()
    assert calls == ['EUNL.DE']
    doc,_ = load_monitoring(tmp_path)
    event, = doc['events']
    assert event['evaluation']['inputs']['proxy_ticker'] == 'EUNL.DE'
    assert event['evaluation']['reference'] == 90
    wrong = select_series(WORLD,lambda spec: replace(history(),currency='USD'),mode=mode)
    assert not wrong.dates and wrong.quality == 'unavailable'


def test_retired_index_only_rule_neither_fetches_nor_changes_saved_history(tmp_path):
    rule = Rule('one','Example',series=WORLD,window=3)
    save_rule(tmp_path,rule)
    before = load_monitoring(tmp_path)
    service = MonitoringService(tmp_path,now=lambda:NOW)
    service.market.get = lambda *a, **k: pytest.fail('Unexpected provider request')
    service.evaluate(refresh=True)
    assert not service.error and before == load_monitoring(tmp_path)
    assert not select_series(WORLD,service.market.get,mode='direct').dates


def test_retired_events_are_historical_only(tmp_path, monkeypatch):
    from portfolio_app.interface.shared import input_cache
    from portfolio_app.interface.shared.notifications_ui import _monitoring_document
    from portfolio_app.monitoring.monitoring import Evaluation
    from portfolio_app.monitoring.monitoring_store import record_evaluations
    rule = Rule('one','Example',series=WORLD,window=3)
    save_rule(tmp_path,rule)
    record_evaluations(tmp_path,rule,[Evaluation('2026-10-09',-5.,condition='triggered')],now=NOW)
    doc,_ = load_monitoring(tmp_path)
    monkeypatch.setattr(input_cache,'monitoring_document',lambda directory: doc)
    assert not _monitoring_document(tmp_path)['events']
    assert len(doc['events']) == 1 and not doc['events'][0]['read']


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
