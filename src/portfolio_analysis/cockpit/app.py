"""The cockpit's Streamlit entry point, started by `portfolio cockpit` (D42); not imported by the package."""

import streamlit as st

from portfolio_analysis.cockpit import ui
from portfolio_analysis.cockpit.pages import balance, checks, layer, live, model, monitor, overview, whatif

st.set_page_config(page_title="Portfolio cockpit (private)", layout="wide")
project = ui.project()
st.sidebar.caption(f"Private: on this computer only, never committed. Reads the outputs in {project.root}.")


def overview_page():
    overview.render(project)


def live_page():
    live.render(project)


def checks_page():
    checks.render(project)


def monitor_page():
    monitor.render(project)


def model_page():
    model.render(project)


def whatif_page():
    whatif.render(project)


def layer_page():
    layer.render(project)


def balance_page():
    balance.render(project)


st.navigation({
    "Every month": [
        st.Page(overview_page, title="Overview", url_path="overview", default=True),
        st.Page(live_page, title="Live record", url_path="live"),
        st.Page(checks_page, title="Data and checks", url_path="checks"),
        st.Page(monitor_page, title="Thesis monitor", url_path="monitor"),
    ],
    "Analysis": [
        st.Page(model_page, title="Model analysis (backtest)", url_path="model"),
        st.Page(whatif_page, title="What-if lab (backtest)", url_path="whatif"),
        st.Page(layer_page, title="Separate layer (gold)", url_path="layer"),
        st.Page(balance_page, title="Balance sheet", url_path="balance"),
    ],
}).run()
