"""Page 5, The separate layer: physical gold's market series next to the portfolio (D35, D39, D42)."""

import streamlit as st

from .. import charts, ui
from ..data import LAYER_TABLES, OutputError, Project, read_model, read_runs

NOTE = ("The market series of the separate layer (gold priced by Xetra-Gold), analysed next to the portfolio; it is not "
        "part of the model portfolio, the backtest or the live record. The holding is on the Balance sheet page.")


def render(project: Project) -> None:
    st.title("Separate layer")
    st.caption(NOTE)
    runs, _ = read_runs(project)
    try:
        model = read_model(project, runs)
    except OutputError as exc:
        st.error(str(exc))
        return
    layers = model.layers()
    if not layers:
        st.info("This analysis has no separate layer: the layer tables are missing or empty. They are written by "
                "`portfolio run` when config/instruments.csv has a row with role separate_layer (GOLD, D39).")
        return
    ui.source(model.run, f"analysis made on download {model.download}" if model.download else "")
    ui.notices(model.notices)
    missing = [n for n in LAYER_TABLES if n not in model.tables]
    if missing:
        st.error(f"The analysis has a separate layer but misses {missing}; run `portfolio run`.")
        return
    layer = st.selectbox("Layer", layers) if len(layers) > 1 else layers[0]
    t = {name: frame[frame["layer"] == layer].drop(columns="layer") for name, frame in model.tables.items() if name.startswith("layer_")}
    empty = [n for n in LAYER_TABLES if n != "layer_rolling" and t[n].empty]
    if empty:
        st.error(f"The analysis of {layer} misses its rows in {empty}; run `portfolio run`.")
        return

    st.subheader("Performance")
    ui.table(t["layer_performance"], percent=["ann_return", "ann_vol", "max_drawdown"])

    st.subheader("Correlation with the portfolio")
    ui.table(t["layer_correlation"])
    rolling = t["layer_rolling"]
    series = list(dict.fromkeys(rolling["series"]))
    if series:
        ui.figure(charts.rolling(rolling, series, f"{layer}: rolling correlation (window as in config/analysis.yaml)"))

    st.subheader("Real interest rate and factors")
    ui.table(t["layer_real_rate"], percent=["per +10bp (simple)", "per +10bp (market-controlled)"])
    ui.table(t["layer_factor_betas"])

    st.subheader("Scenarios and stress windows")
    scenarios = t["layer_scenarios"]
    ui.figure(charts.scenario_bars(list(scenarios["scenario"]), list(scenarios["return"]), f"{layer}: scenarios (factor model)"))
    ui.table(scenarios, percent=["return"])
    ui.table(t["layer_stress"], percent=["return"])
