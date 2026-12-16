"""Which scenario the market resembles (D46, point 5; worked out in point 10).

At every calendar month-end and for each horizon (3 and 12 months) separately:

1. the move of the four scenario factors over the horizon, from the monitor's
   signals: world equity in dollars, the change of the US real yield in
   percentage points, the dollar for a euro investor and commodities in dollars;
2. each move divided by the standard deviation of that factor's moves over the
   same horizon at all month-ends from the start of the backtest up to and
   including this one (no later data is used, so a result never changes once
   its month-end has passed), and only once there are `scenario_min_months`
   such moves and they differ; a factor that cannot be scaled leaves that
   month-end without a comparison;
3. the five scenarios of `analysis.yaml` divided by the same standard
   deviations, and the cosine similarity between the two vectors: +1 the same
   direction, 0 unrelated, -1 the opposite. The cosine looks at direction only,
   not at size, and the scenarios have no horizon: both are limitations.

The scenarios are ranked by cosine; when the best one is below
`scenario_fit_limit`, no scenario fits. Every month-end before
`scenario_fixed_on` is context only: the limit was chosen knowing that history,
and a later change of the settings needs a later date (settings.py).
"""

import datetime as dt

import numpy as np
import pandas as pd

from .signals import MONTHS, MonthlyData, first_month_end_on_or_after, shift_months, value

# The scenario factors (analysis.yaml) and the monitor signal that measures each one
FACTOR_SIGNALS = {
    "world equity (USD)": "world_equity_usd",
    "real yield (pp)": "us_real_yield",
    "USD": "usd_vs_eur",
    "commodities (USD)": "commodities_usd",
}
HORIZONS = list(MONTHS)  # 3m and 12m, ranked separately (D46, point 10)

MOVE_COLUMNS = ["month_end", "horizon", "factor", "move", "std", "observations", "scaled"]
FIT_COLUMNS = ["month_end", "horizon", "scenario", "cosine", "rank", "limit", "fits", "fixed_on", "context"]


def factor_moves(data: MonthlyData, backtest_start: dt.date) -> pd.DataFrame:
    """The move of every factor over every horizon at every month-end (empty where it cannot be computed)."""
    # the month-end close the backtest starts from: the last month-end before its first day
    base = first_month_end_on_or_after(backtest_start - dt.timedelta(days=1))
    out = {}
    for horizon in HORIZONS:
        for factor, signal in FACTOR_SIGNALS.items():
            # a window that starts before the backtest does not count
            out[(horizon, factor)] = pd.Series(
                {m: value(data, signal, horizon, m, None) if shift_months(m, MONTHS[horizon]) >= base else np.nan
                 for m in data.month_ends}, dtype="float64")
    return pd.DataFrame(out)


def cosine(a: np.ndarray, b: np.ndarray) -> float:
    na, nb = float(np.linalg.norm(a)), float(np.linalg.norm(b))
    if na == 0 or nb == 0:
        return np.nan
    return float(a @ b / (na * nb))


def scenario_tables(data: MonthlyData, scenarios: dict[str, dict[str, float]], limit: float, min_months: int,
                    backtest_start: dt.date, fixed_on: dt.date) -> dict[str, pd.DataFrame]:
    """`scenario_moves` (the moves, their scale and the scaled moves) and `scenario_fit` (cosine and rank per scenario)."""
    for name, shocks in scenarios.items():  # `portfolio check` refuses both; a NaN cosine must never be ranked
        assert set(shocks) == set(FACTOR_SIGNALS), f"scenario {name} must use the four factors"
        assert any(v != 0 for v in shocks.values()), f"scenario {name} has no direction (all moves 0)"
    factors = list(FACTOR_SIGNALS)
    moves = factor_moves(data, backtest_start)
    context_until = first_month_end_on_or_after(fixed_on)  # settings.py guards that this date only moves forward
    move_rows, fit_rows = [], []
    for horizon in HORIZONS:
        frame = moves[horizon][factors]
        for m in data.month_ends:
            history = frame.loc[:m]
            counts = history.notna().sum()
            # a scale needs `min_months` moves and some spread; otherwise the factor cannot be compared yet
            stds = history.std(ddof=1).where((counts >= min_months) & (history.std(ddof=1) > 0))
            now = frame.loc[m]
            scaled = now / stds
            for f in factors:
                if not pd.isna(now[f]):
                    move_rows.append({"month_end": m, "horizon": horizon, "factor": f, "move": now[f], "std": stds[f],
                                      "observations": int(counts[f]), "scaled": scaled[f]})
            if scaled.isna().any():
                continue  # a factor is missing or not enough history to scale it: no comparison at this month-end
            z = scaled[factors].to_numpy(dtype="float64")
            cosines = {name: cosine(z, np.array([shocks[f] / stds[f] for f in factors], dtype="float64"))
                       for name, shocks in scenarios.items()}
            assert all(np.isfinite(c) for c in cosines.values()), f"a cosine at {m.date()} is not a number: {cosines}"
            ranked = sorted(cosines, key=lambda name: -cosines[name])  # a tie keeps the order of analysis.yaml
            for rank, name in enumerate(ranked, start=1):
                fit_rows.append({"month_end": m, "horizon": horizon, "scenario": name, "cosine": cosines[name],
                                 "rank": rank, "limit": limit, "fits": bool(cosines[name] >= limit),
                                 "fixed_on": pd.Timestamp(fixed_on), "context": bool(m < context_until)})
    move_table = pd.DataFrame(move_rows, columns=MOVE_COLUMNS).astype(
        {"move": "float64", "std": "float64", "observations": "int64", "scaled": "float64"})
    fit_table = pd.DataFrame(fit_rows, columns=FIT_COLUMNS).astype(
        {"cosine": "float64", "rank": "int64", "limit": "float64", "fits": "bool", "context": "bool"})
    for table in (move_table, fit_table):
        table["month_end"] = pd.to_datetime(table["month_end"])
    return {"scenario_moves": move_table, "scenario_fit": fit_table}
