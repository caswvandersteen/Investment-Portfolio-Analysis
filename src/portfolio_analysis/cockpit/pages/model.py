"""Page 4, Model analysis: the backtest of today's selection, performance, risk, scenarios and stress (D42)."""

import streamlit as st

from .. import charts, ui
from ..data import OutputError, Project, read_model, read_runs

PERFORMANCE = ["ann_return", "ann_vol", "max_drawdown", "tracking_error", "bench_ann_return", "nominal", "inflation", "real"]
DEFAULT_SERIES = ["Portfolio (monthly rebalanced)", "Main benchmark (monthly)", "MSCI World (IWDA)"]
PORTFOLIO_ROW = "Portfolio"  # the row of the portfolio in risk_scenarios and risk_stress (risk_stage.py)
LABELS = {"series", "pie", "block", "period", "start", "window", "model", "confidence", "method", "term", "measure"}
NOTE = ("Backtest: how today's selection would have behaved, with hindsight. It says nothing about how the portfolio is "
        "managed; that is the live record, which is never chained to it (rules section 7).")


def fractions_except_labels(frame) -> list[str]:
    """Every column of a table whose values are all returns, weights or shares (its label columns aside)."""
    return [c for c in frame.columns if c not in LABELS]


def render(project: Project) -> None:
    st.title("Model analysis (backtest)")
    st.caption(NOTE)
    runs, _ = read_runs(project)
    try:
        model = read_model(project, runs)
    except OutputError as exc:
        st.error(str(exc))
        return
    ui.source(model.run, f"analysis made on download {model.download}" if model.download else "")
    ui.notices(model.notices)
    t = model.tables
    performance, risk, scenarios = st.tabs(["Performance", "Risk", "Scenarios and stress"])

    with performance:
        if model.returns is not None:
            available = list(dict.fromkeys(model.returns["series"]))
            chosen = st.multiselect("Series", available, default=[s for s in DEFAULT_SERIES if s in available],
                                    format_func=lambda s: f"{s} ({model.groups.get(s, '?')})")
            if chosen:
                ui.figure(charts.growth(model.returns, chosen))
                ui.figure(charts.drawdown(model.returns, chosen))
        for name, title in [("performance_full", "Full period"), ("performance_subperiods", "Sub-periods"),
                            ("performance_pies", "Pies against their benchmarks"), ("real_returns", "Real returns (annualised)"),
                            ("real_returns_subperiods", "Real returns per sub-period (annualised)")]:
            if name in t:
                st.markdown(f"**{title}**")
                ui.table(t[name], percent=PERFORMANCE)

    with risk:
        if "risk_summary" in t:
            summary = t["risk_summary"]
            share = summary["measure"].str.contains("volatility") | summary["measure"].str.startswith("Share")
            st.markdown("**Summary: volatilities and shares**")
            ui.table(summary[share], percent=["value"])
            st.markdown("**Summary: the USD regression**")
            ui.table(summary[~share])
        for name, title, percent in [
            ("risk_var", "Value at risk and expected shortfall (losses as a fraction)", ["VaR 1d", "ES 1d", "VaR 1m", "ES 1m"]),
            ("risk_var_backtest", "Backtest of the VaR model (days and exceedances are counts)", ["rate"]),
            ("risk_contribution", "Risk contribution per pie", None),
            ("risk_contribution_blocks", "Risk contribution per block", None),
            ("block_correlation", "Correlation of block A and block B", []),
            ("risk_correlation", "Correlation between the pies", []),
            ("risk_real_rate", "Sensitivity to the real interest rate", ["per +10bp (simple)", "per +10bp (market-controlled)"]),
            ("risk_factor_betas", "Factor betas", []),
            ("currency_exposure", "Currency exposure", ["listing", "economic"]),
        ]:
            if name in t:
                st.markdown(f"**{title}**")
                ui.table(t[name], percent=fractions_except_labels(t[name]) if percent is None else percent)
        if "risk_rolling" in t:
            rolling = t["risk_rolling"]
            series = list(dict.fromkeys(rolling["series"]))
            correlations = [s for s in series if s.startswith("corr")]
            volatilities = [s for s in series if s.startswith("vol")]
            if correlations:
                ui.figure(charts.rolling(rolling, correlations, "Backtest: rolling correlation", ".2f"))
            if volatilities:
                ui.figure(charts.rolling(rolling, volatilities, "Backtest: rolling volatility (annualised)", ".0%"))
            unknown = sorted(set(series) - set(correlations) - set(volatilities))
            if unknown:
                st.warning(f"Rolling measures of an unknown kind are not drawn: {unknown}")

    with scenarios:
        if "risk_scenarios" in t:
            st.markdown("**Scenarios (factor model)**")
            frame = t["risk_scenarios"]
            columns = [c for c in frame.columns if c != "series"]
            ui.table(frame, percent=columns)
            row = frame[frame["series"] == PORTFOLIO_ROW]
            if row.empty:
                st.warning(f"risk_scenarios has no row {PORTFOLIO_ROW!r}, so the scenario chart is left out.")
            else:
                ui.figure(charts.scenario_bars(columns, [row.iloc[0][c] for c in columns], "Scenarios: the portfolio"))
        for name, title in [("risk_stress", "Historical stress windows"), ("taiwan_totals", "Taiwan shock")]:
            if name in t:
                st.markdown(f"**{title}**")
                ui.table(t[name], percent=fractions_except_labels(t[name]))
