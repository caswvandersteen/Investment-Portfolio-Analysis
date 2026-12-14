"""The cockpit's Streamlit entry point, started by `portfolio cockpit` (D42); not imported by the package."""

import streamlit as st

from portfolio_analysis.cockpit import ui
from portfolio_analysis.cockpit.pages import checks, live, overview

st.set_page_config(page_title="Portfolio cockpit (private)", layout="wide")
project = ui.project()
st.sidebar.caption(f"Private: on this computer only, never committed. Reads the outputs in {project.root}.")


def overview_page():
    overview.render(project)


def live_page():
    live.render(project)


def checks_page():
    checks.render(project)


st.navigation([
    st.Page(overview_page, title="Overview", url_path="overview", default=True),
    st.Page(live_page, title="Live record", url_path="live"),
    st.Page(checks_page, title="Data and checks", url_path="checks"),
]).run()
