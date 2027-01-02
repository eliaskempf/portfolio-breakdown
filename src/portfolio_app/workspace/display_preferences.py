"""Revision-checked workspace display preferences, separate from currency changes."""
from dataclasses import dataclass, field, replace
from hashlib import sha256
import json
from math import isclose
from sys import float_info
from pathlib import Path

from portfolio_app.portfolio.holdings import DataError
from portfolio_app.portfolio.portfolio_settings import REPORTING_CURRENCIES
from portfolio_app.workspace.storage import save_document

FILE = 'display-preferences.json'
WEEK_STARTS = ('Monday', 'Sunday')
OVERVIEW_VIEWS = ('Allocation', 'Performance', 'Analytics')
OPTION_CHARTS = ('Holdings', 'Premium', 'Underlying', 'Payoff')


@dataclass(frozen=True)
class DisplayPreferences:
    week_start: str = 'Monday'
    revision: str | None = None
    overview_view: str = ''
    allocation_view: str = 'By category'
    position_metrics: dict[str, list[str]] = field(default_factory=dict)
    minimum_purchases: dict[str, float] = field(default_factory=dict)
    option_charts: dict[str, str] = field(default_factory=dict)

    def visible_metrics(self, view, choices, default):
        saved = self.position_metrics.get(view)
        if saved is None:
            return default
        if not saved:
            return []
        return [metric for metric in dict.fromkeys(saved) if metric in choices] or default


def load_preferences(directory):
    path = Path(directory)/FILE
    try:
        content = path.read_bytes() if path.exists() else None
        if content is None:
            return DisplayPreferences()
        raw = json.loads(content)
        if (raw.get('version') != 1 or raw.get('week_start') not in WEEK_STARTS
                or raw.get('overview_view', '') not in ('', *OVERVIEW_VIEWS)
                or raw.get('allocation_view', 'By category') not in ('By category', 'All investments')):
            raise ValueError
        columns = raw.get('position_metrics', {})
        if not isinstance(columns, dict):
            columns = {}
        metrics = {view: names for view, names in columns.items()
                   if isinstance(names, list) and all(isinstance(name, str) for name in names)}
        saved_minimums = raw.get('minimum_purchases', {})
        if not isinstance(saved_minimums, dict):
            saved_minimums = {}
        minimums = {unit: float(value) for unit, value in saved_minimums.items()
                    if unit in REPORTING_CURRENCIES and _valid_minimum(value)}
        saved_charts = raw.get('option_charts', {})
        charts = ({identity: mode for identity, mode in saved_charts.items() if mode in OPTION_CHARTS}
                  if isinstance(saved_charts, dict) else {})
        return DisplayPreferences(raw['week_start'], sha256(content).hexdigest(), raw.get('overview_view', ''),
                                  raw.get('allocation_view', 'By category'), metrics, minimums, charts)
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        raise DataError('Cannot read display preferences. Restore display-preferences.json from a backup.') from exc


def save_preferences(directory, week_start, expected_revision, *, overview_view=None, allocation_view=None):
    if week_start not in WEEK_STARTS:
        raise DataError('Choose Monday or Sunday.')
    previous = load_preferences(directory)
    if overview_view is None:
        overview_view = previous.overview_view
    if allocation_view is None:
        allocation_view = previous.allocation_view
    if allocation_view not in ('By category', 'All investments'):
        raise DataError('Choose an available allocation view.')
    if overview_view not in ('', *OVERVIEW_VIEWS):
        raise DataError('Choose an available Overview view.')
    updated = replace(previous, week_start=week_start, overview_view=overview_view, allocation_view=allocation_view)
    _write_preferences(directory, updated, expected_revision)


def _write_preferences(directory, preferences, expected_revision):
    document = {'version': 1, 'week_start': preferences.week_start,
                'overview_view': preferences.overview_view, 'allocation_view': preferences.allocation_view}
    if preferences.position_metrics:
        document['position_metrics'] = preferences.position_metrics
    if preferences.option_charts:
        document['option_charts'] = preferences.option_charts
    if preferences.minimum_purchases:
        document['minimum_purchases'] = preferences.minimum_purchases
    save_document(Path(directory)/FILE, json.dumps(document)+'\n', expected_revision)


def save_option_chart(directory, strategy_id, mode):
    if mode not in OPTION_CHARTS:
        raise DataError('Choose an available chart.')
    preferences = load_preferences(directory)
    if preferences.option_charts.get(strategy_id) != mode:
        updated = {**preferences.option_charts, strategy_id: mode}
        _write_preferences(directory, replace(preferences, option_charts=updated), preferences.revision)


def save_overview_view(directory, view):
    preferences = load_preferences(directory)
    if preferences.overview_view != view:
        save_preferences(directory, preferences.week_start, preferences.revision, overview_view=view)


def save_allocation_view(directory, view):
    preferences = load_preferences(directory)
    if preferences.allocation_view != view:
        save_preferences(directory, preferences.week_start, preferences.revision, allocation_view=view)


def save_position_metrics(directory, view, columns):
    preferences = load_preferences(directory)
    if preferences.position_metrics.get(view) != columns:
        selections = {**preferences.position_metrics, view: list(columns)}
        _write_preferences(directory, replace(preferences, position_metrics=selections), preferences.revision)


def _valid_minimum(amount):
    if type(amount) not in (float, int) or not .01 <= amount <= float_info.max / 100:
        return False
    cents = float(amount) * 100
    return isclose(cents, round(cents), abs_tol=1e-6, rel_tol=0.)


def save_minimum_purchase(directory, currency, amount):
    if currency not in REPORTING_CURRENCIES or not _valid_minimum(amount):
        raise DataError('Enter a positive minimum purchase in increments of 0.01.')
    preferences = load_preferences(directory)
    if preferences.minimum_purchases.get(currency) != amount:
        minimums = {**preferences.minimum_purchases, currency: amount}
        _write_preferences(directory, replace(preferences, minimum_purchases=minimums), preferences.revision)
