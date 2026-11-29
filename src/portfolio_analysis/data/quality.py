"""Quality checks on market data. They flag; they never repair (docs/tool_design.md, section 4).

The jump and spike rules are those of notebook 02 in version 1.0, fixed by
docs/measurement_rules.md v1.1, section 2: a daily return above the jump
threshold is flagged, and a return above the spike threshold that the next day
undoes by more than the reversal share is flagged as a possible spike.
"""

import datetime as dt

import numpy as np
import pandas as pd

FLAG_COLUMNS = ["date", "yahoo_symbol", "check", "return", "next_day"]


def flag_moves(returns: pd.DataFrame, jump: float, spike: float, reversal: float) -> pd.DataFrame:
    """One row per flagged (date, symbol, check); a move can be flagged as both a jump and a spike."""
    next_day = returns.shift(-1)
    is_jump = returns.abs() > jump
    is_spike = (returns.abs() > spike) & (returns * next_day < 0) & ((returns + next_day).abs() < reversal * returns.abs())
    frames = []
    for check, mask in [("jump", is_jump), ("spike", is_spike)]:
        flagged = returns[mask].stack().dropna()
        if flagged.empty:
            continue
        frame = flagged.rename("return").rename_axis(["date", "yahoo_symbol"]).reset_index()
        frame["check"] = check
        frame["next_day"] = [next_day.loc[d, s] for d, s in zip(frame["date"], frame["yahoo_symbol"])]
        frames.append(frame)
    if not frames:
        return pd.DataFrame({"date": pd.Series(dtype=returns.index.dtype), "yahoo_symbol": pd.Series(dtype="str"),
                             "check": pd.Series(dtype="str"), "return": pd.Series(dtype="float64"),
                             "next_day": pd.Series(dtype="float64")})[FLAG_COLUMNS]
    return pd.concat(frames, ignore_index=True)[FLAG_COLUMNS].sort_values(["date", "yahoo_symbol", "check"], ignore_index=True)


def business_days_between(earlier: dt.date, later: dt.date) -> int:
    """Weekdays from `earlier` (counted) up to `later` (not counted); holidays are not known.

    Friday to Saturday, Sunday or Monday is 1; the same day is 0.
    """
    return int(np.busday_count(earlier, later))


def as_date(value) -> dt.date:
    return pd.Timestamp(value).date()


def months_between(earlier: pd.Period, later: pd.Period) -> int:
    return (later - earlier).n


def gaps_after_start(returns: pd.DataFrame) -> pd.Series:
    """Days without a return after a series has started, per column (they become 0 in the backtest)."""
    started = returns.notna().cummax()
    return (started & returns.isna()).sum()


def coverage(returns: pd.DataFrame, weights: pd.Series) -> pd.Series:
    """Share of the portfolio weight with a return on each date (notebook 02)."""
    return returns[weights.index].notna().mul(weights, axis=1).sum(axis=1)
