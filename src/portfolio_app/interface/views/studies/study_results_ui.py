"""Policy comparison and one paired observation path."""
import plotly.graph_objects as go
import streamlit as st

from portfolio_app.interface.shared.chart_hover import chart_hover
from portfolio_app.interface.shared.charts import chart_config, style_figure
from portfolio_app.interface.shared.language import format_message, tr
from portfolio_app.interface.shared.money import format_money
from portfolio_app.interface.shared.visible_choices import choose
from portfolio_app.interface.shared.listing_picker import literal_label
from portfolio_app.interface.views.studies.benchmark_notices import bank_caption, bank_details, proxy_details, with_input_notice


def comparison(result, prefix, unit, bank_evidence=(), proxy_evidence=None):
    summary, runs, examples = result
    paths = int(summary.iloc[0].paths)
    opening = format_money(next(iter(examples.values())).initial_wealth, unit)
    st.markdown('**'+tr('Funding policy comparison')+'**')
    st.caption(format_message('{paths} matched paths · Starting wealth {opening} · Close-to-close · {unit}',
                              paths=paths, opening=opening, unit=unit),
               help=tr('Liquidation is the share of paths with a forced close. Worst shortfall is the largest cash deposit needed at an opening, maintenance or roll check, before any later transfer.'))
    sources = ' | '.join(dict.fromkeys(bank_details(record) for record in bank_evidence))
    inputs = {tr('Bank rate inputs'): sources} if sources else {}
    if sources:
        names = dict.fromkeys(bank_caption(record, short=True) for record in bank_evidence)
        st.caption(' · '.join([tr('Bank rate inputs'), *names]), help=sources)
    if prices := proxy_details(proxy_evidence):
        column = tr('Price and FX inputs')
        inputs[column] = prices
        st.caption(column+' · '+literal_label(proxy_evidence['ticker']), help=literal_label(prices))
    def amount(value):
        return format_money(value, unit)

    def percent(value):
        return format_message('{value:.1%}', value=value)

    st.dataframe([{tr('Funding policy'): row.policy, tr('Liquidation'): percent(row.liquidation_fraction),
                   tr('Opening failed'): percent(row.opening_failure_fraction),
                   tr('Worst shortfall'): amount(row.worst_shortfall),
                   tr('Median ending wealth'): amount(row.median_wealth),
                   tr('Ending wealth · 5th–95th'): amount(row.p05)+' – '+amount(row.p95), **inputs}
                  for row in summary.itertuples()], hide_index=True, width='stretch')
    if summary.opening_failure_fraction.any():
        st.warning(tr('Opening failed on some paths. Check broker cash, initial margin and entry costs.'))
    if summary.worst_unfunded.any():
        st.caption(tr('Some transfers exceed bank reserves. See policy components.'))
    chosen = choose(tr('Sample path · First path by policy'), {k: k for k in examples}, prefix+'inspect')
    if chosen is not None:
        _sample_path(examples[chosen], unit)
    st.markdown('**' + tr('Policy components') + '**')
    st.dataframe([{tr('Funding policy'): r.policy, tr('Roll failed'): percent(r.roll_failure_fraction),
                   tr('Largest unfunded transfer'): amount(r.worst_unfunded),
                   tr('Paths with issues'): percent(r.issue_fraction), **inputs} for r in summary.itertuples()],
                 hide_index=True)
    st.caption(tr('Median amounts · Cash and long index start with the same capital and exclude futures costs and taxes. Settlement paths have no index benchmark.'))
    columns = {'cash_benchmark': tr('Cash benchmark'), 'index_benchmark': tr('Index benchmark'),
               'market_pnl': tr('Market P&L'), 'fx_pnl': tr('FX P&L'), 'bank_interest': tr('Bank interest'),
               'broker_interest': tr('Broker interest'), 'fees': tr('Fees'), 'taxes': tr('Taxes'),
               'transfer_costs': tr('Transfer costs')}
    amounts = runs.groupby('policy', sort=False)[list(columns)].median().rename(columns=columns)
    st.dataframe(amounts.rename_axis(tr('Funding policy')).assign(**inputs))
    if chosen is not None:
        example = examples[chosen]
        events = example.events
        st.markdown('**' + tr('Path accounting details') + '**')
        st.caption(format_message('Cash reconciliation error: {reconciliation_error:.8f} {reporting_currency}. Notional and '
            'eligible collateral columns use contract currency; currency-labelled cash columns use their '
            'native currencies.', reconciliation_error=example.reconciliation_error, reporting_currency=unit))
        for column, details in inputs.items():
            events = with_input_notice(events, details, column=column)
        st.dataframe(events, hide_index=True)


def _sample_path(example, unit):
    events = example.events
    figure = go.Figure()
    for column, label in [('wealth', tr('Total value')), ('bank', tr('Bank')), ('broker', tr('Broker')),
                          ('transit', tr('In transit'))]:
        figure.add_scatter(x=events.date, y=events[column], name=label, mode='lines')
    forced = events.loc[events.events.str.contains('liquidation')]
    if not forced.empty:
        figure.add_scatter(x=forced.date, y=forced.wealth, mode='markers', name=tr('Liquidation'),
                           marker=dict(symbol='x', size=11))
    figure.update_layout(yaxis_title=unit, height=350, legend=dict(orientation='h', x=0, y=1.02, yanchor='bottom'))
    st.plotly_chart(chart_hover(style_figure(figure)), width='stretch', config=chart_config())
    for issue in example.issues:
        st.caption(tr(issue))
