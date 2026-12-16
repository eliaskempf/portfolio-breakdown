"""Small timer-driven result regions, independent of navigation and editors."""
import streamlit as st

from portfolio_app.interface.shared.freshness_view import has_live_freshness, refresh_freshness


def render_freshness(rows, render):
    """Keep the displayed snapshot until a normal data/navigation rerun replaces it."""
    if not has_live_freshness(rows):
        render(rows)
        return

    @st.fragment(run_every=2)
    def result():
        render(refresh_freshness(rows))
    result()


def render_comparison_freshness(rows, members, categories):
    """Show dated valuations below the chart without changing its gain colors."""
    from portfolio_app.derivatives.futures_valuation import summarize_freshness
    def render(current):
        details = []
        for category in categories:
            label, detail, qualified = summarize_freshness(
                current.loc[current.position_id.isin(members.get(category, ()))])
            if qualified:
                details.append(f'{category}: {label}\n{detail}')
        if details:
            count = len(details)
            st.caption(f'{count} category result' + ('s' if count != 1 else '') + ' with dated or estimated futures valuations',
                       help='\n\n'.join(details))
    render_freshness(rows, render)
