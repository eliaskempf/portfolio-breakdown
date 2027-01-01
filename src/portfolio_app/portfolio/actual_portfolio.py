"""Project the private account journal into ordinary valuation and exposure units.

Cash links replace existing cash contributions. Futures contribute only unsettled
claims to wealth; their signed notional is a separate measure.
"""
from dataclasses import dataclass
from decimal import Decimal
from io import StringIO

import pandas as pd

from portfolio_app.portfolio.holdings import DataError, parse_holdings
from portfolio_app.market.fx import current_rate
from portfolio_app.market.prices import QuoteSnapshot
from portfolio_app.portfolio.row_evidence import RowEvidence
from portfolio_app.portfolio.valuation import ValuationSources
from portfolio_app.workspace.storage import save_document
from portfolio_app.portfolio.positions import read_snapshot
from portfolio_app.workspace.workspace_lock import workspace_lock


def validate_links(journal, holdings):
    indexed = holdings.set_index('position_id')
    from portfolio_app.ledger.account_journal import effective_events
    openings = {(e.account_id,e.currency):e.amount for e in effective_events(journal) if e.kind == 'cash_open'}
    for link in journal.cash_links:
        if link.position_id not in indexed.index:
            raise DataError('An adopted cash holding is missing. Reconcile the account binding before continuing.')
        row = indexed.loc[link.position_id]
        unit = row.get('manual_price', 1)
        unit = unit if pd.notna(unit) and unit != '' else 1
        source_amount = Decimal(str(row.shares)) * Decimal(str(unit))
        if source_amount.quantize(Decimal('.01')) != openings.get((link.account_id,link.currency)):
            raise DataError('An adopted cash holding changed outside Accounts. Restore its opening snapshot or reconcile the binding before continuing.')
        if row.get('instrument_type') != 'cash':
            raise DataError('An adopted cash holding is no longer cash. Reconcile its account binding.')
        currency = row.get('manual_price_currency', '')
        currency = currency if isinstance(currency, str) and currency else row.get('acquisition_currency', '')
        if isinstance(currency, str) and currency and currency != link.currency:
            raise DataError('An adopted cash holding changed currency. Reconcile its account binding.')
    for link in journal.holding_links:
        if link.position_id not in indexed.index:
            raise DataError('An account-linked holding is missing. Reconcile its account binding.')


def position_keys_content(path, snapshot):
    """Freeze only the existing effective identities in a legacy holdings document."""
    raw = pd.read_csv(StringIO(path.read_text(encoding='utf-8-sig')), dtype=str, keep_default_na=False)
    raw['position_key'] = snapshot.holdings.position_id.tolist()
    content = raw.to_csv(index=False)
    parse_holdings(content)
    return content


def freeze_position_keys(directory, expected_revision):
    """Identity-only save; existing effective IDs and financial data are retained."""
    path = directory / 'holdings.csv'
    with workspace_lock(directory):
        snapshot = read_snapshot(path)
        if snapshot.revision != expected_revision:
            raise DataError('Holdings changed. Reload before linking an account.')
        if 'position_key' in snapshot.holdings or not path.exists():
            return snapshot
        content = position_keys_content(path, snapshot)
        save_document(path, content, expected_revision)
        return read_snapshot(path)


def assert_cash_editable(path, position_ids):
    from portfolio_app.ledger.account_journal import load_journal
    journal, _ = load_journal(path.parent)
    adopted = {x.position_id for x in journal.cash_links}
    if adopted.intersection(position_ids):
        raise DataError('This cash balance is maintained in Accounts. Record a dated reconciliation there.')


@dataclass(frozen=True)
class _AccountFX:
    rate: float | None = None
    status: str = 'not_required'
    observed_at: str = ''
    age_hours: float = float('nan')
    evidence: ValuationSources = ValuationSources()


def _account_rate(prices, currency, target, manual_rates, refresh):
    from portfolio_app.ledger.account_observations import manual_conversion
    manual, path = manual_conversion(manual_rates, currency, target)
    if manual is not None:
        # A recorded day is not an instant. Do not assign midnight or an age.
        return _AccountFX(manual, 'manual' if path else 'identity',
                          min((day for _, _, day in path), default=''),
                          evidence=ValuationSources(manual_fx=path))
    result = current_rate(prices, currency, target, refresh=refresh)
    quote = result.quote
    if quote is None:
        return _AccountFX(status='unavailable')
    age = max(0., (prices.now() - quote.observed_at).total_seconds() / 3600)
    return _AccountFX(float(quote.price), result.status, quote.observed_at.isoformat(),
                      age, ValuationSources(fx=quote.source))


def journal_positions(valued, journal, prices, *, reporting_currency='EUR', marks=None, fx_rates=None, valuations=None, now=None, state=None,
                      index_proxies=(), option_marks=None, refresh=False, source_holdings=None, historical=None):
    from portfolio_app.derivatives.index_proxies import DEFAULT_PROXIES, listed_product
    proxies = {**DEFAULT_PROXIES, **dict(index_proxies)}
    from portfolio_app.ledger.account_journal import replay
    if source_holdings is None:
        source_holdings = valued
    validate_links(journal, source_holdings)
    state = replay(journal) if state is None else state
    marks = marks or {}
    from portfolio_app.derivatives.futures_valuation import freshness, select_valuations, valuation_fields
    if valuations is None:
        valuations = select_valuations(journal, now=now, state=state)
        # This projection API accepts caller-selected prices. The application
        # selects manual/automatic observations with load_valuations beforehand.
        for identity, observation in marks.items():
            balance = state.positions.get(identity)
            if balance and observation.contract_id == balance.contract.id:
                valuations[identity] = freshness(observation, now=now, contract=balance.contract, closed=not balance.quantity)
    accounts = {a.id: a.name for a in journal.accounts}
    accounts.update(dict.fromkeys(journal.standalone_options, ''))
    banks = {a.id: a for a in journal.accounts if a.cash_type}
    linked = {(x.account_id, x.currency): x.position_id for x in journal.cash_links}
    original = source_holdings.set_index('position_id')
    result = valued.loc[~valued.position_id.isin(linked.values())].copy()
    for binding in journal.holding_links:
        result.loc[result.position_id.eq(binding.position_id), 'account'] = accounts[binding.account_id]
        result.loc[result.position_id.eq(binding.position_id), 'account_id'] = binding.account_id
    for book in journal.securities:
        if not book.account_id or not book.active:
            continue
        matches = result.position_id.eq(book.position_id)
        if matches.any():
            if not book.custody_id:
                result.loc[matches, 'account'] = accounts[book.account_id]
            result.loc[matches, 'account_id'] = book.account_id
    quotes = prices if isinstance(prices, QuoteSnapshot) else QuoteSnapshot(prices)
    rates: dict[str, _AccountFX] = {}
    replacements = {}
    def converted(amount, currency):
        # Funded investment displays also convert reference capital and posted
        # P&L using these rates, even after their cash and open claims reach zero.
        if amount == 0 and not journal.investments:
            return 0.
        if currency not in rates:
            rates[currency] = _account_rate(quotes, currency, reporting_currency, fx_rates or {}, refresh)
        if amount == 0:
            return 0.
        rate = rates[currency].rate
        return float(amount) * rate if amount is not None and rate is not None else float('nan')
    rows = []
    def row(identity, account_id, currency, amount, name, kind, *, funded=False, **extra):
        reported = converted(amount, currency)
        fx_needed = (amount != 0 or funded
                     or (kind == 'future' and extra['signed_notional_reporting'] != 0)
                     or (kind == 'option' and extra['delta_exposure_reporting'] != 0))
        fx = rates[currency] if fx_needed else _AccountFX()
        replacements[identity] = fx.evidence
        base = dict(position_id=identity, id=identity, name=name, short_name='', ticker='', isin='',
            shares=1., instrument_type=kind, exposure_kind='non_equity',
            quote_currency=currency, acquisition_currency=currency, reporting_currency=reporting_currency,
            current_value_reporting=reported, current_price=float(amount) if amount is not None else float('nan'),
            current_value_native=float(amount) if amount is not None else float('nan'),
            current_fx_rate=rates[currency].rate if currency in rates else None,
            fx_to_reporting=fx.rate if fx.rate is not None else float('nan'),
            fx_observed_at=fx.observed_at, fx_age_hours=fx.age_hours,
            account=accounts[account_id], account_id=account_id, portfolio='', bucket_id='',
            within_bucket_target=float('nan'), target_allocation=float('nan'), acquisition_price=float('nan'),
            cost_basis=float('nan'), cost_basis_reporting=float('nan'), unrealized_gain=float('nan'),
            unrealized_gain_reporting=float('nan'), return_pct=float('nan'), cost_estimated=False,
            price_status='manual', fx_status=fx.status,
            price_observed_at=extra.get('quote_at') or extra.get('quote_date') or '',
            valuation_note='Recorded account balance; notional is not wealth.',
            performance_note='Account transaction history is shown in Accounts; pre-snapshot returns may be unknown.',
            journal_managed=True)
        base.update(extra)
        if fx.status == 'stale':
            base['valuation_note'] += ' Using a stale exchange rate.'
        elif fx.status == 'unavailable':
            base['valuation_note'] += f' Missing {currency}/{reporting_currency} exchange rate.'
        if kind == 'cash':
            from portfolio_app.performance.performance import cash_performance_note
            base['performance_note'] = cash_performance_note(currency, reporting_currency)
        rows.append(base)
    balances = dict(state.cash)
    for bank in banks.values():
        balances.setdefault((bank.id, bank.denomination), None)
    for (account, currency), amount in balances.items():
        identity = linked.get((account, currency), f'account-cash:{account}:{currency}')
        extra = {}
        if identity in original.index:
            prior = original.loc[identity]
            extra = {key: prior.get(key, '') for key in ('bucket_id', 'portfolio')}
        name = f'{accounts[account]} · {currency} cash'
        if account in banks:
            extra['fixed_cash'] = True
            name = banks[account].name
            extra.setdefault('bucket_id', banks[account].bucket_id)
            if identity in original.index:
                extra.update({key: prior.get(key, float('nan')) for key in ('within_bucket_target', 'target_allocation')})
        row(identity, account, currency, None if (account, currency) in state.unknown_cash else amount, name,
            'liability' if amount is not None and amount < 0 else 'cash', **extra)
    for (account, currency, loan), amount in state.loans.items():
        if amount:
            row(f'account-loan:{account}:{currency}:{loan}', account, currency, -amount,
                f'{accounts[account]} · {loan}', 'liability')
    if state.options:
        from portfolio_app.derivatives.option_valuation import value_leg
        from datetime import date
        today = (now.date() if now else date.today()).isoformat()
        for leg in state.options.values():
            if not leg.quantity:
                continue
            contract, strategy = leg.contract, leg.strategy
            result_leg = value_leg(leg, option_marks or {}, today)
            mark = result_leg.mark
            note = ('Signed option value. Premium cash is in the account balance.' if strategy.account_id
                    else 'Signed option value. Cash not tracked.')
            if mark and mark.refresh_failed:
                note += ' Option refresh failed. Using the saved premium.'
            elif mark and mark.inputs_incomplete:
                note += ' Option model inputs could not be refreshed.'
            row(leg.id, strategy.scope_id, contract.currency, result_leg.value,
                f'{strategy.name} · {contract.label}', 'option',
                contracts=leg.quantity, strategy_id=strategy.id, option_strategy_name=strategy.name, bucket_id=strategy.bucket_id,
                exposure_kind='equity', contract_id=contract.id, underlying_id=contract.underlying_id,
                underlying_name=contract.listing, effective_shares=result_leg.effective_shares,
                delta_exposure_reporting=converted(result_leg.market_exposure, contract.currency),
                price_status=('unavailable' if result_leg.value is None else 'stale' if mark.date < today
                              else 'manual' if mark.source == 'Manual'
                              else 'cached fallback' if mark.refresh_failed else 'fresh'),
                price_source=mark.source if mark else '',
                option_retrieved=mark.retrieved if mark else '',
                option_price_inputs=mark.price_inputs if mark else '',
                option_inputs_incomplete=bool(mark and mark.inputs_incomplete),
                quote_date=mark.date if mark else '',
                valuation_note=note)
        from portfolio_app.derivatives.option_holdings import option_figures
        option_figures(journal, state, rows, reporting_currency, historical)
    for identity, balance in state.positions.items():
        contract, spec = balance.contract, balance.spec
        valuation = valuations[identity]
        observation = valuation.observation
        mark = observation.price if observation is not None else None
        pending = sum((p.amount for p in state.pending.values() if p.position_id == identity and p.currency == contract.currency), Decimal(0))
        amount = balance.unsettled_pnl(mark) + pending if mark is not None else (pending if balance.quantity == 0 else None)
        notional = balance.notional(mark) if mark is not None else (Decimal(0) if not balance.quantity else None)
        product = listed_product(contract) if balance.quantity and not spec.proxy_position_id else ''
        row(identity, spec.account_id, contract.currency, amount, f'{contract.product} {contract.expiry}', 'future',
            exposure_kind='equity', bucket_id=spec.bucket_id, contracts=balance.quantity,
            signed_notional_reporting=converted(notional, contract.currency),
            unit_exposure_reporting=converted(contract.multiplier * mark, contract.currency) if mark is not None else float('nan'),
            point_multiplier=float(contract.multiplier), return_convention=contract.return_convention,
            product=contract.product, funded=bool(spec.investment_id), contract_currency=contract.currency,
            proxy_position_id=spec.proxy_position_id, contract_id=contract.id,
            index_proxy_product=product, index_proxy_isin=proxies.get(product, ''),
            mark_price=float(mark) if mark is not None else float('nan'),
            **valuation_fields(valuation),
            valuation_note='Unsettled P&L and outstanding cash claims only; settled P&L is in account cash.')
    # Delayed internal transfers are wealth in transit, counted at neither endpoint.
    bank_categories = {r['account_id']: r['bucket_id'] for r in rows if r['account_id'] in banks}
    for identity, pending in state.pending.items():
        if not pending.position_id or pending.currency != state.positions[pending.position_id].contract.currency:
            row(f'account-pending:{identity}', pending.account_id, pending.currency, pending.amount,
                f'{accounts[pending.account_id]} · cash in transit', 'cash',
                bucket_id=bank_categories.get(pending.account_id, ''), fixed_cash=pending.account_id in banks)
    if rows:
        result = pd.concat([result, pd.DataFrame(rows)], ignore_index=True)
    result.attrs = dict(valued.attrs, reporting_currency=reporting_currency, actual_accounts=True,
                        account_fx_rates={currency: fx.rate for currency, fx in rates.items()})
    prior = valued.attrs.get('valuation_sources')
    result.attrs['valuation_sources'] = (prior.updated(replacements) if isinstance(prior, RowEvidence)
                                          else RowEvidence(replacements))
    result.attrs['futures_freshness'] = {identity: value.context for identity, value in valuations.items()
                                      if value.context is not None}
    result.attrs['futures_freshness_names'] = result.set_index('position_id')['name'].to_dict()
    return result


def capital_plan_positions(valued):
    """Keep ordinary holdings and named cash, including outstanding bank claims."""
    if 'journal_managed' not in valued:
        return valued
    from portfolio_app.portfolio.rebalancing import fixed_cash
    return valued.loc[~valued.journal_managed.eq(True) | fixed_cash(valued)]
