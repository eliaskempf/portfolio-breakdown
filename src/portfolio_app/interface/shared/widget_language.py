"""Translate pinned Streamlit chrome for controls without a label API."""
import streamlit as st

from portfolio_app.interface.shared.language import preferences, tr
from portfolio_app.localization import window_control_labels


# Limit replacements to framework-owned controls. In particular, never walk an
# uploaded filename, table cell, editable value, or user-supplied label.
SCRIPT = """
export default function({data, parentElement}) {
  parentElement.restoreLanguage?.();
  const originalLang = document.documentElement.lang;
  document.documentElement.lang = data.language;
  if (window.parent !== window) window.parent.postMessage({portfolioLanguage:data.language, windowLabels:data.windowLabels}, location.origin);
  const changes = new Map();
  const labels = data.labels;
  const selectors = {
    // Native numeric/date controls may use the inherited language for editing.
    typedInput: 'input:is([type="number"],[type="date"],[type="datetime-local"],[type="time"],[type="month"],[type="week"]):not([lang])',
    up: '[data-testid="stNumberInputStepUp"]',
    down: '[data-testid="stNumberInputStepDown"]',
    help: '[data-testid="stTooltipIcon"] button',
    close: '[data-testid="stDialog"] button[aria-label="Close"]',
    gridButton: '[data-testid="stDataFrame"] button[data-testid="stBaseButton-elementToolbar"]',
    gridHintOwner: '[data-testid="stDataFrame"] [data-testid="stTooltipHoverTarget"][aria-describedby]',
    tooltip: '[role="tooltip"]',
    upload: '[data-testid="stFileUploaderDropzone"] button',
    limit: '[data-testid="stFileUploaderDropzoneInstructions"]'
  };
  const relevant = Object.values(selectors).join(',');
  function change(node, attribute, current, translated) {
    if (current === translated) return;
    changes.set(node, {attribute, original:current, translated});
    if (attribute) node.setAttribute(attribute, translated);
    else node.nodeValue = translated;
  }
  function apply(element) {
    if (element.matches(selectors.typedInput)) {
      if (!element.parentElement?.closest('[lang]:not(html)')) change(element,'lang',null,originalLang);
      return;
    }
    if (element.matches(selectors.tooltip) || element.matches(selectors.gridHintOwner)) {
      const tooltip = element.matches(selectors.tooltip) ? element : document.getElementById(element.getAttribute('aria-describedby'));
      if (!tooltip?.id) return;
      const owner = document.querySelector(selectors.gridHintOwner + '[aria-describedby="' + CSS.escape(tooltip.id) + '"]');
      const node = tooltip.querySelector('p')?.firstChild;
      if (owner?.querySelector(selectors.gridButton) && node?.nodeType === Node.TEXT_NODE && Object.hasOwn(data.gridLabels,node.nodeValue)) {
        change(node,null,node.nodeValue,data.gridLabels[node.nodeValue]);
      }
      return;
    }
    const source = element.getAttribute('aria-label');
    if (element.matches(selectors.gridButton) && Object.hasOwn(data.gridLabels,source)) {
      change(element,'aria-label',source,data.gridLabels[source]);
      return;
    }
    if (element.matches(selectors.close)) element.dataset.portfolioDismiss = 'true';
    if (element.matches(selectors.up) || element.matches(selectors.down) || element.matches(selectors.close)) {
      if (Object.hasOwn(labels, source)) change(element,'aria-label',source,labels[source]);
    } else if (element.matches(selectors.help) && source?.startsWith('Help for ')) {
      change(element,'aria-label',source,labels['Help for {label}'].replace('{label}',()=>source.slice(9)));
    } else if (element.matches(selectors.upload) || element.matches(selectors.limit)) {
      const walker = document.createTreeWalker(element, NodeFilter.SHOW_TEXT);
      while (walker.nextNode()) {
        const node=walker.currentNode, value=node.nodeValue;
        if (value === 'Upload' || value === 'Upload directories') change(node,null,value,labels[value]);
        else if (element.matches(selectors.limit) && value.endsWith(' per file')) {
          change(node,null,value,labels['{size} per file'].replace('{size}',()=>value.slice(0,-9)));
        }
      }
    }
  }
  function visit(root) {
    if (root.nodeType !== Node.ELEMENT_NODE) return;
    if (root.matches(relevant)) apply(root);
    root.querySelectorAll(relevant).forEach(apply);
  }
  let observer;
  if (data.language !== 'en') {
    visit(document.body);
    observer = new MutationObserver(records => {
      for (const record of records) {
        if (record.type === 'attributes') apply(record.target);
        else if (record.type === 'characterData') {
          const owner=record.target.parentElement?.closest(relevant);
          if (owner) apply(owner);
        } else record.addedNodes.forEach(visit);
      }
      for (const node of changes.keys()) if (!node.isConnected) changes.delete(node);
    });
    observer.observe(document.body,{subtree:true,childList:true,characterData:true,attributes:true,attributeFilter:['aria-label','aria-describedby']});
  }
  const restore = () => {
    observer?.disconnect();
    for (const [node, {attribute,original,translated}] of changes) {
      if (attribute && node.getAttribute(attribute) === translated) {
        if (original === null) node.removeAttribute(attribute);
        else node.setAttribute(attribute,original);
      }
      if (!attribute && node.nodeValue === translated) node.nodeValue=original;
    }
    changes.clear();
    document.documentElement.lang=originalLang;
  };
  parentElement.restoreLanguage=restore;
  return restore;
}
"""


def configure_widget_language():
    messages = ('Increment', 'Decrement', 'Close', 'Upload', 'Upload directories',
                'Help for {label}', '{size} per file')
    grid_labels = ('Show/hide columns', 'Download as CSV', 'Search', 'Fullscreen', 'Close fullscreen')
    bridge = st.components.v2.component('portfolio_widget_language', js=SCRIPT)
    bridge(key='widget_language', data={'language': preferences().language,
                                       'windowLabels': window_control_labels(preferences().language),
                                       'labels': {message: tr(message) for message in messages},
                                       'gridLabels': {message: tr(message) for message in grid_labels}})
