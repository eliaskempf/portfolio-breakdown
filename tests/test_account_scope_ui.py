"""Synthetic account identities shared by risk and market-backed tax review."""
from dataclasses import replace

import pandas as pd
from streamlit.testing.v1 import AppTest

from portfolio_app.ledger.account_journal import Account, HoldingLink
from portfolio_app.taxes.tax_service import candidates
from tax_sample import create_tax_sample
from test_ui import by_label


def broker_journal(journal, names=('Desk', 'Desk')):
    return replace(journal, version=3, accounts=(Account('left', names[0]), Account('right', names[1])),
                   securities=tuple(replace(b, account_id=k) for b, k in
                                    zip(journal.securities, ('left', 'left', 'right'), strict=True)))


def risk_app(directory):
    from pathlib import Path
    import streamlit as st
    from portfolio_app.interface.views.analytics.portfolio_analytics_ui import render_portfolio_analytics

    render_portfolio_analytics(st.session_state.rows, Path(directory), [], journal=st.session_state.journal,
                               future=st.session_state.overlay, portfolio_net_equity=870.)


def capture_risk(monkeypatch, tmp_path, rows, journal, overlay=None):
    import streamlit as st
    from portfolio_app.interface.views.analytics import portfolio_analytics_ui as ui

    def capture(frame, *args, **kwargs):
        st.session_state.requested = tuple(frame.position_id), kwargs
        return None, pd.DataFrame()

    monkeypatch.setattr(ui, 'view_risk', capture)
    monkeypatch.setattr(ui, 'render_risk_dashboard', lambda *args, **kwargs: None)
    monkeypatch.setattr(ui, 'render_benchmark', lambda *_: st.stop())
    app = AppTest.from_function(risk_app, args=(str(tmp_path),))
    app.session_state.rows = rows
    app.session_state.journal = journal
    app.session_state.overlay = overlay
    app.run()
    assert not app.exception
    by_label(app.button, 'Calculate risk').click().run()
    assert not app.exception
    return app


def test_risk_selection_stays_on_the_journal_account_after_a_name_swap(tmp_path, monkeypatch):
    rows, journal = create_tax_sample(tmp_path)
    journal = broker_journal(journal)
    rows['account'] = 'Desk'
    app = capture_risk(monkeypatch, tmp_path, rows, journal)
    positions, request = app.session_state.requested
    assert positions == tuple(rows.position_id) and not request['scoped']
    accounts = by_label(app.pills, 'Accounts')
    assert accounts.options == ['Desk · 1', 'Desk · 2']
    accounts.set_value([('account', 'left')]).run()
    for left, right in [('North', 'South'), ('South', 'North')]:
        app.session_state.journal = broker_journal(journal, (left, right))
        app.session_state.rows = rows.assign(account=[left, left, right])
        app.run()
        assert not app.exception
        positions, request = app.session_state.requested
        assert positions == tuple(rows.position_id[:2])
        assert request['scoped'] and request['portfolio_net_equity'] == 870.
        assert by_label(app.pills, 'Accounts').value == [('account', 'left')]


def test_risk_distinguishes_custody_cash_and_plain_labels(tmp_path, monkeypatch):
    rows, journal = create_tax_sample(tmp_path)
    a, b, c = journal.securities
    journal = replace(journal, version=3, accounts=(Account('left', 'Desk'),),
                      holding_links=(HoldingLink(c.position_id, 'left'),),
                      securities=(replace(a, custody_id='left', account_id='left'),
                                  replace(b, custody_id='other')))
    cash = 'investment-cash:example:cash'
    rows = pd.DataFrame({
        'position_id': [a.position_id, b.position_id, c.position_id, cash, 'plain', 'blank', 'special'],
        'account': ['Desk'] * 5 + ['', 'Futures position · no account assigned'],
        # Unmanaged CSV rows can carry arbitrary extra columns.
        'account_id': ['left'] * 7, 'custody_id': ['other'] * 7,
        'journal_managed': [None, None, None, True, None, None, None], 'shares': [1] * 7})
    app = capture_risk(monkeypatch, tmp_path, rows, journal, overlay='example')
    accounts = by_label(app.pills, 'Accounts')
    assert len(set(accounts.options)) == 7
    assert 'Futures position · no account assigned (System option)' in accounts.options
    for target, positions in [(('account', 'left'), (c.position_id, cash)), (('custody', 'left'), (a.position_id,)),
                              (('custody', 'other'), (b.position_id,)), ('Desk', ('plain',)), ('', ('blank',))]:
        by_label(app.pills, 'Accounts').set_value([target]).run()
        assert not app.exception
        result, request = app.session_state.requested
        assert result == positions and request['scoped'] and request['future'] is None


def tax_app(directory):
    from pathlib import Path
    import streamlit as st
    from portfolio_app.interface.views.taxes.tax_ui import render_taxes

    render_taxes(Path(directory), st.session_state.rows, st.session_state.journal, demo=True)


def tax_review(tmp_path, rows, journal):
    app = AppTest.from_function(tax_app, args=(str(tmp_path),), default_timeout=12)
    app.session_state.rows = rows
    app.session_state.journal = journal
    app.run()
    assert not app.exception
    by_label(app.radio, 'Calculation year').set_value(2025).run()
    assert not app.exception
    return app


def test_tax_selection_uses_stable_broker_keys_and_keeps_allowance_on_rename(tmp_path):
    rows, journal = create_tax_sample(tmp_path)
    journal = broker_journal(journal)
    original = candidates(rows, journal, '2025-12-31')
    required = tuple(c.key for c in original if c.depot == 'left')
    app = tax_review(tmp_path, rows, journal)
    accounts = by_label(app.pills, 'Broker / account')
    assert accounts.options == ['Desk · 1', 'Desk · 2']
    accounts.set_value([('account', 'left')]).run()
    assert app.session_state.tax_selection[-1] == required
    assert by_label(app.metric, 'Vorabpauschale').value == '€354.20'
    allowance = 'Available allowance · 2026 (€)'
    by_label(app.number_input, allowance).set_value(100.).run()
    for left, right in [('North', 'South'), ('South', 'North')]:
        app.session_state.journal = broker_journal(journal, (left, right))
        app.run()
        assert not app.exception and app.session_state.tax_selection[-1] == required
        assert by_label(app.number_input, allowance).value == 100.
        assert all(label.endswith(' · '+left) for label in by_label(app.pills, 'ETFs').options)
    by_label(app.pills, 'Broker / account').set_value([('account', 'right')]).run()
    assert by_label(app.number_input, allowance).value == 0
    assert by_label(app.metric, 'Vorabpauschale').value == '€88.55'


def test_tax_depots_remain_separate_under_one_cash_account(tmp_path):
    rows, journal = create_tax_sample(tmp_path)
    journal = broker_journal(journal)
    a, b, c = journal.securities
    journal = replace(journal, securities=(replace(a, custody_id='one'), replace(b, custody_id='one'),
                                           replace(c, custody_id='two', account_id='left')))
    app = tax_review(tmp_path, rows, journal)
    accounts = by_label(app.pills, 'Broker / account')
    assert accounts.options == ['Desk · 1', 'Desk · 2']
    accounts.set_value([('custody', 'two')]).run()
    expected = [c.key for c in candidates(rows, journal, '2025-12-31') if c.depot == 'two']
    assert len(expected) == 1 and by_label(app.pills, 'ETFs').value == expected
    assert all(label.endswith(' · Desk · 2') for label in by_label(app.pills, 'ETFs').options)

def test_imported_custodies_without_cash_and_blank_account_lookalikes(tmp_path, monkeypatch):
    rows, journal = create_tax_sample(tmp_path)
    a, b, c = journal.securities
    journal = replace(journal, version=3, securities=(replace(a, custody_id='independent'), b, c))
    rows['account'] = ['Unassigned account', '', 'Unassigned account']
    app = capture_risk(monkeypatch, tmp_path, rows, journal)
    accounts = by_label(app.pills, 'Accounts')
    assert len(set(accounts.options)) == 3
    accounts.set_value([('custody', 'independent')]).run()
    assert app.session_state.requested[0] == (a.position_id,)
    app = tax_review(tmp_path, rows, journal)
    accounts = by_label(app.pills, 'Broker / account')
    assert len(set(accounts.options)) == 3
    accounts.set_value(['']).run()
    expected = [item.key for item in candidates(rows, journal, '2025-12-31')
                if item.depot == 'position:'+b.position_id]
    assert len(expected) == 1 and by_label(app.pills, 'ETFs').value == expected
    by_label(app.pills, 'Broker / account').set_value([]).run()
    by_label(app.radio, 'Calculation year').set_value(2026).run()
    assert not app.exception and by_label(app.pills, 'Broker / account').value == []
