"""Strategy metrics and indivisible executions in the shared position dialog."""

from datetime import date
from hashlib import sha256

import streamlit as st

from portfolio_app.derivatives.option_model import intrinsic, position_greeks
from portfolio_app.interface.shared.currency_display import money
from portfolio_app.interface.shared.language import display_date, format_message, tr
from portfolio_app.interface.shared.number_format import percentage, signed_number
from portfolio_app.interface.views.derivatives.option_trade_ui import can_correct
from portfolio_app.interface.views.history.transaction_list_ui import render_transaction_rows
from portfolio_app.ledger.account_journal import OptionEvent, effective_events
from portfolio_app.ledger.options import execution_cash


def _contract(contract, quantity, *, listing=True, expiry=True):
    right = tr("Call") if contract.right == "call" else tr("Put")
    parts = [f"{quantity:+d} ×"]
    if listing:
        parts.append(contract.listing)
    parts.extend([f"{contract.strike.normalize():f}", right])
    if expiry:
        parts.append(display_date(date.fromisoformat(contract.expiry)))
    if contract.revision != "standard":
        parts.append(contract.revision)
    return " ".join(parts)


def strategy_greeks(result, quotes):
    legs = [leg for leg in result.legs if leg.balance.quantity]
    if not legs:
        return
    rows, totals = position_greeks(legs, quotes)
    contracts = [leg.balance.contract for leg in legs]
    currency = contracts[0].currency
    same_underlying = len({c.underlying_id for c in contracts}) == 1
    same_expiry = len({c.expiry for c in contracts}) == 1
    st.markdown("**" + tr("Greeks") + "**", help=tr(
        "Gamma measures the change in delta for a one-unit price rise. Rho estimates the value change for a one percentage point rise in rates. Signs include long and short quantities."
    ))
    if same_underlying:
        delta, theta, vega = st.columns(3)
        delta.metric("Delta · " + tr("Effective shares"), signed_number(totals.get("Delta")),
                     help=tr("Equivalent shares for a small move in the underlying."))
        theta.metric("Theta · " + tr("Per day"), money(totals.get("Theta"), signed=True, currency=currency),
                     help=tr("Estimated value change after one calendar day, all else equal."))
        vega.metric("Vega · " + tr("Per point"), money(totals.get("Vega"), signed=True, currency=currency),
                    help=tr("Estimated value change if implied volatility rises by one percentage point."))
    dates = sorted({leg.mark.date for leg in legs if leg.mark})
    if dates:
        label = " – ".join(display_date(date.fromisoformat(d)) for d in dict.fromkeys((dates[0], dates[-1])))
        st.caption(" · ".join([currency, label] + ([tr("Mixed quote dates")] if len(dates) > 1 else [])))

    units = {"Delta": tr("Shares"), "Gamma": tr("Shares per price unit"), "Theta": tr("Per day"),
             "Vega": tr("Per volatility point"), "Rho": tr("Per rate point")}
    def sensitivities(label, values):
        return {tr("Contract"): label, **{
            name: format_message("{value:+,.4f}", value=values[name])
            if name == "Gamma" and values.get(name) is not None
            else signed_number(values.get(name))
            for name in units
        }}

    table = []
    for leg, row in zip(legs, rows):
        label = _contract(leg.balance.contract, leg.balance.quantity,
                          listing=not same_underlying, expiry=not same_expiry)
        table.append(sensitivities(label, row))
    if len(legs) > 1 and same_underlying:
        table.append(sensitivities(tr("Strategy"), totals))
    st.dataframe(
        table, hide_index=True, width="stretch", height="content",
        column_config={name: st.column_config.TextColumn(help=unit, alignment="right")
                       for name, unit in units.items()},
    )
    if len(legs) > 1:
        labels = {c.id: _contract(c, leg.balance.quantity) for c, leg in zip(contracts, legs)}
        selected = st.selectbox(tr("Contract"), list(labels), format_func=labels.get,
                                key="option_metrics_" + legs[0].balance.strategy.id)
        leg = next(x for x in legs if x.balance.contract.id == selected)
    else:
        leg = legs[0]
    _contract_metrics(leg, quotes.get(leg.balance.contract.id) if leg.mark else None)


def _contract_metrics(leg, quote):
    from portfolio_app.interface.shared.source_text import literal_label
    from portfolio_app.interface.views.derivatives.option_analysis_ui import _input_help, _summary

    c = leg.balance.contract
    spot = quote.spot if quote else None
    intrinsic_value = intrinsic(c, float(spot)) if spot else None
    extrinsic = (float(quote.premium) - intrinsic_value
                 if intrinsic_value is not None and quote.premium is not None else None)
    spread = quote.ask - quote.bid if quote and quote.ask and quote.bid else None
    relative = (spot / c.strike - 1) * (1 if c.right == "call" else -1) if spot else None
    leverage = leg.market_exposure / leg.value if leg.value and leg.market_exposure is not None else None

    def cash(value):
        return money(value, currency=c.currency)

    def pct(value):
        return percentage(100 * value, 2) if value is not None else "—"

    def group(title, values, help=None):
        st.markdown("**" + title + "**", help=help)
        st.dataframe([{"Metric": label, "Value": value} for label, value in values],
                     hide_index=True, width="stretch", height="content")

    a, b = st.columns(2)
    with a:
        group(tr("Contract details"), [
            (tr("Days left"), str((date.fromisoformat(c.expiry) - date.today()).days)),
            (tr("Moneyness"), pct(relative)),
            (tr("Intrinsic / unit"), cash(intrinsic_value)),
            (tr("Extrinsic / unit"), cash(extrinsic)),
            (tr("Exposure"), cash(leg.market_exposure)),
            (tr("Notional"), cash(spot * c.multiplier * leg.balance.quantity if spot else None)),
            (tr("Leverage"), f"{leverage:.2f}×" if leverage is not None else "—"),
        ])
    with b:
        group(tr("Market data"), [
            (tr("Date"), display_date(date.fromisoformat(quote.date)) if quote else "—"),
            (tr("Spot"), cash(spot)),
            (tr("Premium"), cash(quote.premium if quote else None)),
            (tr("Bid–ask spread"), cash(spread)),
            (tr("Implied volatility"), pct(quote.iv if quote else None)),
            (tr("Rate"), pct(quote.rate if quote else None)),
            (tr("Dividend yield"), pct(quote.dividend if quote else None)),
        ])
        if quote:
            st.caption(literal_label(_summary(quote) or quote.source), help=_input_help([(c, quote)]))


def execution_rows(events, contracts, currency):
    rows = []
    for index, event in enumerate(events):
        fills = event.fills
        day = display_date(date.fromisoformat(event.date))
        descriptions = [tr(f.effect).capitalize() + " · " + _contract(contracts[f.contract_id], f.quantity)
                        for f in fills]
        prices = ["—" if f.price is None else money(f.price, currency=currency)
                  if f.price == round(f.price, 2) else f"{f.price:f} {currency}" for f in fills]
        if event.net_premium is not None:
            prices = [tr("Net premium") + " " + money(event.net_premium, currency=currency, signed=True)]
        net = money(execution_cash(event, contracts), currency=currency, signed=True)
        rows.append(dict(
            id=event.id, date=event.date, sequence=event.sequence, order=index,
            removable=False, editable=can_correct(event),
            editLabel=format_message("Edit {name}", name=f"{day} · {descriptions[0]} · {net}"),
            cells=[day, "\n".join(descriptions), "\n".join(prices),
                   money(sum(f.fee for f in fills), currency=currency),
                   money(sum(f.tax for f in fills), currency=currency), net],
        ))
    return rows


def strategy_transactions(journal, strategy, views, key):
    events = [e for e in effective_events(journal)
              if isinstance(e, OptionEvent) and e.strategy_id == strategy.id]
    contracts = {c.id: c for c in journal.option_series}
    rows = execution_rows(events, contracts, strategy.currency)

    def choose(action, selected=None):
        st.session_state[key + "from_transactions"] = True
        st.session_state[key + "action"] = action
        st.session_state[key + "execution"] = selected

    with st.container(horizontal=True):
        for action in ("Adjust", "Close", "Roll", "Resolve"):
            if action in views:
                st.button(views[action], key=key + "transaction_" + action, on_click=choose, args=(action,))
    render_transaction_rows(
        rows, ["Date", "Transaction", "Premium", "Fees", "Taxes", "Net cash"],
        key=key + "executions", revision=sha256(repr(events).encode()).hexdigest(),
        on_edit=lambda identity: choose("Correct", identity), numeric=[2, 3, 4, 5],
    )
