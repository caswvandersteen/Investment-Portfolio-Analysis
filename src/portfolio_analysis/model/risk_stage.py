"""Risk of the model portfolio (notebook 05 of version 1.0, moved unchanged).

Correlation between pies and blocks, sensitivity to the US real interest rate,
VaR and ES (historical, parametric and Monte Carlo with a fixed seed) with a
VaR backtest, risk contribution per pie, historical stress tests, currency
risk, factor scenarios and the Taiwan shock. Every line of calculation is that
of the notebook; the constants it held come from config/ (the Taiwan values
are columns of instruments.csv, with the notebook default written out).
"""

import numpy as np
import pandas as pd

from ..config import TRADING_DAYS, WEEKS, Config
from .analysis import SERIES, ModelResult
from .performance import to_weekly
from .risk import Z, ewma_volatility, historical_var_es, kupiec, normal_var_es, ols, risk_contribution, scenario_impact, simulate_portfolio

TABLES = ["risk_correlation", "risk_rolling", "risk_real_rate", "risk_var", "risk_contribution", "risk_stress",
          "risk_var_backtest", "risk_factor_betas", "risk_scenarios", "risk_taiwan"]


def run_risk(cfg: Config, model: ModelResult, returns_total: pd.DataFrame, fx: pd.DataFrame,
             real_yield: pd.Series) -> tuple[dict[str, pd.DataFrame], dict]:
    """The ten risk tables of notebook 05, and the effective USD exposure with the assumed USD move (shown in notebook 05, not stored)."""
    a = cfg.analysis
    var_cfg = a["var"]
    blocks = cfg.portfolio.latest.blocks
    assert set(blocks) == {"A", "B"}, f"the risk stage compares block A with block B (notebook 05); portfolio.yaml has {sorted(blocks)}"
    subperiods = {label: (pd.Timestamp(s), pd.Timestamp(e)) for label, (s, e) in a["subperiods"].items()}
    holdings = model.holdings
    pie_daily = model.pie_returns.dropna()

    pie_weights = holdings.groupby("pie")["weight_in_portfolio"].sum()
    portfolio_daily = model.series[SERIES["monthly"]].dropna()
    benchmark_daily = model.series[SERIES["benchmark"]].dropna()
    block_daily = pd.DataFrame({
        block: pie_daily[pies].mul(pie_weights[pies]).sum(axis=1) / pie_weights[pies].sum()
        for block, pies in blocks.items()
    })
    pie_weekly = to_weekly(pie_daily).dropna()
    block_weekly = to_weekly(block_daily).dropna()
    portfolio_weekly = to_weekly(portfolio_daily).dropna()

    # 1. Do the blocks diversify each other?
    pie_corr = pie_weekly.corr()
    rolling_corr = block_weekly["A"].rolling(a["rolling"]["correlation_weeks"]).corr(block_weekly["B"])
    rolling_vol = pd.concat({
        "Portfolio": portfolio_daily,
        "Block A": block_daily["A"],
        "Block B": block_daily["B"],
    }, axis=1).rolling(a["rolling"]["volatility_days"]).std() * np.sqrt(TRADING_DAYS)

    # 2. The real interest rate
    real_yield_weekly = real_yield.resample("W-FRI").last()
    d_real = real_yield_weekly.diff().rename("d_real_yield")
    market_weekly = to_weekly(returns_total["IWDA"]).rename("market")
    targets = pd.concat([block_weekly.add_prefix("Block "), pie_weekly], axis=1)
    rows = {}
    for name in targets.columns:
        simple = ols(targets[name], d_real.to_frame())
        controlled = ols(targets[name], pd.concat([d_real, market_weekly], axis=1))
        rows[name] = {
            "per +10bp (simple)": simple.loc["d_real_yield", "coef"] * 0.1,
            "t (simple)": simple.loc["d_real_yield", "t"],
            "per +10bp (market-controlled)": controlled.loc["d_real_yield", "coef"] * 0.1,
            "t (controlled)": controlled.loc["d_real_yield", "t"],
            "market beta": controlled.loc["market", "coef"],
            "n_weeks": simple.attrs["n"],
        }
    real_rate_table = pd.DataFrame(rows).T

    # 3. Value-at-Risk and Expected Shortfall
    month_days, n_sims, seed = var_cfg["month_days"], var_cfg["n_simulations"], var_cfg["seed"]
    windows = {"full period": portfolio_daily, "last 2 years": portfolio_daily.iloc[-var_cfg["recent_days"]:]}
    var_rows = []
    for window_name, r in windows.items():
        pies = pie_daily.loc[r.index.min():r.index.max()]
        monthly_overlapping = (1 + r).rolling(month_days).apply(np.prod, raw=True).dropna() - 1
        excess_kurtosis = r.kurt()
        nu = float(np.clip(6 / max(excess_kurtosis, 0.01) + 4, 3, 30))
        sims = {
            "Monte Carlo (normal)": simulate_portfolio(pies, pie_weights, n_sims, month_days, "normal", seed=seed),
            f"Monte Carlo (t, nu={nu:.1f})": simulate_portfolio(pies, pie_weights, n_sims, month_days, "t", nu, seed=seed),
        }
        for level in var_cfg["confidence"]:
            results = {
                "Historical": (historical_var_es(r, level), historical_var_es(monthly_overlapping, level)),
                "Parametric (normal)": (
                    normal_var_es(r.mean(), r.std(), level),
                    normal_var_es(r.mean() * month_days, r.std() * np.sqrt(month_days), level),
                ),
            }
            for method, (one_day, one_month) in sims.items():
                results[method] = (historical_var_es(one_day, level), historical_var_es(one_month, level))
            for method, ((var_1d, es_1d), (var_1m, es_1m)) in results.items():
                var_rows.append({
                    "window": window_name, "confidence": level, "method": method,
                    "VaR 1d": var_1d, "ES 1d": es_1d, "VaR 1m": var_1m, "ES 1m": es_1m,
                })
    var_table = pd.DataFrame(var_rows)

    # VaR backtest
    level = var_cfg["backtest_confidence"]
    window_days = var_cfg["rolling_window_days"]
    z99 = Z.inv_cdf(1 - level)
    r = portfolio_daily
    sigma_ewma = ewma_volatility(r, var_cfg["ewma_lambda"], var_cfg["ewma_seed_days"])
    standardised = r / sigma_ewma
    var_models = {
        f"Historical ({window_days}d)": -r.rolling(window_days).quantile(1 - level).shift(1),
        f"Normal ({window_days}d)": -(r.rolling(window_days).mean().shift(1) + z99 * r.rolling(window_days).std().shift(1)),
        "EWMA (normal)": -z99 * sigma_ewma,
        f"Filtered historical ({window_days}d)": -standardised.rolling(window_days).quantile(1 - level).shift(1) * sigma_ewma,
    }
    var_paths = pd.DataFrame(var_models).dropna()
    backtest_rows = {}
    for name in var_paths.columns:
        hits = int((r[var_paths.index] < -var_paths[name]).sum())
        n = len(var_paths)
        backtest_rows[name] = {"days": n, "exceedances": hits, "rate": hits / n, "expected": n * (1 - level), "kupiec_LR": kupiec(hits, n, 1 - level)}
    var_backtest = pd.DataFrame(backtest_rows).T

    # 4. Risk contribution per pie
    rc_rows = {}
    first, last = pd.Timestamp(a["backtest"]["start"]), pd.Timestamp("2100-01-01")
    for label, (start, end) in {"full period": (first, last), **subperiods}.items():
        rc_rows[label] = risk_contribution(pie_weekly.loc[start:end], pie_weights)
    risk_contrib = pd.DataFrame(rc_rows)
    risk_contrib.insert(0, "capital weight", pie_weights)

    # 5. Historical stress tests
    started = returns_total[holdings["ticker"]].notna().cummax()
    weight_by_ticker = holdings.set_index("ticker")["weight_in_portfolio"]
    stress_rows = {}
    for name, (start, end) in a["stress_windows"].items():
        start, end = pd.Timestamp(start), pd.Timestamp(end)
        window = slice(start + pd.Timedelta(days=1), end)
        cumulative = lambda x: (1 + x.loc[window]).prod() - 1  # noqa: E731
        row = {"Portfolio": cumulative(portfolio_daily), "Main benchmark": cumulative(benchmark_daily)}
        row.update({f"Block {b}": cumulative(block_daily[b]) for b in blocks})
        row.update({pie: cumulative(pie_daily[pie]) for pie in pie_daily.columns})
        row["coverage at start"] = (started.loc[:start].iloc[-1] * weight_by_ticker).sum()
        stress_rows[f"{name} ({start.date()} to {end.date()})"] = row
    stress_table = pd.DataFrame(stress_rows)

    # 6. Currency risk: the effective USD exposure of the portfolio
    fx_returns = fx.shift(1) / fx - 1  # return of holding the foreign currency for a EUR investor
    fx_weekly = to_weekly(fx_returns).dropna(how="all")
    iwda_weekly = to_weekly(returns_total["IWDA"])
    usd_weekly = fx_weekly["USD"]
    world_in_usd = ((1 + iwda_weekly) / (1 + usd_weekly) - 1).rename("world equity (USD)")
    usd_model = ols(portfolio_weekly, pd.concat([world_in_usd, usd_weekly.rename("USD")], axis=1))

    # 7. Hypothetical scenarios: factor betas per pie
    cmod_usd = ((1 + to_weekly(returns_total["CMOD"])) / (1 + usd_weekly) - 1).rename("commodities (USD)")
    factors = pd.concat([
        world_in_usd.rename("world equity (USD)"),
        d_real.rename("real yield (pp)"),
        usd_weekly.rename("USD"),
        cmod_usd,
    ], axis=1, sort=True)
    factor_names = list(factors.columns)
    pie_betas, pie_r2 = {}, {}
    for pie in pie_weekly.columns:
        fit = ols(pie_weekly[pie], factors)
        pie_betas[pie] = fit.loc[factor_names, "coef"]
        pie_r2[pie] = fit.attrs["r2"]
    betas = pd.DataFrame(pie_betas).T
    betas["R2"] = pd.Series(pie_r2)

    scenario_rows = {}
    for world, shocks in a["scenarios"].items():
        per_pie, total = scenario_impact(shocks, betas, pie_weights)
        row = per_pie.to_dict()
        row.update({f"Block {b}": (per_pie[pies] * pie_weights[pies]).sum() / pie_weights[pies].sum() for b, pies in blocks.items()})
        row["Portfolio"] = total
        scenario_rows[world] = row
    scenario_table = pd.DataFrame(scenario_rows)

    # Taiwan shock per holding (values from instruments.csv)
    inst = cfg.instruments.set_index("instrument_id")
    taiwan = holdings[["ticker", "pie", "weight_in_portfolio"]].copy()
    taiwan["Blockade"] = taiwan["ticker"].map(inst["taiwan_blockade"])
    taiwan["Invasion"] = taiwan["ticker"].map(inst["taiwan_invasion"])

    corr_long = pie_corr.stack().rename("correlation").reset_index()
    corr_long.columns = ["pie_1", "pie_2", "correlation"]
    vol_months = round(a["rolling"]["volatility_days"] / var_cfg["month_days"])  # 63 trading days: 3 months
    rolling_long = pd.concat({f"corr A-B ({a['rolling']['correlation_weeks']}w)": rolling_corr,
                              **{f"vol {c} ({vol_months}m)": rolling_vol[c] for c in rolling_vol}}, axis=1, sort=True)
    rolling_long = rolling_long.stack().dropna().rename("value").reset_index()
    rolling_long.columns = ["date", "series", "value"]

    return {
        "risk_correlation": corr_long,
        "risk_rolling": rolling_long,
        "risk_real_rate": real_rate_table.reset_index(names="series"),
        "risk_var": var_table,
        "risk_contribution": risk_contrib.reset_index(names="pie"),
        "risk_stress": stress_table.reset_index(names="series"),
        "risk_var_backtest": var_backtest.reset_index(names="model"),
        "risk_factor_betas": betas.reset_index(names="pie"),
        "risk_scenarios": scenario_table.reset_index(names="series"),
        "risk_taiwan": taiwan,
    }, {"usd_exposure": float(usd_model.loc["USD", "coef"]), "usd_move": a["taiwan"]["usd_move"]}
