"""Browser-local appearance controls using Streamlit's per-viewer theme engine."""
import streamlit as st


def appearance_controls() -> None:
    from html import escape
    import json
    from portfolio_app.interface.shared.language import tr
    html = """
    <style>
    .portfolio-appearance {border:0;padding:0;margin:0;color:inherit}
    .portfolio-appearance legend {font-size:.875rem;margin-bottom:.3rem}
    .portfolio-appearance label {display:inline-flex;align-items:center;margin-right:.85rem;gap:.3rem;cursor:pointer}
    .portfolio-appearance input {accent-color:var(--st-primary-color)}
    </style>
    <fieldset class="portfolio-appearance" id="portfolio-appearance">
      <legend>APPEARANCE_LABEL</legend>THEME_OPTIONS <span role="status"></span>
    </fieldset>
    <script>
    (() => {
      const controls = document.getElementById('portfolio-appearance');
      const radios = [...controls.querySelectorAll('input')];
      const status = controls.querySelector('[role=status]');
      const storageKey = 'stActiveTheme-' + location.pathname + '-v2';
      let preference = 'System';
      try { preference = JSON.parse(localStorage.getItem(storageKey)) || preference; } catch {}
      const sync = () => radios.forEach(radio => {radio.checked = radio.value === preference});
      sync();
      const trigger = document.querySelector('[data-testid="stMainMenuButton"]');
      controls.onchange = async event => {
        const radio = event.target;
        const desired = radio.value;
        const frame = () => new Promise(requestAnimationFrame);
        try {
          if (trigger?.getAttribute('aria-expanded') !== 'true') trigger?.click();
          await frame();
          const item = document.querySelector('[data-testid="stMainMenuItem-theme-' + desired + '"]');
          if (!item) throw Error();
          item.click();
          preference = desired;
          status.textContent = '';
        } catch {
          sync();
          status.textContent = ERROR_LABEL;
        } finally {
          // Flush the theme selection and dismiss its native menu before the
          // browser delivers another key (especially Escape) to Settings.
          await Promise.resolve();
          if (trigger?.getAttribute('aria-expanded') === 'true') trigger.click();
          radio.focus({preventScroll:true});
        }
      };
    })();
    </script>
    """
    options = ''.join(f'<label><input type="radio" name="portfolio-theme" value="{option}">{escape(tr(option))}</label>' for option in ('System', 'Light', 'Dark'))
    st.html(html.replace('APPEARANCE_LABEL', escape(tr('Appearance'))).replace('THEME_OPTIONS', options)
            .replace('ERROR_LABEL', json.dumps(tr('Appearance could not be changed.'))), unsafe_allow_javascript=True)
