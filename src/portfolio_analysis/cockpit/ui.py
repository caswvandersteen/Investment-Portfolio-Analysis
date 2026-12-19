"""Small Streamlit helpers shared by the cockpit pages: notices, sources and table formats."""

import os
from pathlib import Path

import pandas as pd
import streamlit as st

from .data import Notice, Project, Run

PROJECT_ENV = "PORTFOLIO_COCKPIT_PROJECT"  # set by `portfolio cockpit`


def project() -> Project:
    root = os.environ.get(PROJECT_ENV)
    if not root:
        st.error(f"{PROJECT_ENV} is not set; start the cockpit with `portfolio cockpit`.")
        st.stop()
    return Project(Path(root))


def notices(items: list[Notice]) -> None:
    for n in items:
        {"error": st.error, "warning": st.warning, "info": st.info}[n.level](n.text)


def source(run: Run | None, extra: str = "") -> None:
    """Where the numbers on a page come from."""
    if run:
        text = f"Source: run {run.name}, `{run.command}`, started {run.started:%Y-%m-%d %H:%M}"
        text += f", market download {run.download}" if run.download else ", market download not named in its manifest"
    else:
        text = "Source: no run manifest"
    st.caption(text + (f"; {extra}" if extra else ""))


def percent_columns(frame: pd.DataFrame, columns: list[str]) -> dict:
    """Streamlit column formats that show fractions as percentages (the display does the x100, not the data)."""
    return {c: st.column_config.NumberColumn(c, format="percent") for c in columns if c in frame.columns}


def euro_columns(frame: pd.DataFrame, columns: list[str]) -> dict:
    return {c: st.column_config.NumberColumn(c, format="€ %.2f") for c in columns if c in frame.columns}


def table(frame: pd.DataFrame, percent: list[str] = (), euro: list[str] = (), **kwargs) -> None:
    st.dataframe(frame, column_config={**percent_columns(frame, list(percent)), **euro_columns(frame, list(euro))},
                 hide_index=kwargs.pop("hide_index", True), **kwargs)


NO_DOWNLOAD = {"modeBarButtonsToRemove": ["toImage"]}  # Plotly's "download plot as png" button


def figure(fig, download: bool = True) -> None:
    """A Plotly figure; `download=False` removes Plotly's image download (the what-if lab, D47 point 5)."""
    st.plotly_chart(fig, width="stretch", config=None if download else NO_DOWNLOAD)
