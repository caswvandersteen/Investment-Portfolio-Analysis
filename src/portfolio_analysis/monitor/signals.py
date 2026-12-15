"""The eleven signals of the thesis monitor at calendar month-ends (D46, point 2).

Every signal comes from the sources the market-data stage already downloads:

- levels, in percent: the US 10-year real yield (FRED DFII10) on the last day on
  or before the month-end; euro-area inflation, the HICP of the month before
  over the same month a year earlier (at the end of month M the HICP of M - 1 has
  been published; the latest month-end needs it, an older month is never used);
  the euro-area real rate, EUR STR on the month-end minus that inflation.
  A level that is missing at the latest month-end stays empty and the run warns
  (decided by Cas during M1, like the existing HICP warning); the run stops only
  when a recorded criterion needs it (evaluate.py).
  A level signal over a window is its change in percentage points.
- returns, as a fraction, chained from monthly returns, each month from the
  close of one month-end to the close of the next (Adj Close, in EUR):
  the dollar for a euro investor (ECB rates), commodities and world equity in
  dollars (CMOD and IWDA against the dollar, as the risk stage converts them),
  emerging markets against the world (EIMI against IWDA), gold against the world
  (the separate layer against IWDA), block B against block A and each pie
  against its look-through benchmark. A relative signal is (1 + a) / (1 + b) - 1.
- the correlation of the weekly returns (Friday to Friday) of block A and
  block B over the last 52 complete weeks.

Blocks and pies have two bases. `versions`: the model portfolio as configured on
each date, at target weights, rebalanced at every month-end and when a version
starts, exactly as the model portfolio of the live record (`live.compare`); it
starts at the first month-end on or after the first version. `backtest`: today's
selection over the whole history, the series of the risk stage. A thesis is
evaluated on `versions` only; `backtest` is the context before it (D46, point 3).
"""

import datetime as dt
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from ..config import Config, build_holdings, separate_layers
from ..live.compare import basket_return
from ..live.measure import MeasureError
from ..model.analysis import ModelResult
from ..model.performance import to_weekly
from ..model.risk_stage import risk_series


class MonitorError(Exception):
    """A signal the monitor needs cannot be computed; the run stops instead of showing an empty value."""


@dataclass(frozen=True)
class Signal:
    kind: str  # level, return or correlation
    windows: tuple[str, ...]
    unit: str
    description: str
    needs_pie: bool = False
    portfolio: bool = False  # computed on the model portfolio (bases `versions` and `backtest`), not on market series


LEVEL_WINDOWS = ("level", "3m", "12m", "since")
RETURN_WINDOWS = ("3m", "12m", "since")
SIGNALS = {
    "us_real_yield": Signal("level", LEVEL_WINDOWS, "percent; a change in percentage points",
                            "US 10-year real yield (FRED DFII10)"),
    "ea_inflation": Signal("level", LEVEL_WINDOWS, "percent; a change in percentage points",
                           "euro-area inflation: HICP of the month before, year on year"),
    "ea_real_rate": Signal("level", LEVEL_WINDOWS, "percent; a change in percentage points",
                           "euro-area real rate: EUR STR minus euro-area inflation"),
    "usd_vs_eur": Signal("return", RETURN_WINDOWS, "fraction", "the dollar against the euro (ECB rates)"),
    "commodities_usd": Signal("return", RETURN_WINDOWS, "fraction", "commodities in dollars (CMOD)"),
    "world_equity_usd": Signal("return", RETURN_WINDOWS, "fraction", "world equity in dollars (IWDA)"),
    "em_vs_world": Signal("return", RETURN_WINDOWS, "fraction", "emerging markets against the world (EIMI against IWDA)"),
    "gold_vs_world": Signal("return", RETURN_WINDOWS, "fraction", "gold against the world (the separate layer against IWDA)"),
    "block_b_vs_a": Signal("return", RETURN_WINDOWS, "fraction", "block B against block A", portfolio=True),
    "block_correlation": Signal("correlation", ("52w",), "correlation",
                                "correlation of the weekly returns of block A and block B", portfolio=True),
    "pie_vs_benchmark": Signal("return", RETURN_WINDOWS, "fraction", "a pie against its look-through benchmark",
                               needs_pie=True, portfolio=True),
}
MONTHS = {"3m": 3, "12m": 12}
CORRELATION_WEEKS = 52
WORLD, EMERGING, COMMODITIES = "IWDA", "EIMI", "CMOD"  # the components of the main benchmark (rules section 4.1)
MARKET_SERIES = [WORLD, EMERGING, COMMODITIES]


def month_end(period: pd.Period) -> pd.Timestamp:
    return pd.Timestamp(period.end_time.date())


def shift_months(end: pd.Timestamp, months: int) -> pd.Timestamp:
    return month_end(end.to_period("M") - months)


def first_month_end_on_or_after(date: dt.date) -> pd.Timestamp:
    return month_end(pd.Timestamp(date).to_period("M"))


def gold_layer(cfg: Config) -> str | None:
    """The instrument of the separate layer that counts as gold (XAU), if there is one."""
    inst = cfg.instruments.set_index("instrument_id")
    gold = [i for i in separate_layers(cfg.instruments) if inst.at[i, "econ_xau"] == 1]
    assert len(gold) <= 1, f"more than one gold instrument in the separate layer: {gold}"
    return gold[0] if gold else None


@dataclass
class MonthlyData:
    """Everything the signals are computed from, per calendar month-end."""

    month_ends: pd.DatetimeIndex
    levels: pd.DataFrame  # us_real_yield, ea_inflation, ea_real_rate, in percent
    market: pd.DataFrame  # monthly returns: IWDA, EIMI, CMOD, the gold layer (if any) and USD
    bases: dict[str, pd.DataFrame]  # `versions` and `backtest`: monthly returns of "block A", "pie <name>", "benchmark <name>"
    weekly: dict[str, pd.DataFrame]  # `versions` and `backtest`: weekly returns of the blocks
    gold: str | None
    pies: list[str]
    notes: list[str] = field(default_factory=list)  # levels missing at the latest month-end
    pies_by_end: dict[pd.Timestamp, frozenset] = field(default_factory=dict)  # pies of the portfolio version in force


def complete_month_ends(first: pd.Timestamp, as_of: dt.date) -> pd.DatetimeIndex:
    """Calendar month-ends from the month of `first` whose close is in a download made on `as_of` (made after them)."""
    ends = pd.date_range(month_end(first.to_period("M")), pd.Timestamp(as_of), freq="ME")
    return pd.DatetimeIndex([e for e in ends if e.date() < as_of])


def monthly_returns(daily: pd.DataFrame, month_ends: pd.DatetimeIndex) -> pd.DataFrame:
    """Each month from the close of the month-end before to the close of its own; empty when a day has no return."""
    periods = daily.index.to_period("M")
    growth = (1 + daily).groupby(periods).prod() - 1
    incomplete = daily.isna().groupby(periods).any()
    incomplete.iloc[0] = True  # the first month of the data may have begun before its first day
    growth = growth.mask(incomplete)
    growth.index = pd.DatetimeIndex([month_end(p) for p in growth.index])
    return growth.reindex(month_ends)


def at_month_ends(series: pd.Series, month_ends: pd.DatetimeIndex, max_stale: int) -> pd.Series:
    """The last value on or before each month-end; empty when it is more than `max_stale` business days old."""
    s = series.dropna().sort_index()
    out = []
    for m in month_ends:
        before = s.loc[:m]
        if before.empty:
            out.append(np.nan)
            continue
        age = int(np.busday_count(before.index[-1].date(), m.date()))
        out.append(float(before.iloc[-1]) if age <= max_stale else np.nan)
    return pd.Series(out, index=month_ends, dtype="float64")


def inflation(hicp: pd.Series, month_ends: pd.DatetimeIndex) -> pd.Series:
    """Year-on-year HICP of the month before each month-end, in percent."""
    out = []
    for m in month_ends:
        p = m.to_period("M") - 1
        now, before = hicp.get(p), hicp.get(p - 12)
        out.append(np.nan if now is None or before is None or pd.isna(now) or pd.isna(before) else (now / before - 1) * 100)
    return pd.Series(out, index=month_ends, dtype="float64")


def basket_daily(returns: pd.DataFrame, weights: dict[str, float], start: pd.Timestamp, end: pd.Timestamp, what: str) -> pd.Series:
    """Daily returns of a basket bought at the close of `start` at `weights` and held to the close of `end`."""
    window = returns.loc[(returns.index > start) & (returns.index <= end), list(weights)]
    if window.isna().any().any():
        raise MonitorError(f"{what}: missing daily returns between {start.date()} and {end.date()}")
    value = (1 + window).cumprod() @ pd.Series(weights)
    previous = value.shift(1).fillna(sum(weights.values()))
    return value / previous - 1


def _version_series(cfg: Config, version, kind: str, name: str) -> dict[str, float] | None:
    """The weights of a block, a pie or a pie's benchmark in one version; None when the version does not have it."""
    if kind == "benchmark":
        return dict(version.pies[name].benchmark) if name in version.pies else None
    holdings = build_holdings(cfg.instruments, version)
    rows = holdings[holdings["block"] == name] if kind == "block" else holdings[holdings["pie"] == name]
    if rows.empty:
        return None
    column = "weight_in_portfolio" if kind == "block" else "weight_in_pie"
    weights = rows.set_index("ticker")[column]
    return (weights / weights.sum()).to_dict()


def versions_basis(cfg: Config, returns: pd.DataFrame, month_ends: pd.DatetimeIndex,
                   pies: list[str]) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Monthly returns of the blocks, pies and pie benchmarks as configured on each date, and the weekly block returns."""
    first = first_month_end_on_or_after(cfg.portfolio.versions[0].valid_from)
    columns = ["block A", "block B", *[f"pie {p}" for p in pies], *[f"benchmark {p}" for p in pies]]
    monthly = pd.DataFrame(np.nan, index=month_ends, columns=columns, dtype="float64")
    daily_parts: dict[str, list[pd.Series]] = {"A": [], "B": []}
    cache: dict[tuple, dict[str, float] | None] = {}
    ends = [m for m in month_ends if m > first]
    for end in ends:
        start = shift_months(end, 1)
        starts = sorted({start, *[pd.Timestamp(v.valid_from) for v in cfg.portfolio.versions
                                  if start < pd.Timestamp(v.valid_from) < end]})
        segments = list(zip(starts, [*starts[1:], end]))
        for column in columns:
            kind, name = column.split(" ", 1)
            growth = 1.0
            for s, e in segments:
                version = cfg.portfolio.version_on(s.date())
                key = (version.version, kind, name)
                if key not in cache:
                    cache[key] = _version_series(cfg, version, kind, name)
                weights = cache[key]
                if weights is None:
                    growth = np.nan
                    break
                what = f"{column} (portfolio version {version.version})"
                try:
                    growth *= 1 + basket_return(returns, weights, s.date(), e.date(), what)
                except MeasureError as exc:
                    raise MonitorError(str(exc)) from None
                if kind == "block":
                    daily_parts[name].append(basket_daily(returns, weights, s, e, what))
            monthly.at[end, column] = growth - 1
    empty = pd.Series(dtype="float64", index=pd.DatetimeIndex([]))
    weekly = pd.DataFrame({f"block {b}": to_weekly(pd.concat(parts)) if parts else empty for b, parts in daily_parts.items()})
    last = ends[-1] if ends else first
    weekly = weekly.loc[(weekly.index - pd.Timedelta(days=7) >= first) & (weekly.index <= last)]  # complete weeks only
    return monthly, weekly


def backtest_basis(cfg: Config, md, model: ModelResult, month_ends: pd.DatetimeIndex,
                   pies: list[str]) -> tuple[pd.DataFrame, pd.DataFrame]:
    """The same series for today's selection over the whole history (the backtest and the risk stage)."""
    rs = risk_series(cfg, model, md.returns_total, md.fx, md.real_yield)
    blocks = monthly_returns(rs.block_daily, month_ends).rename(columns=lambda b: f"block {b}")
    latest = cfg.portfolio.latest
    pie_monthly = monthly_returns(model.pie_returns, month_ends)
    parts = [blocks]
    for pie in pies:
        if pie not in latest.pies:
            continue
        parts.append(pie_monthly[pie].rename(f"pie {pie}"))
        bench = latest.pies[pie].benchmark
        components = monthly_returns(md.returns_total[list(bench)], month_ends)
        parts.append((components * pd.Series(bench)).sum(axis=1, min_count=len(bench))
                     .where(components.notna().all(axis=1)).rename(f"benchmark {pie}"))
    weekly = rs.block_weekly.rename(columns=lambda b: f"block {b}")
    return pd.concat(parts, axis=1), weekly


def monthly_data(cfg: Config, md, model: ModelResult) -> MonthlyData:
    """The signals' inputs from the market data of a run and its model portfolio."""
    max_stale = cfg.analysis["data_checks"]["max_stale_days"]
    returns = md.returns_total
    month_ends = complete_month_ends(returns.index.min(), md.as_of)
    if month_ends.empty:
        raise MonitorError(f"no complete calendar month in the market data up to {md.as_of}")
    pies = sorted({p for v in cfg.portfolio.versions for p in v.pies})

    real_yield = at_month_ends(md.real_yield, month_ends, max_stale)
    infl = inflation(md.hicp, month_ends)
    estr = at_month_ends(md.estr, month_ends, max_stale)
    levels = pd.DataFrame({"us_real_yield": real_yield, "ea_inflation": infl, "ea_real_rate": estr - infl})
    latest = month_ends[-1]
    causes = {"us_real_yield": "no FRED DFII10 value within the stale limit",
              "ea_inflation": f"no HICP for {latest.to_period('M') - 1}; an older month is never used",
              "ea_real_rate": f"no HICP for {latest.to_period('M') - 1} or no EUR STR value within the stale limit"}
    notes = [f"no {name} at the latest month-end {latest.date()} ({causes[name]}); it stays empty until `portfolio data` "
             "downloads it" for name in levels.columns[levels.loc[latest].isna()]]

    gold = gold_layer(cfg)
    missing = [i for i in MARKET_SERIES + ([gold] if gold else []) if i not in returns.columns]
    if missing:
        raise MonitorError(f"no returns for {missing} in the market data")
    market = monthly_returns(returns[MARKET_SERIES + ([gold] if gold else [])], month_ends)
    usd = at_month_ends(md.fx["USD"], month_ends, max_stale)
    market["USD"] = usd.shift(1) / usd - 1  # holding dollars for a euro investor; the ECB rate is dollars per euro

    versions_monthly, versions_weekly = versions_basis(cfg, returns, month_ends, pies)
    backtest_monthly, backtest_weekly = backtest_basis(cfg, md, model, month_ends, pies)
    return MonthlyData(month_ends=month_ends, levels=levels, market=market,
                       bases={"versions": versions_monthly, "backtest": backtest_monthly},
                       weekly={"versions": versions_weekly, "backtest": backtest_weekly}, gold=gold, pies=pies,
                       notes=notes, pies_by_end={m: frozenset(cfg.portfolio.version_on(m.date()).pies) for m in month_ends
                                                 if m.date() >= cfg.portfolio.versions[0].valid_from})


# ---------------------------------------------------------------------------- one value

def chained(monthly: pd.Series, start: pd.Timestamp, end: pd.Timestamp) -> float:
    """The months after `start` up to `end` chained; empty when one of them is."""
    window = monthly.loc[(monthly.index > start) & (monthly.index <= end)]
    expected = sum(1 for m in pd.date_range(start, end, freq="ME") if m > start)
    if window.empty or len(window) != expected or window.isna().any():
        return np.nan
    return float((1 + window).prod() - 1)


def relative(a: float, b: float) -> float:
    return (1 + a) / (1 + b) - 1


def correlation(weekly: pd.DataFrame, start: pd.Timestamp | None, end: pd.Timestamp) -> float:
    """Correlation of the blocks over the last 52 weeks that end on or before `end` and start after `start`."""
    weeks = weekly[["block A", "block B"]].dropna()
    weeks = weeks.loc[weeks.index <= end]
    if start is not None:
        weeks = weeks.loc[weeks.index - pd.Timedelta(days=7) >= start]
    if len(weeks) < CORRELATION_WEEKS:
        return np.nan
    last = weeks.iloc[-CORRELATION_WEEKS:]
    return float(last["block A"].corr(last["block B"]))


def value(data: MonthlyData, signal: str, window: str, end: pd.Timestamp, start: pd.Timestamp | None,
          basis: str = "versions", pie: str | None = None) -> float:
    """The value of one signal over (start, end]; a level window is the value at `end`.

    `start` is required for the windows `since` and, as the earliest start allowed, for the others; with
    `start=None` a 3 or 12 month window and the 52 weeks simply end at `end`."""
    spec = SIGNALS[signal]
    if window in MONTHS:
        window_start = shift_months(end, MONTHS[window])
        if start is not None and window_start < start:
            return np.nan  # the window reaches back before the thesis (D46, point 3)
    elif window == "since":
        assert start is not None, "the window `since` needs the start of the thesis"
        window_start = start
    else:
        window_start = start

    if spec.kind == "level":
        if end not in data.levels.index:
            return np.nan
        now = data.levels.at[end, signal]
        if window == "level":
            return float(now)
        return float(now - data.levels.at[window_start, signal]) if window_start in data.levels.index else np.nan
    if spec.kind == "correlation":
        return correlation(data.weekly[basis], window_start, end)

    def ret(frame: pd.DataFrame, column: str) -> float:
        return chained(frame[column], window_start, end) if column in frame.columns else np.nan

    m, b = data.market, data.bases[basis]
    if signal == "usd_vs_eur":
        return ret(m, "USD")
    if signal == "commodities_usd":
        return relative(ret(m, COMMODITIES), ret(m, "USD"))
    if signal == "world_equity_usd":
        return relative(ret(m, WORLD), ret(m, "USD"))
    if signal == "em_vs_world":
        return relative(ret(m, EMERGING), ret(m, WORLD))
    if signal == "gold_vs_world":
        return relative(ret(m, data.gold), ret(m, WORLD)) if data.gold else np.nan
    if signal == "block_b_vs_a":
        return relative(ret(b, "block B"), ret(b, "block A"))
    if signal == "pie_vs_benchmark":
        return relative(ret(b, f"pie {pie}"), ret(b, f"benchmark {pie}"))
    raise KeyError(signal)


SIGNAL_COLUMNS = ["month_end", "signal", "pie", "window", "basis", "value", "unit"]


def signal_table(data: MonthlyData) -> pd.DataFrame:
    """Every signal at every month-end over its standard windows (not `since`, which depends on a thesis)."""
    rows = []
    for name, spec in SIGNALS.items():
        bases = ["versions", "backtest"] if spec.portfolio else ["market"]
        subjects = data.pies if spec.needs_pie else [None]
        windows = [w for w in spec.windows if w != "since"]
        for end in data.month_ends:
            for basis in bases:
                for pie in subjects:
                    for window in windows:
                        v = value(data, name, window, end, None, basis if basis != "market" else "versions", pie)
                        if not pd.isna(v):
                            rows.append({"month_end": end, "signal": name, "pie": pie or "", "window": window,
                                         "basis": basis, "value": v, "unit": spec.unit})
    table = pd.DataFrame(rows, columns=SIGNAL_COLUMNS)
    table["month_end"] = pd.to_datetime(table["month_end"])
    table["value"] = table["value"].astype("float64")
    return table
