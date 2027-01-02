"""In-memory source decimals for validating saved holding snapshots across parser releases."""
from dataclasses import dataclass
from functools import cached_property

import pandas as pd

from portfolio_app.portfolio.row_evidence import RowEvidence

ATTRIBUTE = 'holding_csv_summaries'


@dataclass(frozen=True)
class CsvSummary:
    instrument_id: str
    tokens: tuple[str, str, str]
    parsed: tuple[float, float | None, str]
    integer_shares: bool
    integer_price: bool

    @cached_property
    def parser_snapshots(self):
        from portfolio_app.portfolio.legacy_numeric import parser_fingerprints
        return parser_fingerprints(self.tokens, self.integer_shares, self.integer_price)


class CsvSummaries(RowEvidence):
    _marker = 'parsed CSV'


class CostRow(dict):
    """Detached row that keeps its CSV source without adding a serializable field."""
    def __init__(self, values=(), source=None):
        super().__init__(values)
        self.csv_summary = source


def source_for(row):
    if isinstance(row, pd.Series):
        sources = row.attrs.get(ATTRIBUTE)
        if isinstance(sources, CsvSummaries):
            source = sources.get(row.get('position_id', row.name))
            if source is not None and row.get('id') == source.instrument_id:
                return source
        return None
    source = getattr(row, 'csv_summary', None)
    return source if source is not None and row.get('id') == source.instrument_id else None


def cost_records(frame):
    sources = frame.attrs.get(ATTRIBUTE)
    if not isinstance(sources, CsvSummaries) or not {'cost_basis_details', 'purchase_history'}.intersection(frame.columns):
        return frame.to_dict('records')
    records = frame.to_dict('records', into=CostRow)
    for row in records:
        row.csv_summary = sources.get(row.get('position_id'))
    return records
