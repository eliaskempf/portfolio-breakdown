"""History reconciliation and background daily-settlement scheduling."""
from portfolio_app.interface.shared.language import format_message, tr
from datetime import date, timedelta

import pandas as pd
import streamlit as st
from portfolio_app.interface.shared.background_ui import refresh_allowed

from portfolio_app.ledger import account_journal as ledger
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.derivatives.settlement_archive import SettlementArchive, reconciliation_rows
from portfolio_app.derivatives.settlement_collection import collector, read_status, scan_dates, weekdays


def settlement_notices(directory, journal, *, open_contracts=None):
    if not journal or not journal.positions:
        return [], ()
    try:
        issues = reconciliation_rows(journal,SettlementArchive(directory))
        mismatches = [row for row in issues if row['Status'] != 'No archived price']
        gaps = [(cid,day,row.get('error','')) for cid,record in read_status(directory)['contracts'].items()
                for day,row in record.get('dates',{}).items() if row.get('status') in {'unavailable', 'failed'}]
        messages = ([f'{len(mismatches)} settlement price mismatch(es) · Review settlement history.'] if mismatches else [])
        if gaps:
            messages.append(f'{len(gaps)} settlement date(s) unavailable · See history checks for dates and sources.')
        error = collector.error(directory)
        if error:messages.append('Settlement collection unavailable · '+error)
        identities = tuple(('mismatch',row['identity']) for row in mismatches)+tuple(('gap',*gap) for gap in gaps)
        if error:identities += (('collection-error',error),)
        from portfolio_app.derivatives.futures_quotes import read_quotes, collector as quotes
        failures = tuple(sorted((cid, item['error']) for cid, item in read_quotes(directory)['contracts'].items()
                                if item.get('error') and (open_contracts is None or cid in open_contracts)))
        if failures or quotes.error(directory):
            messages.append('Futures quote refresh unavailable · Saved observations retain their original times. Use Refresh prices to retry.')
            identities += tuple(('quote-error', *failure) for failure in failures)
            if quotes.error(directory):
                identities += (('quote-collector-error', quotes.error(directory)),)
        return messages,identities
    except (DataError,OSError) as exc:
        return ['Settlement history needs attention · '+str(exc)], (('archive-error',str(exc)),)


def _signature(directory):
    from portfolio_app.ledger.account_observations import FILE as observations
    from portfolio_app.interface.shared.input_cache import file_stamp
    # Atomic replacements can share a timestamp, especially on Windows.
    return tuple(file_stamp(directory/name)
                 for name in ('settlement-archive.json','settlement-collection.json','futures-quotes.json',ledger.FILE,observations))+(collector.error(directory),)


def valuation_signature(directory, journal, *, now, state=None):
    """Material displayed inputs, excluding check/retrieval times and clock aging."""
    from portfolio_app.derivatives.futures_valuation import load_valuations
    valuations, rates = load_valuations(directory, journal, now=now, state=state)
    observations = []
    for identity, value in sorted(valuations.items()):
        quote = value.observation
        observations.append((identity, None if quote is None else (
            quote.contract_id, quote.date, quote.price, quote.kind, quote.source,
            quote.quote_at, quote.delay_minutes), value.context.fallback,
            value.context.closed, value.context.disputed))
    return tuple(observations), rates


def watch_settlements(directory, journal, *, demo=False, force=False, state=None):
    if demo or not journal or not journal.positions:
        return
    from portfolio_app.derivatives.futures_quotes import collector as quotes
    from portfolio_app.derivatives.futures_valuation import utc_now
    # Only source changes reselect prices; local fragments handle clock aging.
    now = utc_now()
    observed_files = _signature(directory)
    signature = valuation_signature(directory, journal, now=now, state=state)
    changed = False
    mounted = False

    @st.fragment(run_every=2)
    def watch():
        nonlocal observed_files, changed, mounted
        if not mounted:
            mounted = True
            collector.schedule(directory, journal, force=force, state=state)
            quotes.schedule(directory, journal, force=force, state=state)
            return
        latest, _ = ledger.load_journal(directory)
        journal_changed = latest != journal
        latest_state = ledger.replay(latest) if journal_changed else state
        collector.schedule(directory, latest, state=latest_state)
        quotes.schedule(directory, latest, state=latest_state)
        current_files = _signature(directory)
        if current_files != observed_files:
            changed = valuation_signature(directory, latest, now=utc_now(), state=latest_state) != signature
            observed_files = current_files
        if (changed or journal_changed) and refresh_allowed():
            st.rerun()
    watch()


def render_history_checks(directory,journal,members,*,key):
    archive = SettlementArchive(directory)
    positions={p.id:p for p in journal.positions}
    contracts={c.id:c for c in journal.contracts}
    ids=list(dict.fromkeys(positions[p].contract_id for p in members))
    if not ids:return
    with st.expander(tr('History checks')):
        try:
            selected=st.selectbox(tr('Contract history'),ids,
                format_func=lambda cid:f'{contracts[cid].product} · {contracts[cid].expiry}',key=key+'contract')
            contract=contracts[selected]
            yesterday=date.today()-timedelta(days=1)
            left,right=st.columns(2)
            start=left.date_input(tr('Check from'),value=yesterday-timedelta(days=6),max_value=yesterday,key=key+'from')
            end=right.date_input(tr('Check through'),value=yesterday,max_value=yesterday,key=key+'through')
            if st.button(tr('Check source history'),icon=':material/sync:',key=key+'scan',
                help=tr('Re-download up to 31 days and compare with archived and recorded daily settlements. Historical source coverage may be incomplete. New eligible daily settlements update automatically; existing recorded prices need separate corrections.')):
                with st.spinner(tr('Comparing exact-contract history…')):
                    results=scan_dates(directory,contract,weekdays(start.isoformat(),end.isoformat(),contract))
                st.session_state[key+'scan_result']=(selected,start,end,results)
            saved_checks=read_status(directory)['contracts'].get(selected,{}).get('dates',{})
            labels = {'not_published': 'Awaiting publication', 'unavailable': 'Unavailable', 'failed': 'Request failed'}
            unavailable=[{'Date':day,'Source check':labels.get(row['status'], row['status']),'Detail':row.get('error','')}
                         for day,row in sorted(saved_checks.items(),reverse=True) if row['status'] != 'checked']
            if unavailable:
                st.dataframe(pd.DataFrame(unavailable),hide_index=True,width='stretch')
            result=st.session_state.get(key+'scan_result')
            if result and result[:3]==(selected,start,end):
                st.dataframe(pd.DataFrame([{'Date':day,'Source check':row['status'],'Detail':row['error']}
                    for day,row in result[3].items()]),hide_index=True,width='stretch')
            rows=reconciliation_rows(journal,archive,members)
            if rows:
                columns=['Position','Contract','Maturity','Date','Archived price','Retrieved price','Recorded price','Status']
                st.dataframe(pd.DataFrame(rows)[columns],hide_index=True,width='stretch')
                changed=[row for row in rows if 'Source changed' in row['Status']]
                if changed:
                    chosen=st.selectbox(tr('Source change to review'),range(len(changed)),key=key+'change',
                        format_func=lambda i:f"{changed[i]['Contract']} {changed[i]['Maturity']} · {changed[i]['Date']}")
                    row=changed[chosen]
                    st.write(format_message('Archived: {archived_price} → retrieved: {retrieved_price} points',
                        archived_price=row['Archived price'], retrieved_price=row['Retrieved price']))
                    if st.button(tr('Use retrieved price in archive'),key=key+'accept',
                        help=tr('Updates the accepted archive price and retains both versions. Existing recorded settlements remain unchanged; correct those separately if needed.')):
                        archive.accept_latest(contracts[row['contract_id']],row['Date'],row['Retrieved price'])
                        st.rerun()
                st.caption(tr('Recorded differences require reviewing the original transaction under Futures → Positions & transactions.'))
            else:
                st.caption(tr('No differences found among available archived and recorded prices.'))
            dates=archive.entries(contract)
            if dates:
                st.dataframe(pd.DataFrame([{'Date':day,'Archived price':str(observation.price),'Source':observation.source}
                    for day,observation in sorted(dates.items(),reverse=True)]),hide_index=True,width='stretch')
                day=st.selectbox(tr('Observation versions'),sorted(dates,reverse=True),key=key+'versions')
                st.dataframe(pd.DataFrame([{'Price':str(o.price),'Source':o.source,'Retrieved at':o.observed_at}
                    for o in archive.versions(contract,day)]),hide_index=True,width='stretch')
        except (DataError,OSError,ValueError) as exc:
            st.error(str(exc))
