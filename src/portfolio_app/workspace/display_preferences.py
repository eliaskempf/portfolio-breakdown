"""Revision-checked workspace display preferences, separate from currency changes."""
from dataclasses import dataclass, field, replace
from hashlib import sha256
import json
from pathlib import Path

from portfolio_app.portfolio.holdings import DataError
from portfolio_app.workspace.storage import save_document

FILE = 'display-preferences.json'
WEEK_STARTS = ('Monday', 'Sunday')
OVERVIEW_VIEWS = ('Allocation', 'Performance', 'Analytics')


@dataclass(frozen=True)
class DisplayPreferences:
    week_start: str = 'Monday'
    revision: str | None = None
    overview_view: str = ''
    allocation_view: str = 'By category'
    position_metrics: dict[str, list[str]] = field(default_factory=dict)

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
        return DisplayPreferences(raw['week_start'], sha256(content).hexdigest(), raw.get('overview_view', ''),
                                  raw.get('allocation_view', 'By category'), metrics)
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
    save_document(Path(directory)/FILE, json.dumps(document)+'\n', expected_revision)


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
