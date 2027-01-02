"""Venue choices only for verified outright contracts with distinct execution ticks."""

import streamlit as st

from portfolio_app.derivatives.eurex_catalog import ProductDefinition, execution_terms
from portfolio_app.interface.shared.language import format_message, tr


def method_label(method):
    if method == 'order_book':
        return tr('Order book')
    if method == 'trade_entry':
        return tr('T7 Trade Entry')
    return tr('Not recorded')


def method_input(contract, key, *, label=None, saved=None):
    spec = contract if isinstance(contract, ProductDefinition) else execution_terms(contract)
    if not spec or spec.trade_entry_tick is None:
        return ''
    labels = {
        method: format_message('{method} · {tick} pt', method=method_label(method), tick=tick)
        for method, tick in [('order_book', spec.tick), ('trade_entry', spec.trade_entry_tick)]
    }
    if saved == '':
        labels[''] = method_label('')
    return st.segmented_control(
        label or tr('Execution method'), list(labels), format_func=labels.get,
        default='order_book' if saved is None else saved, required=True, key=key,
        help=tr('Choose the method on your trade confirmation. The increment applies to outright fills only.'),
    )


def index_terms(spec):
    return format_message('{code} · {currency} net total return', code=spec.index_code, currency=spec.currency)
