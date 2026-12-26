"""Localized qualifiers for generated planner labels. Raw names and option IDs stay intact."""
from portfolio_app.interface.shared.language import format_message
from portfolio_app.portfolio.rebalance_tables import position_labels
from portfolio_app.portfolio.strategic import category_labels


def planning_category_labels(config):
    return category_labels(config, qualify=lambda label, number: format_message(
        '{label} (category {number})', label=label, number=number))


def planning_position_labels(positions, config=None):
    categories = planning_category_labels(config) if config else {}
    return position_labels(positions, categories=categories, qualify=lambda label, number: format_message(
        '{label} (position {number})', label=label, number=number))


def style_editor_labels(frame, column, display, *, identities=None):
    """Style each disabled label by position ID, including names identical to generated suffixes."""
    keys = frame.position_id if identities is None else identities
    labels = keys.map(display)
    changed = labels.notna() & labels.ne(frame[column])
    if not changed.any():
        return frame
    styled = frame.style
    for index, name in labels[changed].items():
        styled.format(lambda value, label=name: label, subset=([index], [column]))
    return styled
