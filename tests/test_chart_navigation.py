"""Chart selections can outlive their widget in a pending browser timer."""
from portfolio_app.interface.shared import chart_navigation


def test_remounted_chart_ignores_delivered_selections_and_accepts_a_new_click(monkeypatch):
    state = {}
    registration = {}
    opened = []
    monkeypatch.setattr(chart_navigation.st, 'session_state', state)
    monkeypatch.setattr(chart_navigation.st.components.v2, 'component', lambda *args, **kwargs: registration.update)

    def mount():
        chart_navigation.sync_chart_category('chart', {'root': 'all'}, 'scope',
            positions={'slice': 'p1'}, open_position=opened.append)

    def deliver(**event):
        state[registration['key']] = {'selection': event}
        registration['on_selection_change']()

    mount()
    deliver(id='p1', selectedAt=10)
    assert opened == ['p1']
    del state[registration['key']]
    mount()
    deliver(id='p1', selectedAt=10)
    assert opened == ['p1']
    deliver(node='root', selectedAt=12)
    assert state['scope'] == 'all'
    deliver(id='p1', selectedAt=10)
    assert opened == ['p1']
    deliver(id='p1', selectedAt=13)
    assert opened == ['p1', 'p1']
