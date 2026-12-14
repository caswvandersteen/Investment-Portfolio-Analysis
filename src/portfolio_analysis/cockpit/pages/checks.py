"""Page 3, Data and checks: run manifests, reviewed prices and corrections, price lists (D42)."""

import pandas as pd
import streamlit as st

from .. import ui
from ..data import REFERENCE_FILES, Project, pricelists, read_pricelist, read_reference, read_runs


def render(project: Project) -> None:
    st.title("Data and checks")
    runs, notices = read_runs(project)
    ui.notices(notices)

    st.subheader("Runs")
    if runs:
        overview = pd.DataFrame([{"run": r.name, "command": r.command, "started": r.started.strftime("%Y-%m-%d %H:%M"),
                                  "result": r.result, "warnings": sum(f["level"] == "WARN" for f in r.findings),
                                  "errors": sum(f["level"] == "ERROR" for f in r.findings)} for r in runs])
        ui.table(overview)
        chosen = st.selectbox("Run", [r.name for r in runs], format_func=lambda n: f"{n}  {next(r.command for r in runs if r.name == n)}")
        run = next(r for r in runs if r.name == chosen)
        if run.findings:
            ui.table(pd.DataFrame(run.findings))
        else:
            st.success("No findings.")
        with st.expander(f"Files written by run {run.name}"):
            st.write(sorted(run.outputs) or "none")
    else:
        st.info("No run manifests yet.")

    st.subheader("Reference files (data/reference/)")
    for name, frame in read_reference(project).items():
        st.markdown(f"**{name}**: {REFERENCE_FILES[name]}")
        if frame is None:
            st.error(f"{name} is missing; the commands that need it will stop.")
        elif frame.empty:
            st.caption("No rows.")
        else:
            ui.table(frame)

    st.subheader("Price lists (output/pricelist/)")
    files = pricelists(project)
    if not files:
        st.info("No price lists yet; make one with `portfolio pricelist --date <date>`.")
        return
    path = st.selectbox("Price list", files, format_func=lambda p: p.name)
    for sheet, frame in read_pricelist(path).items():
        st.markdown(f"**{sheet}**")
        ui.table(frame)
