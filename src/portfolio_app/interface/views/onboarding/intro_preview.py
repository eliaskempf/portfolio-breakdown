"""Animation workbench: uv run streamlit run src/portfolio_app/intro_preview.py."""
from portfolio_app.interface.shared.language import tr
import streamlit as st

from portfolio_app.interface.views.onboarding.intro import breakdown_intro

def main():
    st.set_page_config(page_title='Breakdown · Animation preview', layout='centered')
    st.title(tr('Startup animation'))
    st.caption(tr('Local preview · No portfolio files or market requests'))
    hold = st.slider(tr('Wordmark hold (ms)'), 0, 3000, 950, 50)
    swirl = st.slider(tr('Swirl duration (ms)'), 300, 4000, 1850, 50)
    replay = st.button(tr('Replay intro'), type='primary')
    done = breakdown_intro(key='preview_intro', hold_ms=hold, swirl_ms=swirl, replay=replay, height=360)
    st.caption(tr('Intro complete') if done else tr('Intro playing…'))
    st.caption(tr('Timing changes take effect on Replay. The system reduced-motion setting is respected.'))


if __name__ == "__main__":
    main()
