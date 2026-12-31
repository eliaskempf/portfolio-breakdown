"""Compact import mappings using the application's public listing search."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import re
from time import monotonic

import streamlit as st

from portfolio_app.market.instruments import Instrument, InstrumentSearch, catalog_search, disputed_listing, valid_isin
from portfolio_app.interface.shared.import_state import review_control
from portfolio_app.interface.shared.language import control_labels, tr
from portfolio_app.interface.shared.listing_picker import literal_label, render_listing_picker
from portfolio_app.interface.shared.visible_choices import distinct_labels
from portfolio_app.ingestion.transaction_csv import digest
from portfolio_app.ingestion.transaction_matching import exact_listings, holding_matches, holding_index, suggested_listing, instrument_fields, holding_label


_MAX_SEARCHES = 256
_SYMBOL = re.compile(r'[A-Z]{1,5}')
_LISTING = re.compile(
    r'[A-Z]{1,5}[.-][AB]|[A-Z]{1,5}-(?:EUR|USD|GBP|CHF|JPY|CAD|AUD|BTC|ETH|USDT)'
    r'|[A-Z0-9]{1,6}\.(?:DE|F|SG|BE|MU|DU|HM|HA|L|PA|MI|AS|SW|VI|BR|MC|LS|ST|CO|OL|HE|'
    r'WA|TO|V|AX|HK|T|TW|KS|SS|SZ|NS|BO|SA|SI)')


def _public_asset(asset):
    # CSV identifiers can also be private labels. Check the original spelling
    # before any case folding, word splitting or truncation for search.
    return bool(asset.isascii() and (valid_isin(asset) or _SYMBOL.fullmatch(asset) or _LISTING.fullmatch(asset)))


def _fetch(query, cache_dir, demo):
    if demo:
        return catalog_search(query), ''
    try:
        provider = InstrumentSearch(cache_dir)
        results = provider.search(query)
        return results, provider.last_error
    except Exception:
        return catalog_search(query), 'Live search unavailable. Local matches are shown.'


def searches(queries, directory, demo):
    cache = st.session_state['import_tx_listing_cache']
    now = monotonic()
    for key, (started, _, error) in list(cache.items()):
        if now - started >= (15 if error else 120):
            del cache[key]
    # Keep this render complete even if the import exceeds the session memo.
    found = {q: cache[q, demo][1:] for q in queries if (q, demo) in cache}
    missing = [q for q in dict.fromkeys(queries) if q not in found]
    if missing:
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = pool.map(lambda q: _fetch(q, directory/'.cache'/'yahoo', demo), missing)
            for query, (listings, error) in zip(missing, results):
                found[query] = listings, error
                if len(cache) >= _MAX_SEARCHES:
                    del cache[next(iter(cache))]
                cache[query, demo] = (now, listings, error)
    return found


def _control(widget, *args, key, **kwargs):
    return review_control(widget, *args, key=key, **kwargs)


def _holding_names(holdings):
    """Keep local destinations distinct even when a name includes a generated suffix."""
    rows = holdings[['position_id', 'name', 'account', 'ticker', 'isin']].to_dict('records')
    names = {row['position_id']: holding_label(row) for row in rows}
    for field in ('ticker', 'isin'):
        counts = Counter(names.values())
        if len(counts) == len(names):
            return names
        for row in rows:
            position = row['position_id']
            if counts[names[position]] > 1 and row[field]:
                names[position] += ' · ' + row[field]
    return distinct_labels(names)


def _row_choice(column, label, options, labels, *, index, key, **kwargs):
    if len(options) <= 5:
        return _control(column.radio, label, options, index=index, key=key, horizontal=True,
                        format_func=lambda value: literal_label(labels[value]), **kwargs)
    # One line per imported asset lets the investor compare a long list of
    # mappings. Search only the destinations belonging to the current cell.
    return _control(column.selectbox, label, options, index=index, key=key, filter_mode='contains',
                    format_func=labels.__getitem__, **kwargs)


def _remember_name(key):
    # The same widget update can switch the holding and unmount its name field.
    st.session_state['import_controls'][key] = st.session_state[key]


def _suggest_default(key, suggestion):
    """Refresh an automatic suggestion without overwriting an edited value."""
    controls = st.session_state.setdefault('import_controls', {})
    previous = st.session_state.get(key+'_suggestion', suggestion)
    value = st.session_state.get(key, controls.get(key, previous))
    if suggestion != previous and value == previous:
        st.session_state[key] = suggestion
        controls[key] = suggestion
    st.session_state[key+'_suggestion'] = suggestion


def render_mapping(directory, snapshot, journal, rows, token, *, currency='EUR', demo=False):
    scope = digest((str(directory.resolve()), token, demo))[:24]
    if st.session_state.get('import_tx_listing_scope') != scope:
        st.session_state['import_tx_listing_scope'] = scope
        st.session_state['import_tx_listing_cache'] = {}
    # A draft can be remounted after another file. Keep its explicit
    # instrument details for exactly as long as its ticker controls.
    prefix = 'import_tx_'+scope+'_'
    drafts = st.session_state.setdefault('import_controls', {})
    custom = drafts.setdefault(prefix+'listings', {})
    st.session_state['import_tx_chosen_listings'] = custom
    pairs = sorted({p for r in rows if not r.issues for p in r.pairs})
    assets = sorted({asset for _, asset in pairs})
    source = rows[0].facts['source_id']
    holdings = snapshot.holdings
    names = _holding_names(holdings)
    destinations = control_labels({None: tr('Choose a holding'), '': tr('New position')}, names)
    by_position = holdings.set_index('position_id')
    retained = {(r.facts['source_id'], a, asset): pos for r in journal.transaction_imports for a, asset, pos in r.positions}
    index = holding_index(holdings)
    matches = {a: holding_matches(a, holdings, index=index) for a in assets}
    crypto = not holdings.empty and 'instrument_type' in holdings and holdings.instrument_type.eq('crypto').all()
    kind = 'CRYPTOCURRENCY' if crypto else ''
    public = {a for a in assets if _public_asset(a)}
    lookup = [a for a in assets if a in public
              and (not matches[a] or (len(matches[a]) == 1 and not by_position.loc[matches[a][0], 'ticker']))
              and not any((source, account, a) in retained for account, symbol in pairs if symbol == a)]
    with st.spinner(tr('Finding price listings…'), show_time=False):
        initial = searches(lookup, directory, demo)
        preferred = [a+'-'+currency for a in lookup
                     if _SYMBOL.fullmatch(a) and (crypto or exact_listings(a, initial[a][0], kind='CRYPTOCURRENCY'))
                     and not any(x.ticker == a.upper()+'-'+currency for x in initial[a][0])]
        extra = searches(preferred, directory, demo)
    mapping, additions, listing_changes, new_details = {}, [], {}, []
    st.markdown(tr('**Assets**'))
    left, middle, right = st.columns([1, 4.4, 4])
    left.caption(tr('CSV asset')); middle.caption(tr('Holding')); right.caption(tr('Price listing'))
    from portfolio_app.ledger.security_history import affected_positions
    rejected_positions = set()
    for owner in journal.securities:
        records = {e.id: e for e in owner.records}
        for event in owner.records:
            if event.source == 'review_exclusion' and event.id in owner.active_ids:
                rejected_positions.update(affected_positions(owner, records[event.replaces]))
    for asset in assets:
        key = prefix+digest(asset)[:12]+'_'
        asset_pairs = [(a, symbol) for a, symbol in pairs if symbol == asset]
        prior = {pair: retained[(source, *pair)] for pair in asset_pairs if (source, *pair) in retained}
        retained_positions = set(prior.values())
        asset_col, holding_col, listing_col = st.columns([1, 4.4, 4], vertical_alignment='center')
        asset_col.markdown('**'+literal_label(asset)+'**')
        missing = retained_positions - names.keys()
        reserved = next((b for b in journal.securities if missing == {b.position_id}
                         and len(retained_positions) == 1 and not b.active
                         and b.position_id in rejected_positions), None)
        if missing and reserved is None:
            holding_col.caption(tr('A previously matched holding is missing. Review the saved import.'))
            continue
        if len(prior) == len(asset_pairs) and len(retained_positions) > 1:
            mapping.update(prior)
            holding_col.caption(literal_label(', '.join(names[p] for p in sorted(retained_positions))))
            listing_col.caption(tr('Existing listings'))
            continue
        candidates = matches[asset]
        default = '' if reserved else next(iter(retained_positions)) if len(retained_positions) == 1 else candidates[0] if len(candidates) == 1 else None if candidates else ''
        position_key = key+'position'
        current_choice = st.session_state.get(position_key, drafts.get(position_key, default))
        if retained_positions:
            # A saved binding takes precedence over any older unsaved draft.
            if current_choice != default:
                st.session_state[position_key] = current_choice = default
        elif current_choice != '' and current_choice not in names:
            # Never transfer an explicit choice to a remaining namesake.
            default = None
            if current_choice is not None:
                st.session_state[position_key] = current_choice = None
        options = [None, '', *names] if default is None else ['', *names]
        choice_col, name_col = holding_col.columns([1, 1.5]) if current_choice == '' else (holding_col, holding_col)
        selected = _row_choice(choice_col, tr('Holding')+' · '+literal_label(asset), options, destinations,
            index=options.index(default), disabled=bool(retained_positions) or len(options) == 1,
            label_visibility='collapsed', key=position_key)
        if selected is None:
            listing_col.caption(tr('Multiple holdings match') if len(candidates) > 1 else tr('Choose an existing holding'))
            continue
        existing = by_position.loc[selected] if selected else None
        ticker_key = key+'listing_'+('at_'+digest(selected)[:24] if selected else 'new')
        direct = initial.get(asset, ([], ''))[0]
        alternate = extra.get(asset+'-'+currency, ([], ''))[0]
        reviewed = custom.get(ticker_key, {})
        available = [*direct, *alternate, *reviewed.values()]
        current = str(existing.ticker) if existing is not None else ''
        prior_ticker = st.session_state.get(ticker_key, drafts.get(ticker_key))
        if prior_ticker != current and (prior_listing := reviewed.get(prior_ticker)):
            # A failed query can invalidate its own automatic suggestion.
            # An independently selected ticker needs a specific contradiction.
            suggested = drafts.get(ticker_key + '_suggested') == prior_ticker
            if any(disputed_listing(prior_listing, batch, suggested=suggested) for batch in (direct, alternate)):
                drafts[ticker_key + '_dispute'] = prior_ticker
        if current:
            available.append(Instrument(current, existing['name'], kind={'crypto':'CRYPTOCURRENCY','etf':'ETF','etc':'ETC'}.get(existing.get('instrument_type'),'EQUITY'), isin=existing['isin']))
        by_ticker = {x.ticker: x for x in available}
        proposed = suggested_listing(asset, list(by_ticker.values()), currency, kind=kind)
        if existing is not None and existing['isin'] and proposed and proposed.isin != existing['isin']:
            proposed = None
        default_ticker = current or (proposed.ticker if proposed else '')
        with listing_col:
            ticker = render_listing_picker(asset, by_ticker, default_ticker, key=ticker_key,
                                           automatic_query=asset if asset in public else '',
                                           directory=directory, currency=currency, demo=demo,
                                           searches=searches, allow_clear=not current)
        listing = by_ticker.get(ticker)
        if ticker is None or ticker and not listing:
            listing_col.warning(tr('Choose the price listing again.'))
            continue
        if listing:
            custom.setdefault(ticker_key, {})[ticker] = listing
        fields = instrument_fields(listing, asset)
        if existing is None:
            name_key = key+'name'
            _suggest_default(name_key, fields['name'])
            fields['name'] = _control(name_col.text_input, 'Name · '+literal_label(asset), value=fields['name'], key=name_key,
                on_change=_remember_name, args=(name_key,),
                label_visibility='collapsed', help='Name to save for this new holding. Editing it does not change the price listing.')
            selected = reserved.position_id if reserved else 'csv-position-'+digest((source, asset))[:24]
            addition = dict(position_key=selected, id=reserved.instrument_id if reserved else 'csv-asset-'+digest((source,asset))[:24], account='Portfolio', **fields)
            additions.append(addition)
            new_details.append((asset, key, addition))
        elif listing and ticker != current:
            listing_changes[existing.id] = listing
        for pair in asset_pairs:
            mapping[pair] = prior.get(pair, selected)
    if new_details:
        from portfolio_app.portfolio.allocation import load_allocation
        from portfolio_app.portfolio.strategic import category_labels
        allocation = load_allocation(directory/'allocation.yaml', holdings)
        categories = ['', *sorted(allocation.descendants())] if allocation else ['']
        labels = category_labels(allocation) if allocation else {}
        kinds = {'crypto': tr('Crypto'), 'equity': tr('Equity'), 'etf': 'ETF', 'etc': 'ETC', 'unknown': tr('Unknown')}
        st.markdown('**' + tr('Asset types & categories') + '**')
        for asset, key, addition in new_details:
            type_col, category_col = st.columns(2)
            _suggest_default(key+'kind', addition['instrument_type'])
            addition['instrument_type'] = _row_choice(type_col, tr('Type')+' · '+literal_label(asset),
                list(kinds), kinds, index=list(kinds).index(addition['instrument_type']), key=key+'kind')
            chosen = st.session_state.get(key+'category', drafts.get(key+'category', ''))
            # Keep an invalidated selection visible until explicitly changed;
            # preview/application validation rejects it rather than reassigning it.
            actions = {'': tr('Unassigned')}
            if chosen not in categories:
                actions[chosen] = tr('Unavailable category')
            options = categories if chosen in categories else [*categories, chosen]
            category_options = control_labels(actions, labels)
            addition['bucket_id'] = _row_choice(category_col, tr('Category')+' · '+literal_label(asset),
                options, category_options, index=0, key=key+'category', disabled=len(options) == 1,
                help='Category for this new holding, including its closed history. Blank is Unassigned. Add categories in Rebalance → Targets; type does not choose a category.')
    errors = [error for _, error in initial.values() if error]
    if errors:
        st.caption(tr('Some live suggestions are unavailable. Open a price listing to retry.'))
    return mapping, additions, listing_changes
