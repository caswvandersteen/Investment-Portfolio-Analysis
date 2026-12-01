"""Backtest, benchmarks, performance and real returns (notebook 04 of version 1.0, moved unchanged).

The model uses the latest portfolio version over the whole history (docs/tool_design.md,
section 3.2). Every line of calculation is that of the notebook; only the
constants (benchmarks, sub-periods) come from config/. The reconciliation with
the workbook's Archief and Koersdata sheets is not part of the stage: its
results are kept as a frozen record of the baseline (tool_design.md, section 7).
"""

from dataclasses import dataclass

import pandas as pd

from ..config import Config, build_holdings
from .backtest import backtest, month_ends, universe_changes
from .performance import metrics

SERIES = {
    "monthly": "Portfolio (monthly rebalanced)",
    "buy_hold": "Portfolio (buy-and-hold)",
    "benchmark": "Main benchmark (monthly)",
    "world": "MSCI World (IWDA)",
}


@dataclass
class ModelResult:
    holdings: pd.DataFrame
    rf: pd.Series  # daily risk-free return from EUR STR
    series: pd.DataFrame  # backtest_returns: the four daily return series
    pie_returns: pd.DataFrame  # daily return per pie (monthly rebalanced)
    performance_full: pd.DataFrame
    performance_subperiods: pd.DataFrame
    performance_pies: pd.DataFrame
    real_returns: pd.DataFrame
    hicp_last: pd.Period | None = None  # the last month of the real returns
    real_returns_subperiods: pd.DataFrame | None = None  # shown in notebook 04, not stored (D26)

    def extra_tables(self) -> dict[str, pd.DataFrame]:
        """Values notebook 04 only displayed, stored for the notebooks that read outputs (D26); not exported to Power BI."""
        return {"real_returns_subperiods": self.real_returns_subperiods}

    def tables(self) -> dict[str, pd.DataFrame]:
        """The tables as notebook 04 wrote them to data/processed/."""
        return {
            "backtest_returns": self.series,
            "pie_returns": self.pie_returns,
            "real_returns": self.real_returns.reset_index(names="series"),
            "performance_full": self.performance_full.infer_objects().reset_index(names="series"),
            "performance_subperiods": self.performance_subperiods.infer_objects().reset_index(names=["series", "period"]),
            "performance_pies": self.performance_pies.infer_objects().reset_index(names="pie"),
        }


def risk_free(estr: pd.Series, dates: pd.DatetimeIndex) -> pd.Series:
    """Daily risk-free return: EUR STR (ACT/360) over the calendar days since the previous date (notebook 04)."""
    estr_daily = estr.reindex(dates.union(estr.index)).ffill().bfill().reindex(dates)
    calendar_days = dates.to_series().diff().dt.days.fillna(1)
    return estr_daily / 100 * calendar_days / 360


def run_model(cfg: Config, returns_total: pd.DataFrame, estr: pd.Series, hicp: pd.Series) -> ModelResult:
    version = cfg.portfolio.latest
    holdings = build_holdings(cfg.instruments, version)
    target = holdings.set_index("ticker")["weight_in_portfolio"]
    pie_of = holdings.set_index("ticker")["pie"]
    missing = set(target.index) - set(returns_total.columns)
    assert not missing, f"No returns for: {missing}"

    dates = returns_total.index
    rf = risk_free(estr, dates)

    # Portfolio and benchmark returns
    holding_returns = returns_total[target.index]
    new_data_dates = universe_changes(holding_returns)
    port_monthly = backtest(holding_returns, target, pie_of, month_ends(dates) + new_data_dates)
    port_buy_hold = backtest(holding_returns, target, pie_of, new_data_dates)
    bench_target = pd.Series(cfg.portfolio.main_benchmark)
    bench_groups = pd.Series("benchmark", index=bench_target.index)
    bench_monthly = backtest(returns_total, bench_target, bench_groups, month_ends(dates))
    series = pd.DataFrame({
        SERIES["monthly"]: port_monthly,
        SERIES["buy_hold"]: port_buy_hold,
        SERIES["benchmark"]: bench_monthly,
        SERIES["world"]: returns_total["IWDA"],
    })

    # Performance metrics
    full = pd.DataFrame({
        name: metrics(series[name], rf, bench=bench_monthly if name.startswith("Portfolio") else None)
        for name in series.columns
    }).T
    rows = {}
    for label, (start, end) in cfg.analysis["subperiods"].items():
        window = slice(pd.Timestamp(start), pd.Timestamp(end))
        rows[("Portfolio", label)] = metrics(port_monthly[window], rf, bench=bench_monthly[window])
        rows[("Benchmark", label)] = metrics(bench_monthly[window], rf)
    subperiods = pd.DataFrame(rows).T

    # Pies versus their look-through benchmark
    pie_rows, pie_series = {}, {}
    for pie in version.pies.values():
        members = target[pie_of == pie.name]
        pie_ret = backtest(holding_returns, members, pie_of[members.index], month_ends(dates) + new_data_dates)
        blend_target = pd.Series(pie.benchmark)
        blend_ret = backtest(returns_total, blend_target, pd.Series("blend", index=blend_target.index), month_ends(dates))
        common = pd.concat([pie_ret, blend_ret], axis=1).dropna().index
        pie_series[pie.name] = pie_ret
        stats = metrics(pie_ret[common], rf, bench=blend_ret[common])
        stats["bench_ann_return"] = metrics(blend_ret[common], rf)["ann_return"]
        pie_rows[pie.name] = stats
    pie_table = pd.DataFrame(pie_rows).T

    real_full, last = real_returns(series, rf, hicp, pd.Timestamp(cfg.analysis["backtest"]["start"]).strftime("%Y-%m"))
    real_sub = real_returns_subperiods(series, rf, hicp, cfg.analysis["subperiods"])
    return ModelResult(holdings, rf, series, pd.DataFrame(pie_series), full, subperiods, pie_table, real_full, last, real_sub)


def _check_hicp(hicp: pd.Series) -> None:
    """The HICP must be one value per month without gaps: a missing month would silently empty the table."""
    if not hicp.index.is_unique:
        raise ValueError(f"the HICP has more than one value for {sorted(set(hicp.index[hicp.index.duplicated()].astype(str)))}")
    empty = hicp.index[hicp.isna()]
    if len(empty):
        raise ValueError(f"the HICP has no value for {sorted(empty.astype(str))}; download again")
    expected = pd.period_range(hicp.index.min(), hicp.index.max(), freq="M")
    if len(expected) != len(hicp):
        raise ValueError(f"the HICP misses the months {sorted(set(expected.astype(str)) - set(hicp.index.astype(str)))}; download again")


def _real_between(series: pd.DataFrame, rf: pd.Series, hicp: pd.Series):
    """The function `real_returns(start_month, end_month)` of notebook 04 and the months it can use."""
    _check_hicp(hicp)
    monthly_wealth = (1 + series.assign(**{"Cash (€STR)": rf})).cumprod().resample("ME").last()
    monthly_wealth.index = monthly_wealth.index.to_period("M")
    months = monthly_wealth.index.intersection(hicp.index)

    def between(start_month, end_month):
        start, end = pd.Period(start_month, "M"), pd.Period(end_month, "M")
        window = [m for m in months if start <= m <= end]
        first, last = window[0], window[-1]
        base_wealth = monthly_wealth.loc[first - 1] if first - 1 in monthly_wealth.index else 1.0
        n_years = (len(window)) / 12
        nominal = monthly_wealth.loc[last] / base_wealth
        inflation = hicp.loc[last] / hicp.loc[first - 1]
        return pd.DataFrame({
            "nominal": nominal ** (1 / n_years) - 1,
            "inflation": inflation ** (1 / n_years) - 1,
            "real": (nominal / inflation) ** (1 / n_years) - 1,
        })

    return between, months


def real_returns(series: pd.DataFrame, rf: pd.Series, hicp: pd.Series, first_month: str) -> tuple[pd.DataFrame, pd.Period]:
    """Annualised nominal, inflation and real return from the first month of the backtest to the last month with an HICP value (notebook 04)."""
    between, months = _real_between(series, rf, hicp)
    return between(first_month, str(months.max())), months.max()


def real_returns_subperiods(series: pd.DataFrame, rf: pd.Series, hicp: pd.Series, subperiods: dict) -> pd.DataFrame:
    """The real returns per sub-period, each ending at the last month with an HICP value at the latest (notebook 04, D26)."""
    between, months = _real_between(series, rf, hicp)
    rows = []
    for label, (start, end) in subperiods.items():
        end_month = min(pd.Period(pd.Timestamp(end), "M"), months.max())
        table = between(pd.Timestamp(start).strftime("%Y-%m"), str(end_month)).assign(period=label)
        rows.append(table.reset_index(names="series"))
    return pd.concat(rows, ignore_index=True)
