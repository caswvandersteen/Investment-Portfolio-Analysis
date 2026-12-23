"""`portfolio refcheck`: config/instruments.csv against the Finance Database (D51).

The Finance Database (JerBouma/FinanceDatabase, MIT) is a public list of
listings with their ISIN, currency and country. The command downloads its
equity and ETF files as a whole, so nothing about the portfolio leaves the
machine, and checks every price, live and proxy symbol of an instrument with
an ISIN:

- the symbol is in the database and not marked delisted (a warning otherwise);
- the symbol belongs to the instrument's ISIN: an ERROR otherwise, as the price
  series would then be that of another instrument. Not for a proxy, which is
  another fund on purpose;
- the currency matches, without case, as the database writes GBP also for a
  listing quoted in pence (a warning otherwise);
- for the price symbol of a share, the country matches, through the English
  names of `display.country_names` (a warning otherwise).

A difference recorded in data/reference/reference_differences.csv for the same
instrument, symbol, field and database value is shown as accepted, with its
reason. A recorded difference that no longer occurs is a warning, so the file
keeps no stale reasons. The database is a second source, not the truth: the
command changes nothing in config/, and a difference is a reason to look, not
to repair.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import time
from dataclasses import dataclass
from importlib import metadata
from pathlib import Path

import pandas as pd

DIFFERENCES_FILE = "reference_differences.csv"
DIFFERENCE_COLUMNS = ["instrument_id", "symbol", "field", "database_value", "reason"]
FIELDS = ("listing", "delisted", "isin", "currency", "country")
NOT_FOUND = "not found"  # the ISIN is in the database on other listings (or the symbol is a proxy)
NOT_FOUND_NOR_ISIN = "not found, nor the ISIN"
DATABASE_COLUMNS = ["symbol", "isin", "currency", "country", "delisted"]
SYMBOL_KINDS = (("price", "price_symbol", "price_currency"), ("live", "live_symbol", "live_currency"),
                ("proxy", "proxy_symbol", "proxy_currency"))
INSTALL_HINT = 'the Finance Database is not installed; run: pip install -e ".[reference]"'


class RefcheckError(Exception):
    """The database or the file of accepted differences cannot be used."""


@dataclass(frozen=True)
class Difference:
    instrument_id: str
    symbol: str
    field: str
    ours: str
    database_value: str
    level: str  # ERROR, WARN or INFO (accepted)
    message: str


def symbols(instruments: pd.DataFrame, country_names: dict[str, str]) -> tuple[pd.DataFrame, list[str]]:
    """One row per symbol to check, and the instruments left out because they have no ISIN (the gold layer)."""
    rows, skipped = [], []
    for _, inst in instruments.iterrows():
        if pd.isna(inst["isin"]):
            skipped.append(inst["instrument_id"])
            continue
        country = None
        if inst["asset_class"] == "equity":
            if inst["country"] not in country_names:
                raise RefcheckError(f"{inst['instrument_id']}: country {inst['country']!r} has no English name in "
                                    "display.country_names of analysis.yaml")
            country = country_names[inst["country"]]
        for kind, symbol_column, currency_column in SYMBOL_KINDS:
            if pd.notna(inst[symbol_column]):
                rows.append({"instrument_id": inst["instrument_id"], "kind": kind, "symbol": inst[symbol_column],
                             "isin": inst["isin"], "currency": inst[currency_column],
                             "country": country if kind == "price" else None})
    return pd.DataFrame(rows, columns=["instrument_id", "kind", "symbol", "isin", "currency", "country"]), skipped


def read_accepted(path: Path, instrument_ids: set[str]) -> pd.DataFrame:
    """The accepted differences; a missing file, a wrong column, an empty value or a duplicate stops the command."""
    if not path.is_file():
        raise RefcheckError(f"{path} not found")
    accepted = pd.read_csv(path, dtype="str", keep_default_na=False)
    if list(accepted.columns) != DIFFERENCE_COLUMNS:
        raise RefcheckError(f"{path.name}: the columns must be {', '.join(DIFFERENCE_COLUMNS)}")
    problems = []
    for i, row in accepted.iterrows():
        where = f"{path.name} row {i + 2}"
        empty = [c for c in DIFFERENCE_COLUMNS if not row[c].strip()]
        if empty:
            problems.append(f"{where}: empty {', '.join(empty)}")
        if row["field"] not in FIELDS:
            problems.append(f"{where}: field {row['field']!r} is not one of {', '.join(FIELDS)}")
        if row["instrument_id"] not in instrument_ids:
            problems.append(f"{where}: instrument {row['instrument_id']!r} is not in instruments.csv")
    duplicated = accepted.duplicated(DIFFERENCE_COLUMNS[:4], keep=False)
    if duplicated.any():
        problems.append(f"{path.name}: the same difference is recorded more than once (rows "
                        f"{', '.join(str(i + 2) for i in accepted.index[duplicated])})")
    if problems:
        raise RefcheckError("; ".join(problems))
    return accepted


def _same(a, b) -> bool:
    return pd.notna(a) and pd.notna(b) and str(a).upper() == str(b).upper()


def compare(checked: pd.DataFrame, database: pd.DataFrame, accepted: pd.DataFrame) -> tuple[list[Difference], pd.DataFrame]:
    """Every difference between the symbols and the database, and one report row per symbol."""
    db = database.set_index("symbol")
    if not db.index.is_unique:
        raise RefcheckError("the database has a symbol more than once")
    keys = {tuple(r[c] for c in DIFFERENCE_COLUMNS[:4]): r["reason"] for _, r in accepted.iterrows()}
    used, found, report = set(), [], []

    def note(row, field, ours, theirs, level, message):
        key = (row["instrument_id"], row["symbol"], field, theirs)
        if key in keys:
            used.add(key)
            found.append(Difference(*key[:3], ours, theirs, "INFO", f"accepted: {keys[key]}"))
        else:
            found.append(Difference(row["instrument_id"], row["symbol"], field, ours, theirs, level, message))

    for _, row in checked.iterrows():
        start = len(found)
        listed = row["symbol"] in db.index
        hit = db.loc[row["symbol"]] if listed else None
        if not listed and row["kind"] == "proxy":  # another fund: the instrument's ISIN says nothing about it
            note(row, "listing", row["symbol"], NOT_FOUND, "WARN", "proxy symbol not in the Finance Database")
        elif not listed:
            others = sorted(database.loc[database["isin"] == row["isin"], "symbol"])
            if others:
                note(row, "listing", row["symbol"], NOT_FOUND, "WARN", f"{row['kind']} symbol not in the Finance Database; "
                     f"the ISIN is in it on {len(others)} other listing(s): {', '.join(others)}")
            else:
                note(row, "listing", row["symbol"], NOT_FOUND_NOR_ISIN, "WARN",
                     f"{row['kind']} symbol not in the Finance Database, nor is the ISIN")
        else:
            if bool(hit["delisted"]):
                note(row, "delisted", row["symbol"], "delisted", "WARN", f"{row['kind']} symbol is marked delisted in the Finance Database")
            if row["kind"] != "proxy":
                theirs = hit["isin"] if pd.notna(hit["isin"]) else "missing"
                if theirs == "missing":
                    note(row, "isin", row["isin"], theirs, "WARN", "the Finance Database has no ISIN for this symbol")
                elif theirs != row["isin"]:
                    note(row, "isin", row["isin"], theirs, "ERROR",
                         f"{row['kind']} symbol belongs to {theirs} in the Finance Database, not to {row['isin']}: "
                         "the price series may be that of another instrument")
            if not _same(row["currency"], hit["currency"]):
                note(row, "currency", row["currency"], str(hit["currency"]), "WARN",
                     f"currency {row['currency']} in instruments.csv, {hit['currency']} in the Finance Database")
            if pd.notna(row["country"]) and not _same(row["country"], hit["country"]):
                note(row, "country", row["country"], str(hit["country"]), "WARN",
                     f"country {row['country']} in instruments.csv, {hit['country']} in the Finance Database")
        levels = {d.level for d in found[start:]}
        result = "error" if "ERROR" in levels else "warning" if "WARN" in levels else "accepted" if levels else "ok"
        checks = ["listing", "currency"] + ([] if row["kind"] == "proxy" else ["isin"]) + (["country"] if pd.notna(row["country"]) else [])
        report.append({"instrument_id": row["instrument_id"], "kind": row["kind"], "symbol": row["symbol"],
                       "checks": ", ".join(checks),
                       "isin": row["isin"], "database_isin": hit["isin"] if listed else None,
                       "currency": row["currency"], "database_currency": hit["currency"] if listed else None,
                       "country": row["country"], "database_country": hit["country"] if listed else None,
                       "result": result})
    for key, reason in keys.items():
        if key not in used:
            found.append(Difference(*key[:3], "", key[3], "WARN",
                                    f"recorded in {DIFFERENCES_FILE} ({reason}), but no longer a difference: remove the row"))
    return found, pd.DataFrame(report)


REQUIRED = {"Equities": ["isin", "currency", "country", "delisted"], "ETFs": ["isin", "currency", "delisted"]}


def database_files(cache_dir: Path, now: float, refresh_seconds: float) -> tuple[list[dict], list[str]]:
    """The cached database files with their ETag and when the package last checked them, and the stale ones.

    The package checks its files on GitHub once a day and, when that fails, quietly uses its older copy; a file
    last checked longer ago than that was not refreshed by this run."""
    files, stale = [], []
    for meta_path in sorted(cache_dir.glob("remote-*.json")):
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        name = str(meta.get("url", "")).rsplit("/", 1)[-1]
        if name not in ("equities.parquet", "etfs.parquet"):
            continue
        checked = float(meta.get("checked", 0))
        files.append({"file": name, "etag": meta.get("etag"),
                      "checked": dt.datetime.fromtimestamp(checked, dt.timezone.utc).isoformat(timespec="seconds")})
        if now - checked > refresh_seconds:
            stale.append(f"{name} was last checked on GitHub at {files[-1]['checked']}: this run used an older copy")
    return files, stale


def load_database() -> tuple[pd.DataFrame, dict]:
    """The equities and ETFs of the Finance Database, delisted ones included, and what was loaded.

    The package downloads its whole files from GitHub (or takes them from its cache in the user's folder); the
    lookup is local. The pin fixes the package, not its data, which comes from the main branch of its repository:
    the returned information names the package version, a hash of the loaded rows and the cached files."""
    try:
        import financedatabase as fd
        from financedatabase import cache_model
    except ImportError:
        raise RefcheckError(INSTALL_HINT) from None
    frames = []
    try:
        loaded = {"Equities": fd.Equities().select(exclude_delisted=False),
                  "ETFs": fd.ETFs().select(exclude_delisted=False)}
    except Exception as exc:  # the package raises several kinds when the download fails and there is no cache
        raise RefcheckError(f"the Finance Database could not be loaded: {exc}") from exc
    for name, frame in loaded.items():
        missing = [c for c in REQUIRED[name] if c not in frame.columns]
        if missing:
            raise RefcheckError(f"the {name} of the Finance Database have no column {', '.join(missing)}")
        frame = frame.reset_index().reindex(columns=DATABASE_COLUMNS)
        if frame["symbol"].isna().any() or frame["delisted"].isna().any():
            raise RefcheckError(f"the {name} of the Finance Database have rows without a symbol or a delisted flag")
        frames.append(frame)
    database = pd.concat(frames, ignore_index=True)
    database["delisted"] = database["delisted"].astype(bool)
    files, stale = database_files(cache_model.get_cache_directory(), time.time(), cache_model.REFRESH_SECONDS)
    info = {"version": metadata.version("financedatabase"),
            "data_sha256": hashlib.sha256(database.to_csv(index=False).encode("utf-8")).hexdigest(),
            "files": files, "stale": stale}
    return database, info
