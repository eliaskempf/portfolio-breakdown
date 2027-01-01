"""Visual comparisons for an option position. Dates and amounts come from the ledger."""

from collections import defaultdict
from datetime import date
from html import escape

import plotly.graph_objects as go

from portfolio_app.interface.shared.chart_hover import chart_hover, money_history_axes
from portfolio_app.interface.shared.charts import PALETTE, style_figure
from portfolio_app.interface.shared.currency_display import money
from portfolio_app.interface.shared.language import display_date, tr
from portfolio_app.ledger.account_journal import OptionEvent, effective_events


def transaction_labels(journal, strategy_id, listing):
    """Include earlier contracts from rolls, and combine executions on the same day."""
    series = {c.id: c for c in journal.option_series if c.listing == listing}
    daily = defaultdict(list)
    for event in effective_events(journal):
        if not isinstance(event, OptionEvent) or event.strategy_id != strategy_id:
            continue
        for fill in event.fills:
            if fill.contract_id not in series or fill.effect.startswith("replace_"):
                continue
            c = series[fill.contract_id]
            right = tr("Call") if c.right == "call" else tr("Put")
            daily[event.date].append(
                f"{fill.quantity:+d} × {c.strike.normalize():f} {right} · {display_date(date.fromisoformat(c.expiry))}"
            )
    return {day: "<br>".join(labels) for day, labels in sorted(daily.items())}


def add_trade_markers(figure, trades):
    """Place trades on their actual dates without inferring an underlying execution price."""
    if not trades or not len(figure.data[0].x):
        return
    first = str(figure.data[0].x[0])[:10]
    days = [day for day in trades if first <= day <= date.today().isoformat()]
    if not days:
        return
    # Plotly interprets date axes in local time. Use dates for both daily bars and markers.
    figure.data[0].x = [str(stamp)[:10] for stamp in figure.data[0].x]
    figure.update_layout(yaxis2=dict(overlaying="y", range=[0, 1], visible=False, fixedrange=True))
    figure.add_scatter(
        x=days,
        y=[0.045] * len(days),
        yaxis="y2",
        mode="markers",
        name=tr("Transactions"),
        marker=dict(color=PALETTE[3], symbol="triangle-up", size=11),
        text=[trades[day] for day in days],
        hovertemplate="%{text}<extra></extra>",
    )


def holdings_figure(points, currency):
    """The difference between position value and net outlay is lifetime trade gain."""
    if len(points) == 1:
        return _holdings_snapshot(points[0], currency)
    dates = [p.day for p in points]
    values = [float(p.mark) if p.mark is not None else None for p in points]
    outlay = [float(p.invested) if p.invested is not None else None for p in points]
    gain = [money(p.contribution, currency=currency, signed=True) for p in points]
    plot = style_figure(go.Figure())
    plot.add_scatter(
        x=dates,
        y=values,
        mode="lines+markers",
        name=tr("Position value"),
        line=dict(color=PALETTE[0], width=2.5),
        marker_size=7 if sum(v is not None for v in values) < 2 else 3,
        connectgaps=False,
        customdata=gain,
    )
    plot.add_scatter(
        x=dates,
        y=outlay,
        mode="lines+markers" if sum(v is not None for v in outlay) == 1 else "lines",
        name=tr("Invested capital"),
        connectgaps=False,
        line=dict(shape="hv", color=PALETTE[2], width=2, dash="dot"),
    )
    money_history_axes(plot, currency)
    plot.data[0].hovertemplate = plot.data[0].hovertemplate.replace(
        "<extra>", "<br>" + escape(tr("Gain")) + ": %{customdata}<extra>"
    )
    plot.update_layout(
        height=340, margin=dict(t=12, b=0, l=0, r=0), legend=dict(orientation="h", yanchor="top", y=-0.14)
    )
    return chart_hover(plot)


def _holdings_snapshot(point, currency):
    """Compare signed amounts on the only available day without implying a trend."""
    plot = style_figure(go.Figure())
    for name, value, color in (
        (tr("Invested capital"), point.invested, PALETTE[2]),
        (tr("Position value"), point.mark, PALETTE[0]),
    ):
        if value is None:
            continue
        plot.add_bar(
            x=[name], y=[float(value)], name=name, marker_color=color,
            text=[money(value, currency=currency)], textposition="outside", cliponaxis=False,
            hovertemplate="%{x}<br>%{text}<extra></extra>",
        )
    plot.update_layout(
        height=250, showlegend=False, bargap=0.45, margin=dict(t=30, b=24, l=0, r=0),
        yaxis=dict(rangemode="tozero", showticklabels=False, showgrid=False, zeroline=True),
    )
    return plot
