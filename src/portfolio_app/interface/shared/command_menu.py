"""Shared command popover with keyboard navigation and a small-screen sheet."""
from contextlib import contextmanager
from html import escape
from string import Template

import streamlit as st

from portfolio_app.interface.shared.language import tr


@contextmanager
def command_menu(label: str, *, key: str, **popover_options):
    """Render a flat list of buttons and links, scoped to this popover's trigger."""
    if not key.isidentifier():
        raise ValueError('Menu keys must be identifiers')
    with st.popover(label, key=key, **popover_options), st.container(key=key+'_commands', gap=None):
        yield
        close = f'<button type="button" class="menu-close">{escape(tr("Close"))}</button>'
        st.html(close + _INTERACTION.substitute(key=key), unsafe_allow_javascript=True)


_INTERACTION = Template(r"""
<style>
[data-testid=stPopoverBody]:has(.st-key-${key}_commands) {padding:.35rem; min-width:14rem}
/* Streamlit subtracts a paragraph margin even when the markdown contains only a divider. */
.st-key-${key}_commands [data-testid=stMarkdownContainer]:has(> hr) {margin-block-end:0}
.st-key-${key}_commands hr {margin:.3rem .5rem}
.st-key-${key}_commands :is(button,a,button p,a p) {font-size:.94rem}
.st-key-${key}_commands :is(button,a) {width:100%; justify-content:flex-start; text-align:left;
  min-height:2.2rem; padding:.35rem .7rem; font-family:inherit; font-weight:normal;
  background:transparent; color:inherit; border:0; border-radius:.3rem; cursor:pointer}
/* Streamlit centers its label inside a full-width flex wrapper. */
.st-key-${key}_commands :is(button,a) > div {justify-content:flex-start}
.st-key-${key}_commands :is(button,a):is(:hover,:focus-visible):not(:disabled) {
  background:color-mix(in srgb,currentColor 10%,transparent)}
.st-key-${key}_commands :is(button,a):active:not(:disabled) {
  background:color-mix(in srgb,currentColor 16%,transparent)}
.st-key-${key}_commands :is(button,a):focus-visible {outline:2px solid var(--st-primary-color,#5470c6);outline-offset:-2px}
.st-key-${key}_commands .menu-close {display:none}
@media (max-width:520px), (max-height:520px) {
  [data-testid=stPopoverBody]:has(.st-key-${key}_commands) {inset:auto 0 0!important;transform:none!important;width:100vw;max-width:100vw!important;max-height:90dvh!important;
    padding:.5rem .75rem max(.5rem,env(safe-area-inset-bottom))}
  .st-key-${key}_commands :is(button,a) {min-height:2.75rem}
  .st-key-${key}_commands .menu-close {display:block;border-top:1px solid var(--st-border-color, color-mix(in srgb,currentColor 16%,transparent))}
}
@media print {[data-testid=stPopoverBody]:has(.st-key-${key}_commands) {display:none!important}}
</style>
<script>
(() => {
  const commands = document.querySelector('.st-key-${key}_commands');
  const trigger = document.querySelector('.st-key-$key button');
  if (!commands || !trigger) return;
  const items = () => [...commands.querySelectorAll('button,a')].filter(el => el.checkVisibility() && !el.disabled);
  const popup = commands.closest('[data-testid=stPopoverBody]');
  popup.setAttribute('role','menu');
  const prepare = () => {
    trigger.setAttribute('aria-haspopup','menu');
    for (const el of commands.querySelectorAll('button,a')) {
      el.setAttribute('role','menuitem');
      if (el.closest('.st-key-portfolio_current')) el.setAttribute('aria-current','true');
      el.tabIndex = -1;
    }
  };
  prepare();
  if (commands.dataset.keyboardReady) return;
  commands.dataset.keyboardReady = 'true';
  const observer = new MutationObserver(prepare);
  observer.observe(commands,{childList:true,subtree:true});
  const focusFirst = () => {
    if (trigger.getAttribute('aria-expanded') === 'true' && commands.isConnected) items()[0]?.focus({preventScroll:true});
  };
  requestAnimationFrame(focusFirst);
  commands.addEventListener('keydown', event => {
    const list = items(), index = list.indexOf(document.activeElement);
    const next = {ArrowDown:(index+1)%list.length, ArrowUp:(index+list.length-1)%list.length, Home:0, End:list.length-1}[event.key];
    if (next !== undefined) {
      event.preventDefault();
      list[next]?.focus();
    } else if (event.key === 'Tab') {
      trigger.click();
      trigger.focus();
    } else if (event.key === ' ' && event.target.closest('a')) {
      event.preventDefault();
      event.target.closest('a').click();
    }
  });
  commands.addEventListener('click', event => {
    const el = event.target.closest('button,a');
    if (!el) return;
    // Let Streamlit receive the command before unmounting its button.
    setTimeout(() => {
      if (trigger.getAttribute('aria-expanded') === 'true') trigger.click();
      trigger.focus({preventScroll:true});
      if (el.matches('.print-view')) window.print();
    });
  });
})();
</script>
""")
