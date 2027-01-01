"""Shared visual styling for the local app; no portfolio calculations."""

from portfolio_app.interface.shared.language import format_message, tr
from portfolio_app.interface.shared.currency_display import money

from datetime import date
from html import escape
from portfolio_app.interface.shared.number_format import return_metric, return_percent

import streamlit as st
from portfolio_app.settings import GAIN_COLOR, LOSS_COLOR

from portfolio_app.interface.shared.rerun_display import SCRIPT as RERUN_DISPLAY
from portfolio_app.interface.shared.grid_interactions import install_grid_interactions
from portfolio_app.interface.shared.metric_interactions import toggle_gain_unit

CSS = """
<style>
[data-stale="true"][data-portfolio-superseded] {display:none!important;}
[class*="st-key-position_dialog_dismissal_"] {display:none;}
/* Keep the title and close target still. Only the bottom edge follows content.
   Bound the body, not the entire page, when a draft outgrows the viewport. */
.stDialog {padding:0;}
.stDialog > div {margin:24px auto;}
.stDialog [role="dialog"] {
  display:flex;flex-direction:column;box-sizing:border-box;overflow:hidden;
  height:auto;max-height:calc(100dvh - 48px);
}
.stDialog [role="dialog"] > div:last-child {
  flex:0 1 auto;min-height:0;overflow-y:auto;scrollbar-gutter:stable;overscroll-behavior:contain;
}
/* Keep related inputs on one baseline when a translated label wraps. */
.st-key-position_entry_fields [data-testid="stColumn"] {align-self:flex-end;}
@media (max-height:800px) {
  [class*="st-key-position_dialog_"][class*="_Add-position"],
  .st-key-position_entry_fields, .st-key-position_entry_fields [data-testid="stVerticalBlock"] {
    row-gap:8px;
  }
}
.option-fill {display:flex;align-items:baseline;gap:4px 18px;flex-wrap:wrap;overflow-wrap:anywhere;}
.option-fill strong {font-weight:550;}
.option-fill span {opacity:.72;font-size:.875rem;}
.st-key-option_cost_inputs [data-testid^="stNumberInputStep"] {display:none;}
@media (max-width:700px) {
  .st-key-option_cost_inputs [data-testid="stHorizontalBlock"] {
    display:grid;grid-template-columns:repeat(2,minmax(0,1fr));
  }
  .st-key-option_cost_inputs [data-testid="stColumn"] {min-width:0!important;width:100%!important;}
  .st-key-option_cost_inputs [data-testid="stColumn"]:first-child {grid-column:1/-1;}
}
.st-key-option_premiums [data-testid="stMetric"] {border:none;padding:0;}
.st-key-option_premiums [data-testid="stMetricValue"] {font-size:1.3rem;line-height:40px;}
.listing-summary {display:flex;align-items:center;gap:14px;overflow-wrap:anywhere;font-weight:550;line-height:1.35;}
.listing-summary strong {color:var(--primary-color,#526bc6);background:color-mix(in srgb,currentColor 8%,transparent);
  padding:5px 10px;border-radius:6px;letter-spacing:.02em;font-size:14px;}
.listing-summary small {display:block;font-size:13px;font-weight:400;opacity:.72;margin-top:3px;}
.st-key-selected_listing {background:color-mix(in srgb,currentColor 2%,transparent);}
[class*="st-key-option_expiry_grid_"] [role="radiogroup"] {
  display:grid;grid-template-columns:repeat(auto-fill,minmax(min(100%,174px),1fr));
  gap:6px;max-height:clamp(136px,24dvh,248px);overflow-y:auto;padding:3px;
}
[class*="st-key-option_expiry_grid_"] [role="radio"] {width:100%;border-radius:6px;font-variant-numeric:tabular-nums;}
.block-container {max-width:1440px;padding:2rem 2.5rem 3rem;}
[data-testid="stHeader"] {background:transparent;}
/* Settings uses Streamlit’s per-viewer theme handlers. Keep them mounted. */
[data-testid="stMainMenu"], [data-testid="stMainMenuPopover"] {display:none !important;}
/* Keep native, keyboard-accessible field help beside its label, not at the
   far edge of the input. Use semantic test IDs instead of generated classes. */
[data-testid="stWidgetLabel"] > div:has(> [data-testid="stTooltipIcon"]) {flex:0 0 auto;margin-inline-start:6px;}
.st-key-app_header {border-bottom:1px solid color-mix(in srgb,currentColor 12%,transparent);padding-bottom:16px;margin-bottom:8px;}
.app-brand {display:flex;align-items:center;gap:12px;font-size:1.85rem;font-weight:650;letter-spacing:-.5px;}
.app-brand img {width:56px;height:56px;flex-shrink:0;}
/* Keep the bell's text available to assistive technology without a visible label. */
.st-key-header_notifications [data-testid="stPopoverButton"] [data-testid="stMarkdownContainer"] {position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%);white-space:nowrap;}
/* Hide the chevron wrapper, preserving the decorative bell icon itself. */
.st-key-header_notifications [data-testid="stPopoverButton"] [aria-hidden="true"]:not([data-testid="stIconMaterial"]) {display:none;}
.st-key-header_notifications [data-testid="stPopoverButton"] {position:relative;padding:0;}
.st-key-header_notifications [data-testid="stIconMaterial"] {position:absolute;left:50%;top:50%;transform:translate(-50%,-50%);font-size:20px;line-height:1;}
.st-key-header_notifications [data-testid="stPopoverButton"]::after {content:none;position:absolute;right:7px;top:7px;width:8px;height:8px;border-radius:50%;background:#d04755;box-shadow:0 0 0 2px var(--st-background-color);pointer-events:none;}
.st-key-app_header [data-testid="stHorizontalBlock"] {flex-wrap:wrap;gap:12px;}
/* Reserve space for the check mark at the trailing edge of each portfolio row. */
.st-key-app_header [data-testid=stHorizontalBlock] > div:has(.app-brand) {min-width:215px;}
.st-key-portfolio_picker [data-testid=stPopoverButton] {text-align:left;background:color-mix(in srgb,currentColor 5%,transparent);border-color:transparent;}
.st-key-portfolio_picker [data-testid=stPopoverButton]:is(:focus-visible,:hover) {border-color:var(--st-primary-color,#5470c6);background:color-mix(in srgb,currentColor 10%,transparent);}
.st-key-portfolio_picker [data-testid=stPopoverButton] > div {width:100%;min-width:0;justify-content:space-between;}
@media (max-width:520px) {
  .st-key-app_header [data-testid=stHorizontalBlock] > div:has(.app-brand) {flex-basis:100%;}
  .st-key-app_header .st-key-portfolio_picker {flex:1 1 128px;}
}
[data-testid=stForm]:has([class*="st-key-portfolio_name_input_"]) {padding:0;}
/* Keep the framework’s English submit hint from covering long names. */
[class*="st-key-portfolio_name_input_"] [data-testid=InputInstructions] {display:none;}
.st-key-portfolio_picker [data-testid=stPopoverButton] > div > div {justify-content:flex-start;}
.st-key-portfolio_picker [data-testid=stMarkdownContainer] p {overflow:hidden;white-space:nowrap;text-overflow:ellipsis;}
.st-key-portfolio_picker_commands [class*="st-key-portfolio_pick_"] button {padding-inline-end:2rem;position:relative;}
.st-key-portfolio_picker_commands .st-key-portfolio_current button::after {content:"✓" / "";position:absolute;inset-inline-end:.7rem;color:inherit;font-weight:600;}
.st-key-portfolio_picker_commands [data-testid=stMarkdownContainer] p,.portfolio-name {overflow-wrap:anywhere;white-space:pre-wrap;}
.st-key-portfolio_list [data-testid=stMarkdownContainer]:has(> hr) {margin-block-end:0;}
.st-key-portfolio_list hr {margin:.25rem 0;}
.st-key-portfolio_list .portfolio-name {font-size:1rem;font-weight:500;line-height:1.4;}
.st-key-portfolio_list .portfolio-name span {display:inline-block;margin-left:.65rem;font-size:.82rem;
  font-weight:400;color:var(--st-text-color);opacity:.72;}
.st-key-portfolio_list [data-testid=stHorizontalBlock]:has(.portfolio-name) {flex-wrap:nowrap;}
.st-key-portfolio_list [data-testid=stHorizontalBlock]:has(.portfolio-name) [data-testid=stPopoverButton] {white-space:nowrap;}
.st-key-portfolio_list [data-testid=stHorizontalBlock] > div:has(.portfolio-name) {min-width:0;}
.stDialog > div:has(.st-key-welcome_personal) {width:min(880px,calc(100vw - 32px))!important;max-width:880px;margin:clamp(24px,12vh,120px) auto!important;}
.st-key-welcome_demo,.st-key-welcome_personal {padding:24px!important;border-radius:16px!important;min-height:285px;}
.st-key-welcome_demo {background:color-mix(in srgb,#5470c6 12%,transparent);border-color:#5470c6!important;}
.st-key-welcome_personal {background:color-mix(in srgb,#4aa9b3 7%,transparent);}
.welcome-symbol {font-size:2.5rem;line-height:1.1;color:#5470c6;margin-bottom:12px;}
.st-key-welcome_demo .welcome-symbol {width:40px;height:40px;border-radius:50%;background:conic-gradient(#5470c6 0deg 220deg,#4aa9b3 220deg 310deg,#9a6dd7 310deg);font-size:0;}
.st-key-welcome_personal .welcome-symbol {color:#4aa9b3;}
.st-key-demo_loading {max-width:38rem;margin:clamp(2rem,8vh,6rem) auto;}
h1 {font-size:1.8rem!important;letter-spacing:-.5px;font-weight:600!important;padding-bottom:.4rem!important;}
h2 {font-size:1.15rem!important;font-weight:600!important;}
h3 {font-size:1rem!important;font-weight:600!important;}
[data-testid="stMetric"] {border:1px solid color-mix(in srgb,currentColor 14%,transparent);border-radius:6px;padding:16px 18px;}
[data-testid="stMetricValue"] {font-size:1.7rem;font-weight:600;font-variant-numeric:tabular-nums;}
[data-testid="stMetricLabel"] {font-size:.8rem;opacity:.75;}
:is(.st-key-overview_value,.st-key-exposure_value,.st-key-position_summary_value,[class*="st-key-history_value_"]) [data-testid="stMetric"] > div {display:grid;grid-template-columns:max-content minmax(0,1fr);column-gap:16px;align-items:center;}
:is(.st-key-overview_value,.st-key-exposure_value,.st-key-position_summary_value,[class*="st-key-history_value_"]) [data-testid="stMetricLabel"] {grid-column:1 / -1;}
:is(.st-key-overview_value,.st-key-exposure_value,.st-key-position_summary_value,[class*="st-key-history_value_"]) [data-testid="stMetricValue"] {grid-column:1;grid-row:2;}
:is(.st-key-overview_value,.st-key-exposure_value,.st-key-position_summary_value,[class*="st-key-history_value_"]) [data-testid="stMetric"] > div > div:has(> [data-testid="stMetricDelta"]) {grid-column:2;grid-row:2;margin-top:0;flex-wrap:wrap;}
.st-key-overview_allocation {container-type:inline-size;}
/* A non-wrapping Streamlit row defaults to overflow:auto. This is a heading,
   not a scroll viewport; allow help and focus outlines beyond its line box. */
.st-key-overview_allocation .st-key-overview_allocation_heading {overflow:visible;}
:is(.st-key-overview_value,.st-key-exposure_value,.st-key-position_summary_value,[class*="st-key-history_value_"]) [data-testid="stMetricDelta"][role="button"], .st-key-equity_exposure_metric [data-testid="stMetricValue"][role="button"] {cursor:pointer;}
:is(.st-key-overview_value,.st-key-exposure_value,.st-key-position_summary_value,[class*="st-key-history_value_"]) [data-testid="stMetricDelta"][role="button"]:hover, .st-key-equity_exposure_metric [data-testid="stMetricValue"][role="button"]:hover {filter:brightness(.85);}
:is(.st-key-overview_value,.st-key-exposure_value,.st-key-position_summary_value,[class*="st-key-history_value_"]) [data-testid="stMetricDelta"][role="button"]:focus-visible, .st-key-equity_exposure_metric [data-testid="stMetricValue"][role="button"]:focus-visible {outline:2px solid currentColor;outline-offset:3px;}
.st-key-exposure_theme_results {container-type:inline-size;}
.st-key-exposure_toolbar [data-testid="stColumn"] {min-width:0;}
.st-key-tax_toolbar [data-testid="stColumn"] {min-width:0;}
/* A fund may be held in several accounts. Keep the distinguishing suffix visible. */
:is([class*="st-key-tax_funds_"],[class*="st-key-tax_accounts_"]) button[data-variant="pills"] {
  height:auto;
}
:is([class*="st-key-tax_funds_"],[class*="st-key-tax_accounts_"]) button[data-variant="pills"] p {
  white-space:normal;overflow-wrap:anywhere;line-height:1.35;
}
@media(max-width:700px) {
  /* Native help is portaled outside its field or dialog. Bound its text to the viewport. */
  [data-testid="stTooltipContent"] {max-inline-size:calc(100vw - 1rem);}
  .st-key-tax_toolbar [data-testid="stColumn"] {flex:1 1 145px!important;min-width:130px!important;}
  .st-key-tax_toolbar [data-testid="stColumn"]:first-child {flex-basis:100%!important;}
}
@container(max-width:860px) {
  .st-key-overview_allocation [data-testid="stHorizontalBlock"]:not(.st-key-overview_allocation_heading) {flex-direction:column;align-items:stretch;}
  .st-key-overview_allocation [data-testid="stColumn"] {width:100%!important;flex:1 1 100%;min-width:0;}
  .st-key-exposure_theme_results [data-testid="stHorizontalBlock"] {flex-direction:column;align-items:stretch;}
  .st-key-exposure_theme_results [data-testid="stColumn"] {width:100%!important;flex:1 1 100%;min-width:0;}
}
[class*="st-key-gain_positive_"] [data-testid="stMetricValue"] {color:var(--st-green-text-color,__GAIN_COLOR__);}
[class*="st-key-gain_negative_"] [data-testid="stMetricValue"] {color:var(--st-red-text-color,__LOSS_COLOR__);}
[data-testid="stTabs"] [role="tablist"] {gap:24px;border-bottom:1px solid color-mix(in srgb,currentColor 14%,transparent);margin:4px 0 20px;}
[data-testid="stTabs"] [role="tab"] {padding:10px 0;font-size:.9rem;font-weight:500;}
[data-testid="stForm"] {border-radius:6px;padding:20px;}
[data-testid="stButton"] button,[data-testid="stFormSubmitButton"] button {border-radius:5px;font-weight:500;}
/* The popover replaces its chevron when opening. Keep the click target on the
   stable button so the detached icon cannot be mistaken for an outside click. */
[data-testid="stPopoverButton"] * {pointer-events:none;}
[data-testid="stExpander"] {border-radius:6px!important;}
/* The toolbar extends above the grid. Round only the cell viewport. */
[data-testid="stDataFrameResizable"] {border-radius:5px;overflow:hidden;}
[data-testid="stDataFrame"] [data-testid="stElementToolbar"]:focus-within {opacity:1;}
/* Let the investment picker share the row with the intrinsic-width type buttons. */
.st-key-position_identity_chooser .st-key-position_existing_choices {
  flex:1 1 12rem;min-width:0;max-width:min(100%,26rem);
}
[data-testid="stPlotlyChart"] {border-radius:6px;}
/* Plotly leaves padded, painted groups behind when toolbar actions are removed. */
[data-testid="stPlotlyChart"] .modebar-group:empty {display:none;}
[data-testid="stPlotlyChart"] .modebar-group:has(> :is([data-title="Fullscreen"],[data-title="Close fullscreen"]):only-child) {
  padding:0;background:transparent!important;
  & > button {
    display:grid;place-items:center;width:2rem;height:2rem;padding:0;border-radius:0.35rem;
    background:transparent;color:inherit;
  }
  & > button:hover, & > button:focus-visible {background:color-mix(in srgb,currentColor 10%,transparent);}
  & > button:focus-visible {outline:2px solid currentColor;outline-offset:-2px;}
  /* Paint the glyph in a square viewBox. Keep Plotly's native button and tooltip. */
  & svg.icon {
    width:1.125rem;height:1.125rem;top:0;background:currentColor;opacity:.65;
    mask:center / contain no-repeat url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24'%3E%3Cpath d='M4 10V4h6v2H6v4zm10-6h6v6h-2V6h-4zM4 14h2v4h4v2H4zm14 0h2v6h-6v-2h4z'/%3E%3C/svg%3E");
  }
  & > button:is(:hover,:focus-visible) svg.icon {opacity:1;}
  & [data-title="Close fullscreen"] svg.icon {
    mask-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24'%3E%3Cpath d='M4 9h5V4h2v7H4zm9-5h2v5h5v2h-7zM4 13h7v7H9v-5H4zm9 0h7v2h-5v5h-2z'/%3E%3C/svg%3E");
  }
  & svg.icon path {display:none;}
}
.allocation-total {display:flex;flex-wrap:wrap;justify-content:space-between;gap:12px;border-bottom:1px solid color-mix(in srgb,currentColor 16%,transparent);padding:10px 0;font-size:.9rem;font-weight:600;}
.plan-progress {display:flex;align-items:center;gap:.55rem;font-size:.9rem;min-height:2rem;}
.plan-progress[hidden] {display:none;}
.plan-progress::before {content:"";width:.9rem;height:.9rem;border:2px solid color-mix(in srgb,currentColor 20%,transparent);border-top-color:var(--st-primary-color);border-radius:50%;animation:plan-spin .8s linear infinite;}
@keyframes plan-spin {to {transform:rotate(1turn);}}
@media(prefers-reduced-motion:reduce){.plan-progress::before{animation:none;}}
.brand {font-size:1.1rem;font-weight:650;letter-spacing:-.25px;padding:4px 0 16px;}
.empty-state {border:1px solid color-mix(in srgb,currentColor 14%,transparent);border-radius:6px;padding:32px;}
[data-testid="stAppDeployButton"] {display:none;}
@media(max-width:700px) {[data-testid="stHorizontalBlock"]{flex-wrap:wrap}[data-testid="stColumn"]{min-width:min(100%,260px)}.block-container{padding:3.5rem 1rem 2rem}h1{font-size:1.5rem!important}[data-testid="stMetric"]{padding:10px}}
</style>
""".replace("__GAIN_COLOR__", GAIN_COLOR).replace("__LOSS_COLOR__", LOSS_COLOR)


def mark_view_ready() -> None:
    """Signal completed empty/error views too, without adding layout space."""
    st.html('<style data-portfolio-view-ready="true">/* View rendered */</style>')


def apply_style() -> None:
    st.html(CSS)
    st.html(RERUN_DISPLAY, unsafe_allow_javascript=True)
    install_grid_interactions()


def workspace_header(demo: bool) -> None:
    st.title(tr("Portfolio"))


def empty_overview() -> None:
    def add_position():
        st.session_state.update(main_tabs='Positions', positions_workflow_request='Positions',
                                empty_overview_add_requested=True)
    st.info(tr('No positions yet.'))
    st.button(tr('Add position'), key='empty_overview_add', icon=':material/add:',
              type='primary', on_click=add_position)


def allocation_total(label: str, value: float) -> None:
    st.html(f'<div class="allocation-total"><span>{escape(label)}</span><span>{money(value)} · 100%</span></div>')


def performance_metric(label: str, value: str, amount, *, key: str, help=None) -> None:
    """Keep signed performance readable even without colour or a known cost."""
    tone = 'positive' if amount is not None and amount > 0 else 'negative' if amount is not None and amount < 0 else 'neutral'
    with st.container(key=f'gain_{tone}_{key}'):
        st.metric(label, value, help=help)


def value_metric(value, performance, *, missing=0, percent=False, key, on_toggle_gain=None, label=None, funded_gain=False, strategy_gain=False, freshness=None, known=None, twr=None, twr_estimated=False, freshness_rows=None, twr_help='', balance_only=False):
    """One value card with an adjacent, optionally clickable unrealized gain."""
    gain = performance.return_pct if percent else performance.gain_reporting
    if known is not None:
        gain = (100*twr if twr is not None else None) if percent else known.amount
    if percent:
        gain_text = return_metric(gain, cash_balance=balance_only or (known is None and performance.cash_only))
    elif gain is None:
        gain_text = tr('N/A · Cash balance' if performance.cash_only else 'Unavailable')
    else:
        gain_text = money(gain, signed=True)
    from portfolio_app.interface.shared.freshness_ui import render_freshness
    from portfolio_app.derivatives.futures_valuation import summarize_freshness
    gain_help = (tr('Estimated TWR: uses supplied transaction estimates.') if twr_estimated else '') if percent else (
        tr(known.coverage_help) if known is not None and known.coverage_note == 'Estimated gain' else '')
    if percent and twr_help:
        gain_help = ' '.join(part for part in (gain_help, twr_help) if part)
    if known is not None:
        known_help = (format_message(
            'TWR: all recorded history. Contributions and withdrawals are excluded from investment profit. {gain_help}',
            gain_help=gain_help) if percent else format_message(
            'Total known gain: realized + unrealized + recorded income, less costs once. Valued {as_of}; '
            'quote/FX dates in price details. Click for full-history TWR. {gain_help}', as_of=date.fromisoformat(known.as_of), gain_help=gain_help))
    def render(rows):
        current_freshness = summarize_freshness(rows) if rows is not None else freshness
        with st.container(key=key):
            st.metric(label or tr('Priced value' if missing else 'Current value'), money(value),
                      delta=gain_text, delta_color=('inverse' if percent and gain < 0 else 'normal') if gain else 'off', delta_arrow='off',
                      help=(known_help if known is not None else
                           (tr('Assets minus debt. Gain includes holdings performance and net futures P&L. ') if strategy_gain else
                            tr('Current holdings value and gain on recorded costs. ')) +
                           format_message('{missing} missing prices. Performance coverage: {covered} of {eligible}. Click gain to switch amount / %.',
                                          missing=missing, covered=performance.covered_count, eligible=performance.eligible_count)))
            if known is not None and known.partial and known.coverage_note != 'Estimated gain':
                st.caption(tr(known.coverage_note), help=tr(known.coverage_help))
            if current_freshness and current_freshness[0]:
                st.caption(current_freshness[0], help=current_freshness[1])
    render_freshness(freshness_rows, render)
    if on_toggle_gain:
        toggle_gain_unit(percent=percent, on_toggle=on_toggle_gain, container_key=key,
                         tooltip=((tr('TWR · All history · Click for amount') if percent else tr('Total gain · Click for TWR'))
                                  + (' · '+gain_help if gain_help else '')) if known is not None else None)
