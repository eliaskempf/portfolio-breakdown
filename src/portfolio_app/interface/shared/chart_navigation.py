"""Forward native Plotly sunburst navigation to a Streamlit category control."""

import streamlit as st

JS = """
export default function({parentElement, data, setStateValue}) {
  parentElement.disposeChartNavigation?.();
  const owners = window.__portfolioChartNavigation ??= new Map();
  owners.get(data.controlKey)?.();
  let plot;
  const select = value => setStateValue('selection', {
    ...value, selectedAt: performance.timeOrigin + performance.now()
  });
  const clicked = event => {
    const point = event.points?.[0]?.id;
    if (Object.hasOwn(data.positions, point)) {
      select({id: data.positions[point]});
      return false;
    }
    // The server maps the current center to its parent. Plotly's nextLevel
    // describes its own zoom state, which we suppress in favour of app scope.
    const node = point ?? event.nextLevel;
    if (Object.hasOwn(data.categories, node)) {
      select({node});
      return false;
    }
    return false;
  };
  const attach = () => {
    const candidate = document.querySelector('.st-key-' + CSS.escape(data.chartKey) + ' .js-plotly-plot');
    if (!candidate?.on) return;
    if (candidate !== plot) plot?.removeListener?.(data.eventName, clicked);
    plot = candidate;
    // Plotly can reset its emitter while reusing the same DOM node. Rebind
    // our own handler after DOM updates instead of assuming it survived.
    plot.removeListener?.(data.eventName, clicked);
    plot.on(data.eventName, clicked);
  };
  const observer = new MutationObserver(attach);
  observer.observe(document.body, {childList: true, subtree: true});
  attach();
  const dispose = () => {
    observer.disconnect();
    plot?.removeListener?.(data.eventName, clicked);
    if (owners.get(data.controlKey) === dispose) owners.delete(data.controlKey);
  };
  parentElement.disposeChartNavigation = dispose;
  owners.set(data.controlKey, dispose);
  return dispose;
}
"""


def sync_chart_category(chart_key: str, categories: dict, control_key: str, *, positions=None, open_position=None, event_name='plotly_sunburstclick') -> None:
    component = st.components.v2.component("strategic_chart_navigation", js=JS)
    bridge_key = f"strategic_navigation_{control_key}"

    def navigate():
        event = st.session_state.get(bridge_key, {}).get("selection")
        if not event:
            return
        # A queued timer can carry the selection after this chart unmounts.
        # Record it outside widget state before navigation requests a rerun.
        receipt = bridge_key + '_last_click'
        selected_at = event.get('selectedAt', 0)
        if selected_at <= st.session_state.get(receipt, 0):
            return
        st.session_state[receipt] = selected_at
        if 'node' in event and event['node'] in categories:
            st.session_state[control_key] = categories[event['node']]
        elif open_position and event.get('id') in (positions or {}).values():
            open_position(event['id'])

    component(key=bridge_key, data={"chartKey": chart_key, 'controlKey': control_key, "categories": categories, 'positions': positions or {}, 'eventName': event_name},
              on_selection_change=navigate)
