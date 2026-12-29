"""Scoped target editor shared by Overview and Rebalance."""
from portfolio_app.interface.shared.language import format_message, tr
from portfolio_app.interface.shared.planning_labels import planning_category_labels, style_editor_labels
from dataclasses import replace
from uuid import uuid4
import math

import streamlit as st
from portfolio_app.interface.shared.display_names import position_names

from portfolio_app.portfolio.holdings import DataError
from portfolio_app.portfolio.target_edit import participating_targets, prepare_target_edit, save_target_edit

STATE = 'overview_target_dialog'


def target_display(rows, holdings):
    # Category IDs may coincide with position IDs. Only relabel investment cells.
    positions = rows.kind.eq('position')
    if not positions.any():
        return rows
    keys = rows.identity.where(positions)
    labels = position_names(holdings.loc[holdings.position_id.isin(keys.dropna())], account='separate')
    return style_editor_labels(rows, 'Investment', labels, identities=keys)


def target_table_height(rows):
    # Streamlit caps content height at 10,000 px. Size longer grids explicitly
    # with room for the header, borders and a horizontal scrollbar.
    height = 35 * (len(rows) + 1) + 18
    return height if height > 10_000 else 'content'


def target_split_status(percentages, *, require_total=False):
    if percentages.empty and not require_total:
        return True, tr('No active position targets')
    missing = int(percentages.isna().sum())
    total = float(percentages.sum())
    complete = not missing and math.isclose(total,100.,abs_tol=1e-7)
    if missing:
        return complete, format_message('{total:g}% assigned · {missing} missing', total=total, missing=missing)
    if complete:
        return True, format_message('{total:g}% assigned', total=total)
    return False, format_message('{total:g}% assigned · needs 100%', total=total)


def request_target_edit(directory, config, scope, *, market=False, exposure_result=None, displayed_positions=None,
                        policy_settings=False, switch_to_members=False, whole_leaf_split=False):
    try:
        draft = prepare_target_edit(directory,config,scope,market=market,
            exposure_result=exposure_result,displayed_positions=displayed_positions,policy_settings=policy_settings,
            switch_to_members=switch_to_members,whole_leaf_split=whole_leaf_split)
        if not draft.rows.empty:
            draft = replace(draft, rows=draft.rows.sort_values(
                'Target', ascending=False, kind='stable', ignore_index=True))
        error = None
    except (DataError,OSError) as exc:
        draft, error = None, str(exc)
    st.session_state[STATE] = dict(directory=str(directory),market=market,draft=draft,error=error,token=uuid4().hex)


def render_target_dialog(directory, *, manage_capital=None, manage_exposure=None):
    request = st.session_state.get(STATE)
    if request is None:
        return
    if request['directory'] != str(directory):
        st.session_state.pop(STATE,None)
        return
    draft = request['draft']
    market = request['market']
    can_manage = manage_capital is not None or manage_exposure is not None
    def dismiss():
        st.session_state.pop(STATE,None)
    def manage():
        callback = manage_exposure if market and (draft is None or draft.policy is not None) else manage_capital
        dismiss()
        if callback:
            callback()
            if draft:
                scope_key = 'exposure_control_target_hierarchy' if market and draft.policy else 'targets_allocation_scope'
                st.session_state[scope_key] = draft.requested_scope
    exposure_policy = market and (draft is None or draft.policy is not None)
    @st.dialog(tr('Edit exposure targets') if exposure_policy else tr('Edit allocation targets'),width='large',on_dismiss=dismiss)
    def editor():
        if STATE not in st.session_state:
            st.rerun()
        complete = True
        if request['error']:
            st.info(tr(request['error']))
        else:
            category = planning_category_labels(draft.config)[draft.scope] if draft.scope else tr('Portfolio')
            st.markdown(f'**{category}**')
            if draft.config is None:
                st.caption(tr('Whole-portfolio position targets'))
            elif draft.switch_to_members:
                st.caption(tr('Saving a 100% split replaces buy and sell priorities with member targets.'))
            elif draft.whole_leaf_split:
                st.caption(tr('Whole-portfolio leaf shares'))
            elif draft.scope != draft.requested_scope:
                st.caption(tr('Shared group target'), help=tr('Edit its share within the displayed parent.'))
            elif market and draft.policy is None:
                st.caption(tr('Capital targets'), help=tr('Market exposure uses these percentages until you save a separate exposure policy.'))
            multiple = draft.policy.multiple if draft.policy else None
            if draft.edits_multiple:
                multiple = st.number_input(tr('Total exposure (× net equity)'),min_value=0.,value=multiple,step=.05,
                    key='overview_target_multiple_'+request['token'])
            edited = draft.rows
            if len(edited):
                kinds = set(edited.kind)
                label = tr('Investment')
                if 'category' in kinds:
                    label = tr('Category') if len(kinds) == 1 else tr('Category or investment')
                edited = st.data_editor(target_display(edited, draft.holdings), hide_index=True,width='stretch',num_rows='fixed',
                    row_height=35, height=target_table_height(edited),
                    key='overview_target_editor_'+request['token'],
                    disabled=['identity','kind','Investment','Account'],
                    column_config={'identity':None,'kind':None,'Investment':label,
                        'Account': tr('Account') if edited.Account.ne('').any() else None,
                        'Target':st.column_config.NumberColumn(tr('Target (%)'),min_value=0.,max_value=100.,
                            help=(format_message('Share of {category}. A complete split totals 100%.', category=category)
                                  + (' ' + tr('Zero-share investments may stay blank until you plan to buy them.')
                                     if draft.policy is None else '')))})
                targets = participating_targets(edited, draft.holdings) if draft.policy is None else edited.Target
                complete, status = target_split_status(targets, require_total=draft.switch_to_members)
                st.caption(status)
            if draft.edits_multiple and multiple is None:
                st.caption(tr('Total exposure required'))
            if edited.empty and draft.policy and draft.policy.policy == 'overlay_only':
                st.caption(tr('Funded weights'), help=tr('The policy retains the funded holdings and assigns the overlay to its saved category.'))
            elif edited.empty:
                st.caption(tr('No members in this category.'))
        def save(*, allow_partial=False):
            try:
                save_target_edit(draft, edited, multiple=multiple, allow_partial=allow_partial)
            except (DataError, OSError, ValueError) as exc:
                st.error(tr(str(exc)))
            else:
                st.session_state['portfolio_save_notice'] = 'Targets saved.'
                dismiss()
                st.rerun()

        with st.container(horizontal=True):
            if draft is None or (draft.rows.empty and not draft.edits_multiple):
                if can_manage:
                    st.button(tr('Manage targets'), type='primary', key='overview_target_manage', on_click=manage)
                if st.button(tr('Close'), key='overview_target_cancel'):
                    dismiss()
                    st.rerun()
                return
            if st.button(tr('Save'), type='primary', key='overview_target_save'):
                save()
            if st.button(tr('Cancel'),key='overview_target_cancel'):
                dismiss()
                st.rerun()
            dirty = draft is not None and (not edited.equals(draft.rows) or
                (draft.edits_multiple and multiple != draft.policy.multiple))
            if not complete and draft.policy is None and not draft.switch_to_members:
                if st.button(tr('Save incomplete split'), type='tertiary', key='target_partial',
                             help=tr('Save the entered percentages and leave the remaining targets unassigned.')):
                    save(allow_partial=True)
            if can_manage:
                st.button(tr('Discard edits & manage targets') if dirty else tr('Manage targets'),type='tertiary',key='overview_target_manage',on_click=manage)
    editor()
