"""Current precious-metal quotes in USD per troy ounce."""
from dataclasses import replace
from datetime import timedelta

from portfolio_app.market.acquisition import Capability, Coverage, Failure, Unavailable
from portfolio_app.market.feeds import GOLD_API, METALCHARTS, public_feeds
from portfolio_app.market.metal_alternatives import MAX_LIVE_AGE, metalcharts_quote
from portfolio_app.market.provider_json import decode_json
from portfolio_app.market.transport import get_bytes
from portfolio_app.portfolio.physical_assets import METALS
from portfolio_app.market.prices import Quote, parse_time

# Public precious-metal spot in USD per troy ounce, with the provider's observation time.
# Contract: https://gold-api.com/docs and https://gold-api.com/llms.txt
METALS_BY_KEY = {metal.quote_key: metal for metal in METALS.values()}


def parse_spot_quote(payload, symbol):
    if not isinstance(payload, dict) or payload.get('symbol') != symbol or payload.get('currency') != 'USD':
        raise ValueError(f'Spot response must identify {symbol} in USD.')
    # The standard response omits the unit. Reject conflicting metadata if
    # it appears instead of converting grams or an ordinary ounce by guess.
    if (payload.get('unit', 'toz') not in ('toz', 'troy_ounce', 'troy oz', 'troy ounce')
            or payload.get('stale', False) is not False or payload.get('delayed_minutes', 0) != 0
            or 'error' in payload):
        raise ValueError('Expected current USD spot per troy ounce.')
    if isinstance(payload.get('price'), bool):
        raise ValueError('Invalid metal spot price.')
    return Quote(float(payload['price']), 'USD', parse_time(payload['updatedAt']))


def fetch_spot_quote(symbol, *, feeds=None, now=None):
    if symbol not in {metal.symbol for metal in METALS_BY_KEY.values()}:
        raise ValueError('Unsupported precious metal.')
    feeds = feeds or public_feeds()
    now = now or feeds.gateway.now

    def download(url, host):
        return get_bytes(url, hosts={host}, limit=65536, timeout=10, redirects=False,
                         headers={'Accept': 'application/json', 'User-Agent': 'PortfolioBreakdown/0.1'})

    def check(quote):
        # Gold API refreshes upstream every 30 seconds. Its timestamp is
        # upstream retrieval time, not an exchange trade or last close.
        age = now() - quote.observed_at
        if quote.currency != 'USD' or not -timedelta(minutes=1) <= age <= MAX_LIVE_AGE:
            raise ValueError('Unexpected spot quote currency or observation time.')
        return Coverage(quote.observed_at.isoformat(), quote.currency)

    def compare(source, quote, key, prior):
        if key != (symbol, symbol):
            return False
        old = prior.value
        if (quote.observed_at < old.observed_at or quote.observed_at == old.observed_at
                and quote.price != old.price and source.id != prior.source.provider):
            raise Unavailable(Failure.CONFLICT)
        return quote.observed_at > old.observed_at

    loaders = {GOLD_API: lambda: parse_spot_quote(decode_json(
        download(f'https://api.gold-api.com/price/{symbol}', 'api.gold-api.com')), symbol)}
    if symbol == 'XAU':
        loaders[METALCHARTS] = lambda: metalcharts_quote(
            symbol, fetch=lambda url: download(url, 'api.metalcharts.org'), now=now())
    result = feeds.read(
        Capability.METAL, symbol, symbol, 'USD per troy ounce', loaders,
        validate=check, ttl=60, size=lambda quote: 512, compare=compare)
    return replace(result.require(), source=result.source)


class SpotMetalProvider:
    """Route metal quotes by identity and delegate listings and FX."""
    def __init__(self, market_provider):
        self.market_provider = market_provider

    def price(self, key):
        metal = METALS_BY_KEY.get(key)
        return fetch_spot_quote(metal.symbol) if metal else self.market_provider.price(key)

    def fx(self, currency):
        return self.market_provider.fx(currency)
