"""On-demand price and conversion columns shared by both exposure calculations."""
import pandas as pd
import streamlit as st

from portfolio_app.interface.shared.language import tr
from portfolio_app.interface.shared.quote_sources import (
    describe_price_inputs, describe_rate, describe_source, display_valuation_note,
)
from portfolio_app.portfolio.valuation import valuation_sources


def show_details():
    return st.checkbox(tr('Show price details'), key='exposure_show_price_details',
                       help=tr('Quote timestamps, FX status and valuation notes'))


def _price_source(row, evidence, account):
    if account:
        if row.instrument_type in ('cash', 'liability'):
            return tr('Recorded transactions')
        # A manual entry may carry a free-text note in the source field.
        if row.price_status == 'basis':
            return tr('Recorded transactions')
        if row.price_status == 'manual' or row.price_source == 'Manual':
            inputs = getattr(row, 'option_price_inputs', '')
            if row.instrument_type == 'option' and isinstance(inputs, str) and inputs:
                return tr('Manually set') + ' · ' + describe_price_inputs(inputs)
            return tr('Manually set')
        label = row.price_source if isinstance(row.price_source, str) else ''
        if row.instrument_type == 'option':
            stamp = getattr(row, 'option_retrieved', '')
            if isinstance(stamp, str) and stamp:
                label += ' · ' + tr('Retrieved') + ' ' + stamp
            if row.price_status == 'cached fallback':
                label += ' · ' + tr('Refresh failed')
            elif getattr(row, 'option_inputs_incomplete', False):
                label += ' · ' + tr('Incomplete model inputs')
        return label
    if row.price_status == 'manual' or pd.isna(row.current_price):
        return ''
    return describe_source(evidence.price, status=row.price_status)


def price_columns(table, valued):
    """Add display columns only to the caller's table copy, leaving dimensions intact."""
    def extra(label, values):
        name = tr(label)
        while name in table:
            name += ' '
        table[name] = values
        return name

    account = table.journal_managed.eq(True) if 'journal_managed' in table else pd.Series(False, index=table.index)
    fixed = table.price_status.eq('manual') & ~account
    if fixed.any():
        days = table.get('manual_price_date')
        table.loc[fixed, 'price_observed_at'] = days.loc[fixed] if days is not None else ''
    prices, rates = [], []
    for row, managed in zip(table.itertuples(index=False), account, strict=True):
        evidence = valuation_sources(valued, row.position_id)
        prices.append(_price_source(row, evidence, managed))
        rates.append(describe_rate(evidence, row.fx_status) if pd.notna(row.fx_to_reporting) else '')
    if account.any():
        table.loc[account & table.instrument_type.isin(('cash', 'liability')), 'price_status'] = tr('Recorded transactions')
    if 'valuation_note' in table:
        table['valuation_note'] = table.valuation_note.map(display_valuation_note)
    return ['price_status', extra('Price source', prices), 'price_observed_at', 'price_age_hours',
            'fx_status', extra('Exchange rate source', rates), 'fx_observed_at', 'fx_age_hours',
            'valuation_note']
