"""Attribute each tax input to the observation or assumption used for it."""
from datetime import date

from portfolio_app.interface.shared.language import display_date, tr
from portfolio_app.interface.shared.quote_sources import describe_source
from portfolio_app.portfolio.valuation import valuation_sources
from portfolio_app.taxes.tax_service import PolicyEntry, PolicyOrigin
from portfolio_app.taxes.vorabpauschale import RULES, number

_OLD_HISTORY = 'Yahoo unadjusted market history; ECB reference FX'
_FIXING_LABELS = {'ecb-xml': 'ECB XML', 'ecb-exr': 'ECB EXR', 'frankfurter-ecb': 'Frankfurter',
                  'frankfurter-ecb-basket': 'Frankfurter'}


def merge_market(recorded, fetched):
    """Keep the price, observation day and source together across partial downloads."""
    market = dict(recorded, **{key: value for key, value in fetched.items() if value is not None})
    recorded_fields = []
    for side in ('start', 'end'):
        field, stamp = side + '_price', side + '_date'
        if fetched.get(field) is None and recorded.get(field) is not None:
            recorded_fields.append(field)
            market[stamp] = recorded.get(stamp)
        elif market.get(field) is None:
            market.pop(stamp, None)
    market.pop('source', None)
    market['recorded_fields'] = tuple(recorded_fields)
    market['history_source'] = fetched.get('source')
    return market


def _date(value, display):
    try:
        day = date.fromisoformat(value)
    except (TypeError, ValueError):
        return ''
    return display_date(day) if display else day.isoformat()


def _join(*parts):
    return ' · '.join(filter(None, parts))


def basiszins_source(year):
    """Canonical attribution in both source-inclusive tax exports."""
    return _join('Source: Deutsche Bundesbank', RULES[year].source)


def _label(message, display):
    return tr(message) if display else message


def quote_label(quote):
    status = quote.get('price_status')
    if status == 'manual':
        return 'Imported portfolio price' if quote.get('import_source') == 'snapshot' else 'Manual portfolio price'
    if status == 'cached fallback':
        return 'Saved market price (refresh failed)'
    if status == 'stale':
        return 'Stale market price'
    if status == 'cached':
        return 'Cached market price'
    return 'Latest market price'


def quote_evidence(quote, valued):
    evidence = dict(quote_label=quote_label(quote))
    if quote.get('price_status') != 'manual':
        evidence['quote_source'] = valuation_sources(valued, quote['position_id']).price
    return evidence


def _fixing_credit(fixing, display):
    """Keep the original ECB series and the delivery service distinct."""
    origin = _label('Source: ECB statistics.', display)
    if not fixing:
        return origin
    delivery = fixing['provider']
    if delivery in ('bundesbank-ecb', 'bundesbank-ecb-basket'):
        credit = _label('Source: {source}', display).format(source='Deutsche Bundesbank')
    elif delivery == 'nbb-stat':
        credit = _label('Source: {source}', display).format(source='National Bank of Belgium (NBB.Stat)')
    elif delivery == 'datahub-ecb':
        credit = _join('DataHub Core · Euro Exchange Rates, Daily · Rufus Pollock',
                       'https://datahub.io/core/euro-exchange-rates',
                       'CC BY 4.0 · https://creativecommons.org/licenses/by/4.0/',
                       _label('Selected observations, rates unchanged.', display))
    else:
        credit = _FIXING_LABELS.get(delivery, delivery) if display else ''
    return _join(origin, credit, '' if display else delivery,
                 (_label('Retrieved', display) if display else 'retrieved') + ' ' + fixing['retrieved'],
                 _label('Backup source', display) if fixing.get('fallback') else '')


def observation_source(market, field, *, display=False):
    """Use only the FX dates for this amount. Older records can lack exact fixings."""
    if market.get(field) is None:
        return _label('Unavailable', display)
    if field == 'distributions':
        days = market.get('distribution_dates', ())
    else:
        days = [market.get(field.replace('price', 'date'))]
    if field in market.get('recorded_fields', ()):
        record = market.get('recorded_sources', {}).get(field, {})
        origin = _label('Manually set', display) if record.get('manual') else record.get('origin')
        return _join(_label('Recorded EUR close', display), record.get('listing'), origin, _date(days[0], display))

    source = market.get('price_source') or {}
    legacy = market.get('history_source')
    if source or legacy == _OLD_HISTORY:
        # The old label mentioned ECB even for EUR observations.
        origin = source['origin'] if source else 'Yahoo Finance'
        label = _join(origin, _label('Split-normalized market history and actions', display))
    elif legacy == 'Split-normalized market history and actions':
        label = _label(legacy, display)
    else:
        label = _join(_label('Market history', display), legacy if isinstance(legacy, str) else None)
    label = _join(label, market.get('ticker'))
    currency = market.get('original_currency')
    converted = bool(days and currency and currency != 'EUR')
    fixing = market.get('fixing_source') if converted else None
    if converted:
        label = _join(label, _label('Converted from {currency} to EUR', display).format(currency=currency))
    events = []
    for day in days:
        stamp = _date(day, display)
        if converted:
            reference = market['fixings'].get(day) if fixing else None
            if reference:
                effective = _date(reference['effective'], display)
                stamp = _join(stamp, _label('ECB reference date {day}', display).format(day=effective))
                if (rate := reference.get('units_per_eur')) is not None:
                    stamp = _join(stamp, _label('Divided by {rate} {currency} per EUR', display).format(
                        rate=rate, currency=currency))
            else:
                stamp = _join(stamp, 'ECB' if legacy == _OLD_HISTORY or fixing else '',
                              _label('Reference date unavailable', display))
        events.append(stamp)
    if not display and source:
        label = _join(label, source['provider'], 'retrieved ' + source['retrieved'])
    if fixing or converted and legacy == _OLD_HISTORY:
        label = _join(label, _fixing_credit(fixing, display))
    result = _join(label, ', '.join(events))
    if not display and market.get('error') and (failed := _date(market.get('failed_on'), False)):
        # Source-inclusive exports travel separately from the review dialog.
        # Keep the original retrieval visible. Error text can contain private details.
        return _join(result, 'Saved observation', 'refresh failed ' + failed)
    return result


def current_source(item, market, *, display=False):
    source = describe_source(market['quote_source'], display=display) if 'quote_source' in market else ''
    return _join(_label(market.get('quote_label', 'Latest market price'), display), source,
                 _date(item.quote_date, display))


_REGISTER_CREDIT = 'ESMA FIRDS · derived from ETF classification codes'


def policy_entries(market):
    if market.get('distribution_policy') == 'Conflict':
        return tuple(PolicyEntry(*entry) for entry in market.get('conflicting_sources', ()))
    if market.get('distribution_source'):
        return (PolicyEntry(market['distribution_policy'], market['distribution_verified_on'],
                            market['distribution_source'], market.get('distribution_origin', PolicyOrigin.PROFILE)),)
    return ()


def register_credit(manual, market):
    if manual.get('distribution_mode', 'Automatic') == 'Automatic':
        if any(entry.origin is PolicyOrigin.FIRDS for entry in policy_entries(market)):
            return _REGISTER_CREDIT
    return ''


def _policy_source(manual, market):
    mode = manual.get('distribution_mode', 'Automatic')
    if mode != 'Automatic':
        return _join('Manually set', mode)
    def describe(entry):
        if entry.origin is PolicyOrigin.FEE_OVERRIDE:
            return _join(entry.policy, entry.day, 'Saved fund fee')
        publisher = _REGISTER_CREDIT if entry.origin is PolicyOrigin.FIRDS else ''
        return _join(entry.policy, publisher, entry.day,
                     entry.source if entry.source.startswith('https://') else 'Saved fund profile')
    return ' / '.join(map(describe, policy_entries(market))) or market.get('distribution_policy', 'Unknown')


def _payout_source(manual, market, inputs, forecast):
    # prepare_inputs already resolved policy conflicts and incomplete evidence.
    if inputs.distributions is None:
        return 'Unavailable'
    mode = manual.get('distribution_mode', 'Automatic')
    if mode == 'Accumulating / no distributions':
        return 'Manually set · Accumulating'
    if mode == 'Automatic' and market.get('distribution_policy') == 'Accumulating':
        if manual.get('payout_override') not in ('', None):
            return 'Manually set'
        return 'Accumulating · payouts €0'
    if (mode == 'Automatic' and manual.get('payout_override') not in ('', None)
            or mode in ('Manual total', 'Distributing') and manual.get('distributions') not in ('', None)):
        source = 'Manually set'
    elif mode == 'Market history' and not market.get('distribution_count'):
        source = 'Zero payouts assumed'
    else:
        source = observation_source(market, 'distributions')
    if forecast and number(manual.get('expected_distributions') or '0'):
        source = _join(source, 'Additional expected payouts · Manually set')
    return source


def export_sources(item, manual, market, inputs, forecast):
    """Canonical CSV values, independent of the UI locale and free of private notes."""
    def price(field):
        if manual.get(field) not in ('', None):
            return 'Manually set'
        if field == 'end_price' and forecast and item.current_price is not None:
            return current_source(item, market)
        return observation_source(market, field)

    exemption = '0% assumed'
    if 'exemption' in manual:
        exemption = 'Manually set'
    elif 'exemption' in market:
        exemption = _join('Teilfreistellung', market['exemption_checked'], market['exemption_source'])
    return {
        'Calculation year': inputs.year, 'Price basis': inputs.basis,
        'Year-start price source': price('start_price'), 'Year-end price source': price('end_price'),
        'Payout source': _payout_source(manual, market, inputs, forecast),
        'Distribution policy source': _policy_source(manual, market),
        'Teilfreistellung source': exemption,
        'Basiszins source': basiszins_source(inputs.year),
    }
