"""A returned statement must arrive intact even if its old UI message expired."""
from portfolio_app.interface.shared import list_ui


def test_remounted_statement_has_fresh_payload_after_selection(monkeypatch):
    state = {}
    registration = {}
    opened = []
    monkeypatch.setattr(list_ui.st, 'session_state', state)
    monkeypatch.setattr(list_ui.st.components.v2, 'component', lambda *args, **kwargs: registration.update)

    def mount():
        list_ui.render_list([{'id': 'deposit', 'Amount': 60}], [list_ui.ListColumn('Amount', 'Amount')],
                            key='statement', context='account', title='Statement', revision='journal-revision',
                            select_row=True, on_open=opened.append)
        return registration['data']

    first = mount()
    event = dict(id='deposit', action='details', context='account', revision='journal-revision', selectedAt=10)
    state['statement'] = {'open': event}
    registration['on_open_change']()
    assert opened == [event]
    del state['statement']  # Streamlit unmounts the list in transaction details.
    returned = mount()
    assert returned != first  # Streamlit hashes the component payload for its browser cache.
    assert returned['rows'] == first['rows'] and returned['revision'] == first['revision']
    assert mount() == returned  # A regular redraw can reuse the cached table.
    state['statement'] = {'open': event}
    registration['on_open_change']()
    assert opened == [event]
