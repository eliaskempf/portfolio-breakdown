"""Compact holding inputs for the position dialog."""
from portfolio_app.interface.shared.language import control_labels, format_message, option_labels, tr
from decimal import Decimal

import pandas as pd
import streamlit as st

from portfolio_app.portfolio.strategic import category_labels
from portfolio_app.portfolio.physical_assets import METALS, WEIGHT_UNITS
from portfolio_app.portfolio.holdings import DataError, metadata_dimensions
from portfolio_app.interface.shared.currency_display import reporting_currency
from portfolio_app.portfolio.portfolio_settings import REPORTING_CURRENCIES
from portfolio_app.portfolio.position_entry import compact_decimal, decimal_input, linked_costs


def physical_pricing(prefix, row, *, unit_locked, columns=None):
    """Keep entered amounts tied to the unit in which the holding is recorded."""
    def clear_unit_amounts():
        for field in ('shares', 'buy_in', 'total_buy_in', 'manual_price', 'trade_quantity', 'trade_price', 'trade_fees'):
            st.session_state.pop(prefix + field, None)
            st.session_state.get('position_draft', {}).pop(prefix + field, None)
        st.session_state[prefix + 'unit_changed'] = True

    methods = {}
    if not unit_locked or row.get('quantity_unit') in WEIGHT_UNITS:
        methods = {f'{metal.name} spot price': source for source, metal in METALS.items()}
    methods['Manual price'] = ''
    initial_source = row.get('price_source', '') if unit_locked else 'gold_spot'

    def change_valuation_method():
        method = st.session_state.get(prefix + 'valuation_method')
        unit = st.session_state.get(prefix + 'quantity_unit')
        if methods.get(method) and unit not in WEIGHT_UNITS:
            unit = 'troy oz'
            clear_unit_amounts()
        if unit:
            st.session_state[prefix + 'quantity_unit'] = unit
            st.session_state.get('position_draft', {})[prefix + 'quantity_unit'] = unit

    method_box, unit_box = columns or st.columns(2)
    method = method_box.selectbox(tr('Valuation method'), list(methods),
        index=list(methods.values()).index(initial_source), disabled=len(methods) == 1,
        help=tr('Choose the spot quote for the metal you hold, or enter a dated manual price per unit.'),
        key=prefix + 'valuation_method', on_change=change_valuation_method)
    price_source = methods[method]

    units = list(WEIGHT_UNITS) if price_source else ['units', *WEIGHT_UNITS]
    saved_unit = row.get('quantity_unit') or units[0]
    if saved_unit not in units:
        units.append(saved_unit)
    unit_help = (f'Enter the fine {METALS[price_source].name.lower()} content. The spot quote excludes dealer premiums.'
                 if price_source else 'Choose a unit or enter your own, such as bottles. Use it for quantity, cost and price.')
    quantity_unit = unit_box.selectbox(tr('Quantity unit'), units, index=units.index(saved_unit),
        disabled=unit_locked, accept_new_options=not price_source and not unit_locked,
        key=prefix + 'quantity_unit', on_change=clear_unit_amounts, help=unit_help)
    if st.session_state.get(prefix + 'unit_changed'):
        st.caption(tr('Unit changed. Re-enter the quantity and prices.'))
    return price_source, (quantity_unit or '').strip()


def optional_number(value) -> float | None:
    return None if value is None or pd.isna(value) or value == "" else float(value)


def _price_label(label, price):
    # Unit, currency and date become required together when a price is entered.
    return format_message('{label} (optional)', label=label) if price is None else label


def manual_price_fields(prefix, row, *, physical=False, quantity_unit=None, columns=None):
    price_box, currency_box, date_box = columns or st.columns(3)
    manual_price = price_box.number_input(tr('Current unit price (optional)') if physical else tr('Manual unit price (optional)'),
        min_value=0., value=optional_number(row.get('manual_price')), key=prefix + 'manual_price',
        help=f'Price for one unit ({quantity_unit}). Leave blank for an unknown value.' if physical else tr('Overrides market quotes. Clear to return to provider pricing.'))
    currency_label = tr('Price currency') if physical else tr('Manual price currency')
    manual_currency = currency_box.text_input(_price_label(currency_label, manual_price), help=tr('Currency of the manually entered current unit price.'),
                                    value=row.get('manual_price_currency') or (reporting_currency() if physical else ''), key=prefix + 'manual_currency')
    if physical:
        from datetime import date
        initial_date = date.fromisoformat(row['manual_price_date']) if row.get('manual_price_date') else date.today()
        manual_date = date_box.date_input(tr('Price date'), value=initial_date, max_value=date.today(), key=prefix + 'manual_date').isoformat()
    else:
        manual_date = date_box.text_input(_price_label(tr('Manual price date'), manual_price),
            placeholder=tr('YYYY-MM-DD'), help=tr('Date the manual price was observed, in year-month-day format.'), value=row.get('manual_price_date', ''), key=prefix + 'manual_date')

    return manual_price, manual_currency, manual_date


def position_allocation(prefix, row, allocation, *, physical, locked=False):
    """Reuse the same row for editable allocations and the destination of an existing buy."""
    account_box, category_column, target_column = st.columns([2, 1, 1], vertical_alignment='bottom')
    account = account_box.text_input(tr('Storage location (optional)') if physical else tr('Account / broker (optional)'),
        value=row.get('account', ''), key=prefix + 'account', disabled=locked,
        help=tr('Optional location or account label. Use separate positions for holdings in different accounts.'))
    bucket = ''
    with category_column:
        if allocation:
            bucket_ids = ['', *sorted(allocation.descendants())]
            bucket_names = control_labels({'': tr('Unassigned')}, category_labels(allocation))
            bucket = st.selectbox(tr('Category (optional)'), bucket_ids, index=bucket_ids.index(row.get('bucket_id', '')),
                key=prefix + 'bucket', disabled=locked, format_func=bucket_names.__getitem__,
                help=tr('Category owning this holding. The position target beside it is a share of this category.'))
        else:
            st.caption(tr('Add categories in Rebalance → Targets.'))
    with target_column:
        target_field = 'within_bucket_target' if allocation else 'target_allocation'
        initial_target = optional_number(row.get(target_field))
        target = st.number_input(tr('Target within category % (optional)') if allocation else tr('Target allocation % (optional)'),
            min_value=0.0, max_value=100.0, value=None if initial_target is None else initial_target * 100,
            key=prefix + 'target', disabled=locked, help=tr('Share of the selected category, not the whole portfolio. Blank means undecided.') if allocation else
            tr('Share of the whole portfolio. Blank means undecided.'))
    return account, bucket, target_field, initial_target, target


def position_metadata(prefix, row, holdings, *, physical, price_source, quantity_unit, ticker,
                      editing, show_sleeve, classification, pricing_box):
    """Keep pricing overrides next to the valuation choice and visible while active."""
    manual_price, manual_currency, manual_date = None, '', ''
    if physical and not price_source:
        manual_price, manual_currency, manual_date = manual_price_fields(
            prefix, row, physical=True, quantity_unit=quantity_unit)
    if not physical:
        pricing = pricing_box if pricing_box is not None else st
        if classification:
            pricing, type_box, exposure_box = st.columns(3)
        # Override prices belong to one quote listing, never to its replacement.
        listing = st.session_state.get(prefix + 'listing')
        price_key = prefix + st.session_state.get(prefix + 'listing_key', listing.ticker) + '_' if listing and ticker == listing.ticker else prefix
        manual_default = optional_number(row.get('manual_price')) is not None or not ticker
        method = pricing.selectbox(tr('Valuation method'), ['Automatic', 'Manual pricing'],
            index=int(manual_default), format_func=option_labels(), key=price_key + 'pricing',
            width=220 if pricing_box is not None else 'stretch')
        if method == 'Manual pricing':
            unit, *prices = st.columns(4)
            manual_price, manual_currency, manual_date = manual_price_fields(price_key, row, columns=prices)
            quantity_unit = unit.text_input(_price_label(tr('Quantity unit'), manual_price),
                help=tr('Required for a manual unit price, e.g. shares or units.'),
                value=quantity_unit, key=price_key + 'quantity_unit')
    short_name = row.get('short_name', '')
    portfolio = row.get('portfolio', '')
    if editing:
        short_name = st.text_input(tr('Short display name (optional)'), value=short_name,
            help=tr('Optional shorter label for charts and lists; the full instrument name is retained.'),
            key=prefix + 'short_name')
    if show_sleeve:
        portfolio = st.text_input(tr('Portfolio / sleeve (optional)'), value=portfolio,
            help=tr('Separate holdings within an account. Use categories for allocation targets.'),
            key=prefix + 'portfolio')
    if physical:
        instrument_type, exposure_kind = 'physical', 'non_equity'
    elif not classification:
        instrument_type = st.session_state.get(prefix + 'instrument_type', row.get('instrument_type', 'unknown'))
        exposure_kind = st.session_state.get(prefix + 'exposure_kind', row.get('exposure_kind', 'unknown'))
    else:
        kinds = ['unknown', 'equity', 'etf', 'etc', 'crypto', 'physical', 'cash', 'other']
        instrument_type = type_box.selectbox(tr('Instrument type'), kinds, help=tr('Legal or product type of the holding, separate from the assets it contains.'), index=kinds.index(row.get('instrument_type')) if row.get('instrument_type') in kinds else 0, key=prefix + 'instrument_type')
        exposure_kinds = ['unknown', 'equity', 'non_equity']
        exposure_kind = exposure_box.selectbox(tr('Underlying exposure'), exposure_kinds, help=tr('Leave mixed or uncertain composition unknown.'),
                                     index=exposure_kinds.index(row.get('exposure_kind')) if row.get('exposure_kind') in exposure_kinds else 0,
                                     format_func=lambda value: {'unknown': 'Unknown / mixed', 'equity': 'Equity', 'non_equity': 'Non-equity'}[value],
                                     key=prefix + 'exposure_kind')
    extras = {}
    for column in metadata_dimensions(holdings) if editing else ():
        if column not in {'portfolio', 'account', 'bucket_id', 'instrument_type', 'exposure_kind'}:
            extras[column] = st.text_input(format_message('{label} (optional)', label=column.replace('_', ' ').title()), help=tr('Optional saved classification or grouping label for this position.'), value=row.get(column, ''), key=prefix + 'extra_' + column)
    return dict(
        short_name=short_name, portfolio=portfolio, instrument_type=instrument_type,
        exposure_kind=exposure_kind, quantity_unit=quantity_unit, price_source=price_source,
        manual_price='' if manual_price is None else manual_price,
        manual_price_currency=manual_currency.upper(), manual_price_date=manual_date, **extras,
    )


def buy_in_currency(prefix, row, *, editing):
    initial = row.get('acquisition_currency', '') if editing else reporting_currency()
    key = prefix + 'currency'
    st.session_state.setdefault(key, initial)
    current = st.session_state[key]
    choices = list(dict.fromkeys([current, *REPORTING_CURRENCIES]))
    return st.selectbox(tr('Buy-in currency'), choices, key=key, accept_new_options=True,
        format_func=lambda value: value or 'Unspecified',
        help=tr('Original currency of purchase costs, including fees. Select or enter a three-letter currency code; foreign costs need a purchase conversion for portfolio gains.')).strip().upper()


def holding_amounts(prefix, row, *, editing, columns=None):
    """Return quantity, average cost, currency and validation errors."""
    initial = {'shares': compact_decimal(row.get('shares')), 'buy_in': compact_decimal(row.get('acquisition_price'))}
    def amount_input(field, text, label, *, optional=False):
        # Existing CSVs can contain exact values outside the entry widget's
        # limits. Keep them when untouched; validate every changed input.
        if editing and text and text == initial[field]:
            return Decimal(text)
        return decimal_input(text, label, optional=optional)

    initial['total_buy_in'] = compact_decimal(linked_costs(
        amount_input('shares', initial['shares'], 'Quantity', optional=True),
        amount_input('buy_in', initial['buy_in'], 'Average', optional=True), 'average')[1])
    for field, value in initial.items():
        st.session_state.setdefault(prefix + field, value)
    st.session_state.setdefault(prefix + 'cost_source', 'average')

    def synchronize(source=None):
        # A browser callback can arrive after save/cancel cleared the dialog.
        if prefix + 'cost_source' not in st.session_state:
            return
        if source:
            st.session_state[prefix + 'cost_source'] = source
        st.session_state[prefix + 'sync_cost'] = True

    # Quantity and cost edits can arrive together. Let all callbacks identify
    # the edited amount before writing the calculated field.
    if st.session_state.pop(prefix + 'sync_cost', False):
        active = st.session_state[prefix + 'cost_source']
        field = 'buy_in' if active == 'average' else 'total_buy_in'
        other = 'total_buy_in' if active == 'average' else 'buy_in'
        try:
            quantity = amount_input('shares', st.session_state[prefix + 'shares'], 'Quantity', optional=True)
            amount = amount_input(field, st.session_state[prefix + field], 'Buy-in', optional=True)
            average, total = linked_costs(quantity, amount, active)
            st.session_state[prefix + other] = compact_decimal(total if active == 'average' else average)
        except DataError:
            st.session_state[prefix + other] = ''

    def clear_cost():
        if prefix + 'cost_source' not in st.session_state:
            return
        st.session_state[prefix + 'buy_in'] = ''
        st.session_state[prefix + 'total_buy_in'] = ''
        st.session_state[prefix + 'cost_source'] = 'average'

    quantity_column, currency_column = columns or st.columns([3, 1])
    with currency_column:
        currency = buy_in_currency(prefix, row, editing=editing)
    errors = []
    quantity_text = quantity_column.text_input(tr('Quantity held (total)'), key=prefix + 'shares',
            placeholder=tr('e.g. 12.5'), on_change=synchronize,
            help=tr('Total units currently held, including fractional units. Zero keeps a planned position. Decimal points or commas are accepted.'))
    try:
        quantity = amount_input('shares', quantity_text, 'Quantity')
    except DataError as exc:
        quantity = None
        if quantity_text:
            st.error(str(exc))
        errors.append(str(exc))
    left, right = st.columns(2)
    with left:
        average_text = st.text_input(tr('Average buy-in per unit (optional)'), key=prefix + 'buy_in',
            placeholder=tr('Unknown'), on_change=synchronize, args=('average',),
            help=tr('Average purchase cost per unit including fees. Editing this recalculates total cost; it stays fixed when quantity changes.'))
    with right:
        total_text = st.text_input(tr('Total buy-in (optional)'), key=prefix + 'total_buy_in',
            placeholder=tr('Unknown'), on_change=synchronize, args=('total',),
            help=tr('Cost of the quantity still held, including purchase fees; not lifetime deposits. Editing this recalculates average cost.'))
    source = st.session_state[prefix + 'cost_source']
    try:
        field, text = ('buy_in', average_text) if source == 'average' else ('total_buy_in', total_text)
        amount = amount_input(field, text, 'Buy-in', optional=True)
        average, _ = linked_costs(quantity, amount, source)
    except DataError as exc:
        average = None
        errors.append(str(exc))
        st.error(str(exc))
    explanation, clear = st.columns([5, 1])
    explanation.caption('Enter either cost; the other updates automatically. ' + ('Average per unit' if source == 'average' else 'Total buy-in') + ' stays fixed when quantity changes.')
    clear.button(tr('Clear buy-in'), help=tr('Remove both cost amounts; the holding remains saved with unknown purchase cost.'), type='tertiary', key='position_clear_cost_' + prefix, on_click=clear_cost)
    return quantity, average, currency, errors
