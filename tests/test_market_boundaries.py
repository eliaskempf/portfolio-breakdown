"""Keep network access inside the adapters and explicit non-market services."""
import ast
from importlib.util import resolve_name
from pathlib import Path

from portfolio_app.market.acquisition import Capability
from portfolio_app.market.feeds import POLICIES, public_feeds
from portfolio_app.market.service import _LISTED, market_for


def imported_names(path, package):
    parent = '.'.join((package.name, *path.relative_to(package).parent.parts))
    for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
        if isinstance(node, ast.Import):
            yield from (name.name for name in node.names)
        elif isinstance(node, ast.ImportFrom):
            module = resolve_name('.' * node.level + (node.module or ''), parent)
            yield from (f'{module}.{name.name}' for name in node.names)


def test_sdk_and_transport_imports_stay_with_their_owners():
    # Keep these exceptions narrow. In particular, rendering and calculation
    # code must obtain observations via its service, never an HTTP client.
    package = Path(__file__).parents[1] / 'src/portfolio_app'
    updates = {'runtime/launcher.py', 'runtime/updates.py', 'runtime/windows_update.py'}
    owners = {
        'yfinance': {'market/yahoo.py'},
        'curl_cffi': {'market/yahoo.py'},
        'websockets': {'derivatives/eurex_quotes.py'},
        'http.client': {'derivatives/margin_sources.py', *updates},
        'urllib.request': {'market/transport.py', *updates},
        'socket': {'runtime/launcher.py'},
        'requests': set(), 'httpx': set(), 'aiohttp': set(), 'urllib3': set(),
        'portfolio_app.market.transport': {
            'market/yahoo.py', 'market/instruments.py', 'market/openfigi.py', 'market/fixings.py',
            'market/rate_feeds.py', 'market/metal_prices.py', 'taxes/firds.py', 'funds/issuer_data.py',
            'derivatives/derivative_market.py', 'derivatives/contract_margin.py',
            'derivatives/margin_sources.py', 'studies/futures_reference.py',
        },
        'portfolio_app.market.yahoo.YahooAdapter': {'market/service.py'},
    }
    for path in package.rglob('*.py'):
        for name in imported_names(path, package):
            for module, allowed in owners.items():
                if name == module or name.startswith(module + '.'):
                    assert path.relative_to(package).as_posix() in allowed, (path, name)


def test_every_capability_has_one_policy_owner_and_consistent_provider_metadata():
    listed = set(_LISTED)
    public = {cap for cap, variant in POLICIES}
    assert listed.isdisjoint(public)
    assert listed | public == set(Capability) - {Capability.ACCOUNT}
    routes = [*_LISTED.values(), *(p.active + p.candidates for p in POLICIES.values())]
    sources = {}
    for route in routes:
        assert route and len({s.id for s in route}) == len(route)
        for source in route:
            assert source.id and source.origin
            assert sources.setdefault(source.id, source) == source


def test_separate_workspaces_share_quota_and_publications_only(tmp_path):
    a = market_for(tmp_path / 'a').gateway
    b = market_for(tmp_path / 'b').gateway
    public = public_feeds().gateway
    assert a is market_for(tmp_path / 'a' / '.').gateway
    assert len({a, b, public}) == 3
    assert a.admission is b.admission is public.admission
