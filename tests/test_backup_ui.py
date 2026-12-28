"""Recovery controls stay accessible when saved portfolio inputs are damaged."""
import pytest
from streamlit.testing.v1 import AppTest

from portfolio_app.demo_data.demo import create_demo_data


@pytest.mark.parametrize('broken', ['portfolio.yaml', 'holdings.csv'])
def test_recovery_controls_survive_input_errors(tmp_path, broken):
    directory = create_demo_data(tmp_path / 'invented')
    (directory / broken).write_text('deliberately invalid synthetic input')
    app = AppTest.from_string(f'''
from pathlib import Path
from portfolio_app.interface.ui import render_app
from portfolio_app.market.prices import PriceService, StaticProvider
root = Path({str(directory)!r})
render_app(root, managed=True, price_service=PriceService(StaticProvider(root / 'demo_prices.json')))
''').run()
    assert not app.exception
    assert app.error
    assert not app.button(key='recover_folder').disabled
    app.button(key='recover_backup').click().run()
    assert not app.exception
    assert next(b for b in app.button if b.label == 'Cancel restore')


def test_demo_explains_where_backups_are_available(tmp_path):
    directory = create_demo_data(tmp_path / 'invented')
    app = AppTest.from_string(f'''
from pathlib import Path
from portfolio_app.interface.ui import render_app
render_app(Path({str(directory)!r}), demo=True)
''').run()
    assert not app.exception
    assert not {'Create backup', 'Restore backup'} & {button.label for button in app.button}
    next(b for b in app.button if b.label == 'Settings').click().run()
    assert any('Backups are available in personal portfolios' in caption.value for caption in app.caption)


def test_direct_streamlit_exposes_only_supported_workspace_operations(tmp_path):
    directory = create_demo_data(tmp_path / 'invented')
    app = AppTest.from_string(f"""
from pathlib import Path
from portfolio_app.interface.ui import render_app
from portfolio_app.market.prices import PriceService, StaticProvider
root = Path({str(directory)!r})
render_app(root, price_service=PriceService(StaticProvider(root / 'demo_prices.json')))
""").run()
    assert not app.exception
    actions = {button.label: button for button in app.button}
    assert not actions['Create backup'].disabled
    assert actions['Restore backup'].disabled
    assert 'Stop application' not in actions
    assert any('desktop shortcut to restore' in caption.value for caption in app.caption)


def test_folder_command_uses_the_active_demo_folder(tmp_path, monkeypatch):
    from portfolio_app.runtime import desktop
    opened = []
    monkeypatch.setattr(desktop, 'open_folder', opened.append)
    demo = create_demo_data(tmp_path / 'invented demo')
    personal = tmp_path / 'invented personal'
    app = AppTest.from_string(f"""
from pathlib import Path
from portfolio_app.interface.ui import render_app
render_app(Path({str(personal)!r}), demo_dir=Path({str(demo)!r}), demo=True)
""").run()
    next(button for button in app.button if button.label == 'Open portfolio folder').click().run()
    assert not app.exception
    assert opened == [demo]
    assert not personal.exists()


def test_portfolio_names_do_not_carry_over_between_dialogs(tmp_path):
    def script(directory):
        from pathlib import Path
        import streamlit as st
        from portfolio_app.interface.views.workspace.portfolio_ui import render_management
        from portfolio_app.workspace.workspace_selection import Selection

        launch = Path(directory)
        st.session_state.setdefault('portfolio_dialog', ('rename', 'My portfolio'))
        render_management(launch, Selection(launch))

    app = AppTest.from_function(script, args=(str(tmp_path),)).run()
    assert not app.exception
    app.session_state[app.text_input[0].key] = 'Synthetic A'
    # A new command can arrive before Streamlit cleans up the previous input.
    for action, key, expected in [('create', None, ''), ('duplicate', 'My portfolio', 'Copy of My portfolio')]:
        app.session_state['portfolio_dialog'] = (action, key)
        app.run()
        assert not app.exception
        assert app.text_input[0].value == expected
