"""Page 2, Live record: monthly returns, pie weights and bands, reconciliation and position weights (D42)."""

import pandas as pd
import streamlit as st

from .. import charts, ui
from ..data import OutputError, Project, measurement_dates, read_live, read_runs

PERCENT = ["twr", "mwr", "main_benchmark", "model", "difference", "threshold", "pie_return", "benchmark_return",
           "weight_in_pie", "target_in_pie", "deviation_in_pie", "weight_in_portfolio", "target_in_portfolio",
           "deviation_in_portfolio", "target", "weight", "low", "high", "benchmark_month", "reconciliation",
           "month", "ytd", "since_inception"]


def render(project: Project) -> None:
    st.title("Live record")
    dates = measurement_dates(project)
    if not dates:
        st.warning("No final live measurement in output/live/ yet; run `portfolio live --date <month-end>`.")
        return
    date = st.selectbox("Measurement date", dates[::-1], format_func=str)
    runs, _ = read_runs(project)
    try:
        rec = read_live(project, date, runs)
    except OutputError as exc:
        st.error(str(exc))
        return
    ui.source(rec.run, f"output/live/{date}/")
    ui.notices(rec.notices)

    st.subheader("Returns")
    ui.figure(charts.monthly_returns(rec.monthly))
    if rec.report is not None:
        r = rec.report
        rows = [{"measure": name, "month": x.month, "ytd": x.ytd, "since_inception": x.since_inception}
                for name, x in [("Portfolio (TWR)", r.portfolio_twr), ("Portfolio (MWR)", r.portfolio_mwr),
                                (f"Main benchmark ({r.main_benchmark_label})", r.main_benchmark), ("Model portfolio", r.model)]]
        ui.table(pd.DataFrame(rows), percent=PERCENT)
        st.caption(f"Rules version {r.rules_version}; {r.months_live} month(s) live. No annualised figures before 12 months "
                   "(rules section 5).")
    with st.expander("Monthly returns as a table"):
        ui.table(rec.monthly, percent=PERCENT)
    if rec.pie_monthly is not None:
        with st.expander("Pie returns per month (rules v1.2)"):
            ui.table(rec.pie_monthly, percent=PERCENT)

    st.subheader("Pie weights")
    if rec.report is not None:
        ui.figure(charts.pie_weights(rec.report))
        st.caption(f"Block A {rec.report.block_a:.2%}, range {rec.report.block_a_range[0]:.0%} to {rec.report.block_a_range[1]:.0%}. "
                   "Weight = positions plus the cash inside the pie, divided by the reconstructed total (rules section 4.3).")
        pies = pd.DataFrame([{k: getattr(p, k) for k in ("pie", "block", "target", "weight", "low", "high", "benchmark",
                                                         "benchmark_month", "reconciliation")} for p in rec.report.pies])
        ui.table(pies, percent=PERCENT)

    st.subheader("Reconciliation with the Trading 212 app")
    ui.table(rec.reconciliation, percent=PERCENT)

    st.subheader("Position weights")
    if rec.position_weights is not None:
        w = rec.position_weights
        st.caption("Private definition (D43, Cas): the weight in the pie is the position's value divided by all positions in "
                   "the pie, without its cash, at the moment the app values were recorded; the weight in the portfolio is "
                   "divided by the reconstructed total. Limitation: the target weights in the portfolio add up to 100%, the "
                   "weights in the portfolio to 100% minus the share of cash, so every deviation in the portfolio is lower "
                   "by part of the cash. Changes to corrections or recorded app values after the run are not detected; "
                   "run `portfolio live` again after a correction.")
        pies = list(dict.fromkeys(w["pie"]))
        pie = st.selectbox("Pie", pies)
        basis = st.radio("Deviation", ["in the pie", "in the portfolio"], horizontal=True)
        column = "deviation_in_pie" if basis == "in the pie" else "deviation_in_portfolio"
        if not w.loc[w["pie"] == pie, column].isna().all():
            ui.figure(charts.position_deviation(w, pie, column))
        ui.table(w[w["pie"] == pie], percent=PERCENT, euro=["value_eur"])
