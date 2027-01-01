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
