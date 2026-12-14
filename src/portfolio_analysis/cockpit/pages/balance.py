"""Page 6, Balance sheet: the four views of `portfolio balance`, with the physical gold (D40, D42; private)."""

import streamlit as st

from .. import charts, ui
from ..data import BALANCE_VIEW_COLUMNS, BALANCE_VIEWS, OutputError, Project, balance_dates, read_balance, read_runs


def render(project: Project) -> None:
    st.title("Balance sheet")
    st.caption("Private: the equity portfolio and its cash as measured on a measurement date, with the physical gold at the "
               "Xetra-Gold close of that date. Never published (D36).")
    dates = balance_dates(project)
    if not dates:
        st.info("No balance sheet yet: fill in data/raw/balance.xlsx and run `portfolio balance --date <measurement date>`.")
        return
    date = st.selectbox("Measurement date", dates, format_func=str)
    runs, _ = read_runs(project)
    try:
        sheet = read_balance(project, date, runs)
    except OutputError as exc:
        st.error(str(exc))
        return
    ui.source(sheet.run, f"output/balance/{date}/balance.xlsx")
    ui.notices(sheet.notices)
    for row in [BALANCE_VIEWS[:2], BALANCE_VIEWS[2:]]:
        for col, view in zip(st.columns(2), row):
            with col:
                frame = sheet.sheets[view]
                ui.figure(charts.balance_shares(frame, BALANCE_VIEW_COLUMNS[view], view))
                ui.table(frame, percent=["share"], euro=["value_eur"])
    with st.expander("Items"):
        ui.table(sheet.sheets["Items"], euro=["value_eur"])
    with st.expander("Precious metals"):
        ui.table(sheet.sheets["Precious metals"], euro=["value_eur", "price_eur_per_g"])
    with st.expander("About"):
        ui.table(sheet.sheets["About"])
