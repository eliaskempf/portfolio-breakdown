"""Strategic category grouping, allocation modes and trade priorities."""

from portfolio_app.interface.shared.language import format_message, tr
import pandas as pd
import streamlit as st
from portfolio_app.interface.shared.display_names import position_names

from portfolio_app.portfolio.category_commands import create_category, save_category_settings
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.portfolio.strategic import category_labels
from portfolio_app.interface.shared.view_state import persistent_editor
from portfolio_app.interface.shared.planning_labels import style_editor_labels


def render_create_category(path, snapshot, config, stamp):
    with st.popover(tr('Create category from selection'), help=tr('Combine positions sharing a parent into one flexible allocation category.')):
        names = category_labels(config)
        choices = [b.id for b in config.buckets if not config.flexible(b.id)]
        if not choices:
            st.caption(tr('Set a parent category to Member targets first.'))
            return
        parent = st.selectbox(tr('Containing category'), choices, format_func=names.get, key='targets_create_category_parent')
        rows = snapshot.holdings.loc[snapshot.holdings.bucket_id.eq(parent)]
        labels = position_names(rows, account='always')
        members = st.multiselect(tr('Investments to combine'), list(labels), format_func=labels.get, key=f'targets_create_category_members_{parent}_{snapshot.revision}')
        name = st.text_input(tr('New category name'), key='targets_create_category_name')
        selected = rows.loc[rows.position_id.isin(members)]
        known = len(selected) and selected.within_bucket_target.notna().all()
        default = float(selected.within_bucket_target.sum()*100) if known and selected.within_bucket_target.sum() <= 1 else None
        target = st.number_input(tr('Combined target (% of parent)'), min_value=0., max_value=100., value=default,
                                 key=f'targets_create_category_target_{parent}_{tuple(members)}')
        if st.button(tr('Create category'), disabled=not members or not name.strip(), type='primary'):
            try:
                create_category(path.parent, config, members, name, target/100 if target is not None else None,
                                holdings_revision=snapshot.revision, allocation_revision=stamp)
            except (DataError, OSError) as exc:
                st.error(str(exc))
            else:
                st.rerun()


def render_member_editor(path, snapshot, config, stamp, scope):
    node = next((b for b in config.buckets if b.id == scope), None)
    children = config.children(scope)
    direct = snapshot.holdings.loc[snapshot.holdings.bucket_id.eq(scope)] if scope else snapshot.holdings.iloc[:0]
    mode = node.allocation_mode if node else 'targets'
    if node and not children:
        mode = st.segmented_control(tr('Internal allocation'), ['targets', 'flexible'],
            format_func=lambda v: 'Member targets' if v == 'targets' else 'Flexible', default=mode, required=True,
            key=f'targets_category_mode_{scope}_{stamp}', help=tr('Flexible allocation constrains only the combined category value.'))

    if mode != 'flexible':
        if node and node.allocation_mode == 'flexible':
            from portfolio_app.interface.views.portfolio.target_dialog import request_target_edit
            st.button(tr('Review member targets'), on_click=request_target_edit, args=(path.parent,config,scope),
                      kwargs={'switch_to_members':True})
        return
    frame = direct[['position_id','name','account']].rename(columns={'position_id':'identity','name':'Investment','account':'Account'}).copy()
    labels = {'Buy': tr('Buy priority'), 'Sell': tr('Sell priority')}
    help_text = tr('Start at 1. You can rank just one investment. Blank entries tie for last place.')
    columns = {'identity': None}
    for field, ordered in [('Buy', node.buy_priority), ('Sell', node.sell_priority)]:
        frame[field] = frame.identity.map({pid: i for i, pid in enumerate(ordered, 1)}).astype('Int64')
        columns[field] = st.column_config.NumberColumn(labels[field], min_value=1, max_value=max(1, len(direct)),
                                                       step=1, help=help_text)
    names = position_names(direct, account='separate')
    edited = persistent_editor(frame, display_style=lambda data: style_editor_labels(
        data, 'Investment', names, identities=data.identity), hide_index=True, width='stretch', height='content',
        disabled=['identity','Investment','Account'], key=f'targets_member_editor_{scope}_{stamp}_{snapshot.revision}_{mode}',
        column_config=columns)
    if st.button(tr('Save priorities'), type='primary', key=f'targets_save_members_{scope}'):
        try:
            orders = []
            for field, label in labels.items():
                ranked = edited.dropna(subset=[field]).sort_values(field)
                if ranked[field].tolist() != list(range(1, len(ranked) + 1)):
                    raise DataError(format_message('{priority} ranks must start at 1 and have no gaps or duplicates.',
                                                   priority=label))
                orders.append(tuple(ranked.identity))
            save_category_settings(path.parent, config, scope, mode, *orders, holdings_revision=snapshot.revision, allocation_revision=stamp)
        except (DataError, OSError, ValueError) as exc:
            st.error(str(exc))
        else:
            st.session_state['portfolio_save_notice'] = 'Allocation saved.'
            st.rerun()
