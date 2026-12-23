"""The current version and the what-if side by side, with the difference what-if minus current (D47, point 3).

Every section is a long table: its key columns, `measure`, `current`, `what-if`
and `difference`. The difference is a plain subtraction, without a judgement;
a row that exists on one side only (a pie taken out) has no difference. The
rows keep the order of the current version, followed by those of the what-if
only.
"""

import re

import pandas as pd

from ..model.analysis import SERIES
from ..model.performance import drawdown
from .calculate import own_scenario

CURRENT, WHAT_IF, DIFFERENCE = "current", "what-if", "difference"
PORTFOLIO = SERIES["monthly"]
PERFORMANCE = ["ann_return", "ann_vol", "max_drawdown", "sharpe", "tracking_error"]  # D47, point 3
FULL_PERIOD = "full period"
COVERAGE, BENCHMARK = "coverage at start", "Main benchmark"  # the two rows of risk_stress that are no result of the version
T_METHOD = re.compile(r"^Monte Carlo \(t, nu=[^)]*\)$")  # nu follows from the returns, so it differs between the two


def side_by_side(current: pd.DataFrame, what_if: pd.DataFrame, keys: list[str], measures: list[str]) -> pd.DataFrame:
    """Two wide tables with the same key columns as one long table with the difference."""
    def long(frame: pd.DataFrame, side: str) -> pd.DataFrame:
        assert not frame.duplicated(keys).any(), f"the keys {keys} are not unique"
        out = frame[keys + measures].melt(id_vars=keys, value_vars=measures, var_name="measure", value_name=side)
        out[side] = out[side].astype("float64")
        return out
    both = long(current, CURRENT).merge(long(what_if, WHAT_IF), on=[*keys, "measure"], how="outer", sort=False)
    order = {m: i for i, m in enumerate(measures)}
    first = {}  # the order of the current version, then that of the rows of the what-if only
    for frame in (current, what_if):
        for row in frame[keys].itertuples(index=False):
            first.setdefault(tuple(row), len(first))
    rank = [first[tuple(row)] for row in both[keys].itertuples(index=False)]
    both = both.assign(_rank=rank, _measure=both["measure"].map(order)).sort_values(["_rank", "_measure"], kind="stable")
    both = both.drop(columns=["_rank", "_measure"]).reset_index(drop=True)
    both[DIFFERENCE] = both[WHAT_IF] - both[CURRENT]
    return both


def _performance(tables: dict[str, pd.DataFrame]) -> pd.DataFrame:
    full = tables["performance_full"]
    full = full[full["series"] == PORTFOLIO].assign(period=FULL_PERIOD)
    sub = tables["performance_subperiods"]
    sub = sub[sub["series"] == "Portfolio"]
    return pd.concat([full, sub], ignore_index=True)[["period", *PERFORMANCE]]


def _real(tables: dict[str, pd.DataFrame]) -> pd.DataFrame:
    real = tables["real_returns"]
    return real[real["series"] == PORTFOLIO][["series", "nominal", "inflation", "real"]].assign(series="Portfolio")


def _var(tables: dict[str, pd.DataFrame]) -> pd.DataFrame:
    var = tables["risk_var"].copy()
    var["method"] = var["method"].str.replace(T_METHOD, "Monte Carlo (t)", regex=True)
    return var


def _wide(table: pd.DataFrame, key: str, name: str) -> pd.DataFrame:
    """A table with one column per scenario or stress window as rows of (key, name)."""
    columns = [c for c in table.columns if c != key]
    return table.melt(id_vars=[key], value_vars=columns, var_name=name, value_name="result")


def comparison(current: dict[str, pd.DataFrame], what_if: dict[str, pd.DataFrame]) -> dict[str, pd.DataFrame]:
    """The sections of D47, point 3, each side by side."""
    def risk_columns(tables):
        return [c for c in tables["risk_contribution"].columns if c != "pie"]

    assert risk_columns(current) == risk_columns(what_if), "the two risk contribution tables have other periods"
    return {
        "performance": side_by_side(_performance(current), _performance(what_if), ["period"], PERFORMANCE),
        "real_return": side_by_side(_real(current), _real(what_if), ["series"], ["nominal", "inflation", "real"]),
        "block_correlation": side_by_side(current["block_correlation"], what_if["block_correlation"], ["period"], ["correlation"]),
        "risk_contribution": side_by_side(current["risk_contribution"], what_if["risk_contribution"], ["pie"],
                                          risk_columns(current)),
        "var": side_by_side(_var(current), _var(what_if), ["window", "confidence", "method"], ["VaR 1d", "ES 1d", "VaR 1m", "ES 1m"]),
        "scenarios": side_by_side(_wide(current["risk_scenarios"], "series", "scenario"),
                                  _wide(what_if["risk_scenarios"], "series", "scenario"), ["scenario", "series"], ["result"]),
        "stress": side_by_side(_wide(current["risk_stress"], "series", "window"),
                               _wide(what_if["risk_stress"], "series", "window"), ["window", "series"], ["result"]),
        "currency_exposure": side_by_side(current["currency_exposure"], what_if["currency_exposure"], ["currency"],
                                          ["listing", "economic"]),
    }


def growth(current: dict[str, pd.DataFrame], what_if: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """Growth of 1 and drawdown of the monthly rebalanced portfolio, both versions, as the export computes them."""
    frames = []
    for side, tables in [(CURRENT, current), (WHAT_IF, what_if)]:
        r = tables["backtest_returns"][PORTFOLIO].dropna()
        g = (1 + r).cumprod()
        frames.append(pd.DataFrame({"date": r.index, "version": side, "growth": g.to_numpy(),
                                    "drawdown": drawdown(r).to_numpy()}))
    return pd.concat(frames, ignore_index=True)


def stress_parts(stress: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """The stress comparison in three parts (decided by Cas with the plan of L2, choice 2a).

    Two rows of risk_stress are not a return of the version: "coverage at start", the share of the target weight
    whose positions had a return at the start of the window (a lower coverage means the result rests on a smaller
    part of the portfolio), and the main benchmark, the same for both versions. Returned: the windows of the
    portfolio, blocks and pies side by side; the coverage side by side; the main benchmark once (window, result).
    """
    coverage, benchmark = stress["series"] == COVERAGE, stress["series"] == BENCHMARK
    assert coverage.any() and benchmark.any(), f"the stress windows have no row {COVERAGE!r} or {BENCHMARK!r}"
    bench = stress[benchmark]
    assert (bench[CURRENT].to_numpy() == bench[WHAT_IF].to_numpy()).all(), "the main benchmark differs between the versions"
    return (stress[~coverage & ~benchmark].reset_index(drop=True), stress[coverage].reset_index(drop=True),
            bench[["window", CURRENT]].rename(columns={CURRENT: "result"}).reset_index(drop=True))


def own_scenario_side_by_side(shocks: dict[str, float], current: dict[str, pd.DataFrame], current_blocks: dict[str, list[str]],
                              what_if: dict[str, pd.DataFrame], what_if_blocks: dict[str, list[str]]) -> pd.DataFrame:
    """One own scenario for both versions (D47, point 4): per pie, per block and for the portfolio."""
    def frame(tables, blocks):
        result = own_scenario(shocks, tables, blocks)
        return pd.DataFrame({"series": result.index, "result": result.to_numpy()})
    return side_by_side(frame(current, current_blocks), frame(what_if, what_if_blocks), ["series"], ["result"])
