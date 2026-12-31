"""Anonymous Eurex website delayed quotes; no orders, user credentials or postings.

The public widget's session token is used only in memory. The protocol and
normalization are isolated here because this website is not a guaranteed API.
"""
from datetime import date, timedelta
from decimal import Decimal
import json
import logging
import re
from time import monotonic
from urllib.parse import urlencode

from websockets.sync.client import reconnect
from websockets.exceptions import WebSocketException

from portfolio_app.derivatives.derivative_market import _known_product, _rows, download, statistics, statistics_request
from portfolio_app.market.acquisition import (
    Capability, Coverage, Failure, Unavailable, reject_response, status_failure, wire_timeout,
)
from portfolio_app.market.feeds import EUREX_WIDGET, public_feeds
from portfolio_app.market.provider_json import decode_json
from portfolio_app.derivatives.derivative_types import PriceObservation, decimal
from portfolio_app.derivatives.futures_clock import business_date, instant, utc_now
from portfolio_app.portfolio.holdings import DataError

HOST = 'eurex-api.factsetdigitalsolutions.com'


class _SingleOrigin(reconnect):
    """Used once as a context manager. No redirects, retries or token logging."""
    def process_redirect(self, exc):
        return exc


def _check_status(reply, *, unrelated=False):
    """Keep refusals and rate limits effective across the entire session."""
    if 'status_code' not in reply:
        return False
    field = reply['status_code']
    if not isinstance(field, dict) or type(field.get('value')) not in (int, str):
        raise DataError('Invalid public quote response status.')
    status = field['value']
    if type(status) is int and status == 200:
        return True
    if isinstance(status, str) and re.fullmatch('[0-9]{3}', status):
        status = int(status)
    if not unrelated or status_failure(status, None, utc_now()).reason in {Failure.DENIED, Failure.LIMITED}:
        reject_response(status)
    return False


class WebsiteSession:
    """Bounded, non-streaming reads using the public widget's own protocol."""
    def __init__(self, token):
        if not isinstance(token, str) or not 1 <= len(token) <= 16_384:
            raise DataError('Invalid public quote session.')
        self.token = token
        self.connection = None
        self.job = 0

    def __enter__(self):
        self._session = _SingleOrigin('wss://' + HOST + '/ws',
            subprotocols=['v2.ws-jsjson.mdgms.com'], origin='https://www.eurex.com',
            open_timeout=wire_timeout(10), close_timeout=2, max_size=2**20,
            logger=logging.Logger('public-quote-session', logging.CRITICAL + 1))
        try:
            self.connection = self._session.__enter__()
            remaining = wire_timeout(10)
            self.connection.send(json.dumps(dict(Message='AuthenticationByTokenRequest', Version=1,
                token={'value': {'b64': self.token}}, software='Portfolio public delayed quotes', os='',
                feature_flags_wanted={'value': 0}, maximum_idle_interval=60000000,
                maximum_receivable_message_size=1048576, flags=0,
                cache_authentication_salt={'value': []},
                cache_authentication_encrypted_secret={'encrypted_secret': []})))
            self.token = ''
            reply = decode_json(self.connection.recv(timeout=remaining))
            _check_status(reply)
            if reply.get('Message') != 'Foundation::AuthenticationByTokenResponse':
                raise DataError('Public quote session is unavailable.')
            return self
        except BaseException:
            self.__exit__(None, None, None)
            raise

    def __exit__(self, *exc):
        self.token = ''
        if self.connection is not None:
            self.connection = None
            self._session.__exit__(*exc)

    def get(self, path, **params):
        deadline = monotonic() + wire_timeout(10)
        self.job += 1
        self.connection.send(json.dumps(dict(Message='HighLevelRequest', Version=3,
            header=dict(dataset={'id_dataset': 0}, id_job=self.job, flags_r2=0,
                resend_counter=0, timeout=6000,
                authentication_identifiers={'id_application': -2, 'id_user': -2},
                cache_key={'value': []}, previous_response_hash={'value': []},
                tracing={'value': {'value': ''}}),
            accept='application/json', content_type='application/json', body={'value': []},
            query=urlencode(params), path='/api/v3/' + path, method={'value': 1})))
        for _ in range(12):
            remaining = deadline - monotonic()
            if remaining <= 0:
                break
            raw = decode_json(self.connection.recv(timeout=remaining))
            header = raw.get('header')
            job = header.get('id_job') if isinstance(header, dict) else None
            unrelated = type(job) is int and job > 0 and job != self.job
            ok = _check_status(raw, unrelated=unrelated)
            if unrelated:
                continue
            if raw.get('Message') == 'Foundation::ErrorResponse':
                raise DataError('Public quote request failed; saved prices are retained.')
            if type(job) is not int or job != self.job:
                continue
            if not ok:
                raise DataError('Missing public quote response status.')
            result = decode_json(raw['body']['value'])
            return result['data']
        raise DataError('Public quote response timed out.')


def monthly_notation(listing, contract):
    """The quote vendor labels MSCI by settlement date, statistics by last trade.

    Only a unique monthly series with the same year/month can bridge those two
    labels, after the canonical exact expiry was verified in Eurex statistics.
    Daily/flexible/rolling contracts never qualify.
    """
    candidates = [row for row in listing['contracts']
                  if row.get('idMaturityInterval') == 1
                  and row.get('dateMaturity', '')[:7] == contract.expiry[:7]]
    if len(candidates) != 1:
        raise DataError('Exact monthly quote series is missing or ambiguous.')
    return str(candidates[0]['idNotation'])


def _quote_kind(raw, settlement, stamp):
    volumes = (raw['latest'].get('tradingVolume'), raw['accumulated'].get('tradingVolume'))
    if any(v is not None and (type(v) not in (int, float) or not 0 <= v < float('inf')) for v in volumes):
        raise ValueError('Invalid trading volume')
    if all(volumes):
        return 'mark'
    # The widget can report a settlement as its last price. The contract
    # listing also carries an undated settlement price, which can be older.
    if (settlement.get('time') and settlement.get('price') is not None
            and instant(settlement['time']) == stamp
            and decimal(settlement['price']) == decimal(raw['latest']['price'])):
        return 'provisional_settlement'
    return 'indicative'


def quote_terms(contract):
    """Canonical identity for a delayed quote, beyond exchange/product/expiry."""
    product = _known_product(contract)
    return {
        'contract': contract.id, 'product_isin': product.product_isin,
        'currency': product.currency, 'multiplier': str(product.multiplier),
        'tick': str(product.tick), 'return_convention': product.return_convention,
        'last_trade_date': contract.last_trade_date or contract.expiry,
        'final_settlement_date': contract.final_settlement_date or contract.expiry,
    }


def parse_quote(contract, notation, metadata, raw, *, now=None):
    now = now or utc_now()
    product = _known_product(contract)
    try:
        series = metadata['class']
        lifecycle = metadata['lifeCycle']
        expiry = date.fromisoformat(contract.expiry)
        unit = metadata['settlement']['valueUnit']
        if (contract.return_convention != product.return_convention
                or series['isin'] != product.product_isin or series['symbol'] != product.product
                or metadata['market']['name'] != 'Eurex'
                or Decimal(str(metadata['contractSize'])) != contract.multiplier
                or unit['code'] != contract.currency
                or lifecycle['maturity']['interval'] != 'monthly'
                or lifecycle['expiration'] != {'month': expiry.month, 'year': expiry.year}
                or metadata['normalizedSymbol'] != f'{product.product}/{expiry:%y%m}'
                or str(metadata['sourceIdentifier']) != notation
                or str(raw['sourceIdentifier']) != notation or str(raw['idNotation']) != notation
                or raw['currency']['id'] != unit['id']
                or raw['market']['id'] != metadata['market']['id']):
            raise ValueError('Quote identity differs from the exact contract')
        if raw['quality'] != 'DLY':
            raise ValueError('Unverified price quality')
        stamp = instant(raw['latest']['time'])
        if stamp > now + timedelta(seconds=5):
            raise ValueError('Quote time is in the future')
        if business_date(stamp).isoformat() > (contract.last_trade_date or contract.expiry):
            raise ValueError('Quote follows the last trading day')
        kind = _quote_kind(raw, metadata['settlement'], stamp)
        return PriceObservation(contract.id, business_date(stamp).isoformat(), raw['latest']['price'],
            kind=kind, source=product.source, observed_at=now.isoformat(),
            quote_at=stamp.isoformat(), delay_minutes=15)
    except (KeyError, TypeError, ValueError, AttributeError, ArithmeticError) as exc:
        raise DataError(f'Cannot verify exact-contract quote: {exc}') from exc


def _read_quote(contract, fetch, session, now):
    product = _known_product(contract)
    try:
        html = fetch(product.source)
        settings = [decode_json(value) for value in re.findall(
            r'<script\b[^>]*data-product="' + re.escape(product.statistics_id) + r'"[^>]*>(.*?)</script>', html, re.S)]
        settings = [s for s in settings if s.get('isin') == product.product_isin and s.get('factsetHostUrl') == HOST]
        if len(settings) != 1:
            raise ValueError('Public quote configuration is missing or ambiguous')
        day, _ = statistics_request(html, product)
        rows = _rows(statistics(product, day, fetch).require(), product, day)
        exact = [r for r in rows if r.get('contractType') == 'M' and r.get('date') == contract.expiry.replace('-', '')]
        monthly = [r for r in rows if r.get('contractType') == 'M' and r.get('date', '')[:6] == contract.expiry.replace('-', '')[:6]]
        if len(exact) != 1 or len(monthly) != 1:
            raise ValueError('Canonical exact monthly expiry could not be verified')
        with session(settings[0]['connectionToken']) as client:
            listing = client.get('customer/contract/get', isin=product.product_isin,
                                 zeroValues='true', _paginationOffset=0, _paginationLimit=500)
            if len(listing['contracts']) >= 500:
                raise ValueError('Quote listing is incomplete')
            notation = monthly_notation(listing, contract)
            identity = dict(identifier=notation, identifierType='idNotation')
            metadata = client.get('future/get', **identity)
            raw = client.get('customer/prices/get', **identity)
        return parse_quote(contract, notation, metadata, raw, now=now)
    except (OSError, WebSocketException):
        # Let the gateway inspect HTTP status codes before discarding details.
        raise
    except (KeyError, ValueError, TypeError, AttributeError) as exc:
        if isinstance(exc, Unavailable):
            raise
        raise DataError('Free delayed quotes unavailable. Previous dated prices are retained.') from None


def fetch_quote(contract, *, fetch=download, session=WebsiteSession, now=None):
    terms = quote_terms(contract)
    now = now or utc_now()
    if business_date(now).isoformat() > terms['last_trade_date']:
        raise DataError('Contract no longer trades. Retain its historical valuation.')
    if fetch is not download or session is not WebsiteSession:
        # Injected transports must never populate the public feed.
        return _read_quote(contract, fetch, session, now)
    key = tuple(terms.values())
    result = public_feeds().read(
        Capability.DELAYED, 'EUREX', key, 'delayed monthly contract',
        {EUREX_WIDGET: lambda: _read_quote(contract, fetch, session, now)},
        validate=lambda quote: Coverage(observed=quote.quote_at, currency=contract.currency),
        ttl=30, timeout=50, wire_limit=12, retry=False, size=lambda quote: 1024)
    if result.value is None:
        raise DataError('Free delayed quotes unavailable. Previous dated prices are retained.')
    return result.value
