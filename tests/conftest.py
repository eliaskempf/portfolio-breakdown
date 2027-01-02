from datetime import datetime, timezone
from threading import Event

import pytest

from synthetic_sample import create_sample_data
from portfolio_app.portfolio.holdings import load_holdings
from portfolio_app.market.prices import PriceService, StaticProvider
from portfolio_app.exposure.taxonomy import load_classifications
from portfolio_app.portfolio.valuation import value_holdings


_OUTBOUND = pytest.StashKey[Event]()
_BROWSER_POOL = pytest.StashKey()
_NETWORK_FAILURE = 'Synthetic test attempted external network access.'


@pytest.fixture
def freeze_stat(monkeypatch):
    """Simulate a rapid write that leaves file or directory metadata unchanged."""
    def freeze(target):
        original = type(target).stat
        before = target.stat()

        def stat(path, **kwargs):
            return before if path == target else original(path, **kwargs)

        monkeypatch.setattr(type(target), 'stat', stat)
    return freeze


def pytest_configure(config):
    from browser_guard.synthetic_network import guard_native, guard_release_checks, guard_sockets
    attempted = config.stash[_OUTBOUND] = Event()
    config.add_cleanup(guard_sockets(attempted.set))
    config.add_cleanup(guard_native(attempted.set))
    config.add_cleanup(guard_release_checks())


@pytest.fixture
def sparse_curve(monkeypatch):
    """Rate/option unit fixtures model only the days needed for a comparison.

    Leave holidays, premature publications and maturity checks in effect.
    test_curve_mirror exercises the actual complete yearly schedule.
    """
    from portfolio_app.market.acquisition import Failure, Unavailable
    from portfolio_app.market.us_publications import check_curve_dates

    def selected(days, year, now):
        try:
            check_curve_dates(days, year, now)
        except Unavailable as exc:
            if exc.reason != Failure.INCOMPLETE:
                raise

    monkeypatch.setattr('portfolio_app.market.rate_feeds.check_curve_dates', selected)


@pytest.fixture(autouse=True)
def preserve_process_main_module(monkeypatch):
    # AppTest replaces __main__ with its temporary application script. Restore
    # pytest's entrypoint so later multiprocessing spawn tests can import it.
    import sys
    monkeypatch.setitem(sys.modules, '__main__', sys.modules['__main__'])


@pytest.fixture(autouse=True)
def isolated_application_paths(tmp_path, monkeypatch):
    from collections import OrderedDict
    from weakref import WeakValueDictionary
    from portfolio_app.market import service

    # Each synthetic installation has independent provider sessions and quotas.
    monkeypatch.setattr(service, '_ADMISSION', service._new_admission())
    monkeypatch.setattr(service, '_markets', OrderedDict())
    monkeypatch.setattr(service, '_active_readers', WeakValueDictionary())
    monkeypatch.setenv('PORTFOLIO_STATE_DIR', str(tmp_path / 'app-state'))
    monkeypatch.setattr('portfolio_app.settings.user_data_path', lambda *a, **kw: tmp_path / 'data')


def pytest_sessionfinish(session, exitstatus):
    # A worker can finish after the final test's teardown.
    if session.config.stash[_OUTBOUND].is_set():
        reporter = session.config.pluginmanager.get_plugin('terminalreporter')
        if reporter:
            reporter.write_line(_NETWORK_FAILURE)
        if not session.exitstatus:
            session.exitstatus = 1
    # Browser CI must not turn missing Playwright or missing browsers into green skips.
    import os
    if os.environ.get('PORTFOLIO_REQUIRE_BROWSER') == '1':
        reporter = session.config.pluginmanager.get_plugin('terminalreporter')
        skipped_browsers = reporter and any(
            report.nodeid.split('::', 1)[0].endswith('browser.py')
            for report in reporter.stats.get('skipped', [])
        )
        # POSIX-only lifecycle tests legitimately skip on Windows. Browser
        # test/module skips must still fail the required-browser job.
        if skipped_browsers or session.testscollected == 0:
            session.exitstatus = 1


@pytest.fixture(autouse=True)
def stateful_layout_test_support(monkeypatch):
    # Streamlit's AppTest does not serialize stateful layout widget state.
    # Supply the same value the browser sends, without changing app behavior.
    from streamlit.testing.v1.element_tree import ElementTree
    from streamlit.proto.WidgetStates_pb2 import WidgetState
    original = ElementTree.get_widget_states
    def states(tree):
        result = original(tree)
        for node in tree:
            if node.type == 'tab_container' and node.proto.tab_container.id:
                identity = node.proto.tab_container.id
                result.widgets.append(WidgetState(id=identity, string_value=tree.session_state[identity]))
            elif node.type == 'expander' and node.proto.id:
                identity = node.proto.id
                result.widgets.append(WidgetState(id=identity, bool_value=tree.session_state[identity]))
        return result
    monkeypatch.setattr(ElementTree, 'get_widget_states', states)


@pytest.fixture(autouse=True)
def no_background_network(monkeypatch):
    # UI tests use synthetic workspaces even when exercising the live-mode UI.
    # Background refresh is tested separately with injected offline providers.
    from portfolio_app.funds.etf_refresh import coordinator
    monkeypatch.setattr(coordinator, 'schedule', lambda *args, **kwargs: False)
    from portfolio_app.derivatives.settlement_collection import collector
    monkeypatch.setattr(collector, 'schedule', lambda *args, **kwargs: False)
    from portfolio_app.derivatives.futures_quotes import collector as quotes
    monkeypatch.setattr(quotes, 'schedule', lambda *args, **kwargs: False)
    from portfolio_app.derivatives.derivative_market import make_contract
    monkeypatch.setattr('portfolio_app.interface.views.derivatives.contract_maturity_ui.listed_contracts',
        lambda product: tuple(make_contract(product, day) for day in ('2027-03-19','2027-06-18')))


@pytest.fixture
def sample_data_dir(tmp_path):
    # Views persist their selections. Sharing this directory can activate a
    # different set of background readers in a later, unrelated test.
    return create_sample_data(tmp_path / "synthetic-portfolio")


@pytest.fixture
def now():
    return datetime(2026, 9, 5, 12, tzinfo=timezone.utc)


@pytest.fixture
def holdings(sample_data_dir):
    return load_holdings(sample_data_dir / "holdings.csv")


@pytest.fixture
def classifications(sample_data_dir):
    return load_classifications(sample_data_dir / "classifications.yaml")


@pytest.fixture
def service(now, sample_data_dir):
    return PriceService(StaticProvider(sample_data_dir / "demo_prices.json"), now=lambda: now)


@pytest.fixture
def valued(holdings, service):
    return value_holdings(holdings, service)


def _browser_test(item):
    return item.nodeid.split('::')[0].endswith('browser.py')


@pytest.hookimpl(tryfirst=True)
def pytest_runtest_setup(item):
    # Playwright's sync API owns a running asyncio loop until stop().
    # Return the test thread before ordinary fixtures or tests need it.
    pool = item.config.stash.get(_BROWSER_POOL, None)
    if pool is not None and pool.runner is not None and not _browser_test(item):
        pool.close()


@pytest.fixture(scope='session')
def browser_pool(request):
    from browser_runtime import BrowserPool
    pool = request.config.stash[_BROWSER_POOL] = BrowserPool()
    yield pool
    pool.close()


@pytest.fixture(autouse=True)
def browser_diagnostics(request):
    import os
    if not _browser_test(request.node):
        yield
        return
    from browser_runtime import Evidence, OWNER
    owner = Evidence(request.node.nodeid, os.environ.get('PORTFOLIO_BROWSER_EVIDENCE'))
    owner.pool = request.getfixturevalue('browser_pool')
    request.node.browser_evidence = owner
    token = OWNER.set(owner)
    yield
    OWNER.reset(token)


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    report = outcome.get_result()
    attempted = item.config.stash.get(_OUTBOUND, None)
    if report.when == 'teardown' and attempted is not None and attempted.is_set():
        attempted.clear()
        if not report.failed:
            report.outcome = 'failed'
            report.longrepr = _NETWORK_FAILURE
    owner = getattr(item, 'browser_evidence', None)
    if owner is None:
        return
    try:
        if report.failed:
            owner.failures.append(dict(phase=report.when, error=str(report.longrepr)))
            owner.capture()
        if report.when == 'teardown':
            owner.close()
    except Exception as exc:
        # Preserve the original assertion/setup/teardown failure.
        import warnings
        warnings.warn(f'Could not retain synthetic browser evidence: {exc}')
    finally:
        # Optional evidence capture must never mask a network attempt.
        if (report.when == 'teardown' and not report.failed
                and (owner.network_failure or owner.network_marker.exists())):
            from browser_runtime import NETWORK_FAILURE
            report.outcome = 'failed'
            report.longrepr = NETWORK_FAILURE
