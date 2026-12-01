"""The private inputs of the live measurement in data/raw/live/ (docs/tool_design.md, section 3.5).

- the quantity snapshot quantities_20261127.xlsx: pie, ticker, name, quantity;
- pie_values.xlsx: the values recorded from the Trading 212 app on every
  measurement date (date, item, value_eur, cash_eur, recorded_at).

Every problem raises LiveInputError with a clear message; nothing is guessed.
Messages never contain amounts or quantities.
"""

import datetime as dt
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from ..config import Config
from . import rules


class LiveInputError(Exception):
    """A live input that cannot be used as it is."""


SNAPSHOT_COLUMNS = ["pie", "ticker", "name", "quantity"]
PIE_VALUE_COLUMNS = ["date", "item", "value_eur", "cash_eur", "recorded_at"]


def read_snapshot(path: Path, cfg: Config) -> pd.DataFrame:
    """The quantity snapshot mapped to the instruments: instrument_id, isin, pie, quantity.

    Every row must match an instrument and the pie it has in the portfolio
    version valid at inception, and every holding of that version must be in it.
    """
    path = Path(path)
    if not path.exists():
        raise LiveInputError(f"quantity snapshot not found: {path}")
    snap = pd.read_excel(path, dtype={"pie": str, "ticker": str, "name": str})
    if list(snap.columns) != SNAPSHOT_COLUMNS:
        raise LiveInputError(f"{path.name}: columns must be {SNAPSHOT_COLUMNS}, found {list(snap.columns)}")
    version = cfg.portfolio.version_on(rules.INCEPTION)
    pie_of = {h: p.name for p in version.pies.values() for h in p.holdings}
    inst = cfg.instruments.set_index("instrument_id")

    problems = []
    unknown = sorted(set(snap["ticker"]) - set(inst.index))
    if unknown:
        problems.append(f"tickers that are not an instrument_id in instruments.csv: {unknown}")
    duplicated = sorted(set(snap.loc[snap["ticker"].duplicated(), "ticker"]))
    if duplicated:
        problems.append(f"tickers listed more than once: {duplicated}")
    wrong_pie = [f"{t} ({p}, version {version.version} says {pie_of.get(t)})" for t, p in zip(snap["ticker"], snap["pie"]) if pie_of.get(t) != p]
    if wrong_pie:
        problems.append(f"pie differs from portfolio version {version.version}: {wrong_pie}")
    missing = sorted(set(pie_of) - set(snap["ticker"]))
    if missing:
        problems.append(f"holdings of version {version.version} not in the snapshot: {missing}")
    quantity = pd.to_numeric(snap["quantity"], errors="coerce")
    bad = snap.loc[quantity.isna() | (quantity <= 0), "ticker"].tolist()
    if bad:
        problems.append(f"quantity missing, not a number or not above 0 for: {bad}")
    if problems:
        raise LiveInputError(f"{path.name}: " + "; ".join(problems))
    return pd.DataFrame({
        "instrument_id": snap["ticker"].values,
        "isin": inst.loc[snap["ticker"], "isin"].values,
        "pie": snap["pie"].values,
        "quantity": quantity.astype("float64").values,
    })


@dataclass(frozen=True)
class Recorded:
    """The values recorded from the app on one measurement date."""

    date: dt.date
    recorded_at: pd.Timestamp  # Amsterdam time
    pies: dict[str, tuple[float, float]]  # pie -> (value including its cash, cash inside the pie)
    cash_outside: float
    total: float

    @property
    def cash(self) -> float:
        return sum(cash for _, cash in self.pies.values()) + self.cash_outside


def _as_date(value) -> dt.date:
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    return dt.date.fromisoformat(str(value).strip())


def _as_time(value) -> dt.time:
    if isinstance(value, dt.datetime):
        return value.time()
    if isinstance(value, dt.time):
        return value
    text = str(value).strip()
    return dt.time.fromisoformat(text if len(text) > 5 else text + ":00")


def read_pie_values(path: Path, cfg: Config) -> tuple[dict[dt.date, Recorded], list[str]]:
    """pie_values.xlsx per measurement date, and warnings (recorded outside the window of rules section 2)."""
    path = Path(path)
    if not path.exists():
        raise LiveInputError(f"recorded app values not found: {path}")
    pv = pd.read_excel(path, dtype={"item": str})
    if list(pv.columns) != PIE_VALUE_COLUMNS:
        raise LiveInputError(f"{path.name}: columns must be {PIE_VALUE_COLUMNS}, found {list(pv.columns)}")
    try:
        pv["date"] = pv["date"].map(_as_date)
        pv["recorded_at"] = pv["recorded_at"].map(_as_time)
    except (ValueError, TypeError) as exc:
        raise LiveInputError(f"{path.name}: a date (YYYY-MM-DD) or recorded_at (HH:MM) cannot be read: {exc}") from None
    for col in ["value_eur", "cash_eur"]:
        pv[col] = pd.to_numeric(pv[col], errors="coerce")

    out, warnings = {}, []
    for date, rows in pv.groupby("date"):
        loc = f"{path.name} {date}"
        if not rules.is_month_end(date):
            raise LiveInputError(f"{loc}: not a calendar month-end; app values are recorded on measurement dates only")
        version = cfg.portfolio.version_on(date)
        expected = sorted([*version.pies, rules.CASH_OUTSIDE, rules.TOTAL])
        if sorted(rows["item"]) != expected:
            raise LiveInputError(f"{loc}: items must be exactly {expected} (the pies of version {version.version}), "
                                 f"found {sorted(rows['item'])}")
        if rows["value_eur"].isna().any():
            raise LiveInputError(f"{loc}: value_eur is empty or not a number for {rows.loc[rows['value_eur'].isna(), 'item'].tolist()}")
        times = set(rows["recorded_at"])
        if len(times) != 1:
            raise LiveInputError(f"{loc}: every row of one date must have the same recorded_at")
        recorded_time = times.pop()
        by_item = rows.set_index("item")
        pies = {}
        for pie in version.pies:
            value, cash = by_item.loc[pie, "value_eur"], by_item.loc[pie, "cash_eur"]
            if pd.isna(cash) or not 0 <= cash <= value:
                raise LiveInputError(f"{loc} {pie}: cash_eur must be filled, at least 0 and at most the value of the pie")
            pies[pie] = (float(value), float(cash))
        outside = by_item.loc[rules.CASH_OUTSIDE]
        if outside["value_eur"] < 0 or (pd.notna(outside["cash_eur"]) and abs(outside["cash_eur"] - outside["value_eur"]) > 0.005):
            raise LiveInputError(f"{loc} {rules.CASH_OUTSIDE}: value_eur is the cash outside the pies; "
                                 "cash_eur must be empty or equal to it")
        total = by_item.loc[rules.TOTAL]
        pie_cash = sum(c for _, c in pies.values())
        if pd.notna(total["cash_eur"]) and abs(total["cash_eur"] - (pie_cash + outside["value_eur"])) > 0.01:
            raise LiveInputError(f"{loc} {rules.TOTAL}: cash_eur must be empty or the cash of the pies plus the cash outside them")
        if abs(sum(v for v, _ in pies.values()) + outside["value_eur"] - total["value_eur"]) > 0.01:
            raise LiveInputError(f"{loc}: the six pie values plus the cash outside the pies differ from the total by more than one cent")
        if not rules.RECORDING_WINDOW[0] <= recorded_time <= rules.RECORDING_WINDOW[1]:
            warnings.append(f"{loc}: recorded at {recorded_time:%H:%M}, outside the window of rules section 2 "
                            f"({rules.RECORDING_WINDOW[0]:%H:%M} to {rules.RECORDING_WINDOW[1]:%H:%M} Amsterdam time)")
        out[date] = Recorded(
            date=date,
            recorded_at=pd.Timestamp(dt.datetime.combine(date, recorded_time)).tz_localize(rules.TIMEZONE),
            pies=pies,
            cash_outside=float(outside["value_eur"]),
            total=float(total["value_eur"]),
        )
    return out, warnings


def read_reconciliation_notes(path: Path) -> pd.DataFrame:
    """data/reference/reconciliation_notes.csv: measurement_date, item, difference, cause (content checked by `portfolio check`)."""
    notes = pd.read_csv(path, dtype="str", keep_default_na=False, na_values=[""])
    notes["measurement_date"] = notes["measurement_date"].map(dt.date.fromisoformat)
    notes["difference"] = notes["difference"].astype("float64")
    return notes
