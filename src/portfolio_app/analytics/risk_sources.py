"""Source rows for the histories selected by a single risk calculation."""
from dataclasses import dataclass

import pandas as pd

from portfolio_app.market.contracts import FXPair
from portfolio_app.market.conversion import ConversionLeg


@dataclass(frozen=True)
class HistoryInput:
    """Evidence without a copy of the input series or a reference to its cache."""

    symbol: str
    delivery: ConversionLeg
    observed: str
    note: str

    @classmethod
    def from_history(cls, symbol, history, *, inverse=False, factor=1.):
        leg = ConversionLeg.from_history(history, FXPair.from_key(symbol), inverse=inverse, factor=factor)
        last = '' if history.prices.empty else pd.Timestamp(history.prices.index[-1]).date().isoformat()
        return cls(symbol, leg, last, history.note)


def inputs_for(history, symbol):
    return history.inputs or (HistoryInput.from_history(symbol, history),)


def record_history(rows, instrument, role, history, *, member=None, symbol='', note=''):
    """Keep distinct roles even when the benchmark and a position share a symbol."""
    for item in inputs_for(history, symbol or instrument):
        leg = item.delivery
        source = leg.source
        pair = leg.pair
        observation = f'{pair.base}/{pair.target}' if pair else item.symbol
        status = leg.status if item.observed or leg.status == 'pending' else 'unavailable'
        confirmed = leg.confirmed_through or (source.coverage.confirmed_through if source else '')
        if pair:
            operation = 'Divide' if leg.inverse else 'Multiply'
        else:
            operation = f'× {leg.factor:g}' if leg.factor != 1 else ''
        # A failed or stale sibling must not be attributed to an up-to-date input.
        if pair and leg.currency and leg.currency != pair.target:
            status = 'unavailable'
        comments = dict.fromkeys(filter(None, (note, history.selection, item.note)))
        coverage = 'Dates omitted' if history.omitted else ''
        if source and source.coverage.complete is False:
            coverage = 'partial'
        rows.append({
            '_member': member, 'Instrument': instrument, 'Role': role, 'Input': observation, 'Status': status,
            'As of': item.observed, 'Confirmed through': confirmed, 'Retrieved': leg.fetched_at,
            'Currency': leg.currency, 'Operation': operation,
            'Coverage': coverage,
            'Provider': source.provider if source else '', 'Origin': source.origin if source else '',
            'Basis': str(source.basis) if source else '',
            'Fallback': source.fallback.value if source and source.fallback else '',
            'Note': ' '.join(comments),
        })


def source_table(rows, benchmark, result):
    """Disclose rejected inputs separately from histories used in a metric."""
    included = set(result.holdings.index)
    if included:
        included.add(None)  # benchmark
    unique = {}
    for row in rows:
        member = row.pop('_member')
        row['Use'] = ('Excluded' if member in result.excluded else
                      'Included' if member in included else 'Unavailable')
        unique[tuple(row.values())] = row
    table = pd.DataFrame(unique.values())
    table.attrs['benchmark_symbol'] = benchmark
    return table
