"""Comparisons and reconciliation on a measurement date (docs/measurement_rules.md, sections 2 and 4).

- Benchmarks (main and per pie) and the model portfolio are rebalanced to
  their weights at every month-end close (and the model also when a new
  portfolio version starts), from Yahoo Adj Close total returns in EUR.
- Weight per pie: its reconstructed value (positions plus the cash recorded
  inside the pie) divided by the reconstructed total, against target and band.
- Reconciliation: reconstructed against recorded total, pies and cash; a
  difference above the threshold needs a note in reconciliation_notes.csv.
"""

import datetime as dt
from dataclasses import dataclass

import pandas as pd

from ..config import Config, build_holdings
from . import rules
from .inputs import Recorded
from .measure import Ledger, MeasureError, Market, eur_prices, positions


def month_ends(start: dt.date, end: dt.date) -> list[dt.date]:
    """Calendar month-ends after `start` up to `end`, and `end` itself."""
    out = [d.date() for d in pd.date_range(pd.Timestamp(start) + pd.Timedelta(days=1), end, freq="ME")]
    return out if out and out[-1] == end else [*out, end]


def months(start: dt.date, end: dt.date) -> list[tuple[dt.date, dt.date]]:
    """(start, end) of every month of the live record up to `end`; the first starts at inception."""
    ends = month_ends(start, end)
    return list(zip([start, *ends[:-1]], ends))


def basket_return(returns: pd.DataFrame, weights: dict[str, float], start: dt.date, end: dt.date, what: str) -> float:
    """Return of a basket held from the close of `start` to the close of `end` without rebalancing in between."""
    missing = sorted(set(weights) - set(returns.columns))
    if missing:
        raise MeasureError(f"{what}: no returns for {missing} in the market data")
    window = returns.loc[(returns.index > pd.Timestamp(start)) & (returns.index <= pd.Timestamp(end)), list(weights)]
    if window.empty:
        raise MeasureError(f"{what}: no returns between {start} and {end}")
    if pd.Timestamp(end) - window.index.max() > pd.Timedelta(days=7):
        raise MeasureError(f"{what}: the market data ends on {window.index.max().date()}, before {end}")
    empty = window.columns[window.isna().any()].tolist()
    if empty:
        raise MeasureError(f"{what}: missing daily returns for {empty} between {start} and {end}")
    growth = (1 + window).prod() - 1
    return float(sum(w * growth[i] for i, w in weights.items()))


def model_return(cfg: Config, returns: pd.DataFrame, start: dt.date, end: dt.date) -> float:
    """The model portfolio over one month: target weights of the version in force, rebalanced when a version starts."""
    starts = sorted({start, *[v.valid_from for v in cfg.portfolio.versions if start < v.valid_from < end]})
    growth = 1.0
    for s, e in zip(starts, [*starts[1:], end]):
        version = cfg.portfolio.version_on(s)
        weights = build_holdings(cfg.instruments, version).set_index("ticker")["weight_in_portfolio"].to_dict()
        growth *= 1 + basket_return(returns, weights, s, e, f"model portfolio version {version.version}")
    return growth - 1


def chain_months(monthly: dict[tuple[dt.date, dt.date], float], year: int | None = None) -> float:
    growth = 1.0
    for (_, end), r in monthly.items():
        if year is None or end.year == year:
            growth *= 1 + r
    return growth - 1


@dataclass
class PieWeight:
    pie: str
    block: str
    target: float
    weight: float
    low: float
    high: float

    @property
    def deviation(self) -> float:
        return self.weight - self.target

    @property
    def inside_band(self) -> bool:
        return self.low <= self.weight <= self.high


@dataclass
class Reconstructed:
    """The reconstructed portfolio at the moment the app values were recorded."""

    positions_by_pie: dict[str, float]
    positions_outside_pies: float
    cash: float

    @property
    def total(self) -> float:
        return sum(self.positions_by_pie.values()) + self.positions_outside_pies + self.cash


def reconstruct(cfg: Config, ledger: Ledger, market: Market, recorded: Recorded, max_stale: int) -> Reconstructed:
    """Positions after the transactions before the recording, at the closing prices of the measurement date."""
    date = pd.DatetimeIndex([pd.Timestamp(recorded.date)])
    held = positions(ledger, date, until=recorded.recorded_at).iloc[0]
    held = held[held > 0]
    prices = eur_prices(cfg.instruments, list(held.index), market, date, max_stale).iloc[0]
    values = held * prices
    version = cfg.portfolio.version_on(recorded.date)
    pie_of = {h: p.name for p in version.pies.values() for h in p.holdings}
    by_pie = {pie: float(values[[i for i in values.index if pie_of.get(i) == pie]].sum()) for pie in version.pies}
    outside = float(values[[i for i in values.index if i not in pie_of]].sum())
    tx = ledger.transactions
    cash = ledger.opening_cash + float(tx.loc[tx["time"] < recorded.recorded_at, "cash_eur"].sum())
    return Reconstructed(by_pie, outside, cash)


def pie_weights(cfg: Config, recon: Reconstructed, recorded: Recorded) -> tuple[list[PieWeight], float, tuple[float, float]]:
    """Weight per pie (rules section 4.3), the weight of block A and its range."""
    version = cfg.portfolio.version_on(recorded.date)
    band = version.rules["pie_band_relative"]
    block_of = version.block_of()
    out = []
    for pie in version.pies.values():
        value = recon.positions_by_pie[pie.name] + recorded.pies[pie.name][1]
        out.append(PieWeight(pie.name, block_of[pie.name], pie.target_weight, value / recon.total,
                             pie.target_weight * (1 - band), pie.target_weight * (1 + band)))
    block_a = sum(w.weight for w in out if w.block == "A")
    return out, block_a, tuple(version.rules["block_a_range"])


@dataclass
class Reconciliation:
    date: dt.date
    item: str  # Total, Cash or a pie
    difference: float  # reconstructed / recorded - 1; for cash: (reconstructed - recorded) / recorded total
    threshold: float | None
    note: str | None = None

    @property
    def breach(self) -> bool:
        return self.threshold is not None and abs(self.difference) > self.threshold


def reconcile(recon: Reconstructed, recorded: Recorded) -> list[Reconciliation]:
    rows = [Reconciliation(recorded.date, rules.TOTAL, recon.total / recorded.total - 1, rules.RECONCILE_TOTAL)]
    for pie, (value, cash) in recorded.pies.items():
        rows.append(Reconciliation(recorded.date, pie, (recon.positions_by_pie[pie] + cash) / value - 1, rules.RECONCILE_PIE))
    rows.append(Reconciliation(recorded.date, "Cash", (recon.cash - recorded.cash) / recorded.total, None))
    return rows


def apply_notes(rows: list[Reconciliation], notes: pd.DataFrame) -> list[str]:
    """Attach the notes; returns the problems: a breach without a note, or a note about another number."""
    problems = []
    keyed = {(d, i): (diff, cause) for d, i, diff, cause in zip(notes["measurement_date"], notes["item"], notes["difference"], notes["cause"])}
    for row in rows:
        note = keyed.get((row.date, row.item))
        if note is not None:
            if abs(note[0] - row.difference) > rules.NOTE_TOLERANCE:
                problems.append(f"reconciliation_notes.csv {row.date} {row.item}: the note explains a difference of {note[0]:+.2%}, "
                                f"but the difference is now {row.difference:+.2%}; investigate again")
            row.note = note[1]
        elif row.breach:
            problems.append(f"Reconciliation {row.date} {row.item}: reconstructed and recorded differ by {row.difference:+.2%}, "
                            f"more than {row.threshold:.1%}. Investigate it before results are reported (rules section 2) "
                            "and log the cause in data/reference/reconciliation_notes.csv")
    return problems
