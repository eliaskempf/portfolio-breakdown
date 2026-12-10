"""Rendering adapters; all portfolio math is already present in the node table."""

from portfolio_app.interface.shared.currency_display import currency_symbol, reporting_currency

from html import escape
from textwrap import wrap
import colorsys

import plotly.graph_objects as go
import pandas as pd
from portfolio_app.settings import PRIMARY_COLOR


def sort_allocation_nodes(nodes: pd.DataFrame) -> pd.DataFrame:
    """Largest allocations first among siblings, retaining the parent/child tree."""
    if nodes.empty:
        return nodes.copy()
    ordered = nodes.sort_values(["percentage", "label", "node_id"], ascending=[False, True, True], kind="stable", na_position="last")
    children = {parent: rows.node_id.tolist() for parent, rows in ordered.groupby("parent_id", sort=False)}
    pending = list(reversed(children.get("", [])))
    traversal = []
    while pending:
        node = pending.pop()
        traversal.append(node)
        pending.extend(reversed(children.get(node, [])))
    return nodes.set_index("node_id", drop=False).loc[traversal].reset_index(drop=True)

# The icon's largest-to-smallest wedges establish the default allocation order.
PALETTE = [PRIMARY_COLOR, "#4aa9b3", "#9a6dd7", "#e5a04b", "#d76e91", "#75a565", "#c57b55", "#7b91b3"]
SUNBURST_PALETTE = PALETTE


def chart_config(*, zoom=False, fullscreen=False, toolbar=False):
    """Shared controls: compact allocations or explicit zoom/pan/reset studies.

Return fresh containers so a view cannot alter another chart's controls.
"""
    config = dict(displayModeBar=toolbar, showSendToCloud=False, displaylogo=False)
    from portfolio_app.interface.shared.language import preferences, tr
    if preferences().language == 'de':
        actions = ('Zoom', 'Pan', 'Reset axes', 'Autoscale', 'Zoom in', 'Zoom out', 'Download plot as a PNG')
        config.update(locale='de', locales={'de': {'dictionary': {name: tr(name) for name in actions}}})
    if zoom:
        config.update(displayModeBar=True, modeBarButtons=[['zoom2d', 'pan2d', 'resetScale2d']], doubleClick='reset')
    elif fullscreen:
        # Streamlit adds its fullscreen toggle to Plotly's default modebar.
        config.update(displayModeBar=True, modeBarButtonsToRemove=[
            'toImage', 'zoom2d', 'pan2d', 'zoomIn2d', 'zoomOut2d', 'autoScale2d', 'resetScale2d',
        ])
    return config


def style_figure(figure: go.Figure) -> go.Figure:
    return figure.update_layout(colorway=PALETTE, paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
                                font=dict(family="Inter, system-ui, sans-serif", size=12),
                                hoverlabel=dict(bgcolor="#202632", font_color="white"))


def correlation_chart(correlations: pd.DataFrame, names: dict[str, str], *, compact: bool = False) -> go.Figure:
    """A full-width matrix with display names and distinct cells for equal names."""
    rows = [escape(names.get(key, key)) for key in correlations.index]
    columns = [escape(names.get(key, key)) for key in correlations.columns]
    # Category coordinates distinguish equal names. Explicit tick text can be
    # shortened independently of the full axis aliases used in a cell's hover.
    x = [str(i) for i in range(len(columns))]
    y = [str(i) for i in range(len(rows))]
    figure = style_figure(go.Figure(go.Heatmap(
        z=correlations.to_numpy(), x=x, y=y,
        zmin=-1, zmax=1, zmid=0,
        colorscale=[[0, '#b8a0dd'], [.25, '#76628f'], [.5, '#303744'],
                    [.75, '#398b87'], [1, '#80d3c5']],
        hovertemplate='%{y}<br>%{x}<br>Correlation: %{z:.2f}<extra></extra>',
        hoverongaps=False,
        colorbar=dict(x=1.01, xanchor='left', xpad=0, thickness=14, len=.9,
                      outlinewidth=0, tickvals=[-1, -.5, 0, .5, 1], title='Correlation'),
    )))
    figure.update_xaxes(type='category', tickmode='array', tickvals=x, ticktext=columns,
                        labelalias=dict(zip(x, columns)),
                        tickangle=-40, automargin=True, showgrid=False, zeroline=False)
    figure.update_yaxes(type='category', tickmode='array', tickvals=y, ticktext=rows,
                        labelalias=dict(zip(y, rows)),
                        autorange='reversed', automargin=True, showgrid=False, zeroline=False)
    figure.update_layout(height=max(640, min(1000, 36 * len(rows) + 220)),
                         margin=dict(l=12, r=20, t=24, b=12))
    if compact:
        def short_name(key):
            name = names.get(key, key)
            return escape(name if len(name) <= 28 else name[:27] + '…')
        figure.update_xaxes(ticktext=[short_name(key) for key in correlations.columns], tickangle=-35)
        figure.update_yaxes(ticktext=[short_name(key) for key in correlations.index])
        figure.update_traces(xgap=2, ygap=2, colorbar=dict(title='', thickness=10, tickvals=[-1, 0, 1]))
        figure.update_layout(height=max(420, min(760, 30 * len(rows) + 200)))
        if max(len(rows), len(columns)) <= 15:
            figure.update_layout(annotations=[dict(x=x, y=y, text=f'{value:.2f}', showarrow=False,
                font=dict(size=11, color='#202632' if value >= .75 or value <= -.9 else '#fff'))
                for y, row in enumerate(correlations.to_numpy()) for x, value in enumerate(row) if pd.notna(value)])
    return figure


def hierarchy_chart(nodes: pd.DataFrame, chart_type: str, *, preserve_order: bool = False) -> go.Figure:
    if not preserve_order:
        nodes = sort_allocation_nodes(nodes)
    trace_class = go.Treemap if chart_type == "Treemap" else go.Sunburst
    figure = style_figure(go.Figure(trace_class(
        ids=nodes["node_id"], parents=nodes["parent_id"], labels=nodes["label"],
        values=nodes["value"], branchvalues="total", sort=False,
        customdata=nodes[["percentage"]].to_numpy(),
        hovertemplate='%{label}<br>' + currency_symbol() + '%{value:,.2f}<br>%{customdata[0]:.2%} of displayed root<extra></extra>',
        marker=dict(line=dict(color="rgba(127,127,127,0.7)", width=2)),
    )).update_layout(margin=dict(t=24, l=24, r=24, b=24), height=480, treemapcolorway=PALETTE))
    if chart_type == "Sunburst":
        # Keep the actual areas and hover data; suppress only tiny labels.
        text = ["<br>".join(escape(line) for line in wrap(row.label, width=18, max_lines=3, placeholder="…"))
                if row.percentage >= .01 or row.parent_id == '' else ''
                for row in nodes.itertuples()]
        figure.update_traces(text=text, textinfo="text", insidetextorientation="radial", root=dict(color="rgba(127,127,127,0.12)"))
        figure.update_layout(height=640, sunburstcolorway=SUNBURST_PALETTE,
                             uniformtext=dict(minsize=11, mode="hide"))
    return figure


def hatch_foregrounds(colors):
    """Keep hatch strokes legible without changing the shared background."""
    result = []
    for color in colors:
        if color.startswith('#') and len(color) == 7:
            red, green, blue = (int(color[i:i+2], 16) / 255 for i in (1, 3, 5))
            brightness = .2126 * red + .7152 * green + .0722 * blue
            result.append('#f8fafc' if brightness < .55 else '#172033')
        else:
            result.append('#172033')
    return result


def strategic_colors(nodes, config):
    """Rank the full portfolio by value; callers reuse it while drilling down."""
    ranked = nodes.sort_values(['value', 'label', 'node_id'], ascending=[False, True, True], kind='stable')
    top = [row.path[0] for row in ranked.itertuples() if len(row.path) == 1 and row.kind != 'holding']
    top += sorted(b.id for b in config.children() if b.id not in top)
    palettes = {key: SUNBURST_PALETTE[i % len(SUNBURST_PALETTE)] for i, key in enumerate(top)}
    sibling_indices = {node: (i, len(group)) for _, group in ranked.groupby('parent_id')
                       for i, node in enumerate(group.node_id)}
    colors = []
    for row in nodes.itertuples():
        if not row.path:
            colors.append('rgba(127,127,127,0.12)')
            continue
        base = palettes.get(row.path[0], '#7b8493')
        rgb = tuple(int(base[i:i+2], 16) / 255 for i in (1, 3, 5))
        hue, light, saturation = colorsys.rgb_to_hls(*rgb)
        if len(row.path) > 1 or row.kind == 'holding':
            index, count = sibling_indices[row.node_id]
            fraction = index / max(1, count - 1)
            hue = (hue + (fraction - .5) * .09) % 1
            light = .36 + fraction * .34
        rgb = colorsys.hls_to_rgb(hue, light, saturation)
        colors.append('#' + ''.join(f'{round(v * 255):02x}' for v in rgb))
    return colors


def bar_chart(nodes: pd.DataFrame) -> go.Figure:
    leaves = nodes.loc[nodes["is_leaf"]].sort_values("value", ascending=True)
    labels = [" > ".join(row.path) + (" > Assigned here" if row.kind == "assigned" else "") for row in leaves.itertuples()]
    return style_figure(go.Figure(go.Bar(
        x=leaves["value"], y=labels, orientation="h",
        customdata=leaves[["percentage"]].to_numpy(),
        hovertemplate='%{y}<br>' + currency_symbol() + '%{x:,.2f}<br>%{customdata[0]:.2%}<extra></extra>',
        text=[f"{value:.1%}" for value in leaves["percentage"]], textposition="auto",
    )).update_layout(xaxis_title=reporting_currency(), margin=dict(t=15, b=0), height=max(350, 32 * len(leaves))))


def pie_chart(nodes: pd.DataFrame) -> go.Figure:
    # Only disjoint leaf buckets belong in a pie; parent totals would double-count.
    leaves = nodes.loc[nodes["is_leaf"]].sort_values(['value', 'label', 'node_id'], ascending=[False, True, True], kind='stable')
    labels = [" > ".join(row.path) + (" > Assigned here" if row.kind == "assigned" else "") for row in leaves.itertuples()]
    return style_figure(go.Figure(go.Pie(
        ids=leaves["node_id"], labels=labels, values=leaves["value"],
        customdata=leaves[["percentage"]].to_numpy(),
        textinfo="percent", hole=.52, marker=dict(colors=PALETTE, line=dict(color="rgba(127,127,127,0.25)", width=1)),
        hovertemplate='%{label}<br>' + currency_symbol() + '%{value:,.2f}<br>%{customdata[0]:.2%} of displayed root<extra></extra>',
    )).update_layout(margin=dict(t=20, l=15, r=15, b=20), height=480, legend=dict(orientation="h", y=-.08)))


def hierarchy_table(nodes: pd.DataFrame, *, show_paths: bool = False) -> pd.DataFrame:
    # The root is a total, not another allocation. Render it separately so table
    # sorting can never mix it into holdings or category rows.
    ordered = sort_allocation_nodes(nodes)
    rows = ordered.loc[ordered["parent_id"] != ""]
    table = pd.DataFrame({
        "Category": ["　" * max(0, row.depth - 1) + row.label for row in rows.itertuples()],
        "Value": rows["value"].to_numpy(),
        "Allocation %": (100 * rows["percentage"]).to_numpy(),
    })
    if show_paths:
        table.insert(1, "Classification path", [" › ".join(path) for path in rows["path"]])
    return table
