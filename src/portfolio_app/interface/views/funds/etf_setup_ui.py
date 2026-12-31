"""Manual source discovery and normalized CSV fallback for held funds."""
from portfolio_app.interface.shared.language import format_message, option_labels, tr
from datetime import date
from hashlib import sha256

import streamlit as st
from portfolio_app.interface.shared.display_names import position_names
from portfolio_app.interface.shared.listing_picker import literal_label
from portfolio_app.funds.etf import matching_fund

from portfolio_app.funds.etf_setup import physical_upload_allowed, prepare_draft, save_draft
from portfolio_app.funds.etf_refresh import allows_breakdown
from portfolio_app.interface.shared.visible_choices import choose


def render_setup(data_dir, holdings, funds, *, demo=False):
    rows = {str(row['position_id']): row for row in holdings.to_dict('records') if allows_breakdown(row)}
    if not rows:
        st.session_state.pop('etf_setup_preview', None)
        st.caption(tr('No eligible fund positions.'))
        return
    names = position_names(holdings)
    asset = choose(tr('Fund position'), {key: names[row['position_id']] for key, row in rows.items()}, 'etf_setup_asset')
    if asset is None:
        st.session_state.pop('etf_setup_preview', None)
        return
    row = rows[asset]
    # Streamlit reuses widget values by key. In particular a file selected
    # for one share class must never be submitted for another.
    identity = tuple(row.get(field) for field in ('id', 'isin', 'wkn', 'ticker'))
    scope = sha256(repr((str(data_dir.resolve()), asset, identity)).encode()).hexdigest()[:20]
    mode = st.radio(tr('Breakdown source'), ['Official product page', 'Normalized holdings CSV'], format_func=option_labels(), help=tr('Load a fund breakdown from an official product page or a normalized holdings file.'), key='etf_setup_mode')
    product_url, content, stamp, kind = '', None, date.today(), 'equity'
    resolved = matching_fund(row, funds)
    expected = row.get('isin') or (resolved.isin if resolved else '')
    manual_isin = None
    if mode == 'Official product page':
        product_url = st.text_input(tr('Official iShares, Xtrackers, Amundi, Vanguard or State Street/SPDR product URL'), help=tr('Official issuer product page for this exact fund and share class.'), key=f'etf_setup_url_{scope}')
    else:
        st.caption(format_message('Physical holdings only. Required columns: {required}. '
                                  'Weights are whole-fund fractions. Optional fields: {optional}.',
                                  required='constituent_id, name, ticker, isin, weight',
                                  optional='instrument_type, issuer, country, market_currency, maturity (YYYY-MM-DD), credit_rating'))
        manual_isin = st.text_input(tr('Fund ISIN'), help=tr('Verified international identifier of this exact fund share class.'), value=expected, key=f'etf_setup_isin_{scope}').strip().upper()
        if expected and manual_isin != expected:
            st.session_state.pop('etf_setup_preview', None)
            st.warning(tr('The snapshot ISIN must match this position.'))
            return
        existing = next((f for f in funds if f.isin == manual_isin), None)
        if not physical_upload_allowed(manual_isin, existing):
            st.session_state.pop('etf_setup_preview', None)
            st.info(tr('A physical holdings CSV cannot represent this fund. Use its official product page.'))
            return
        upload_scope = sha256((scope + manual_isin).encode()).hexdigest()[:20]
        upload = st.file_uploader(tr('Normalized constituent CSV'), type=['csv'], key=f'etf_setup_csv_{upload_scope}')
        content = upload.getvalue() if upload else None
        stamp = st.date_input(tr('Holdings date'), max_value=date.today(), key=f'etf_setup_date_{scope}')
        classes = {'equity': tr('Equity'), 'fixed_income': tr('Fixed income'), 'money_market': tr('Money market')}
        kind = st.radio(tr('Physical fund asset class'), list(classes),
                        horizontal=True, format_func=classes.get, help=tr('Type of physical assets in the supplied fund holdings.'), key=f'etf_setup_class_{scope}')
    signature = sha256(repr((scope, expected, manual_isin, mode, product_url, stamp, kind)).encode())
    if content is not None:
        signature.update(content)
    token = signature.hexdigest()
    if st.session_state.get('etf_setup_preview', (None,))[0] != token:
        st.session_state.pop('etf_setup_preview', None)
    if st.button(tr('Preview breakdown'), help=tr('Load and validate a proposed breakdown without saving it.'), disabled=demo or (not product_url if mode == 'Official product page' else content is None)):
        st.session_state.pop('etf_setup_preview', None)
        try:
            with st.spinner(tr('Reading and validating fund holdings…')):
                draft = prepare_draft(data_dir, row, product_url=product_url, content=content,
                                      manual_isin=manual_isin, as_of=stamp, asset_class=kind)
            st.session_state['etf_setup_preview'] = (token, draft)
        except Exception as exc:
            st.warning(literal_label(str(exc)))
    preview = st.session_state.get('etf_setup_preview')
    if preview and preview[0] == token:
        draft = preview[1]
        source = draft.source
        st.markdown(f'**{literal_label(draft.fund.name)} · {draft.fund.isin}**')
        st.caption(format_message('{stamp} · {frame_count:,} components · {sum:.2%} represented · {description}',
            stamp=draft.stamp, frame_count=len(draft.frame), sum=draft.frame.weight.sum(), description=source.breakdown_basis if source else 'physical holdings'))
        st.caption(literal_label(draft.notes))
        st.dataframe(draft.frame, hide_index=True, height=280)
        # A supplied URL cannot silently bind a different WKN or ticker-only position.
        effective_wkn = source.wkn if source else draft.fund.wkn
        linked = bool(expected == draft.fund.isin or row.get('wkn') and row['wkn'] == effective_wkn
                      or row.get('ticker') and source and row['ticker'] in source.tickers)
        if not linked:
            st.info(tr('Connect this position to the matching ISIN in Positions → Connect live prices. Saving a snapshot does not change position identity or pricing.'))
        if st.button(tr('Save breakdown'), help=tr('Save the validated fund source and snapshot for later exposure analysis.'), disabled=demo):
            try:
                save_draft(data_dir, draft)
                del st.session_state['etf_setup_preview']
                st.rerun()
            except Exception as exc:
                st.warning(literal_label(str(exc)))
