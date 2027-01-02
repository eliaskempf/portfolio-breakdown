"""Strategy membership for position and allocation views."""


def option_groups(holdings):
    """Keep the first open leg as the link to the strategy editor."""
    if 'option_strategy_name' in holdings:
        options = holdings.loc[holdings.instrument_type.eq('option')]
        for _, legs in options.groupby('strategy_id', sort=False):
            yield legs


def option_combinations(holdings):
    """Map a strategy's clickable row to all of its open source positions."""
    return {legs.position_id.iloc[0]: tuple(legs.position_id)
            for legs in option_groups(holdings) if len(legs) > 1}


def allocation_positions(positions, combinations, *, known_only=False):
    """Net option legs for display after valuation or exposure projection.

    The first leg links to the strategy. Keep the underlying ledger positions
    intact for coverage, history, target editing and exposure attribution.
    """
    if not combinations:
        return positions
    result = positions.set_index('position_id', drop=False)
    omitted = []
    for first, members in combinations.items():
        legs = result.loc[list(members)]
        result.at[first, 'name'] = legs.option_strategy_name.iloc[0]
        if 'current_value_reporting' in legs:
            result.at[first, 'current_value_reporting'] = legs.current_value_reporting.sum(
                min_count=1 if known_only else len(legs))
        if 'within_bucket_target' in legs:
            result.at[first, 'within_bucket_target'] = legs.within_bucket_target.sum(min_count=len(legs))
        omitted.extend(members[1:])
    return result.drop(index=omitted).reset_index(drop=True)


def strategy_positions(positions):
    """One position per open strategy for instrument lists and diagnostics."""
    return allocation_positions(positions, option_combinations(positions))


def option_filter_members(positions):
    """A filter choice for a strategy selects all of its actual instrument IDs."""
    return {legs.id.iloc[0]: tuple(legs.id) for legs in option_groups(positions) if len(legs) > 1}


def strategy_sources(rows, selected, *, funded=False):
    """Use one asset for funded value or one source for a preview, preserving signed rows."""
    combinations = option_combinations(selected)
    if not combinations:
        return rows
    owners = {pid: first for first, members in combinations.items() for pid in members}
    source = rows.source_position_id
    mask = source.isin(owners)
    result = rows.copy()
    if funded:
        legs = selected.set_index('position_id')
        result.loc[mask, 'asset_id'] = 'option-strategy:' + source[mask].map(legs.strategy_id)
        result.loc[mask, 'asset_name'] = source[mask].map(legs.option_strategy_name)
    else:
        result.loc[mask, 'source_position_id'] = source[mask].map(owners)
    return result
