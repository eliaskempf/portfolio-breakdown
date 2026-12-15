"""Synthetic workspace calendar preferences preserve independent reporting settings."""
import json

import pytest
from streamlit.testing.v1 import AppTest

from portfolio_app.workspace.display_preferences import FILE, load_preferences, save_preferences, save_overview_view
from portfolio_app.portfolio.holdings import DataError
from test_ui import by_label


def test_default_persistence_revision_and_workspace_isolation(tmp_path):
    first,second=tmp_path/'first',tmp_path/'second'
    assert load_preferences(first).week_start=='Monday'
    assert not first.exists()
    save_preferences(first,'Sunday',None)
    saved=load_preferences(first)
    assert saved.week_start=='Sunday'
    assert load_preferences(second).week_start=='Monday'
    with pytest.raises(DataError,match='changed'):
        save_preferences(first,'Monday',None)
    save_preferences(first,'Monday',saved.revision)
    assert load_preferences(first).week_start=='Monday'
    assert not (first/'portfolio.yaml').exists()
    with pytest.raises(DataError,match='Choose'):
        save_preferences(second,'Friday',None)


def test_settings_control_persists_and_reload_uses_saved_choice(tmp_path):
    script=f'''
from pathlib import Path
import streamlit as st
from portfolio_app.interface.shared.calendar_ui import configure_calendar
configure_calendar(Path({str(tmp_path)!r}),st.container())
'''
    app=AppTest.from_string(script).run()
    assert by_label(app.get('button_group'),'Week starts on').value=='Monday'
    by_label(app.get('button_group'),'Week starts on').set_value('Sunday').run()
    assert not app.exception
    assert load_preferences(tmp_path).week_start=='Sunday'
    reopened=AppTest.from_string(script).run()
    assert by_label(reopened.get('button_group'),'Week starts on').value=='Sunday'


@pytest.mark.parametrize('saved', [False, True])
def test_replayed_week_start_does_not_write_preferences(tmp_path, monkeypatch, saved):
    from portfolio_app.interface.shared import calendar_ui

    if saved:
        save_preferences(tmp_path, 'Sunday', None)
    preferences = load_preferences(tmp_path)
    state = {}
    monkeypatch.setattr(calendar_ui.st, 'session_state', state)

    def replay_selection(*args, key, default, on_change, **kwargs):
        state[key] = default
        on_change()

    monkeypatch.setattr(calendar_ui.st, 'segmented_control', replay_selection)
    calendar_ui.week_start_control(tmp_path, preferences)
    assert load_preferences(tmp_path) == preferences
    assert not (tmp_path / '.backups').exists()


def test_invalid_preferences_are_not_overwritten(tmp_path):
    (tmp_path/FILE).write_text('broken')
    with pytest.raises(DataError,match='display preferences'):
        load_preferences(tmp_path)
    assert (tmp_path/FILE).read_text()=='broken'


def test_overview_choice_preserves_calendar_and_calendar_preserves_overview(tmp_path):
    save_preferences(tmp_path, 'Sunday', None)
    save_overview_view(tmp_path, 'Allocation')
    saved = load_preferences(tmp_path)
    assert saved.week_start == 'Sunday' and saved.overview_view == 'Allocation'
    save_preferences(tmp_path, 'Monday', saved.revision)
    assert load_preferences(tmp_path).overview_view == 'Allocation'
    before = (tmp_path/FILE).read_bytes()
    save_overview_view(tmp_path, 'Allocation')
    assert (tmp_path/FILE).read_bytes() == before
    with pytest.raises(DataError, match='Overview'):
        save_overview_view(tmp_path, 'Unsupported')
    assert (tmp_path/FILE).read_bytes() == before


def test_metric_selections_are_workspace_scoped_and_preserved_by_other_settings(tmp_path):
    from portfolio_app.workspace.display_preferences import save_allocation_view, save_position_metrics

    first, other = tmp_path / 'first', tmp_path / 'other'
    save_preferences(first, 'Sunday', None)
    save_position_metrics(first, 'Risk', [])
    save_position_metrics(first, 'Valuation', ['forward_pe'])
    save_overview_view(first, 'Analytics')
    save_allocation_view(first, 'All investments')
    prefs = load_preferences(first)
    assert prefs.position_metrics == {'Risk': [], 'Valuation': ['forward_pe']}
    assert (prefs.week_start, prefs.overview_view, prefs.allocation_view) == ('Sunday', 'Analytics', 'All investments')
    assert load_preferences(other).position_metrics == {} and not other.exists()


def test_metric_defaults_stale_ids_and_explicit_empty_do_not_rewrite_preferences(tmp_path):
    raw = {'version': 1, 'week_start': 'Monday', 'position_metrics': {
        'Valuation': ['retired', 'forward_pe', 'forward_pe'], 'Risk': [], 'Income & fees': ['retired']}}
    path = tmp_path / FILE
    path.write_text(json.dumps(raw))
    prefs = load_preferences(tmp_path)
    assert prefs.visible_metrics('Valuation', ['forward_pe'], ['trailing_pe']) == ['forward_pe']
    assert prefs.visible_metrics('Risk', ['beta'], ['beta']) == []
    assert prefs.visible_metrics('Income & fees', ['fee'], ['fee']) == ['fee']
    assert path.read_text() == json.dumps(raw)


def test_minimum_purchase_is_scoped_to_workspace_and_currency(tmp_path):
    from portfolio_app.workspace.display_preferences import save_minimum_purchase

    first, other = tmp_path / 'first', tmp_path / 'other'
    save_minimum_purchase(first, 'EUR', 75.5)
    save_minimum_purchase(first, 'USD', 35)
    assert type(load_preferences(first).minimum_purchases['USD']) is float
    save_preferences(first, 'Sunday', load_preferences(first).revision)
    prefs = load_preferences(first)
    assert prefs.minimum_purchases == {'EUR': 75.5, 'USD': 35.}
    assert load_preferences(other).minimum_purchases == {}
    for amount in (float('nan'), float('inf'), -.01, 0., .125, True):
        with pytest.raises(DataError):
            save_minimum_purchase(first, 'EUR', amount)
    assert load_preferences(first) == prefs


def test_invalid_minimum_leaves_other_preferences_available(tmp_path):
    path = tmp_path / FILE
    path.write_text(json.dumps({'version': 1, 'week_start': 'Sunday',
                               'minimum_purchases': {'EUR': 55, 'USD': 'unknown', 'GBP': 1.125}}))
    preferences = load_preferences(tmp_path)
    assert preferences.week_start == 'Sunday'
    assert preferences.minimum_purchases == {'EUR': 55.}
