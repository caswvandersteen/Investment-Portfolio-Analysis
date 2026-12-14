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


def recorded_values(cfg: Config, ledger: Ledger, market: Market, recorded: Recorded, max_stale: int) -> pd.Series:
    """Value in EUR of each position held at the moment the app values were recorded, at the closing prices of the measurement date."""
    date = pd.DatetimeIndex([pd.Timestamp(recorded.date)])
    held = positions(ledger, date, until=recorded.recorded_at).iloc[0]
    held = held[held > 0]
    prices = eur_prices(cfg.instruments, list(held.index), market, date, max_stale).iloc[0]
    return held * prices


def reconstruct(cfg: Config, ledger: Ledger, market: Market, recorded: Recorded, max_stale: int,
                values: pd.Series | None = None) -> Reconstructed:
    """Positions after the transactions before the recording, at the closing prices of the measurement date.

    `values` are those of recorded_values when the caller already has them.
    """
    values = recorded_values(cfg, ledger, market, recorded, max_stale) if values is None else values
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


OUTSIDE_PIES = "Outside pies"
POSITION_WEIGHT_COLUMNS = ["instrument_id", "pie", "value_eur", "weight_in_pie", "target_in_pie", "deviation_in_pie",
                           "weight_in_portfolio", "target_in_portfolio", "deviation_in_portfolio"]


def position_weights(cfg: Config, values: pd.Series, recon: Reconstructed, recorded: Recorded) -> pd.DataFrame:
    """Weight of each position, for the private cockpit only (D43, decided by Cas; not part of the measurement rules).

    On the basis of the pie weights (rules section 4.3): the positions held at
    the moment the app values were recorded, at the closing prices of the
    measurement date. The weight in its pie is the position's value divided by
    the value of all positions in that pie, without the cash inside the pie,
    so that the weights of a pie add up to 1 like its target weights. The
    weight in the portfolio is divided by the reconstructed total, cash
    included, the denominator of the pie weights. A holding of the version
    that is not held shows with value 0; a position held outside the pies of
    the version shows with pie "Outside pies" and target 0.
    """
    version = cfg.portfolio.version_on(recorded.date)
    rows = []
    for pie in version.pies.values():
        in_pie = float(sum(values.get(h, 0.0) for h in pie.holdings))
        for h, target in pie.holdings.items():
            value = float(values.get(h, 0.0))
            rows.append({"instrument_id": h, "pie": pie.name, "value_eur": value,
                         "weight_in_pie": value / in_pie if in_pie else float("nan"), "target_in_pie": target,
                         "weight_in_portfolio": value / recon.total, "target_in_portfolio": target * pie.target_weight})
    in_version = {h for p in version.pies.values() for h in p.holdings}
    for i in sorted(set(values.index) - in_version):
        rows.append({"instrument_id": i, "pie": OUTSIDE_PIES, "value_eur": float(values[i]), "weight_in_pie": float("nan"),
                     "target_in_pie": 0.0, "weight_in_portfolio": float(values[i]) / recon.total, "target_in_portfolio": 0.0})
    out = pd.DataFrame(rows)
    out["deviation_in_pie"] = out["weight_in_pie"] - out["target_in_pie"]
    out["deviation_in_portfolio"] = out["weight_in_portfolio"] - out["target_in_portfolio"]
    out = out[POSITION_WEIGHT_COLUMNS]
    # the same values as the reconstruction: the positions add up to it, and each pie with positions to 1. A failure is
    # a bug that also puts the reconstruction in doubt, so it stops the measurement with a message and a manifest.
    if abs(out["value_eur"].sum() - (recon.total - recon.cash)) > 1e-9 * max(1.0, abs(recon.total)):
        raise MeasureError("position weights: the position values do not add up to the reconstruction (a bug)")
    sums = out[out["pie"] != OUTSIDE_PIES].groupby("pie")["weight_in_pie"].sum(min_count=1).dropna()
    if not ((sums - 1).abs() < 1e-9).all():
        raise MeasureError(f"position weights: the weights in a pie do not add up to 1 (a bug): {sums.to_dict()}")
    return out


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
