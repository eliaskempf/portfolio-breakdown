"""Collect actionable problems for the active study without generating paths."""
from datetime import date
from math import isfinite

from portfolio_app.portfolio.holdings import DataError
from portfolio_app.studies.generalized_studies import Collateral, InterestRate, ScheduledPayment, StudyPolicy


FORWARD = 'Forward Monte Carlo'
ROLLING = 'Rolling Monte Carlo'
SETTLEMENTS = 'Historical settlements'
PROXY = 'Historical proxy reconstruction'
COHORTS = 'Funding policy cohorts'
MONTE_CARLO = (FORWARD, ROLLING)
MODES = (*MONTE_CARLO, SETTLEMENTS, PROXY, COHORTS)


def active_currencies(config, unit, reporting):
    currencies = {unit, reporting}
    currencies.update(r['currency'] for r in config['pools'] if r['bank'] or r['broker'])
    currencies.update(r['currency'] for r in config['collateral'] if r.get('value'))
    currencies.update(r['currency'] for r in config['payments'] if r.get('date'))
    return currencies


def _date(value):
    try:
        return date.fromisoformat(value).isoformat() == value
    except (ValueError, TypeError):
        return False


def _positive(value):
    return isinstance(value, (int, float)) and isfinite(value) and value > 0


def _integer(value, label):
    try:
        if isinstance(value, bool) or float(value) != int(value):
            raise ValueError
        return int(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise DataError(f'{label} must be a whole number.') from exc


def policy(row):
    if not row.get('enabled'):
        return None
    return StudyPolicy(float(row['target']), float(row['trigger']),
        tuple(c.strip().upper() for c in (row['sources'] or '').split(',')), _integer(row['delay'], 'Transfer delay'),
        float(row['conversion_cost']), float(row['transfer_fee']), bool(row['reenter']), row['reset'],
        mode=row.get('mode', 'target'), proportional=bool(row.get('proportional', False)),
        withdraw_excess=bool(row.get('withdraw_excess', False)))


def study_issues(config, contract, reporting):
    errors = []
    mode = config['mode']
    expiry = contract.expiry if contract else config['expiry']
    unit = contract.currency if contract else config['currency']
    if not contract and not config['product'].strip():
        errors.append('Enter a product identifier in Contract and scenario.')
    if not _date(expiry):
        errors.append('Enter the last trading date as YYYY-MM-DD.')
    if not 0 < abs(config['quantity']) <= 10000:
        errors.append('Use a nonzero whole signed contract quantity, at most 10,000.')
    if not _positive(config['mark']):
        errors.append('Enter a positive opening price.')
    if config['initial_margin'] is None or config['maintenance_margin'] is None:
        errors.append('Enter initial and maintenance margin per contract. Use zero only as an explicit assumption.')
    elif config['maintenance_margin'] > config['initial_margin']:
        errors.append('Maintenance margin cannot exceed initial margin.')
    active = active_currencies(config, unit, reporting)
    for row in config['pools']:
        if row.get('broker') is None or row.get('bank') is None:
            errors.append('Enter broker cash and bank reserves. Use zero for an empty reserve.')
        if mode in (*MONTE_CARLO, COHORTS) and row['currency'] in active and (
                not _positive(row.get('fx')) or
                (row['currency'] == reporting and row['fx'] != 1)):
            errors.append('In Cash, collateral and currency, enter positive FX and 1 for the reporting currency.')
        if any(row.get(k) is None or row[k] < -.99 for k in ('bank_credit', 'broker_credit', 'broker_debit')):
            errors.append('Complete all interest rates in Cash, collateral and currency.')
    names = set()
    if not 1 <= len(config['policies']) <= 12:
        errors.append('Choose 1–12 policies.')
    for row in config['policies']:
        name = (row.get('name') or '').strip()
        if not name or name in names:
            errors.append('Policy names must be nonempty and unique.')
        names.add(name)
        try:
            policy(row)
        except DataError as exc:
            errors.append(str(exc))
        except (ValueError, TypeError, KeyError):
            errors.append('Complete each enabled funding policy or remove its row.')
    for row in config['collateral']:
        try:
            Collateral(row['currency'], row['value'], row['haircut'])
        except (ValueError, TypeError, KeyError):
            errors.append('Check noncash collateral currency, value and haircut (0 to 1).')
    for row in config['payments']:
        if row.get('date') or row.get('amount'):
            try:
                ScheduledPayment(row['date'], row['currency'], row['amount'], row['kind'], row['pool'])
            except (ValueError, TypeError, KeyError):
                errors.append('Check payment dates, amounts, currencies, kinds and pools.')
    dates = set()
    for row in config.get('rate_schedule', ()):
        if not row.get('date') and not any(row.get(k) for k in ('bank_credit', 'broker_credit', 'broker_debit')):
            continue
        try:
            rate = InterestRate(row['currency'], row['bank_credit'], row['broker_credit'], row['broker_debit'], row['date'])
            key = (rate.currency, rate.effective_on)
            if not _date(row['date']) or key in dates:
                raise ValueError
            dates.add(key)
        except (ValueError, TypeError, KeyError):
            errors.append('Check dated rates and use one row per currency and date.')
    errors.extend(_path_issues(config, contract, reporting, unit, expiry, active))
    return list(dict.fromkeys(errors))


def _path_issues(config, contract, reporting, unit, expiry, active):
    errors = []
    mode = config['mode']
    if mode in (*MONTE_CARLO, COHORTS):
        if not _date(config['start']) or mode in MONTE_CARLO and not _date(config['end']):
            errors.append('Enter scenario dates as YYYY-MM-DD.')
        elif mode in MONTE_CARLO and config['end'] <= config['start']:
            errors.append('Choose an end date after the start date.')
        elif _date(expiry) and (config['start'] >= expiry or mode == FORWARD and config['end'] > expiry):
            errors.append('Start before expiry and end by expiry or use a rolling study.')
    if mode == ROLLING and not any(r.get('date') for r in config['rolls']):
        errors.append('Rolling Monte Carlo needs an explicit roll calendar.')
    if mode != SETTLEMENTS and config['carry'] < -99:
        errors.append('Effective carry must be at least −99%.')
    for row in config.get('rolls', ()) if mode in (ROLLING, PROXY, COHORTS) else ():
        if row.get('date') or row.get('next_expiry'):
            if not _date(row.get('date')) or not _date(row.get('next_expiry')) or row['next_expiry'] <= expiry:
                errors.append('Enter roll dates and later expiries as YYYY-MM-DD.')
    if mode not in MONTE_CARLO:
        history = [r for r in config['history'] if r.get('date') or r.get('price')
                   or r.get('next_expiry') or r.get('roll_entry') is not None]
        if not config['history_source'].strip():
            errors.append('Identify the historical price source.')
        if config['history_currency'] != unit:
            errors.append('Historical prices must be in contract currency.')
        if len(history) < (config['cohort_window'] if mode == COHORTS else 2):
            errors.append('Enter at least two observations and enough rows for a full window.')
        days = [r.get('date') for r in history]
        if any(not _date(d) or d > date.today().isoformat() for d in days) or days != sorted(set(days)):
            errors.append('Use increasing historical dates through today (YYYY-MM-DD).')
        if any(not _positive(r.get('price')) or r.get(reporting) != 1 or
               not all(_positive(r.get(c)) for c in active) for r in history):
            errors.append('Enter positive prices and dated FX with 1 for the reporting currency.')
        if mode == SETTLEMENTS:
            for row in history:
                if row.get('next_expiry') or row.get('roll_entry') is not None:
                    if not _positive(row.get('roll_entry')) or not _date(row.get('next_expiry')):
                        errors.append('Enter both the roll entry price and next expiry.')
            if history and history[0].get('price') != config['mark']:
                errors.append('Match the opening price to the first settlement.')
        else:
            from portfolio_app.derivatives.derivative_market import CATALOG
            benchmark = config['history_benchmark']
            product = CATALOG.get(contract.product if contract else config['product'])
            if not benchmark.strip() or product and benchmark != product.underlying:
                errors.append('Identify the matching underlying index in the historical inputs.')
            convention = contract.return_convention if contract else config['convention']
            if convention == 'unknown' or config['history_convention'] != convention:
                errors.append('Choose matching, known return conventions for contract and history.')
    if not errors and _date(expiry) and mode != COHORTS:
        errors.extend(_calendar_issues(config, expiry))
    return errors


def _calendar_issues(config, expiry):
    mode = config['mode']
    if mode in MONTE_CARLO:
        start, end = config['start'], config['end']
        def observed(day):
            return day in (start, end) or start < day < end and date.fromisoformat(day).weekday() < 5
    else:
        days = {row['date'] for row in config['history'] if row.get('date')}
        start, end = min(days), max(days)
        observed = days.__contains__
    rows = config['history'] if mode == SETTLEMENTS else config.get('rolls', ()) if mode != FORWARD else ()
    rolls = sorted((r['date'], r['next_expiry']) for r in rows if r.get('next_expiry'))
    previous = start
    for day, maturity in rolls:
        if not previous < day < end or not observed(day) or maturity <= expiry:
            yield 'Use distinct roll observations inside the path and advance expiry each time.'
        if day > expiry:
            yield 'The path passes contract expiry without an explicit roll.'
        previous, expiry = day, maturity
    if end > expiry:
        yield 'The path passes contract expiry without an explicit roll.'
    if any(p.get('date') and _date(p['date']) and not observed(p['date']) for p in config['payments']):
        yield 'Every scheduled payment needs an observation on its exact date.'
