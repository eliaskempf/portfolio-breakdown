"""A direct comparison of selected labels, alongside the advanced tree views."""
from portfolio_app.interface.shared.language import format_message, option_labels, tr
from portfolio_app.interface.shared.number_format import change_columns
from portfolio_app.interface.shared.display_names import display_name
from portfolio_app.interface.shared.chart_hover import chart_hover

from portfolio_app.interface.shared.currency_display import money, money_format, currency_symbol

from hashlib import sha256
import json

import pandas as pd
import streamlit as st
from portfolio_app.interface.shared.charts import chart_config

from portfolio_app.interface.shared.charts import bar_chart, hierarchy_chart, pie_chart, sort_allocation_nodes
from portfolio_app.interface.shared.chart_navigation import sync_chart_category
from portfolio_app.exposure.exposure_presentation import with_asset_tickers
from portfolio_app.exposure.label_comparison import (
    available_labels, comparison_assets, comparison_tree, immediate_children, LabelSelection,
)
from portfolio_app.interface.shared.presentation import allocation_total
from portfolio_app.performance.performance_allocation import PerformanceExposures, add_performance_column
from portfolio_app.interface.views.portfolio.performance_ui import performance_column_config
from portfolio_app.exposure.label_presentation import asset_badges, badge_column, color_label_chart, taxonomy_colors
from portfolio_app.exposure.taxonomy import Classifications, UNCLASSIFIED, paths_for, taxonomy_names
from portfolio_app.portfolio.targets import TargetExposures, add_target_columns, target_totals
from portfolio_app.interface.shared.target_ui import target_caption, target_column_config


def render_label_comparison(exposures: pd.DataFrame, classifications: Classifications, *,
                            targets: TargetExposures | None = None, portfolio_value: float = 0., valuation_complete: bool = True,
                            performance: PerformanceExposures | None = None, performance_percent: bool = True, measure=None, equity=None, complete=True, ticker_holdings=None) -> None:
    market = measure == 'Market exposure'
    st.subheader(tr("Themes & sectors"))
    choose, navigation, options = st.columns([1.2, 3, 1.2], vertical_alignment='bottom')
    controls = options.popover(tr('Chart options'), help=tr('Adjust the grouping, hierarchy and display of this chart.'))
    with st.container(key="exposure_theme_results"):
        chart_area, table_area = st.columns([1, 1.3], gap="large", vertical_alignment="center")
    names = taxonomy_names(classifications)
    if not names:
        st.info(tr("Add classification labels to your investments to compare their allocation."))
        return
    with choose.popover(tr("Choose labels"), help=tr('Choose the classification labels included in this comparison.')):
        # A first live download can add sectors after this view has mounted.
        # Adopt the useful default until the user explicitly chooses a label set.
        if (st.session_state.get('label_compare_set') not in names
                or not st.session_state.get('label_compare_set_chosen', False)):
            st.session_state['label_compare_set'] = next((name for name in ('labels', 'sector') if name in names), names[0])
        taxonomy = st.selectbox(tr("Label set"), names, help=tr('Select the classification system used for this analysis.'), key="label_compare_set",
                                on_change=lambda: st.session_state.update(label_compare_set_chosen=True))
        choices = available_labels(classifications, taxonomy)
        by_key = {label.key: label for label in choices}
        unclassified = any(paths_for(classifications, asset, taxonomy) == (UNCLASSIFIED,) for asset in exposures.asset_id.unique())
        defaults = [label.key for label in choices if len(label.path) == 1 and (label.path != UNCLASSIFIED or unclassified)]
        signature = sha256(repr(list(by_key)).encode()).hexdigest()[:16]
        remembered = st.session_state.get('label_compare_saved', {})
        defaults = [key for key in remembered.get(taxonomy, defaults) if key in by_key]
        selected = st.multiselect(tr("Labels to compare"), list(by_key), default=defaults,
                                  format_func=lambda key: by_key[key].title,
                                  key=f"label_compare_selection_{signature}",
                                  help=tr("Select any labels. Each includes assets assigned to it or to a category beneath it."))
        st.session_state['label_compare_saved'] = {**remembered, taxonomy: selected}
    labels = [by_key[key] for key in selected]
    if taxonomy == 'sector' and any(label.path[0] == 'No business sector' for label in labels):
        st.caption(tr('No business sector groups money market, precious metals, crypto and cash separately. Unclassified means sector data is missing.'))
    colors = taxonomy_colors(classifications, taxonomy)
    if not labels:
        st.info(tr("Choose one or more labels to compare their combined asset allocations."))
        return
    selection = LabelSelection(classifications, labels)
    def overlaps(asset_ids):
        return any(len(selection.matches(asset)) > 1 for asset in asset_ids.unique())
    has_overlap = overlaps(exposures.loc[exposures.value.ne(0).fillna(True), 'asset_id'])
    if targets is not None and not has_overlap:
        has_overlap = any(overlaps(measure.loc[measure.value.gt(0), 'asset_id'])
                          for measure in (targets.known, targets.missing))
    policy = "split"  # With disjoint labels, both policies give the same result.
    with controls:
        if has_overlap:
            choice = st.radio(tr("Assets matching multiple labels"), ["Split equally", "Count in each label"], format_func=option_labels(), index=None,
                              key="label_compare_overlap",
                              help=tr("Splitting gives a 100% allocation. Counting in each label shows overlapping exposures whose percentages can exceed 100%."))
            if choice is None:
                st.info(tr("Choose how to count assets that match multiple selected labels."))
                return
            policy = "split" if choice == "Split equally" else "overlap"
        chart_types = ["Bar"] if has_overlap and policy == "overlap" else ["Bar", "Pie", "Sunburst", "Treemap"]
        chart_type = st.selectbox(tr("Chart"), chart_types, help=tr('Choose how the selected analysis is visualized.'), index=chart_types.index("Sunburst") if "Sunburst" in chart_types else 0,
                                  key=f"label_compare_chart_{policy}")
    detail_key = f'label_compare_detail_{taxonomy}'
    # Streamlit publishes the selected drill and chart options before the rerun.
    # Category-only charts never display individual investment names.
    if ticker_holdings is not None and (st.session_state.get(detail_key) or
            (chart_type in {'Sunburst', 'Treemap'} and st.session_state.get('label_compare_assets_only'))):
        exposures = with_asset_tickers(exposures, ticker_holdings)
    comparison = selection.compare(exposures, overlap=policy)
    if comparison.unmatched_value:
        st.caption(format_message('Outside selected labels: {unmatched_value} · These assets remain in the Assets view.',
            unmatched_value=money(comparison.unmatched_value)))
    if targets is not None:
        target_caption(valuation_complete=valuation_complete)
    if not comparison.branches:
        st.info(tr("No positive valued assets match these labels in the current portfolio selection."))
    else:
        coverage = comparison.matched_value / comparison.portfolio_value if comparison.portfolio_value > 0 else float("nan")
        if complete and comparison.portfolio_value > 0:
            st.caption(format_message('Coverage: {coverage:.1%} of selected exposure · {unmatched_value} falls outside these labels.',
                coverage=coverage, unmatched_value=money(comparison.unmatched_value)))
        else:
            st.caption(tr('Composition percentages are unavailable with incomplete or nonpositive totals.'))
        if has_overlap:
            st.caption(f"{money(comparison.overlapping_value)} matches multiple selected labels. " +
                       ("Its value is split equally between those labels." if policy == "split" else
                        "Each matching label includes its full value. Label percentages can exceed 100% in total; bars show this overlap."))
        roots = comparison.branches
        if st.session_state.get(detail_key, ()) not in [(), *roots]:
            st.session_state[detail_key] = ()
        root = navigation.selectbox(tr("Detail view"), [(), *roots],
                            format_func=lambda path: "All selected labels" if not path else " › ".join((by_key[path[0]].title, *path[1:])),
                            key=detail_key,
                            help=tr("Choose a label or subcategory to update both the chart and its individual-assets table."))
        if root:
            navigation.button(tr("Back to overview"), help=tr('Return to the overview of all labels in this selection.'), on_click=lambda: st.session_state.update({detail_key: ()}))
        assets_only = (controls.checkbox(tr("Show individual assets directly"), help=tr('Display individual investments instead of grouping them beneath labels.'), key="label_compare_assets_only")
                       if root or chart_type in {"Sunburst", "Treemap"} else False)
        tree = sort_allocation_nodes(comparison_tree(comparison, labels, root=root, assets_only=assets_only, include_holdings=assets_only))
        if root:
            nodes = immediate_children(tree)
        else:
            nodes = sort_allocation_nodes(comparison.nodes)
        signed = exposures.value.lt(0).any()
        bounded = len(tree) > 300
        if signed or bounded:
            from portfolio_app.interface.views.exposure.portfolio_exposure_ui import signed_chart
            with chart_area:
                st.caption(tr('Signed contributions') if signed else tr('Largest contributions; all rows remain available in the table.'))
                shown = tree.loc[tree.is_leaf, ['label', 'value']]
                signed_chart(shown, 'label', 'value', 'exposure_label_signed')
        else:
            if chart_type in {"Sunburst", "Treemap"}:
                figure = hierarchy_chart(tree, chart_type)
                figure.update_traces(maxdepth=3)
            else:
                figure = bar_chart(nodes) if chart_type == "Bar" else pie_chart(nodes)
            color_label_chart(figure, tree if chart_type in {"Sunburst", "Treemap"} else nodes, colors,
                              detail_color=colors[by_key[root[0]].title] if root else None)
            if not complete:
                figure.update_traces(hovertemplate='%{label}<br>Known amount: %{value:,.2f}<extra></extra>')
            if float(tree.iloc[0]["value"]) > 0:
                figure.update_layout(height=400, uniformtext=None, margin=dict(t=12, b=12, l=12, r=12))
                chart_key = f'exposure_label_chart_{detail_key}_{sha256(repr(root).encode()).hexdigest()[:10]}'
                with chart_area:
                    st.plotly_chart(chart_hover(figure), width='stretch', key=chart_key, config=chart_config())
                    if chart_type in {'Sunburst', 'Treemap'}:
                        categories = {row.node_id: tuple(json.loads(row.node_id)[1]) for row in tree.itertuples() if row.kind == 'category'}
                        categories[tree.iloc[0].node_id] = root[:-1] if root else ()
                        sync_chart_category(chart_key, categories, detail_key, event_name=f'plotly_{chart_type.lower()}click')
            else:
                st.info(tr("This branch has no positive allocation. Its amounts are shown below."))
        if root:
            allocation_total(" › ".join((by_key[root[0]].title, *root[1:])), float(tree.iloc[0]["value"]))
            st.caption(tr("Asset percentages use this detail’s assigned value. Assets with several paths within a label share its value equally across those paths."))
            assets = comparison_assets(comparison, root, include_ids=True)
            if targets is not None:
                target_details = [selection.measure_values(measure, overlap=policy, root=root)
                                  for measure in (targets.known, targets.missing)]
                # Include targets for assets awaiting a quote in this branch.
                identities = target_details[0][["asset_id", "asset_name"]].drop_duplicates("asset_id").rename(columns={"asset_name": "Investment"})
                assets = assets.merge(identities, on="asset_id", how="outer", suffixes=("", "_target"))
                target_names = assets.pop("Investment_target")
                target_only = assets["Investment"].isna()
                assets.loc[target_only, "Investment"] = target_names.loc[target_only].map(display_name)
                assets = add_target_columns(assets, assets["asset_id"].tolist(), target_totals(*target_details, key="asset_id"),
                                            portfolio_value=portfolio_value, valuation_complete=valuation_complete)
                assets = assets.sort_values(["Value", "Investment"], ascending=[False, True],
                                             na_position="last", kind="stable", ignore_index=True)
            if performance is not None:
                performance_details = [selection.measure_values(measure, overlap=policy, root=root)
                                       for measure in performance.measures()]
                assets = add_performance_column(assets, assets.asset_id.tolist(), performance_details, key="asset_id", percent=performance_percent)
            if not complete:
                assets['Allocation %'] = float('nan')
                unknown_assets = set(exposures.loc[exposures.value.isna(), 'asset_id'])
                assets.loc[assets.asset_id.isin(unknown_assets), 'Value'] = float('nan')
            if market:
                assets['% of portfolio equity'] = assets.Value * 100 / equity if complete and equity and equity > 0 else float('nan')
            assets["Labels"] = assets.pop("asset_id").map(lambda asset: asset_badges(classifications, asset, taxonomy))
            table_area.dataframe(change_columns(assets, percent=["Performance"] if performance_percent else [], points=["Gap (pp)"]), column_order=['Investment', 'Value', 'Allocation %', 'Labels', *(['% of portfolio equity'] if market else [])], hide_index=True, height="content", width="stretch", column_config={
                "Labels": badge_column("Labels", colors),
                "Value": st.column_config.NumberColumn(format=money_format()),
                "Allocation %": st.column_config.NumberColumn(tr("Within this detail (%)"), help=tr('Share normalized within this selected detail, not the entire portfolio.'), format="%.2f %%"),
            } | target_column_config() | performance_column_config(percent=performance_percent))
            return
        allocation_total("Assets matching the selected labels — counted once", comparison.matched_value)
    table = comparison.table.copy()
    if targets is not None:
        target_tables = [selection.measure_values(measure, overlap=policy) for measure in (targets.known, targets.missing)]
        table = add_target_columns(table, table["Label"].tolist(), target_totals(*target_tables, key="Label", value="Value"),
                                   portfolio_value=portfolio_value, valuation_complete=valuation_complete)
    if performance is not None:
        performance_tables = [selection.measure_values(measure, overlap=policy) for measure in performance.measures()]
        table = add_performance_column(table, table.Label.tolist(), performance_tables,
                                       key="Label", value="Value", percent=performance_percent)
    if not complete:
        table[['Portfolio %', 'Selected labels %']] = float('nan')
        unknown_assets = exposures.loc[exposures.value.isna(), "asset_id"].unique()
        unknown_labels = {label.title for asset in unknown_assets for label in selection.matches(asset)}
        table.loc[table.Label.isin(unknown_labels), 'Value'] = float('nan')
    if market:
        table['% of portfolio equity'] = table.Value * 100 / equity if complete and equity and equity > 0 else float('nan')
    table["Label"] = table["Label"].map(lambda label: [label])
    table_area.dataframe(change_columns(table, percent=["Performance"] if performance_percent else [], points=["Gap (pp)"]), column_order=['Label', 'Value', 'Portfolio %', 'Selected labels %', *(['% of portfolio equity'] if market else [])], hide_index=True, height="content", width="stretch", column_config={
        "Label": badge_column("Label", colors),
        "Value": st.column_config.NumberColumn(format=money_format()),
        "Selected labels %": st.column_config.NumberColumn(tr("% of labels"), format="%.2f %%",
                                                           help=tr("Share of the unique value matching any selected label.")),
        "Portfolio %": st.column_config.NumberColumn(tr("% of scope"), help=tr('Share of the value in the current portfolio scope.'), format="%.2f %%"),
        "Assets": st.column_config.NumberColumn(help=tr("Unique matching assets; direct and ETF-derived exposure to the same asset count once.")),
    } | target_column_config() | performance_column_config(percent=performance_percent))
