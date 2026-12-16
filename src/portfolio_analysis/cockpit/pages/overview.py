"""Page 1, Overview: the latest measurement, how fresh the data is, and open warnings (D42)."""

import datetime as dt

import pandas as pd
import streamlit as st

from .. import charts, ui
from ..data import (OutputError, Project, latest_per_command, live_status, measurement_dates, read_live, read_market_info,
                    read_monitor, read_runs)


def render(project: Project, today: dt.date | None = None) -> None:
    today = today or dt.date.today()
    st.title("Overview")
    runs, run_notices = read_runs(project)
    dates = measurement_dates(project)
    ui.notices(run_notices + live_status(dates, today))

    rec = None
    if dates:
        try:
            rec = read_live(project, dates[-1], runs)
        except OutputError as exc:
            st.error(str(exc))
    if rec is not None:
        st.subheader(f"Live record on {rec.date}")
        ui.source(rec.run)
        last = rec.daily.iloc[-1]
        month = rec.monthly.iloc[-1]
        cols = st.columns(4)
        cols[0].metric("Value", f"€ {last['total']:,.2f}")
        cols[1].metric("Cash", f"€ {last['cash']:,.2f}")
        cols[2].metric(f"Return {pd.Timestamp(month['end']):%B %Y} (TWR)", f"{month['twr']:+.2%}",
                       help="Time-weighted return of the month, from monthly.parquet")
        if rec.report is not None:
            cols[3].metric("Since inception (TWR)", f"{rec.report.portfolio_twr.since_inception:+.2%}",
                           help=f"From report.json; {rec.report.months_live} month(s) live")
        else:
            cols[3].metric("Since inception (TWR)", "not stored", help="report.json is written from the cockpit build on (D42)")
        ui.notices([n for n in rec.notices if n.level != "info"])
        ui.figure(charts.value_history(rec.daily))

    st.subheader("Market data")
    market, market_notices = read_market_info(project)
    if market is not None:
        cols = st.columns(3)
        cols[0].metric("Downloaded", f"{market.downloaded_at:%Y-%m-%d %H:%M}",
                       help=f"{(today - market.downloaded_at.date()).days} day(s) ago")
        cols[1].metric("Prices up to", f"{market.as_of}")
        cols[2].metric("Model analysis on download", market.model_raw_folder or "none")
        st.caption(f"Source: data/processed/market/run.json, written by run {market.run}; raw download {market.raw_folder}")
    ui.notices(market_notices)

    st.subheader("Thesis monitor")
    try:
        m = read_monitor(project, runs)
    except OutputError as exc:
        st.info(str(exc))
    else:
        due = m.review_due()
        if due:
            st.warning(f"Review due for {len(due)} thesis(es): {', '.join(due)}. See the page Thesis monitor.")
        elif m.tables["status"].empty:
            st.info("No theses recorded yet.")
        else:
            st.success(f"No review due for the {len(m.tables['status'])} theses.")

    st.subheader("Warnings and errors of the latest run of each command")
    rows = [{"command": kind, "run": r.name, "started": r.started.strftime("%Y-%m-%d %H:%M"), "result": r.result,
             "level": f["level"], "where": f["location"], "message": f["message"]}
            for kind, r in latest_per_command(runs).items() for f in r.problems()]
    if rows:
        ui.table(pd.DataFrame(rows))
    else:
        st.success("No warnings or errors in the latest run of any command.")
