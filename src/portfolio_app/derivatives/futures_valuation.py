"""Pure selection and freshness of absolute futures prices, independent of cash."""
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta

from portfolio_app.ledger.account_journal import effective_events, replay
from portfolio_app.ledger.account_observations import BASIS_KINDS, current_marks
from portfolio_app.derivatives.derivative_types import ESTIMATE_KINDS, ContractSpec, PriceObservation
from portfolio_app.derivatives.futures_clock import EXCHANGE_ZONE, available_by, business_date, instant, settlement_reference, utc_now

# Only used when effective times coincide. Date-only execution fallbacks
# rank below independent observations for that day.
_TIE_PRIORITY = {'daily_settlement': 3, 'mark': 2, 'provisional_settlement': 1}


@dataclass(frozen=True)
class Valuation:
    observation: PriceObservation | None
    status: str
    label: str
    detail: str
    qualified: bool
    context: 'FreshnessContext | None' = None


@dataclass(frozen=True)
class FreshnessContext:
    """Inputs for aging the displayed observation, without selecting a new price."""
    observation: PriceObservation | None
    contract: ContractSpec | None = None
    fallback: bool = False
    error: str = ''
    closed: bool = False
    disputed: bool = False

    def at(self, now):
        return freshness(self.observation, now=now, contract=self.contract,
            fallback=self.fallback, error=self.error, closed=self.closed, disputed=self.disputed)


def price_time(observation):
    if observation.kind == 'provisional_settlement':
        # Publication can lag the settlement reference. Preserve later trades.
        return min(instant(observation.quote_at), settlement_reference(date.fromisoformat(observation.date)))
    if observation.quote_at:
        return instant(observation.quote_at)
    day = date.fromisoformat(observation.date)
    if observation.kind == 'daily_settlement':
        return settlement_reference(day)
    return datetime.combine(day, time.max, EXCHANGE_ZONE)


def freshness(observation, *, now=None, fallback=False, error='', closed=False, disputed=False, contract=None):
    context = FreshnessContext(observation, contract, fallback, error, closed, disputed)
    return replace(_freshness(observation, now=now, fallback=fallback, error=error,
        closed=closed, disputed=disputed, contract=contract), context=context)


def _freshness(observation, *, now=None, fallback=False, error='', closed=False, disputed=False, contract=None):
    now = now or utc_now()
    if closed:
        return Valuation(observation, 'closed', 'Closed', 'Recorded closed-contract performance.', False)
    if observation is None:
        return Valuation(None, 'unavailable', 'No price', error or 'No recorded valuation price.', True)
    from portfolio_app.derivatives.futures_sessions import market_session, trading_age
    session = market_session(contract, now)
    detail = f'{observation.contract_id} · {observation.source}. Business date {observation.date}.'
    if observation.quote_at:
        stamp = instant(observation.quote_at)
        minutes = max(0, int((now - stamp).total_seconds() // 60))
        age = f'{minutes}m' if minutes < 60 else f'{minutes // 60}h' if minutes < 1440 else f'{minutes // 1440}d'
        elapsed = trading_age(contract, stamp, now)
        current = (elapsed if elapsed is not None else now-stamp) <= timedelta(minutes=30)
        status = 'delayed' if current else 'stale'
        label = '' if status == 'delayed' else f'Stale · {age}'
        detail += f' Quote time {observation.quote_at}; declared delay {observation.delay_minutes or 0} minutes.'
        closed_session = (session is not None and not session.is_open and not error
                          and session.opening <= stamp <= session.closing)
        if observation.kind in ESTIMATE_KINDS:
            provisional = observation.kind == 'provisional_settlement'
            name = 'Provisional settlement' if provisional else 'Indicative'
            status = observation.kind if current or closed_session else 'stale'
            suffix = 'Market closed' if closed_session else (age if current else f'Stale · {age}')
            label = f'{name} · {suffix}'
            if provisional:
                detail += ' The price and source time match the feed’s settlement fields. Official confirmation pending.'
            else:
                detail += ' The feed supplied an indicative price without verified trade volume.'
            detail += ' Valuation only. Cash and clearing basis are unchanged.'
        elif closed_session:
            status, label = 'market_closed', 'Market closed'
            detail += ' Latest available trade from the latest completed session; market closed. This is not an official closing or settlement price.'
        if disputed:
            status, label = 'revised', f'Revised · {age}'
            detail += ' Conflicting source prices at this quote time; first observation retained pending a newer quote or manual mark.'
        if not available_by(observation, stamp, now + timedelta(seconds=5)):
            status, label = 'stale', 'Stale'
            detail += ' Check the clock. The quote or receipt time cannot be verified for this view.'
    else:
        status = 'basis' if fallback else 'settlement' if observation.kind == 'daily_settlement' else 'manual'
        label = {'basis': 'Recorded', 'settlement': 'Settlement', 'manual': 'Manual'}[status] + ' · ' + date.fromisoformat(observation.date).strftime('%d %b')
        detail += ' Date-only valuation; not a current intraday quote.'
    if observation.observed_at:
        detail += f' Retrieved/entered {observation.observed_at}.'
    if error:
        detail += ' Refresh unavailable: ' + error
    qualified = status not in ('delayed', 'market_closed')
    if (status == 'settlement' and session is not None and not session.is_open
            and observation.date == session.closing.date().isoformat()):
        qualified = False
        detail += ' Latest session settlement; market closed. This is not an intraday quote.'
    return Valuation(observation, status, label, detail, qualified)


def select_valuations(journal, manual=None, automatic=None, settlements=None, *, now=None, errors=None, disputed=None, state=None):
    """A settlement changes basis, not the independent absolute market price.

    Same-day date-only manual marks win ambiguous comparisons. Accepted source
    settlements cannot override recorded corrections/voids on that date.
    """
    if automatic:
        from portfolio_app.derivatives.futures_quotes import usable_quote

    now = now or utc_now()
    today = business_date(now)
    manual = current_marks(journal, manual or {}, today=today)
    automatic, settlements, errors = automatic or {}, settlements or {}, errors or {}
    events = effective_events(journal)
    result = {}
    state = replay(journal) if state is None else state
    for pid, balance in state.positions.items():
        history = [e for e in events if e.position_id == pid and e.kind in BASIS_KINDS]
        last = history[-1] if history else None
        recorded = None
        if last is not None:
            recorded = PriceObservation(balance.contract.id, last.date, last.price,
                kind='daily_settlement' if last.kind == 'settlement' else 'manual', source=last.source)
        candidates = [recorded] if recorded else []
        touched = {e.date for e in journal.events if e.position_id == pid and e.kind in {'settlement', 'final_settlement'}}
        for settlement in settlements.get(balance.contract.id, ()):
            if (settlement.date not in touched and settlement.date <= today.isoformat()
                    and (last is None or settlement.date >= last.date)):
                candidates.append(settlement)
                touched.add(settlement.date)
        quotes = automatic.get(balance.contract.id, ())
        if isinstance(quotes, PriceObservation):
            quotes = (quotes,)
        for quote in quotes:
            if not usable_quote(balance.contract, quote, now) or (last and quote.date < last.date):
                continue
            # A confirmed, corrected or voided settlement supersedes estimates
            # for its business day. Only an actual later trade can outrank it.
            if quote.kind in ESTIMATE_KINDS and quote.date in touched:
                continue
            if last is None or last.kind not in {'settlement', 'final_settlement'} or price_time(quote) > price_time(recorded):
                candidates.append(quote)
        chosen = None
        if candidates:
            # A date-only execution fallback is weaker than independently dated
            # market observations from that date, unlike an actual settlement.
            chosen = max(candidates, key=lambda q: (q.date,
                0 if q is recorded and last.kind in {'trade', 'snapshot'} else 1,
                price_time(q), _TIE_PRIORITY.get(q.kind, 0)))
        mark = manual.get(pid)
        if mark and (chosen is None or mark.date > chosen.date or (
                mark.date == chosen.date and (not mark.quote_at or price_time(mark) >= price_time(chosen)))):
            chosen = mark
        result[pid] = freshness(chosen, now=now, contract=balance.contract,
            fallback=chosen is recorded and last is not None and last.kind != 'settlement',
            error=errors.get(balance.contract.id, ''), closed=not balance.quantity,
            disputed=chosen in (disputed or ()))
    return result


def load_valuations(directory, journal, *, now=None, state=None):
    from portfolio_app.ledger.account_observations import load_observations
    from portfolio_app.derivatives.futures_quotes import read_quote_snapshot, collector
    from portfolio_app.derivatives.settlement_archive import SettlementArchive
    from portfolio_app.portfolio.holdings import DataError
    now = now or utc_now()
    manual, rates, _ = load_observations(directory)
    try:
        snapshot = read_quote_snapshot(directory, now=now, contracts=journal.contracts)
        automatic = dict(snapshot.candidates())
        disputed = snapshot.disputed
        errors = {cid: item.get('error', '') for cid, item in snapshot.raw['contracts'].items()}
        errors.update(snapshot.issues)
    except DataError as exc:
        automatic, disputed, errors = {}, set(), {c.id: str(exc) for c in journal.contracts}
    if collector.error(directory):
        errors.update({c.id: collector.error(directory) for c in journal.contracts})
    archive, settlements = SettlementArchive(directory), {}
    try:
        settlements.update(archive.undisputed_entries(journal.contracts))
    except DataError as exc:
        errors.update({c.id: str(exc) for c in journal.contracts})
    return select_valuations(journal, manual, automatic, settlements, now=now, errors=errors, disputed=disputed, state=state), rates


def valuation_fields(valuation):
    observation = valuation.observation
    return dict(price_status=valuation.status, valuation_status=valuation.status,
        valuation_label=valuation.label, valuation_detail=valuation.detail,
        valuation_qualified=valuation.qualified, quote_date=observation.date if observation else '',
        quote_at=observation.quote_at if observation else '',
        price_source=observation.source if observation else '')


def summarize_freshness(rows):
    """Scope-local summary; investment rows already summarize only their open legs."""
    if 'valuation_qualified' not in rows:
        return '', '', False
    relevant = rows.loc[~rows.valuation_status.fillna('').isin(['', 'closed'])]
    affected = relevant.loc[relevant.valuation_qualified.eq(True)]
    if relevant.empty:
        return '', '', False
    label = ''
    if len(affected):
        estimated = affected.valuation_status.isin(ESTIMATE_KINDS)
        qualifier = 'estimated' if estimated.all() else 'dated or estimated' if estimated.any() else 'dated'
        label = f'{len(affected)} {qualifier} futures valuation' + ('s' if len(affected) != 1 else '')
    details = '\n'.join(f'{r.name}: {r.valuation_label}. {r.valuation_detail}' for r in relevant.itertuples())
    return label, details, not affected.empty
