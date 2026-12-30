"""Synthetic Streamlit workflows with injected market data and no network."""
from pathlib import Path

from streamlit.testing.v1 import AppTest

from portfolio_app.monitoring.monitoring_service import monitoring_for
from portfolio_app.monitoring.monitoring_store import load_monitoring
from portfolio_app.monitoring.monitoring import SeriesSpec
from test_ui import by_label


def test_heartbeat_observes_aliased_workspace_completion(tmp_path, monkeypatch):
    from threading import Event
    from portfolio_app.interface.shared import background_ui
    from portfolio_app.market import market_data; from portfolio_app.monitoring import monitoring_service; from portfolio_app.interface.views.monitoring import monitoring_ui
    from portfolio_app.market.market_data import RequestCoordinator
    from portfolio_app.monitoring.monitoring_store import save_rule
    from test_monitoring import rule

    (tmp_path / 'parent').mkdir()
    directory = tmp_path / 'invented-demo'
    directory.mkdir()
    alias = tmp_path / 'parent' / '..' / directory.name
    save_rule(directory, rule())
    coordinator = RequestCoordinator(workers=1)
    monkeypatch.setattr(monitoring_service, 'coordinator', coordinator)
    monkeypatch.setattr(market_data, 'coordinator', coordinator)
    monkeypatch.setattr(monitoring_service, '_services', {})
    service = monitoring_for(alias, demo=True)
    started, release = Event(), Event()
    original_get = service.market.get
    def get(*args, **kwargs):
        started.set()
        assert release.wait(5), 'Synthetic evaluation was not released'
        return original_get(*args, **kwargs)
    monkeypatch.setattr(service.market, 'get', get)
    callbacks, reruns, intervals = [], [], []
    def fragment():
        def capture(callback):
            callbacks.append(callback)
            return callback
        return capture
    monkeypatch.setattr(background_ui.st, 'fragment', fragment)
    monkeypatch.setattr(background_ui, '_set_poll_interval', intervals.append)
    monkeypatch.setattr(monitoring_ui.st, 'rerun', lambda: reruns.append(True))
    monkeypatch.setattr(monitoring_ui, 'refresh_allowed', lambda: True)
    try:
        monitoring_ui.watch_monitoring(alias, demo=True)
        assert started.wait(5), 'Synthetic evaluation did not start'
        assert not reruns
    finally:
        release.set()
        coordinator.close()
    assert coordinator.revision(directory.resolve()) == 1
    callbacks[0]()
    assert reruns == [True]
    assert intervals == [.5, 60]


def test_alert_click_is_saved_before_an_interrupting_redraw(tmp_path):
    from portfolio_app.monitoring.monitoring import Evaluation
    from portfolio_app.monitoring.monitoring_store import record_evaluations, save_rule
    from test_monitoring import NOW, rule

    alert_rule = rule()
    save_rule(tmp_path, alert_rule)
    record_evaluations(tmp_path, alert_rule, [Evaluation('2026-10-09', -3., condition='triggered')], now=NOW)
    app = AppTest.from_string("""
import streamlit as st
from portfolio_app.interface.views.monitoring.monitoring_ui import render_alert_event
from portfolio_app.monitoring.monitoring_store import load_monitoring, rule_from_dict
root = st.session_state.root
if st.session_state.pop('refresh_before_alert', False):
    st.rerun()
doc, _ = load_monitoring(root)
event, = doc['events']
if not event['acknowledged']:
    render_alert_event(root, rule_from_dict(doc['rules'][0]), event)
""")
    app.session_state.root = tmp_path
    app.run()
    app.session_state.refresh_before_alert = True
    by_label(app.button, 'Acknowledge alert').click().run()
    assert not app.exception
    doc, _ = load_monitoring(tmp_path)
    assert doc['events'][0]['acknowledged'] and doc['rules'][0]['enabled']


def launch(tmp_path, *, seed='INVENTED'):
    service=monitoring_for(tmp_path,demo=True)
    spec=SeriesSpec('INVENTED','Invented security','', 'close','Yahoo Finance','Closing price')
    service.series[(spec, 'direct')]=service.market.get(spec)
    app=AppTest.from_string('''
from pathlib import Path
import pandas as pd
import streamlit as st
from portfolio_app.interface.views.monitoring.monitoring_ui import render_monitoring
from portfolio_app.ledger.account_journal import Journal
root=Path(st.session_state.directory)
held=pd.DataFrame([dict(position_id='invented',ticker='INVENTED',name='Invented security',instrument_type='equity')])
render_monitoring(root,held,Journal(),demo=True)
''',default_timeout=15)
    app.session_state.directory=str(tmp_path)
    from portfolio_app.monitoring.monitoring_market import select_series
    service.browse=lambda spec, **kwargs:select_series(spec, service.market.get, mode=kwargs.get('mode','direct'))
    if seed:
        app.session_state['monitoring_seed_symbol']=seed
    return app.run()


def test_browse_save_edit_pause_delete_and_recorded_history(tmp_path):
    app=launch(tmp_path)
    assert not app.exception
    assert len(app.get('plotly_chart')) == 1
    by_label(app.selectbox,'SMA preset').select('10 months').run()
    by_label(app.text_input,'Rule name').set_value('Invented trend').run()
    by_label(app.number_input,'Distance from SMA trigger (%)').set_value(-2.).run()
    by_label(app.button,'Track rule').click().run()
    assert not app.exception
    doc,_=load_monitoring(tmp_path)
    assert len(doc['rules']) == 1 and doc['rules'][0]['window'] == 10
    assert doc['rules'][0]['series']['source'] == ''
    assert doc['rules'][0]['period'] == 'months'
    assert app.session_state['monitoring_view'] == 'Tracked rules'
    assert 'strictly above -1.00%' in by_label(app.metric, 'Rule status').help
    assert not by_label(app.button, 'Check all rules now').disabled
    by_label(app.button,'Edit rule').click().run()
    assert not app.exception
    by_label(app.text_input,'Rule name').set_value('Edited invented trend').run()
    by_label(app.selectbox, 'Trigger direction').set_value('above').run()
    by_label(app.number_input, 'Approaching band (percentage points)').set_value(0.).run()
    by_label(app.button,'Save changes').click().run()
    assert not app.exception
    assert load_monitoring(tmp_path)[0]['rules'][0]['revision'] == 2
    assert load_monitoring(tmp_path)[0]['rules'][0]['series']['source'] == ''
    assert 'strictly below -2.00%' in by_label(app.metric, 'Rule status').help
    by_label(app.button,'Pause rule').click().run()
    assert not load_monitoring(tmp_path)[0]['rules'][0]['enabled']
    assert 'Resume the rule' in by_label(app.metric, 'Paused rule condition').help
    assert by_label(app.button, 'Check all rules now').disabled
    assert 'Resume a rule' in by_label(app.button, 'Check all rules now').help
    by_label(app.button,'Resume rule').click().run()
    by_label(app.button,'Delete rule').click().run()
    actions = [b.label for b in app.button]
    assert actions.index('Cancel deletion') < actions.index('Confirm deletion')
    by_label(app.button,'Cancel deletion').click().run()
    assert len(load_monitoring(tmp_path)[0]['rules']) == 1
    assert 'Confirm deletion' not in [b.label for b in app.button]
    by_label(app.button,'Delete rule').click().run()
    by_label(app.get('button_group'), 'Monitoring view').set_value('History').run()
    by_label(app.get('button_group'), 'Monitoring view').set_value('Tracked rules').run()
    assert 'Confirm deletion' not in [b.label for b in app.button]
    by_label(app.button,'Delete rule').click().run()
    by_label(app.button,'Confirm deletion').click().run()
    assert not app.exception and not load_monitoring(tmp_path)[0]['rules']
    assert 'Check all rules now' not in [button.label for button in app.button]


def test_new_asset_request_and_removed_holding_clear_previous_condition(tmp_path):
    app = launch(tmp_path)
    by_label(app.number_input, 'Distance from SMA trigger (%)').set_value(-4.).run()
    app.session_state['monitoring_seed_symbol'] = 'SYNTHETIC-NEW'
    app.run()
    assert by_label(app.text_input, 'Provider ticker').value == 'SYNTHETIC-NEW'
    assert by_label(app.number_input, 'Distance from SMA trigger (%)').value is None

    key = f"monitoring_browse_{app.session_state['monitoring_browse_id']}_"
    app.session_state[key+'source'] = 'Portfolio assets'
    app.session_state[key+'holding'] = 'SYNTHETIC-REMOVED'
    app.session_state[key+'threshold'] = -4.
    app.run()
    assert not app.exception
    assert by_label(app.selectbox, 'Portfolio asset').value == 'INVENTED'
    assert by_label(app.number_input, 'Distance from SMA trigger (%)').value is None
    assert by_label(app.button, 'Track rule').disabled
    assert any('no longer held' in message.value for message in app.info)


def test_msci_has_no_intraday_option_and_account_limits_require_input(tmp_path):
    app=launch(tmp_path)
    app.session_state['monitoring_seed_symbol']='MSCI:990100:NETR:EUR'
    app.run()
    assert 'Latest intraday observation' not in by_label(app.selectbox,'Evaluate on').options
    assert not app.exception


def test_route_switches_to_saved_rule_without_widget_mutation(tmp_path):
    from portfolio_app.monitoring.monitoring_store import save_rule
    from test_monitoring import rule
    save_rule(tmp_path,rule())
    app=launch(tmp_path)
    app.session_state['monitoring_route']='invented'
    app.run()
    assert not app.exception
    assert app.session_state['monitoring_view']=='Tracked rules'


def test_switching_index_portfolio_and_crypto_keeps_price_bases_valid(tmp_path):
    app=launch(tmp_path)
    app.session_state['monitoring_seed_symbol']='MSCI:891800:NETR:USD'
    app.run()
    assert not any(control.label == 'History source' for control in app.selectbox)
    assert any('IEMA.L' in item.value for item in app.caption)
    app.session_state['monitoring_seed_symbol']='INVENTED'
    app.run()
    assert 'Dividend-adjusted history' in by_label(app.selectbox,'Price basis').options
    by_label(app.selectbox,'Price basis').select('adjusted').run()
    app.session_state['monitoring_seed_symbol']='BTC-EUR'
    app.run()
    assert by_label(app.selectbox,'Price basis').value in {'close','adjusted'}
    assert 'Latest intraday observation' in by_label(app.selectbox,'Evaluate on').options
    assert not app.exception
    assert any(x.label=='Distance from SMA trigger (%)' for x in app.number_input)
    assert by_label(app.selectbox,'Age unit').value=='Days'
    assert by_label(app.number_input,'Maximum data age').value==7


def test_historical_chart_uses_full_warmup_and_never_creates_events(tmp_path):
    import json
    import base64
    import numpy as np
    import pandas as pd
    from portfolio_app.monitoring.monitoring import MarketSeries, utc_now
    app=launch(tmp_path)
    dates=pd.bdate_range('1990-01-01','2026-10-09')
    values=tuple(100.+i*.01 for i in range(len(dates)))
    series=MarketSeries(tuple(d.date().isoformat() for d in dates),values,(True,)*len(dates),'EUR',utc_now().isoformat(),quality='valid')
    monitoring_for(tmp_path,demo=True).browse=lambda *a,**kw:series
    app.run()
    by_label(app.number_input,'Distance from SMA trigger (%)').set_value(-2.).run()
    by_label(app.selectbox,'Chart period').select('GFC (2007–2009)').run()
    chart=json.loads(app.get('plotly_chart')[0].proto.spec)
    first=chart['data'][0]['x'][0]
    assert first.startswith('2007-01') and chart['data'][0]['x'][-1].startswith('2009-12')
    sma=chart['data'][1]['y']
    numeric=np.frombuffer(base64.b64decode(sma['bdata']),dtype=sma['dtype']) if isinstance(sma,dict) else sma
    index=dates.get_loc(pd.Timestamp(first))
    assert numeric[0]==sum(values[index-199:index+1])/200
    assert 'final close' in by_label(app.metric, 'Historical condition').help
    assert load_monitoring(tmp_path)[0]['events']==[]
    by_label(app.selectbox,'Chart period').select('Custom dates').run()
    by_label(app.date_input,'Start date').set_value(pd.Timestamp('2008-01-01').date()).run()
    by_label(app.date_input,'End date').set_value(pd.Timestamp('2008-12-31').date()).run()
    chart=json.loads(app.get('plotly_chart')[0].proto.spec)
    assert all(x.startswith('2008-') for x in chart['data'][0]['x'])
    assert not app.exception


def test_first_visit_shows_plain_world_sma_until_a_threshold_is_entered(tmp_path):
    import json
    app=launch(tmp_path,seed=None)
    assert not app.exception
    view=by_label(app.get('button_group'),'Monitoring view')
    assert view.value=='Browse'
    # A late initial reset must not overwrite a user's next view selection.
    assert not view.proto.set_value
    assert by_label(app.selectbox,'Market index').value=='990100'
    assert by_label(app.selectbox,'SMA preset').value=='200 sessions'
    threshold=by_label(app.number_input,'Distance from SMA trigger (%)')
    assert threshold.value is None
    def traces():
        return [x['name'] for x in json.loads(app.get('plotly_chart')[0].proto.spec)['data']]
    assert traces()==['Completed close','SMA']
    assert not any(m.label in {'Rule status','Preview condition','Historical condition'} for m in app.metric)
    assert by_label(app.button,'Track rule').disabled
    assert by_label(app.number_input,'Approaching band (percentage points)').disabled
    threshold.set_value(0.).run()
    assert 'at -1% as the distance falls' in by_label(app.number_input, 'Approaching band (percentage points)').help
    by_label(app.selectbox, 'Trigger direction').set_value('above').run()
    assert 'at -3% as the distance rises' in by_label(app.number_input, 'Approaching band (percentage points)').help
    assert 'Trigger boundary' in traces() and 'Approaching boundary' in traces()
    assert 'preview does not create alerts' in by_label(app.metric, 'Preview condition').help
    assert not by_label(app.button,'Track rule').disabled
    assert load_monitoring(tmp_path)[0]['rules']==[]
    by_label(app.number_input,'Distance from SMA trigger (%)').set_value(None).run()
    assert traces()==['Completed close','SMA']
    assert by_label(app.button,'Track rule').disabled
    assert not app.exception


def test_sma_pair_preview_save_edit_and_switch_to_price(tmp_path):
    import json
    app = launch(tmp_path, seed=None)
    by_label(app.selectbox, 'Comparison').select('SMA vs. SMA').run()
    chart = json.loads(app.get('plotly_chart')[0].proto.spec)
    assert [trace['name'] for trace in chart['data']] == ['5-session SMA', '200-session SMA']
    by_label(app.number_input, 'Comparison SMA (sessions)').set_value(8).run()
    by_label(app.number_input, 'Reference SMA (sessions)').set_value(50).run()
    by_label(app.number_input, 'Distance from SMA trigger (%)').set_value(0.).run()
    assert {'8-session SMA', '50-session SMA', 'Preview condition'} <= {metric.label for metric in app.metric}
    by_label(app.button, 'Track rule').click().run()
    saved = load_monitoring(tmp_path)[0]['rules'][0]
    assert saved['name'].endswith('SMA 8 vs. 50')
    assert (saved['comparison_window'], saved['window'], saved['cadence']) == (8, 50, 'daily')
    by_label(app.button, 'Edit rule').click().run()
    assert by_label(app.selectbox, 'Comparison').value == 'SMA vs. SMA'
    assert by_label(app.number_input, 'Comparison SMA (sessions)').value == 8
    by_label(app.selectbox, 'Comparison').select('Price vs. SMA').run()
    by_label(app.button, 'Save changes').click().run()
    assert load_monitoring(tmp_path)[0]['rules'][0]['comparison_window'] is None
    assert not app.exception


def test_chart_range_and_threshold_reuse_full_monitoring_history(tmp_path, monkeypatch):
    from portfolio_app.interface.views.monitoring import monitoring_ui
    original = monitoring_ui.indicator_frame
    calls = []
    def counted(*args, **kwargs):
        calls.append(1)
        return original(*args, **kwargs)
    monkeypatch.setattr(monitoring_ui, 'indicator_frame', counted)
    app = launch(tmp_path)
    assert not app.exception and calls == [1]
    by_label(app.selectbox, 'Chart period').set_value('1 year').run()
    assert not app.exception and calls == [1]
    by_label(app.number_input, 'Distance from SMA trigger (%)').set_value(-3.).run()
    assert not app.exception and calls == [1]
    by_label(app.selectbox, 'SMA preset').set_value('10 months').run()
    assert not app.exception and calls == [1, 1]


def test_account_rule_name_follows_account_and_metric_until_edited(tmp_path):
    from test_monitoring_service import account_workspace
    from test_ui import launch as launch_portfolio

    account_workspace(tmp_path)
    app = launch_portfolio(tmp_path, 'Monitoring')
    by_label(app.get('button_group'), 'Monitoring view').set_value('Account alerts').run()
    name = lambda: by_label(app.text_input, 'Account rule name')
    assert name().value == 'Invented account LTV'
    by_label(app.selectbox, 'Account metric').set_value('coverage').run()
    assert name().value == 'Invented account maintenance headroom'
    by_label(app.selectbox, 'Monitored account').set_value('unrelated').run()
    assert name().value == 'Other invented account maintenance headroom'
    name().set_value('My account alert').run()
    by_label(app.selectbox, 'Account metric').set_value('ltv').run()
    assert name().value == 'My account alert'
    assert not app.exception


def test_saved_index_requires_explicit_change_and_keeps_thresholds(tmp_path):
    from portfolio_app.monitoring.monitoring import Rule
    from portfolio_app.monitoring.monitoring_store import save_rule, rule_from_dict
    from test_index_sources import WORLD

    saved = Rule('monitor', 'Example', series=WORLD, window=140, threshold=-4.5,
                 warning_band=2., comparison_window=8, enabled=False)
    save_rule(tmp_path, saved)
    app = launch(tmp_path, seed=None)
    app.session_state['monitoring_route'] = saved.id
    app.run()
    by_label(app.button, 'Edit rule').click().run()
    assert by_label(app.button,'Save changes').disabled
    assert any('Alerts are paused' in item.value for item in app.warning)
    by_label(app.checkbox, 'Use EUNL.DE for this rule').check().run()
    assert rule_from_dict(load_monitoring(tmp_path)[0]['rules'][0]) == saved
    by_label(app.button, 'Save changes').click().run()
    assert not app.exception
    revised = rule_from_dict(load_monitoring(tmp_path)[0]['rules'][0])
    assert revised.source_mode == 'etf' and not revised.enabled
    assert (revised.window,revised.comparison_window,revised.threshold,revised.warning_band) == (140,8,-4.5,2.)
    by_label(app.button, 'Edit rule').click().run()
    assert not any('Use EUNL.DE' in c.label for c in app.checkbox)


def test_edit_retains_registration_and_displays_only_matching_event_and_chart_origins(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from portfolio_app.interface.views.monitoring import monitoring_ui
    from test_monitoring import history
    from test_monitoring_provenance import OTHER

    requested = []
    def browse(spec, **kwargs):
        requested.append(spec.source)
        return history(source=OTHER, proxy_ticker='EUNL.DE')
    monkeypatch.setattr(monitoring_ui, 'monitoring_for', lambda *a, **k: SimpleNamespace(browse=browse))
    for provider in ('alternate', ''):
        app = AppTest.from_string("""
from pathlib import Path
import streamlit as st
from portfolio_app.monitoring.monitoring import Rule, SeriesSpec
from portfolio_app.interface.views.monitoring.monitoring_ui import _browse, render_alert_event
spec = SeriesSpec('MSCI:990100:NETR:EUR', 'MSCI World', 'EUR', 'close', st.session_state.pin, 'ETF closing price')
rule = Rule('synthetic', 'Sample rule', series=spec, window=3, source_mode='etf')
directory = Path(st.session_state.directory)
_browse(directory, None, existing=rule)
event = dict(id='sample', name=rule.name, observed_at='2026-10-12T12:00:00+00:00',
             evaluation=dict(value=-9., price=80., reference=92.,
                             inputs=dict(origin='Original publisher', provider='previous',
                                         currency='EUR', proxy_ticker='EUNL.DE')))
render_alert_event(directory, rule, event)
""")
        app.session_state.directory = str(tmp_path)
        app.session_state.pin = provider
        app.run()
        assert not app.exception
        assert requested[-1] == provider
        assert any('EUNL.DE' in c.value and OTHER.origin in c.value for c in app.caption)
        details = ' '.join(x.value for x in app.markdown)
        assert 'Original publisher' in details
        assert OTHER.origin in details
        assert 'Yahoo Finance' not in details
