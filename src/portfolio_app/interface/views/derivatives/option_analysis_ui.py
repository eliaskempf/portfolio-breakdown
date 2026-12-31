"""Display strategy results, evidence, and read-only scenario comparisons."""

from datetime import date, datetime, timezone
from dataclasses import replace
import math

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from portfolio_app.derivatives.option_model import intrinsic, payoff, sensitivities, with_greeks
from portfolio_app.derivatives.option_scenarios import scenario
from portfolio_app.interface.shared.currency_display import reporting_currency
from portfolio_app.interface.shared.language import tr
from portfolio_app.interface.views.derivatives.option_trade_ui import leg_editor
from portfolio_app.ledger.account_journal import OptionEvent, effective_events
from portfolio_app.ledger.options import execution_cash
from portfolio_app.market.option_market import Quote, csv_closes, read_quotes, save_closes, write_quotes
from portfolio_app.performance.history_observations import load_observations
from portfolio_app.performance.option_performance import OptionHistory
from portfolio_app.portfolio.holdings import DataError


def amount(value):
    return '—' if value is None else tr('Unlimited') if math.isinf(value) else f'{value:,.2f}'


def percent(value):
    return '—' if value is None else f'{value:.2%}'


def _curve_credit(source):
    if source and source.origin == 'US Treasury':
        if source.provider == 'yieldwatch':
            return tr('US Treasury via YieldWatch')
        return {'treasury-csv': 'US Treasury CSV', 'treasury-xml': 'US Treasury XML'}.get(source.provider)


def _summary(quote):
    # The table's CSV export includes this field, but omits caption help.
    parts = [str(quote.assumptions or '').partition('\n')[0]]
    if quote.curve:
        rate = _curve_credit(quote.curve.source)
        coverage = _curve_credit(quote.curve.mark_year)
        if rate:
            parts.append(rate)
        if coverage and coverage != rate:
            parts.extend((tr('January coverage'), coverage))
        if quote.curve.before_first_release:
            parts.append(tr('First January curve pending at check'))
    return ' · '.join(parts)


def _input_help(contracts):
    """Use only the evidence retained with each mark, including legacy quotes."""
    labels = {
        'Option chain': tr('Option chain'), 'Premium': tr('Premium'), 'Spot': tr('Spot'),
        'Rate': tr('Rate'), 'Dividend history': tr('Dividend history'),
        'Source not recorded': tr('Source not recorded'),
        'Implied by premium': tr('Implied by premium'),
        'Chain estimate without a separate timestamp': tr('Chain estimate without a separate timestamp'),
    }

    def field(text):
        if text.startswith('Retrieved '):
            return tr('Retrieved') + text[len('Retrieved'):]
        if text.startswith('Alternative ('):
            return tr('Alternative') + text[len('Alternative'):]
        return labels.get(text, text)

    blocks = []
    for contract, quote in contracts:
        details = str(quote.assumptions or '').splitlines()[1:]
        lines = [contract.label + ' · ' + quote.date]
        if quote.source == 'Manual':
            lines.append(tr('Manual') + ' · ' + tr('Saved') + ' ' + quote.retrieved)
        elif details:
            lines.extend(' · '.join(field(token) for token in line.split(' · ')) for line in details)
        else:
            lines.append(quote.source + ' · ' + tr('Retrieved') + ' ' + quote.retrieved)
            lines.append(tr('Some input sources were not recorded.'))
        if quote.curve and (coverage := _curve_credit(quote.curve.mark_year)):
            lines.append(' · '.join((tr('January coverage'), coverage,
                                     tr('Retrieved') + ' ' + quote.curve.mark_year.retrieved)))
        elif quote.curve and quote.curve.before_first_release:
            lines.append(' · '.join((tr('First January curve pending at check'), quote.curve.before_first_release)))
        # Render stored labels as text, never as Markdown links or images.
        blocks.append('  \n'.join('`' + line.replace('`', '’') + '`' for line in lines))
    if blocks:
        return '\n\n'.join([tr('Saved observations may differ from current market values.'), *blocks])


def _metrics(items):
    for col, (label, value) in zip(st.columns(len(items)), items):
        col.metric(label, value)


def legs_table(result):
    st.dataframe(
        [
            {
                tr('Contract'): x.balance.contract.label,
                tr('Contracts'): x.balance.quantity,
                tr('Value'): amount(x.value),
                tr('Realized'): amount(x.balance.realized),
                tr('Unrealized'): amount(x.unrealized),
                tr('Effective shares'): amount(x.effective_shares),
                tr('Exposure'): amount(x.market_exposure),
                tr('Source'): x.mark.source if x.mark else '',
                tr('Date'): x.mark.date if x.mark else '',
            }
            for x in result.legs
        ],
        hide_index=True,
    )
    if any(x.balance.quantity and x.balance.contract.expiry < date.today().isoformat() for x in result.legs):
        st.warning(tr('Confirm the outcome of expired legs.'))


def _payoff(legs, cash, *, shares=0, cost=0.0):
    if not legs:
        return
    if len({(c.expiry, c.underlying_id) for c, n in legs}) > 1:
        st.caption(tr('A single payoff requires one underlying and maturity.'))
        return
    result = payoff(legs, cash)
    _metrics(
        [
            (tr('Max profit'), amount(result.max_profit)),
            (tr('Max loss'), amount(result.max_loss)),
            (tr('Break-even'), ', '.join(map(amount, result.breakevens)) or '—'),
        ]
    )
    x, y = zip(*result.points)
    plot = go.Figure(go.Scatter(x=x, y=y, mode='lines', name=tr('Options')))
    if shares:
        plot.add_scatter(x=x, y=[shares * (v - cost) for v in x], name=tr('Shares'), mode='lines')
    plot.update_layout(
        height=310,
        xaxis_title=tr('Underlying at expiry'),
        yaxis_title=tr('Gain'),
        margin=dict(t=10, b=10),
        showlegend=bool(shares),
    )
    st.plotly_chart(plot, width='stretch')


def analyse(result, quotes):
    active = [x for x in result.legs if x.balance.quantity]
    if result.transfer_pending:
        st.warning(tr('Missing share transfer price.'))
    else:
        _payoff([(x.balance.contract, x.balance.quantity) for x in active], result.net_cash)
    rows = []
    inputs = []
    for x in active:
        c = x.balance.contract
        q = quotes.get(c.id) if x.mark else None
        scale = c.multiplier * x.balance.quantity
        intrinsic_value = intrinsic(c, float(q.spot)) if q and q.spot else None
        notional = scale * float(q.spot) if q and q.spot else None
        delta = float(x.effective_shares) if x.effective_shares is not None else None
        row = {
            tr('Contract'): c.label,
            tr('Days left'): (date.fromisoformat(c.expiry) - date.today()).days,
            tr('Notional'): notional,
            'Delta': delta,
            tr('Leverage'): float(x.market_exposure / x.value)
            if x.value and x.market_exposure is not None
            else None,
            tr('Intrinsic / unit'): intrinsic_value,
            tr('Extrinsic / unit'): float(q.premium) - intrinsic_value
            if intrinsic_value is not None and q.premium is not None
            else None,
        }
        if q:
            inputs.append((c, q))
            row.update(
                {
                    'IV': percent(q.iv),
                    tr('Source'): q.source,
                    tr('Date'): q.date,
                    tr('Rate'): percent(q.rate),
                    tr('Dividend yield'): percent(q.dividend),
                    tr('Assumptions'): _summary(q),
                    'Spot': amount(q.spot),
                    tr('Moneyness'): percent(
                        (q.spot / c.strike - 1) * (1 if c.right == 'call' else -1) if q.spot else None
                    ),
                    tr('Bid–ask spread'): amount(q.ask - q.bid if q.ask and q.bid else None),
                }
            )
            try:
                g = sensitivities(c, q.date, q.spot, q.rate, q.dividend, q.iv, q.premium)
                row.update(Gamma=g.gamma * scale, Theta=g.theta * scale, Vega=g.vega * scale, Rho=g.rho * scale)
            except DataError:
                pass
            for field in ('gamma', 'theta', 'vega', 'rho'):
                if getattr(q, field) is not None:
                    row[field.title()] = float(getattr(q, field)) * scale
        rows.append(row)
    if rows:
        if len({x.balance.contract.underlying_id for x in active}) == 1:
            rows.append(
                {
                    tr('Contract'): tr('Total'),
                    **{
                        k: sum(r[k] for r in rows)
                        for k in ('Delta', 'Gamma', 'Theta', 'Vega', 'Rho')
                        if all(r.get(k) is not None for r in rows)
                    },
                }
            )
        st.dataframe(pd.DataFrame(rows), hide_index=True)
        st.caption(
            tr(
                'Signed totals. Delta in shares, gamma per price unit, theta per day, vega and rho per percentage point. Mixed dates are indicative.'
            ),
            help=_input_help(inputs),
        )


def performance(directory, journal, strategy, key, result, marks):
    store, _ = load_observations(directory)
    options = list(dict.fromkeys([strategy.currency, reporting_currency()]))
    currency = st.selectbox(tr('Currency'), options) if len(options) > 1 else options[0]
    options = {'': tr('Strategy'), **{x.balance.contract.id: x.balance.contract.label for x in result.legs}}
    contract_id = st.selectbox(tr('Contract'), list(options), format_func=options.get, key=key + 'leg')
    history = OptionHistory(journal, store, strategy.id, currency, contract_id=contract_id, current=marks)
    first = date.fromisoformat(
        min(
            history.start,
            min(
                e.date
                for e in effective_events(journal)
                if isinstance(e, OptionEvent) and e.strategy_id == strategy.id
            ),
        )
    )
    period = st.session_state.pop('option_requested_dates', None)
    if period and all(period):
        begin, end = map(date.fromisoformat, period)
        st.session_state[key + 'period'] = (max(first, begin), max(first, end))
    dates = st.date_input(
        tr('Performance period'),
        (first, date.today()),
        min_value=first,
        max_value=date.today(),
        key=key + 'period',
    )
    if len(dates) != 2:
        return
    result = history.report(dates[1].isoformat(), dates[0].isoformat())
    last = result.points[-1]
    _metrics(
        [
            (tr('Gain') + ' · ' + currency, amount(result.period_gain)),
            ('TWR', percent(result.twr)),
            ('XIRR', percent(result.xirr)),
        ]
    )
    _metrics(
        [
            (tr('Allocated capital'), amount(last.capital)),
            (tr('Funded equity'), amount(last.equity)),
            (tr('Lifetime contribution'), amount(last.contribution)),
        ]
    )
    if result.reasons:
        st.caption(' · '.join(map(tr, result.reasons[:4])))
    values = [float(p.gain) if p.gain is not None else None for p in result.points]
    days = [p.day for p in result.points]
    if len(days) > 1 and any(v is not None for v in values):
        plot = go.Figure(go.Scatter(x=days, y=values, mode='lines+markers', marker_size=3, connectgaps=False))
        plot.update_layout(height=280, margin=dict(t=10, b=10), yaxis_title=tr('Cumulative gain'))
        st.plotly_chart(plot, width='stretch')
    with st.expander(tr('Daily closes and coverage')):
        st.dataframe(
            pd.DataFrame(
                {
                    tr('Date'): days,
                    tr('Gain'): values,
                    tr('Daily change'): pd.Series(values, dtype=float).diff(),
                    tr('Value'): [amount(p.mark) for p in result.points],
                    tr('Missing'): [' · '.join(p.missing) for p in result.points],
                }
            ),
            hide_index=True,
        )
    contracts = {c.id: c for c in journal.option_series}
    st.dataframe(
        [
            {
                tr('Date'): e.date,
                tr('Contract'): ', '.join(f'{f.quantity:+d} {contracts[f.contract_id].label}' for f in e.fills),
                tr('Net cash') + ' · ' + strategy.currency: amount(
                    None if contract_id and e.net_premium is not None else execution_cash(e, contracts)
                ),
                tr('Fees'): amount(sum(f.fee for f in e.fills)),
                tr('Taxes'): amount(sum(f.tax for f in e.fills)),
            }
            for e in history.events
            if days[0] <= e.date <= days[-1]
        ],
        hide_index=True,
    )


def evidence(directory, journal, result, quotes, revision):
    c = st.selectbox(tr('Contract'), [x.balance.contract for x in result.legs], format_func=lambda x: x.label)
    q = quotes.get(c.id)
    if st.session_state.get('option_active_contract') != c.id:
        for field in (
            'premium',
            'spot',
            'delta',
            'rate',
            'dividend',
            'iv',
            'closing',
            'gamma',
            'vega',
            'theta',
            'rho',
        ):
            st.session_state.pop('mark_' + field, None)
        st.session_state.option_active_contract = c.id
    if q:
        st.caption(
            ' · '.join(
                [tr(q.source), q.date, amount(q.premium) + ' ' + c.currency, 'Δ ' + amount(q.delta), _summary(q)]
            ),
            help=_input_help([(c, q)]),
        )
    mode = st.radio(tr('Source'), [tr('Current mark'), tr('Daily close'), 'CSV'], horizontal=True)
    today = date.today()
    if mode == tr('Current mark'):
        if c.expiry < today.isoformat():
            st.info(tr('Confirm expiry or enter a historical close.'))
            return
        a, b, d = st.columns(3)
        day = a.date_input(tr('Date'), today, max_value=today)
        premium = b.number_input(tr('Premium'), key='mark_premium', min_value=0.0, value=None, format='%.4f')
        spot = d.number_input(tr('Spot'), key='mark_spot', min_value=0.0, value=None, format='%.4f')
        delta = st.number_input(
            tr('Long unit delta'), key='mark_delta', min_value=-1.0, max_value=1.0, value=None, format='%.5f'
        )
        with st.expander(tr('Estimate Greeks')):
            a, b, d = st.columns(3)
            rate = a.number_input(tr('Annual rate (%)'), key='mark_rate', value=None)
            dividend = b.number_input(tr('Dividend yield (%)'), key='mark_dividend', min_value=0.0, value=None)
            iv = d.number_input(tr('IV (%)'), key='mark_iv', min_value=0.0, value=None)
        with st.expander(tr('Broker Greeks per long unit')):
            st.caption(tr('Theta per day. Vega and rho per percentage point.'))
            extras = {
                field: col.number_input(tr(field.title()), key='mark_' + field, value=None, format='%.6f')
                for field, col in zip(('gamma', 'theta', 'vega', 'rho'), st.columns(4))
            }
        if st.button(tr('Save quote'), type='primary', key=f'{revision}_{c.id}'):
            if premium is delta is None and (iv is None or None in (spot, rate, dividend)):
                raise DataError(tr('Enter a premium or delta.'))
            if q and day.isoformat() < q.date:
                raise DataError(tr('Use daily closes for earlier dates.'))
            if q and day.isoformat() == q.date:
                if premium is None:
                    premium = q.premium
                if spot is None:
                    spot = q.spot
            q = Quote(
                c.id,
                day.isoformat(),
                premium,
                spot,
                'Manual',
                datetime.now(timezone.utc).isoformat(),
                delta=delta,
                rate=None if rate is None else rate / 100,
                dividend=None if dividend is None else dividend / 100,
                iv=None if iv is None else iv / 100,
                assumptions=tr('Manual'),
                **extras,
            )
            if None not in (rate, dividend, spot):
                try:
                    model = with_greeks(c, q)
                    q = replace(model, delta=delta if delta is not None else model.delta)
                except DataError as exc:
                    if q.premium is None and q.delta is None:
                        raise
                    st.session_state.option_model_warning = str(exc)
            q.mark(c)  # Validate the sign before persisting a manual delta.
            write_quotes(directory, quotes | {c.id: q}, revision)
            st.rerun()
    else:
        _, rev = load_observations(directory)
        if mode == 'CSV':
            st.code('contract,date,close,currency')
            st.code(c.provider_symbol or c.id)
            file = st.file_uploader(tr('Option closes'), type='csv')
            if not file:
                return
            rows = csv_closes(file.getvalue().decode('utf-8-sig'), journal.option_series)
        else:
            end = min(today, date.fromisoformat(c.expiry))
            day = st.date_input(tr('Date'), end, max_value=end)
            price = st.number_input(
                tr('Closing premium'), key='mark_closing', min_value=0.0, value=None, format='%.4f'
            )
            if not price:
                return
            rows = [(c, day.isoformat(), price)]
        st.dataframe(
            [{tr('Contract'): c.label, tr('Date'): d, tr('Price'): str(v)} for c, d, v in rows], hide_index=True
        )
        if st.button(tr('Confirm closes and corrections'), key=str(rev)):
            n = save_closes(directory, rows, manual=True, expected_revision=rev)
            st.success(f'{tr("Saved")} · {n}')


def simulate(snapshot, results, key, exposure):
    from portfolio_app.interface.shared.visible_choices import choose

    st.caption(tr('Hypothetical purchase from cash. Other holdings stay fixed. Nothing is saved.'))
    target = reporting_currency()
    choices = {'': tr('New scenario')}
    for k, r in results.items():
        if any(x.balance.quantity for x in r.legs):
            choices[k] = r.legs[0].balance.strategy.name
    copy = choose(tr('Copy open legs'), choices, key + 'copy')
    if copy is None:
        return
    if copy:
        result = results[copy]
        currency = result.currency
        legs = [(x.balance.contract, x.balance.quantity) for x in result.legs if x.balance.quantity]
        debit = st.number_input(
            tr('Entry debit + / credit −'), value=float(result.value) if result.value is not None else None
        )
        if debit is None:
            return
    else:
        from portfolio_app.derivatives.derivative_types import CURRENCIES

        currency = st.radio(
            tr('Premium currency'), CURRENCIES, index=CURRENCIES.index(target), key=key + 'currency', horizontal=True
        )
        rows = leg_editor(snapshot.holdings, currency, key, offline=True, simulation=True)
        if not rows or any(c is None or not qty or price is None for c, qty, price, _ in rows):
            return
        legs = [(c, n) for c, n, p, e in rows]
        debit = sum(c.multiplier * n * p for c, n, p, e in rows)
    first = legs[0][0]
    initial = float(first.strike)
    last = min(date.fromisoformat(c.expiry) for c, n in legs)
    if last < date.today():
        raise DataError(tr('Select unexpired contracts.'))
    a, b, d = st.columns(3)
    entry = a.number_input(tr('Starting spot'), min_value=0.01, value=initial)
    spot = b.number_input(tr('Scenario spot'), min_value=0.01, value=initial * 1.1)
    day = d.date_input(tr('Scenario date'), date.today(), min_value=date.today(), max_value=last)
    a, b, d = st.columns(3)
    iv = a.number_input(tr('IV (%)'), min_value=0.01, value=25.0) / 100
    rate = b.number_input(tr('Annual rate (%)'), value=3.0) / 100
    dividend = d.number_input(tr('Dividend yield (%)'), min_value=0.0, value=0.0) / 100
    baseline = {}
    if exposure and exposure.exposure_complete and currency == target:
        amounts = exposure.exposures
        baseline = dict(
            equity=exposure.net_equity,
            gross=exposure.market_amount(gross=True),
            underlying=amounts.loc[amounts.asset_id.eq(first.underlying_id)].market_exposure_reporting.sum(),
        )
    if not baseline:
        st.caption(tr('Portfolio comparison requires complete exposure in the scenario currency.'))
    size = abs(legs[0][1])
    shares = first.multiplier * size
    st.caption(f'{currency} · {tr("Shares")} × {shares} · {tr("ATM call")} × {size}')
    from portfolio_app.ledger.options import OptionSeries

    benchmark = OptionSeries(
        first.underlying_id, first.listing, currency, last.isoformat(), entry, 'call', first.multiplier
    )
    call_cost = (
        sensitivities(benchmark, date.today().isoformat(), entry, rate, dividend, iv).value * shares
        if last > date.today()
        else None
    )
    alternatives = [(tr('Options'), legs, debit, 0), (tr('Shares'), [], entry * shares, shares)]
    if call_cost is not None:
        alternatives.append((tr('ATM call'), [(benchmark, size)], call_cost, 0))
    table = []
    for name, contract_list, cost, stock in alternatives:
        what = scenario(contract_list, cost, day.isoformat(), spot, rate, dividend, iv, shares=stock, **baseline)
        table.append(
            {
                tr('Investment'): name,
                tr('Debit'): amount(cost),
                tr('Gain'): amount(what.gain),
                'Delta': amount(what.shares),
                'Gamma': amount(what.gamma),
                'Theta': amount(what.theta),
                'Vega': amount(what.vega),
                'Rho': amount(what.rho),
                tr('Net equity'): amount(what.equity),
                tr('Underlying / equity'): percent(what.weight),
                tr('Gross leverage'): amount(what.gross_multiple),
            }
        )
    st.markdown('**' + (tr('Model estimate') if day < last else tr('At first expiry')) + f' · {currency}**')
    st.dataframe(table, hide_index=True)
    st.markdown('**' + tr('Expiration payoff') + '**')
    _payoff(legs, -debit, shares=shares, cost=entry)
