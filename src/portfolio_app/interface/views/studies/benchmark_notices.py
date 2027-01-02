"""Attribution for study inputs. Keep presentation metadata out of the scenario."""
from datetime import date
from math import isfinite

from portfolio_app.interface.shared.language import tr
from portfolio_app.interface.shared.listing_picker import literal_label
from portfolio_app.studies.study_market import BENCHMARKS

_SONIA_NOTICE = 'https://www.bankofengland.co.uk/legal'
_OGL = 'https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/'
_SOFR_NOTICE = 'https://www.newyorkfed.org/privacy/termsofuse#use_restrictions'


def source_detail(source):
    if not isinstance(source, dict) or not all(isinstance(source.get(field), str) and source[field]
                                               for field in ('origin', 'provider', 'retrieved')):
        return tr('Source as recorded. Retrieval details unavailable.')
    delivery = {'agent-data-hub-estr': 'Agent Data Hub'}.get(source['provider'], source['provider'])
    parts = [source['origin'], delivery, tr('Retrieved')+' '+source['retrieved']]
    if source.get('fallback'):
        parts.append(tr('Alternative'))
    return ' · '.join(parts)


def proxy_details(evidence):
    """Identify both legs of a cross rate and keep the price unit explicit."""
    if not evidence or not isinstance(evidence.get('ticker'), str):
        return ''
    lines = []
    if price := evidence.get('price'):
        lines.append(' · '.join((tr('Price'), evidence['ticker'], evidence['currency'], source_detail(price))))
    for unit, source in evidence['fx'].items():
        if not source:
            continue
        parts = []
        legs = source.get('legs') if isinstance(source, dict) else None
        for leg in legs if isinstance(legs, (list, tuple)) else ():
            pair = leg.get('pair') if isinstance(leg, dict) else None
            if not isinstance(pair, dict) or not (pair.get('base') and pair.get('target')):
                continue
            operator = ('÷' if parts else '1 ÷') if leg.get('inverse') else ('×' if parts else '')
            parts.append(f"{operator} {pair['base']}/{pair['target']} ({source_detail(leg.get('source'))})".strip())
        detail = ' '.join(parts) or source_detail(source)
        lines.append(f"{tr('FX')} {unit} → {evidence['reporting']} · {detail}")
    return ' | '.join(lines)


def publisher_notice(currency):
    """Terms follow the publisher even when a different service delivers the rate."""
    if currency == 'EUR':
        return ' · '.join(('€STR © European Central Bank',
            tr('The ECB provides the original statistics free of charge.'),
            'https://www.ecb.europa.eu/services/using-our-site/disclaimer/html/index.en.html'))
    if currency == 'USD':
        return ' · '.join(('Secured Overnight Financing Rate (SOFR) Data © Federal Reserve Bank of New York',
            'Terms of Use ' + _SOFR_NOTICE,
            tr('The New York Fed has no affiliation with Portfolio Breakdown and does not approve, endorse or recommend it. '
               'The New York Fed accepts no responsibility for republication or liability for use. '
               'DTCC Solutions LLC, its affiliates and data suppliers also disclaim liability.')))
    if currency == 'GBP':
        return ' · '.join(('SONIA © Governor and Company of the Bank of England',
            tr('The Bank of England holds the registered trade marks “Bank of England” and “SONIA”.'),
            'SONIA © ' + _SONIA_NOTICE, 'Open Government Licence v3.0 ' + _OGL))
    return ''


def bank_caption(record, *, short=False):
    label = record['benchmark'] if short else ' · '.join([record['currency'], record['benchmark'], record['day_count']])
    currency = record['currency']
    if (record['benchmark'], record['day_count'], record['source']) == BENCHMARKS.get(currency):
        if currency == 'GBP':
            return f'[{label}]({_SONIA_NOTICE}) · [OGL v3.0]({_OGL})'
        if currency == 'USD':
            return f'[{label}]({_SOFR_NOTICE})'
    return literal_label(label)


def _observation(row):
    value, day, currency, source = (row.get(k) for k in ('bank_credit', 'date', 'currency', 'source'))
    if type(value) not in (int, float) or not isfinite(value) or not all(isinstance(s, str) for s in (day, currency, source)):
        return None
    try:
        if date.fromisoformat(day).isoformat() == day:
            return currency, day, source
    except ValueError:
        pass
    return None


def notice_records(rows, records):
    """Display saved attributions without inferring any missing delivery evidence."""
    remaining = dict.fromkeys(key for row in rows if (key := _observation(row)))
    notices = []
    for record in records:
        days = []
        for day in record['dates']:
            key = record['currency'], day, record['source']
            if key in remaining:
                del remaining[key]
                days.append(day)
        if days:
            notices.append(record if days == record['dates'] else {**record, 'dates': days})
    # Older settings stored only the publisher URL on individual schedule rows.
    legacy = {}
    for currency, day, source in remaining:
        identity = BENCHMARKS.get(currency)
        if identity and source == identity[2]:
            legacy.setdefault(currency, []).append(day)
    for currency, days in legacy.items():
        benchmark, day_count, source = BENCHMARKS[currency]
        notices.append(dict(currency=currency, benchmark=benchmark, day_count=day_count, source=source, dates=days))
    return notices


def bank_details(record):
    currency = record['currency']
    lines = [currency, record['benchmark'], record['day_count'], source_detail(record.get('provenance')),
             record['source']]
    if record.get('qualification'):
        lines.append(tr(record['qualification']))
    identity = record['benchmark'], record['day_count'], record['source']
    if BENCHMARKS.get(currency) == identity:
        lines.extend([tr('Annual fraction from the published percentage. Broker rates are separate assumptions.'),
                      publisher_notice(currency)])
    return ' · '.join(lines)


def bank_cells(rows, records):
    """Match only the bank observations with evidence, preferring the newest import."""
    details = {}
    for record in records:
        notice = bank_details(record)
        for day in record['dates']:
            details.setdefault((record['currency'], day, record['source']), notice)
    return [details.get(_observation(row), '') for row in rows]


def estr_inputs(settings, reference):
    """Only credit the ECB when the study uses the dated reference."""
    roles = []
    if settings.benchmark_source == 'ecb':
        roles.append(tr('Cash benchmark'))
    if settings.financing_source == 'ecb':
        roles.append(tr('Financing source'))
    if not roles or not reference:
        return ''
    return ' · '.join([*roles, reference['estr_reference_date'], publisher_notice('EUR'),
                       reference.get('ecb_source') or BENCHMARKS['EUR'][2], source_detail(reference.get('rate_provenance'))])


def with_input_notice(frame, notice, *, column='ECB €STR'):
    """Attach the study-wide inputs once per export, including long sample paths."""
    if not notice or frame.empty:
        return frame
    result = frame.copy(deep=False)
    result[column] = [notice] + ['']*(len(frame)-1)
    return result
