"""Per-position history diagnostics using the existing coverage and metric rules."""
from dataclasses import dataclass
from portfolio_app.performance.history_diagnostics import issue_kind, issue_tree
from datetime import date

from portfolio_app.performance.history_observations import HistoryScope, active_observations
from portfolio_app.performance.history_valuation import option_subjects
from portfolio_app.performance.history_view import full_history_summary
from portfolio_app.performance.personal_performance import HistoryCalculation
from portfolio_app.ledger.security_history import current_records


@dataclass(frozen=True)
class HistoryStatus:
    position_id: str
    transactions: str
    market: str
    action: str
    target: str
    screen: str
    scope: HistoryScope
    reasons: tuple[str, ...] = ()
    needs_attention: bool = True
    start: str = ''
    end: str = ''
    money_weighted: str = '—'
    time_weighted: str = '—'
    freshness: str = ''


def position_history_statuses(holdings, journal, observations, *, target='EUR', today=None):
    """Assess saved evidence once per scope; do not download or infer missing facts."""
    today = today or date.today()
    end = today.isoformat()
    calculation = HistoryCalculation(journal, observations)
    books = {book.position_id: book for book in journal.securities}
    owners = {item.position_id: item.account_id for item in journal.cash_links}
    owners.update({item.id: item.account_id for item in (*journal.positions, *journal.investments)})
    options = {s.id: s.performance_id for s in journal.option_strategies}
    owners.update({pool.id: owners[pool.members[0]] for pool in journal.active_strategies})
    account_ids = set(journal.performance_ids)
    latest_prices, latest_values = {}, {}
    for observation in active_observations(calculation.observations):
        if observation.date <= end and observation.side == 'close':
            index = latest_prices if observation.kind == 'price' else latest_values if observation.kind == 'value' else None
            if index is not None:
                index[observation.subject] = max(index.get(observation.subject, ''), observation.date)
    summaries, results = {}, []
    for row in holdings.itertuples():
        identity = row.position_id
        book = books.get(identity)
        account = owners.get(identity)
        if getattr(row, 'instrument_type', '') == 'option':
            account = options.get(row.strategy_id)
        if not book and not account and getattr(row, 'account_id', None) in account_ids:
            account = row.account_id
        account_managed = bool(account) or getattr(row, 'instrument_type', '') in {'cash', 'future'}
        scope = HistoryScope(accounts=(account,)) if account else HistoryScope((identity,))
        route = 'accounts' if account_managed else 'transactions'
        if not book and not account:
            results.append(HistoryStatus(identity, 'No account history' if account_managed else 'No history',
                '—', 'Open account journal' if account_managed else 'Add transactions', route, 'list', scope))
            continue
        if book and not book.active:
            recorded = bool(current_records(book))
            results.append(HistoryStatus(identity, 'Not applied' if recorded else 'No history', '—',
                'Review transactions' if recorded else 'Add transactions', route, 'review' if recorded else 'list', scope))
            continue
        dates = calculation.event_dates(scope)
        if not dates:
            results.append(HistoryStatus(identity, 'No account history', '—', 'Open account journal', 'accounts', 'list', scope))
            continue
        pending = False
        if book:
            pending = any(event.id not in book.active_ids for event in current_records(book))
        if scope not in summaries:
            subjects = set(scope.positions)
            subjects.update(b.instrument_id for b in journal.securities if b.position_id in scope.positions)
            subjects.update(p.id for p in journal.positions if p.account_id in scope.accounts)
            subjects.update(p.contract_id for p in journal.positions if p.account_id in scope.accounts)
            if journal.option_strategies:
                subjects.update(option_subjects(calculation._account_events, scope.accounts))
            latest = max([dates[0], *(stamp for stamp in dates if stamp <= end),
                          *(latest_prices[subject] for subject in subjects if subject in latest_prices),
                          latest_values.get(scope.key, '')])
            # Cash/account balances can be valued today without a market quote.
            if scope.accounts and not subjects:
                latest = end
            view = full_history_summary(calculation, scope, date.fromisoformat(latest), target)
            # Check the recorded interval, not invented weekend/today prices.
            coverage = calculation.coverage(scope, dates[0], latest)
            reasons = [*coverage, *view.all_result.value_reasons, *view.all_result.flow_reasons,
                       *view.all_result.capital_reasons, *view.all_result.money_weighted_reasons,
                       *view.all_result.time_weighted_reasons]
            # Interior gaps can be joined in charts and need not block endpoint
            # metrics. Flag required inputs and unsupported latest evidence.
            if latest > view.all_end:
                reasons.extend(calculation.value(scope, latest, target).reasons)
            summaries[scope] = view, coverage, tuple(dict.fromkeys(reasons)), latest
        view, coverage, reasons, latest = summaries[scope]
        transaction_issues = list(coverage)
        cost_issues = [reason for reason in view.all_result.capital_reasons if issue_kind(reason) == 'transaction']
        transaction_issues.extend(cost_issues)
        transactions = ('Unapplied changes' if pending else 'Needs transaction details' if transaction_issues else
                        'Applied')
        evidence_reasons = tuple(issue_tree(reasons))
        missing_prices = any(issue_kind(reason) == 'price' for reason in evidence_reasons)
        missing_fx = any(issue_kind(reason) == 'fx' for reason in evidence_reasons)
        market = ('Prices and FX missing' if missing_prices and missing_fx else 'Prices missing' if missing_prices else
                  'FX / cash inputs missing' if missing_fx else 'Available' if view.useful else 'Starting value only')
        market_issue = missing_prices or missing_fx
        mwr = 'Available' if view.all_result.money_weighted is not None else 'Unavailable' if view.useful else '—'
        twr = 'Available' if view.all_result.time_weighted is not None else 'Unavailable' if view.useful else '—'
        method_issue = view.useful and (mwr == 'Unavailable' or twr == 'Unavailable')
        if pending or transaction_issues:
            action, screen = 'Review transactions', 'review'
        elif market_issue:
            action, screen = 'Review market data', 'list'
            route = 'accounts' if account_managed else 'holdings'
        else:
            action, screen = 'View history', 'list'
            route = 'accounts' if account_managed else 'holdings'
        if account_managed:
            action = 'Open account journal'
        current = calculation.value(scope, end, target)
        carried = sorted({item.as_of for item in current.evidence if item.as_of != end})
        carry_label = 'Market closed' if any(item.kind == 'price' and item.as_of != end for item in current.evidence) else 'Prior FX close'
        freshness = (carry_label+' · '+', '.join(carried) if current.amount is not None and carried else
                     'Current' if current.amount is not None else f'Valued {view.all_end}')
        if account in calculation._option_scopes:
            action = 'Strategy details'
            if current.amount is None and view.all_result.ending_value is None:
                freshness = 'Unavailable'
        results.append(HistoryStatus(identity, transactions, market, action, route, screen, scope, reasons,
                                     bool(pending or transaction_issues or market_issue or method_issue), view.all_start, latest, mwr, twr,
                                     freshness))
    return tuple(results)
