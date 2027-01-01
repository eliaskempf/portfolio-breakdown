"""Experimental snapshot onboarding and optional later market-listing setup."""
from portfolio_app.interface.shared.language import control_labels, format_message, option_labels, tr
from hashlib import sha256
from pathlib import Path

import streamlit as st

from portfolio_app.portfolio.physical_assets import METALS
from portfolio_app.funds.etf import validate_fund_listings
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.portfolio.listing_identity import compatible_type
from portfolio_app.ingestion.import_readers import (
    detect_text_format,
    excel_sheets,
    read_table,
    suggest_mapping,
)
from portfolio_app.ingestion.imports import (
    ImportOptions,
    combine_drafts,
    link_listing,
    normalize_table,
    save_import,
)
from portfolio_app.market.instruments import InstrumentSearch, catalog_search, normalized_query, preferred_listing, valid_isin
from portfolio_app.market.acquisition import Failure, Unavailable
from portfolio_app.interface.shared.visible_choices import choose
from portfolio_app.interface.shared.currency_display import reporting_currency
from portfolio_app.interface.shared.view_state import persistent_editor
from portfolio_app.interface.shared.import_state import import_files, review_control

FIELD_LABELS = {
    'name': 'Instrument name (required)', 'shares': 'Quantity (required)',
    'isin': 'ISIN', 'wkn': 'WKN', 'ticker': 'Exchange-qualified price ticker', 'account': 'Account / depot',
    'price': 'Snapshot price per unit', 'price_currency': 'Snapshot price currency', 'price_date': 'Snapshot price date',
    'acquisition_price': 'Average buy-in per unit', 'total_cost': 'Total buy-in of remaining position',
    'acquisition_currency': 'Buy-in currency',
}


def _mapping_controls(fields, table, suggestions, prefix):
    mapping = {}
    columns = st.columns(3)
    labels = control_labels({'': tr('Not supplied')}, {name: name for name in table.columns})
    choices = list(labels)
    for index, field in enumerate(fields):
        mapping[field] = review_control(columns[index % 3].selectbox,
            tr(FIELD_LABELS[field]), choices, index=choices.index(suggestions[field]),
            format_func=labels.__getitem__, key=prefix + field)
    return mapping


def clear_import(*, snapshot_only=False):
    def owns(key):
        if snapshot_only:
            return key.startswith('import_snapshot_') or key in {
                'import_kind', 'import_files', 'import_revision', 'import_uploads'}
        return key.startswith('import_')

    for store in ('view_editor_drafts', 'view_editor_bases', 'import_controls'):
        values = st.session_state.get(store, {})
        for key in list(values):
            if owns(key):
                del values[key]
    if not st.session_state.get('import_controls'):
        st.session_state.pop('import_controls', None)
    for key in list(st.session_state):
        if owns(key):
            del st.session_state[key]
    st.session_state['positions_workflow'] = 'Positions'
    st.session_state['positions_workflow_request'] = 'Positions'


def _statement_position(directory, snapshot):
    from portfolio_app.portfolio.rebalance_tables import position_labels
    from portfolio_app.interface.views.history.history_ui import _key, _history_action
    from portfolio_app.interface.views.positions.position_ui import request_position

    positions = snapshot.holdings
    if 'instrument_type' in positions:
        positions = positions.loc[~positions.instrument_type.isin(['cash', 'future'])]
    labels = position_labels(positions)
    if not labels:
        st.info(tr('Add the holding first to import its Consorsbank buy or sale statements.'))
        st.button(tr('Add holding for statement'), on_click=st.session_state.update,
                  kwargs={'positions_workflow_request': 'Positions', 'positions_existing_holding_requested': True})
        return
    select = st.selectbox(tr('Holding on the statement'), list(labels), format_func=labels.get,
                          index=None, placeholder=tr('Choose a holding'), key='import_pdf_position')
    def open_statements():
        request_position(select, local=False)
        st.session_state[f'position_edit_detail_view_{select}'] = 'Transactions'
        _history_action(_key(directory, select), 'import_pdf')
    st.button(tr('Open statement import'), disabled=select is None, on_click=open_statements)


def render_import(path, snapshot, funds, *, demo=False):
    kind = 'Transactions'
    csv_in_progress = (st.session_state.get('import_tx_content') or st.session_state.get('import_tx_parked_review')
                       or st.session_state.get('import_tx_input') == 'Saved imports')
    if not csv_in_progress:
        kinds = {'Transactions': 'Transaction CSV', 'Statement PDFs': 'Statement PDFs',
                 'Holdings snapshot': 'Holdings snapshot'}
        kind = review_control(st.segmented_control, tr('Import type'), list(kinds),
            format_func={key: tr(label) for key, label in kinds.items()}.__getitem__, required=True, default='Transactions', key='import_kind')
    if kind == 'Statement PDFs':
        _statement_position(path.parent, snapshot)
        return
    if kind == 'Transactions':
        from portfolio_app.interface.views.ingestion.csv_transaction_import_ui import render_transaction_import
        render_transaction_import(path.parent, demo=demo)
        return
    st.subheader(tr('Import holdings snapshot'))
    st.caption(tr('Current holdings only. Import first; add allocation, targets and classifications later.'))
    if not snapshot.holdings.empty:
        st.info(tr('Holdings snapshots initialize an empty portfolio. Import trades using Transaction CSV above.'))
        st.button(tr('Update balances'), key='import_existing_balances', on_click=st.session_state.update,
                  kwargs={'positions_workflow_request': 'Update balances'})
        return
    st.info(tr('FinanzManager column recognition is provisional. Export a current holdings report, not a transaction ledger. '
            'Check the report date and choose Bank or FinanzManager quantity explicitly if both are present.'))
    with st.expander(tr('Export and privacy help')):
        st.markdown(tr('In FinanzManager, look for a current depot/holdings report and **Bericht exportieren**. '
                    'Available formats and columns depend on your version. Use Excel or a delimited text export; '
                    'QIF, PDF and transaction-history exports are not supported.\n\n'
                    'Files are processed locally and held in this session. Only accepted position fields are saved '
                    'in the selected private portfolio directory. Prices from the report remain dated manual prices '
                    'until you explicitly switch to live pricing.'))
    uploads = import_files()
    if not uploads:
        return
    from portfolio_app.workspace.storage import revision
    st.session_state.setdefault('import_revision', snapshot.revision)
    st.session_state.setdefault('import_snapshot_journal', revision(path.parent / 'account-journal.json'))
    drafts = []
    failed = False
    awaiting_units = False
    for number, (filename, content) in enumerate(uploads):
        token = sha256(content).hexdigest()[:16]
        prefix = f'import_snapshot_{number}_{token}_'
        with st.expander(f'{number + 1}. {filename}', expanded=True):
            try:
                excel = Path(filename).suffix.lower() in {'.xls', '.xlsx'}
                detected = None if excel else detect_text_format(content)
                settings = st.columns(3)
                file_formats = {'1.234,56 (German)': ',', '1,234.56 (English)': '.'}
                decimal_label = review_control(settings[0].selectbox, tr('Number format'), list(file_formats),
                                               format_func=option_labels(), key=prefix + 'decimal')
                decimal = file_formats[decimal_label]
                header = review_control(settings[1].number_input, tr('Header row'), min_value=1, value=1, step=1, key=prefix + 'header')
                sheet, encoding, delimiter = 0, 'utf-8-sig', ';'
                if excel:
                    sheet = review_control(settings[2].selectbox, tr('Worksheet'), excel_sheets(content), key=prefix + 'sheet')
                else:
                    encodings = ['utf-8-sig', 'cp1252', 'utf-16']
                    encoding = review_control(settings[2].selectbox, tr('Text encoding'), encodings, index=encodings.index(detected.encoding), key=prefix + 'encoding')
                    delimiter = review_control(st.selectbox, tr('Delimiter'), [';', '\t', ',', '|'], index=[';', '\t', ',', '|'].index(detected.delimiter),
                                             format_func={'\t': tr('Tab'), ';': ';', ',': ',', '|': '|'}.__getitem__, key=prefix + 'delimiter')
                    with st.expander(tr('First lines (for header selection)')):
                        st.text('\n'.join(content.decode(encoding).splitlines()[:12]))
                table = read_table(content, excel=excel, sheet=sheet, header_row=int(header), encoding=encoding,
                                   delimiter=delimiter, decimal=decimal)
                if table.empty:
                    raise DataError('No position rows found after this header.')
                schema = sha256(repr((sheet, header, encoding, delimiter, decimal, list(table.columns))).encode()).hexdigest()[:10]
                prefix += schema + '_'
                suggestions = suggest_mapping(table.columns)
                st.caption(tr('Check the column mappings. Unmapped columns are not saved. WKN is not a price ticker.'))
                mapping = _mapping_controls(['name', 'shares', 'account'], table, suggestions, prefix)
                with st.expander(tr('Optional identifiers, snapshot prices and buy-ins')):
                    mapping.update(_mapping_controls([field for field in FIELD_LABELS if field not in {'name', 'shares', 'account'}],
                                                     table, suggestions, prefix))
                from datetime import date
                confirmed = review_control(st.date_input, tr('Holding as of'), value=None, max_value=date.today(),
                                           key=prefix+'confirmed', help=tr('Leave blank for undated holdings without performance history.'))
                defaults = {'holdings_confirmed_on': confirmed.isoformat() if confirmed else ''}
                with st.expander(tr('Optional values for blank cells')):
                    st.caption(tr('These values apply to this file only. Leave unknown information blank.'))
                    for field, label in [('account', 'Account / depot for this file'), ('price_currency', 'Snapshot currency'),
                                         ('price_date', 'Snapshot date (YYYY-MM-DD)'), ('acquisition_currency', 'Buy-in currency for this file')]:
                        defaults[field] = review_control(st.text_input, tr(label), key=prefix + 'default_' + field)
                use_prices = review_control(st.checkbox, tr('Use dated snapshot prices'), value=bool(mapping['price']), key=prefix + 'use_prices')
                units = review_control(st.checkbox, tr('Quantities are shares/units and prices are amounts per unit (not nominal values or percent quotes)'),
                                    key=prefix + 'units')
                st.caption(tr('Correct cells below or uncheck Include for headings, totals and other non-position rows.'))
                include_column = 'Include'
                while include_column in table:
                    include_column += ' row'
                editor = table.copy()
                editor.insert(0, include_column, True)
                edited = persistent_editor(editor, key=prefix + 'rows', hide_index=True, width='stretch',
                                           column_config={include_column: st.column_config.CheckboxColumn(label=tr('Include') if include_column == 'Include' else include_column, required=True)})
                included = edited[include_column].fillna(False).tolist()
                if any(included) and not units:
                    awaiting_units = True
                    st.caption(format_message('Confirm the quantity and price convention for {filename} to review these rows.', filename=filename))
                    continue
                draft = normalize_table(edited.drop(columns=[include_column]),
                                        ImportOptions(mapping, decimal, defaults, use_prices, 'units' if units else ''),
                                        source=f'File {number + 1}', first_row=int(header) + 1,
                                        included=included)
                drafts.append(draft)
            except (DataError, UnicodeError, OSError) as exc:
                st.error(str(exc))
                failed = True
    draft = combine_drafts(drafts)
    st.subheader(tr('Review import'))
    if drafts:
        st.write(format_message('{included} reviewed rows · {excluded} explicitly excluded rows', included=draft.included, excluded=draft.excluded))
    for issue in draft.issues:
        st.error(issue)
    if draft.warnings:
        with st.expander(format_message('{count} missing-information notices', count=len(draft.warnings))):
            for warning in draft.warnings:
                st.warning(warning)
    if not draft.positions.empty:
        st.dataframe(draft.positions[['name', 'shares', 'holdings_confirmed_on', 'account', 'isin', 'wkn', 'ticker', 'manual_price',
                                     'manual_price_currency', 'manual_price_date', 'acquisition_price', 'acquisition_currency']],
                     hide_index=True, width='stretch')
        priced = draft.positions.manual_price.ne('').sum()
        live = (draft.positions.manual_price.eq('') & draft.positions.ticker.ne('')).sum()
        st.caption(format_message('{priced} dated snapshot prices · {live} live-price tickers (availability not verified). '
            'Missing prices remain unknown. Allocation and targets are not inferred.',
            priced=priced, live=live))
    with st.container(horizontal=True):
        submit = st.button(tr('Import reviewed positions'), help=tr('Save the reviewed holdings and optional dated prices to the active workspace.'), type='primary', disabled=failed or awaiting_units or bool(draft.issues) or draft.positions.empty)
        st.button(tr('Cancel import'), help=tr('Discard the staged import without changing saved holdings.'),
                  on_click=clear_import, kwargs={'snapshot_only': True})
    if submit:
        try:
            save_import(path, draft, expected_revision=st.session_state['import_revision'],
                        expected_journal_revision=st.session_state['import_snapshot_journal'],
                        validate=lambda frame: validate_fund_listings(frame, funds))
        except (DataError, OSError) as exc:
            st.error(str(exc))
        else:
            st.session_state['import_pending_complete'] = True
            st.rerun()


def finish_import():
    if completion := st.session_state.get('import_tx_save'):
        if completion.result():
            clear_import()
            st.session_state['portfolio_save_notice'] = 'Reviewed transactions applied.'
        else:
            st.session_state.pop('import_tx_save', None)
    if st.session_state.pop('import_pending_complete', False):
        clear_import()
        st.session_state['import_complete'] = True
        st.session_state['import_destination'] = 'Overview'


def apply_import_destination():
    # Consume the requested route immediately before the navigation widgets mount.
    destination = st.session_state.pop('import_destination', None)
    if destination:
        st.session_state['main_tabs'] = destination
        if destination == 'Rebalance':
            st.session_state['rebalance_tabs'] = 'Targets'
        elif destination == 'Positions':
            st.session_state['positions_workflow_request'] = 'Connect live prices'


def render_import_next_steps():
    st.success(tr('Portfolio imported. Allocation, targets, buy-ins and classifications can be completed whenever you need them.'))
    allocation, prices, done = st.columns(3)
    allocation.button(tr('Set up allocation'), on_click=st.session_state.update, kwargs={'import_destination': 'Rebalance'},
                      help=tr('Create categories and assign targets for the imported portfolio.'))
    prices.button(tr('Connect live prices'), on_click=st.session_state.update, kwargs={'import_destination': 'Positions'},
                  help=tr('Link imported instruments to verified exchange listings for live quotes.'))
    done.button(tr('Dismiss import tips'), on_click=st.session_state.pop, args=('import_complete', None),
                help=tr('Hide these next-step suggestions for the current session.'))


def render_listing_link(path, snapshot, funds, *, demo=False):
    st.subheader(tr('Connect live prices'))
    if snapshot.holdings.empty:
        st.info(tr('Import or add positions first.'))
        return
    instruments = snapshot.holdings.drop_duplicates('id').set_index('id')
    scope = (path.resolve(), snapshot.revision, demo)
    if st.session_state.get('import_link_scope') != scope:
        for key in list(st.session_state):
            if key.startswith('import_link_'):
                del st.session_state[key]
        st.session_state['import_link_scope'] = scope
    labels = {item.Index: ' · '.join(filter(None, (item.name, item.ticker, item.isin)))
              for item in instruments.itertuples()}
    asset_id = choose(tr('Instrument to link'), labels, 'import_link_asset', keep_current=True,
                      required=len(labels) == 1, help=tr('Choose the saved instrument whose live-price listing should be configured.'))
    if asset_id is None:
        return
    row = instruments.loc[asset_id]
    if metal := METALS.get(row.get('price_source')):
        st.info(format_message('This holding uses the {name} spot price. Change its valuation method in Edit position.',
            name=metal.name.lower()))
        return
    prefix = f'import_link_{asset_id}_{snapshot.revision}_'
    accounts = snapshot.holdings.loc[snapshot.holdings.id.eq(asset_id)]
    st.caption(tr('Listing changes apply to all accounts for this instrument. Quantities, costs and allocation assignments stay saved.'))
    query = st.text_input(tr('Search by ISIN, WKN, ticker or name'), help=tr('Search public instrument metadata; verify identity and exchange before saving.'), value=row['isin'] or row.get('wkn', '') or row['name'], key=prefix + 'query')
    def clear_review():
        st.session_state[prefix + 'confirm'] = False
        st.session_state[prefix + 'live'] = False

    if st.session_state.pop(prefix + 'conflict', False):
        clear_review()
        st.warning(tr('The listing details conflict. Check the identifier, currency and instrument type.'))
    if st.button(tr('Search listings'), help=tr('Find candidate quote listings for this instrument.'), key=prefix + 'search'):
        try:
            if demo:
                results = catalog_search(query)
            else:
                directory = InstrumentSearch(path.parent / '.cache' / 'yahoo')
                results = directory.search(query)
                if directory.last_error:
                    st.warning(tr(directory.last_error))
        except Exception:  # noqa: BLE001 -- optional external provider; offline fallback remains usable
            results = catalog_search(query)
            st.warning(tr('Live search is unavailable. Showing matching local catalog entries.'))
        st.session_state[prefix + 'results'] = results
        st.session_state[prefix + 'searched'] = normalized_query(query)
        # A fresh search may reorder candidates. Never carry a selection or
        # authorization to replace manual prices over from the previous search.
        occupied = set(instruments.loc[instruments.index != asset_id, 'ticker'])
        eligible = [item for item in results if item.ticker not in occupied and compatible_type(accounts, item)]
        isin = valid_isin(row['isin'])
        explicit = normalized_query(query).upper()
        typed_ticker = explicit if any(item.ticker == explicit for item in results) else ''
        if row['isin']:
            eligible = [item for item in eligible if isin and item.isin == isin]
        if typed_ticker or not row['isin']:
            eligible = [item for item in eligible if item.ticker == (typed_ticker or row['ticker'])]
        suggestion = None
        if eligible and len({item.kind for item in eligible}) == 1:
            suggestion = preferred_listing(eligible, query=query, held_tickers=[row['ticker']], currency=reporting_currency())
        st.session_state[prefix + 'listing'] = results.index(suggestion) if suggestion else None
        st.session_state.pop(prefix + 'listing_filter', None)
        clear_review()
    results = st.session_state.get(prefix + 'results', [])
    if not results or st.session_state.get(prefix + 'searched') != normalized_query(query):
        st.caption(tr('Search for a price source. You can also keep the holding without a live quote.'))
        return
    labels = {index: item.label for index, item in enumerate(results)}
    index = choose(tr('Price listing'), labels, prefix + 'listing', required=False, keep_current=True,
                   help=tr('The app uses this quote to value the holding.'), on_change=clear_review)
    if index is None:
        return
    listing = results[index]
    st.write(format_message('ISIN: {value} · Currency: {value_next}',
        value=listing.isin or tr('not yet verified'), value_next=listing.currency or tr('not supplied')))
    if not compatible_type(accounts, listing):
        st.warning(tr('The listing conflicts with the saved instrument type. Check the type in Edit position.'))
        return
    if row['isin'] and listing.isin and row['isin'] != listing.isin:
        st.warning(tr('The listing must have the same verified ISIN as the imported instrument.'))
        return
    live = st.checkbox(tr('Switch to live prices and clear dated manual prices for this instrument'), help=tr('Remove manual-price overrides for this instrument so provider prices can be used.'), key=prefix + 'live')
    confirmed = st.checkbox(tr('I confirm this is the same instrument/share class and intended exchange listing'), help=tr('Confirm identity and listing; similar names alone are insufficient.'), key=prefix + 'confirm')
    if st.button(tr('Save listing'), help=tr('Save the verified ticker and selected pricing changes for this instrument.'), disabled=not confirmed, key=prefix + 'save'):
        try:
            if not demo:
                listing = InstrumentSearch(path.parent / '.cache' / 'yahoo').details(listing)
                if listing.isin and any(value and listing.isin != value for value in (valid_isin(query), row['isin'])):
                    raise Unavailable(Failure.CONFLICT)
            link_listing(path, asset_id, listing, expected_revision=snapshot.revision, use_live_prices=live,
                         validate=lambda frame: validate_fund_listings(frame, funds))
        except Unavailable:
            st.session_state.pop(prefix + 'results', None)
            st.session_state[prefix + 'conflict'] = True
            st.rerun()
        except (DataError, OSError) as exc:
            st.error(str(exc))
        else:
            st.session_state['position_saved_notice'] = 'Listing saved. Live pricing enabled.' if live else 'Listing saved. Existing snapshot prices retained.'
            st.rerun()
