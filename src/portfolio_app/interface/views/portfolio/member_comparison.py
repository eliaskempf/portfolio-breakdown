"""Subcategory-relative allocation comparisons for the Overview table."""
import pandas as pd

from portfolio_app.interface.shared.number_format import signed_number


def member_comparisons(positions, config, scope, paths, *, policy_members=None):
    """Compare explicit member weights against the whole owning category in the active measure."""
    groups = {b.id: b.name for b in config.buckets if b.parent and b.id != scope and b.allocation_mode == 'targets'}
    if not groups:
        return {}
    targets = positions.within_bucket_target if policy_members is None else positions.position_id.map(policy_members)
    eligible = positions.bucket_id.isin(groups) & targets.notna()
    members = positions.loc[eligible, ['bucket_id', 'position_id', 'current_value_reporting']]
    if members.empty:
        return {}

    owners = set(members.bucket_id)
    totals = dict.fromkeys(owners, 0.)
    for owner, amounts in positions.groupby('bucket_id').current_value_reporting:
        # An incomplete descendant invalidates every enclosing category's denominator.
        total = amounts.sum(skipna=False)
        for ancestor in paths[owner]:
            if ancestor in owners:
                totals[ancestor] += total

    notes = {}
    for row, member_target in zip(members.itertuples(), targets.loc[eligible]):
        owner = row.bucket_id
        total = totals[owner]
        target = 100 * member_target
        current = 100 * row.current_value_reporting / total if total > 0 else float('nan')
        current_text = f'{current:.2f}%' if pd.notna(current) else '—'
        gap = signed_number(current - target, suffix=' pp')
        text = f'Within {groups[owner]} · {current_text} current · {target:.2f}% target · {gap}'
        notes[row.position_id] = (owner, text)
    return notes
