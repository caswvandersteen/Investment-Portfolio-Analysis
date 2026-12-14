"""The separate layer next to the equity portfolio (D35): physical gold, later silver.

Its market series is compared with the model portfolio through the series of the
risk stage (`risk_series`), so with exactly what notebook 05 uses for the blocks:

- performance: annualised return, volatility, Sharpe, Sortino and maximum
  drawdown, over the full period and per sub-period (as `fact_performance`),
  from the first day of the model portfolio;
- the correlation of its weekly returns with block A, block B, the portfolio and
  the main benchmark, over the full period and per sub-period, and over a rolling
  window of 52 weeks with blocks A and B;
- its sensitivity to the US real yield, simple and controlled for the market
  (as notebook 05 does for the blocks and pies);
- its betas on the four scenario factors and its result in each scenario
  (linear, as for the pies);
- its return in each historical stress window (the exact days, as `risk_stress`).

The layer is never part of the model portfolio, the backtest or the live record.
Every output is a return, correlation or coefficient: never an amount (D36).
"""

import pandas as pd

from ..config import Config, separate_layers
from .analysis import ModelResult
from .performance import metrics, to_weekly
from .risk import ols, scenario_impact
from .risk_stage import risk_series

LAYER_TABLES = ["layer_performance", "layer_correlation", "layer_rolling", "layer_real_rate", "layer_factor_betas",
                "layer_scenarios", "layer_stress"]
COLUMNS = {
    "layer_performance": ["layer", "period", "start", "ann_return", "ann_vol", "sharpe", "sortino", "max_drawdown"],
    "layer_correlation": ["layer", "series", "period", "correlation", "n_weeks"],
    "layer_rolling": ["date", "layer", "series", "value"],
    "layer_real_rate": ["layer", "per +10bp (simple)", "t (simple)", "per +10bp (market-controlled)", "t (controlled)",
                        "market beta", "n_weeks"],
    "layer_factor_betas": ["layer", "world equity (USD)", "real yield (pp)", "USD", "commodities (USD)", "R2", "n_weeks"],
    "layer_scenarios": ["layer", "scenario", "return"],
    "layer_stress": ["layer", "window", "start", "end", "return"],
}
FULL_PERIOD = "full period"


def run_layers(cfg: Config, model: ModelResult, returns_total: pd.DataFrame, fx: pd.DataFrame,
               real_yield: pd.Series) -> dict[str, pd.DataFrame]:
    """The tables of LAYER_TABLES for every instrument of the separate layer; empty tables when there is none."""
    layers = separate_layers(cfg.instruments)
    missing = [layer for layer in layers if layer not in returns_total.columns or returns_total[layer].dropna().empty]
    assert not missing, f"no returns for the separate layer {missing}; run `portfolio data` again"
    rows: dict[str, list[dict]] = {name: [] for name in LAYER_TABLES}
    if layers:
        rs = risk_series(cfg, model, returns_total, fx, real_yield)
        for layer in layers:
            _analyse(cfg, model, rs, layer, returns_total[layer], rows)
    tables = {name: pd.DataFrame(rows[name], columns=COLUMNS[name]) for name in LAYER_TABLES}
    for name, table in tables.items():
        assert table.notna().all().all() or name == "layer_rolling", f"{name} has empty values: {table[table.isna().any(axis=1)]}"
    return tables


def _analyse(cfg: Config, model: ModelResult, rs, layer: str, daily: pd.Series, rows: dict[str, list[dict]]) -> None:
    a = cfg.analysis
    start = pd.Timestamp(a["backtest"]["start"])
    periods = {FULL_PERIOD: (start, pd.Timestamp("2100-01-01"))}
    periods.update({label: (pd.Timestamp(s), pd.Timestamp(e)) for label, (s, e) in a["subperiods"].items()})
    # From the first day of the model portfolio, so every period covers the same days as the portfolio's
    daily = daily.dropna().loc[rs.portfolio_daily.index.min():]
    weekly = to_weekly(daily).dropna().rename(layer)

    # Performance, with the risk-free rate of the model (EUR STR)
    for label, (first, last) in periods.items():
        stats = metrics(daily.loc[first:last], model.rf)
        rows["layer_performance"].append({"layer": layer, "period": label, "start": stats["start"],
                                          **{k: float(stats[k]) for k in COLUMNS["layer_performance"][3:]}})

    # Correlation of weekly returns
    benchmark_weekly = to_weekly(rs.benchmark_daily).dropna()
    others = {"Block A": rs.block_weekly["A"], "Block B": rs.block_weekly["B"], "Portfolio": rs.portfolio_weekly,
              "Main benchmark": benchmark_weekly}
    for series, other in others.items():
        both = pd.concat([weekly, other.rename("other")], axis=1, join="inner", sort=True).dropna()
        for label, (first, last) in periods.items():
            window = both.loc[first:last]
            rows["layer_correlation"].append({"layer": layer, "series": series, "period": label,
                                              "correlation": float(window[layer].corr(window["other"])), "n_weeks": len(window)})
    n = a["rolling"]["correlation_weeks"]
    for block in ["A", "B"]:
        both = pd.concat([weekly, rs.block_weekly[block].rename("other")], axis=1, join="inner", sort=True).dropna()
        rolling = both[layer].rolling(n).corr(both["other"]).dropna()
        rows["layer_rolling"] += [{"date": d, "layer": layer, "series": f"corr with Block {block} ({n}w)", "value": float(v)}
                                  for d, v in rolling.items()]

    # The real interest rate (notebook 05, section 2)
    simple = ols(weekly, rs.d_real.to_frame())
    controlled = ols(weekly, pd.concat([rs.d_real, rs.market_weekly], axis=1, sort=True))
    rows["layer_real_rate"].append({
        "layer": layer,
        "per +10bp (simple)": simple.loc["d_real_yield", "coef"] * 0.1,
        "t (simple)": simple.loc["d_real_yield", "t"],
        "per +10bp (market-controlled)": controlled.loc["d_real_yield", "coef"] * 0.1,
        "t (controlled)": controlled.loc["d_real_yield", "t"],
        "market beta": controlled.loc["market", "coef"],
        "n_weeks": simple.attrs["n"],
    })

    # Factor betas and the scenarios (notebook 05, section 7)
    fit = ols(weekly, rs.factors)
    names = list(rs.factors.columns)
    betas = fit.loc[names, "coef"]
    rows["layer_factor_betas"].append({"layer": layer, **betas.to_dict(), "R2": fit.attrs["r2"], "n_weeks": fit.attrs["n"]})
    for world, shocks in a["scenarios"].items():
        per_layer, _ = scenario_impact(shocks, betas.to_frame(layer).T, pd.Series({layer: 1.0}))
        rows["layer_scenarios"].append({"layer": layer, "scenario": world, "return": float(per_layer[layer])})

    # Historical stress windows: the days after the start up to and including the end (risk_stress)
    for name, (first, last) in a["stress_windows"].items():
        first, last = pd.Timestamp(first), pd.Timestamp(last)
        window = daily.loc[first + pd.Timedelta(days=1):last]
        assert not window.empty and daily.index.min() <= first, f"{layer} has no returns over the stress window {name}"
        rows["layer_stress"].append({"layer": layer, "window": name, "start": first.date(), "end": last.date(),
                                     "return": float((1 + window).prod() - 1)})
