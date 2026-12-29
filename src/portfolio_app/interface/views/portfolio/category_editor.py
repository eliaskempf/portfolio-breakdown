"""Strategic category grouping, allocation modes and trade priorities."""

from dataclasses import replace

import streamlit as st

from portfolio_app.interface.shared.display_names import position_names
from portfolio_app.interface.shared.language import format_message, tr
from portfolio_app.interface.shared.planning_labels import style_editor_labels
from portfolio_app.interface.shared.view_state import persistent_editor
from portfolio_app.portfolio.allocation import save_allocation
from portfolio_app.portfolio.category_commands import create_category, save_category_settings
from portfolio_app.portfolio.holdings import DataError
from portfolio_app.workspace.storage import revision


def render_create_category(path, snapshot, config, stamp, parent, rows):
    with st.popover(tr('Create category from selection'),
                    help=tr('Combine positions sharing a parent into one flexible allocation category.')):
        labels = position_names(rows, account='always')
        members = st.multiselect(tr('Investments to combine'), list(labels), format_func=labels.get, key=f'targets_create_category_members_{parent}_{snapshot.revision}')
        name = st.text_input(tr('New category name'), key=f'targets_create_category_name_{parent}_{snapshot.revision}')
        selected = rows.loc[rows.position_id.isin(members)]
        known = len(selected) and selected.within_bucket_target.notna().all()
        default = float(selected.within_bucket_target.sum()*100) if known and selected.within_bucket_target.sum() <= 1 else None
        target = st.number_input(tr('Combined target (% of parent)'), min_value=0., max_value=100., value=default,
                                 key=f'targets_create_category_target_{parent}_{snapshot.revision}_{tuple(members)}')
        if st.button(tr('Create category'), disabled=not members or not name.strip(), type='primary'):
            try:
                created = create_category(path.parent, config, members, name, target/100 if target is not None else None,
                                          holdings_revision=snapshot.revision, allocation_revision=stamp)
            except (DataError, OSError) as exc:
                st.error(tr(str(exc)))
            else:
                st.session_state['targets_created_category'] = created
                st.rerun()


def render_category_settings(path, snapshot, config, stamp, node):
    from portfolio_app.interface.views.portfolio.target_dialog import request_target_edit

    with st.expander(tr('Category settings'), key='targets_settings_open', on_change='rerun') as settings:
        if not settings.open:
            return

        def preference(field, label, help_text):
            key = f'targets_{field}_{node.id}_{stamp}'

            def save():
                updated = replace(node, **{field: st.session_state[key]})
                buckets = tuple(updated if item.id == node.id else item for item in config.buckets)
                try:
                    if revision(path) != snapshot.revision:
                        raise DataError('Positions changed. Reload before saving categories.')
                    save_allocation(path.parent/'allocation.yaml', replace(config, buckets=buckets), snapshot.holdings, stamp)
                except (DataError, OSError) as exc:
                    st.session_state[key] = getattr(node, field)
                    st.error(tr(str(exc)))

            st.toggle(label, value=getattr(node, field), key=key, on_change=save, help=help_text)

        preference('sell_protected', tr('Protect from selling'),
                   tr('Prevent sell suggestions when rebalancing this category or its descendants.'))
        if node.parent:
            preference('show_chart_members', tr('Show members individually in parent charts'),
                       tr('Show the investments or subcategories in this group when viewing an ancestor’s allocation chart.'))
        if config.children(node.id):
            return
        if node.allocation_mode == 'flexible':
            st.button(tr('Review member targets'), on_click=request_target_edit, args=(path.parent, config, node.id),
                      kwargs={'switch_to_members': True})
        else:
            st.caption(tr('Flexible allocation keeps the category target and stops using member percentages.'))
            if st.button(tr('Switch to flexible')):
                try:
                    save_category_settings(path.parent, config, node.id, 'flexible', (), (),
                                           holdings_revision=snapshot.revision, allocation_revision=stamp)
                except (DataError, OSError, ValueError) as exc:
                    st.error(tr(str(exc)))
                else:
                    st.rerun()


def render_priorities(path, snapshot, config, stamp, node, direct):
    scope = node.id
    if direct.empty:
        st.caption(tr('No members in this category.'))
        return False
    st.markdown('**' + tr('Buy and sell priorities') + '**')
    frame = direct[['position_id','name','account']].rename(columns={'position_id':'identity','name':'Investment','account':'Account'}).copy()
    labels = {'Buy': tr('Buy priority'), 'Sell': tr('Sell priority')}
    help_text = tr('Start at 1. You can rank just one investment. Blank entries tie for last place.')
    st.caption(help_text if len(direct) > 1 else tr('A single investment needs no priority.'))
    # Compact minimum widths keep both ranks visible together on narrow screens.
    columns = {'identity': None, 'Investment': st.column_config.TextColumn(tr('Investment'), width=145),
               'Account': st.column_config.TextColumn(tr('Account'), width=72)}
    for field, title, size, ordered in [('Buy', tr('Buy'), 62, node.buy_priority),
                                         ('Sell', tr('Sell'), 77, node.sell_priority)]:
        frame[field] = frame.identity.map({pid: i for i, pid in enumerate(ordered, 1)}).astype('Int64')
        columns[field] = st.column_config.NumberColumn(title, width=size, min_value=1, max_value=len(direct),
                                                       step=1, help=help_text)
    names = position_names(direct, account='separate')
    generation_key = f'targets_priority_generation_{scope}'
    generation = st.session_state.get(generation_key, 0)
    key = f'targets_member_editor_{scope}_{stamp}_{snapshot.revision}_{generation}'
    edited = persistent_editor(frame, display_style=lambda data: style_editor_labels(
        data, 'Investment', names, identities=data.identity), hide_index=True, width='stretch', height='content',
        disabled=['identity','Investment','Account'], key=key,
        column_config=columns)
    dirty = not edited.equals(frame)
    with st.container(horizontal=True, vertical_alignment='center'):
        save = st.button(tr('Save priorities'), type='primary', key=f'targets_save_members_{scope}')
        if st.button(tr('Cancel'), key=f'targets_cancel_members_{scope}'):
            st.session_state[generation_key] = generation + 1
            st.rerun()
        if dirty:
            st.caption(tr('Unsaved priorities'))
    if save:
        try:
            orders = []
            for field, label in labels.items():
                ranked = edited.dropna(subset=[field]).sort_values(field)
                if ranked[field].tolist() != list(range(1, len(ranked) + 1)):
                    raise DataError(format_message('{priority} ranks must start at 1 and have no gaps or duplicates.',
                                                   priority=label))
                orders.append(tuple(ranked.identity))
            save_category_settings(path.parent, config, scope, node.allocation_mode, *orders, holdings_revision=snapshot.revision, allocation_revision=stamp)
        except (DataError, OSError, ValueError) as exc:
            st.error(tr(str(exc)))
        else:
            st.session_state['portfolio_save_notice'] = 'Priorities saved.'
            st.rerun()
    return dirty
