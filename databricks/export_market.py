"""Export public market data for the Databricks exercise, and compute the local reference values.

A stand-alone exercise, not part of the pipeline: nothing in `portfolio` calls it.
It writes two frozen Parquet files, which are uploaded to Databricks by hand:

- returns_eur_<date>.parquet: the daily total return in EUR per ticker, with its source (actual or proxy);
- instruments_<date>.parquet: public attributes of those tickers.

Privacy: it reads only the processed market data and config/instruments.csv. The
columns come from a fixed list, and a test holds that list. No weight, quantity,
amount, pie, score or rating is exported.

Frozen: an existing export is never overwritten. Yahoo rescales Adj Close after a
dividend, so an export made again after a later download can differ.

    python databricks/export_market.py export    --market-dir <data/processed/market> --out-dir <folder>
    python databricks/export_market.py reference --out-dir <folder>
"""

import argparse
import datetime as dt
import hashlib
import json
from pathlib import Path

import duckdb
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from portfolio_analysis import sql
from portfolio_analysis.monitor import signals

ROOT = Path(__file__).resolve().parents[1]
SQL_DIR = Path(__file__).parent / "sql"
END_DATE = dt.date(2026, 11, 30)  # the last complete month in the download
RETURNS_SCHEMA = pa.schema([("date", pa.date32()), ("ticker", pa.string()), ("return_eur", pa.float64()), ("source", pa.string())])
INSTRUMENTS_SCHEMA = pa.schema([(c, pa.string()) for c in ["ticker", "isin", "name", "asset_class", "price_currency"]])
CHECKS = {  # check in the package -> view in Databricks
    "01_returns_unique": "check_01_returns_unique",
    "03_proxy_only_before_actual": "check_03_proxy_only_before_actual",
    "05_every_instrument_has_returns": "check_05_every_instrument_has_returns",
}


class ExportError(Exception):
    """The data is not what the export expects; nothing is written."""


def file_names(end: dt.date) -> tuple[str, str]:
    return f"returns_eur_{end:%Y%m%d}.parquet", f"instruments_{end:%Y%m%d}.parquet"


def build_returns(returns_total: pd.DataFrame, returns_source: pd.DataFrame, end: dt.date) -> pd.DataFrame:
    """The wide tables of the market-data stage as one long table up to and including `end`, without empty rows."""
    if pd.Timestamp(end) not in returns_total.index or returns_total.index.max() <= pd.Timestamp(end):
        raise ExportError(f"the market data must contain {end} and a later day, so that the close of {end} is final")

    def long(wide: pd.DataFrame, name: str) -> pd.DataFrame:
        out = wide.loc[wide.index <= pd.Timestamp(end)].stack().dropna().rename(name).reset_index()
        out.columns = ["date", "ticker", name]
        return out

    merged = long(returns_total, "return_eur").merge(long(returns_source, "source"), on=["date", "ticker"], how="outer")
    return merged.sort_values(["date", "ticker"], ignore_index=True)


def build_instruments(instruments: pd.DataFrame, tickers: set[str]) -> tuple[pd.DataFrame, list[str]]:
    """Public attributes of the instruments with returns, and the instruments left out.

    Only an instrument of the separate layer (gold) may be left out: it has no market data yet.
    """
    inst = instruments.rename(columns={"instrument_id": "ticker"})
    unknown = sorted(tickers - set(inst["ticker"]))
    if unknown:
        raise ExportError(f"returns for tickers that are not in instruments.csv: {unknown}")
    left_out = inst[~inst["ticker"].isin(tickers)]
    wrong = left_out.loc[left_out["instrument_role"] != "separate_layer", "ticker"].tolist()
    if wrong:
        raise ExportError(f"no returns for {wrong}")
    kept = inst.loc[inst["ticker"].isin(tickers), INSTRUMENTS_SCHEMA.names].sort_values("ticker", ignore_index=True)
    return kept, sorted(left_out["ticker"])


def validate(returns: pd.DataFrame, instruments: pd.DataFrame, end: dt.date) -> None:
    """Stop on an unexpected column, an empty value, an unknown ticker or a date after `end`."""
    for name, frame, schema in [("returns", returns, RETURNS_SCHEMA), ("instruments", instruments, INSTRUMENTS_SCHEMA)]:
        if list(frame.columns) != schema.names:
            raise ExportError(f"{name}: columns {list(frame.columns)}, allowed are exactly {schema.names}")
        empty = frame.isna() | frame.astype(str).eq("")
        if empty.any().any():
            raise ExportError(f"{name}: empty values in {empty.sum()[empty.sum() > 0].to_dict()}")
    if returns["date"].max() != pd.Timestamp(end):
        raise ExportError(f"returns: the last date is {returns['date'].max().date()}, not {end}")
    if returns.duplicated(["date", "ticker"]).any():
        raise ExportError("returns: a (date, ticker) appears twice")
    if (returns["return_eur"] <= -1).any():
        raise ExportError("returns: a return of -100% or lower, which the logarithm in the gold table cannot take")
    if instruments["ticker"].duplicated().any() or set(returns["ticker"]) != set(instruments["ticker"]):
        raise ExportError("the tickers of the two files differ, or a ticker appears twice")


def write_exports(returns: pd.DataFrame, instruments: pd.DataFrame, out_dir: Path, end: dt.date) -> list[Path]:
    validate(returns, instruments, end)
    paths = [out_dir / name for name in file_names(end)]
    existing = [p.name for p in paths if p.exists()]
    if existing:
        raise ExportError(f"{existing} already exist in {out_dir}; an export is frozen and never overwritten")
    out_dir.mkdir(parents=True, exist_ok=True)
    for path, frame, schema in zip(paths, [returns, instruments], [RETURNS_SCHEMA, INSTRUMENTS_SCHEMA]):
        table = pa.Table.from_pandas(frame, preserve_index=False).replace_schema_metadata(None).cast(schema)
        pq.write_table(table, path)
    return paths


# ------------------------------------------------------------------ reference values

def signal_values(returns: pd.DataFrame, end: dt.date) -> dict:
    """em_vs_world over 12 months, with the functions of the thesis monitor on the exported returns."""
    wide = returns.assign(date=pd.to_datetime(returns["date"])).pivot(index="date", columns="ticker", values="return_eur")
    month_ends = signals.complete_month_ends(wide.index.min(), end + dt.timedelta(days=1))
    monthly = signals.monthly_returns(wide, month_ends)
    stop = pd.Timestamp(end)
    start = signals.shift_months(stop, 12)
    year = {t: signals.chained(monthly[t], start, stop) for t in (signals.EMERGING, signals.WORLD)}
    months = monthly.loc[monthly.index > start, list(year)]
    return {
        "monthly": {t: {str(d.date()): float(v) for d, v in months[t].items()} for t in year},
        "return_12m": year,
        "em_vs_world_12m": signals.relative(year[signals.EMERGING], year[signals.WORLD]),
        "complete_ticker_months": int(monthly.notna().sum().sum()),
    }


def original_checks(returns: pd.DataFrame, instruments: pd.DataFrame) -> dict[str, pd.DataFrame]:
    """The checks of the package, unchanged, on the given tables."""
    con = duckdb.connect()
    try:
        con.register("returns", returns)
        con.register("instruments", instruments[["ticker"]])
        return {name: con.execute((Path(sql.__file__).parent / "market" / f"{name}.sql").read_text(encoding="utf-8")).df()
                for name in CHECKS}
    finally:
        con.close()


def databricks_in_duckdb(out_dir: Path, end: dt.date) -> duckdb.DuckDBPyConnection:
    """Run the Databricks SQL files in DuckDB, in an in-memory catalog with the same three-part names.

    Only the reading of the files differs: `read_files` and its metadata column do not exist in DuckDB.
    """
    con = duckdb.connect()
    con.execute("ATTACH ':memory:' AS workspace; CREATE SCHEMA workspace.portfolio")
    text = (SQL_DIR / "01_bronze.sql").read_text(encoding="utf-8")
    for name in file_names(end):
        volume = f"read_files('/Volumes/workspace/portfolio/raw/{name}', format => 'parquet')"
        assert volume in text, f"01_bronze.sql does not read {name} as expected"
        text = text.replace(volume, f"read_parquet('{(out_dir / name).as_posix()}')")
    con.execute(text.replace("_metadata.file_name", "'local'").replace("current_timestamp()", "now()"))
    for name in ["02_silver.sql", "03_gold.sql", "04_checks.sql", "05_checks_broken.sql"]:
        con.execute((SQL_DIR / name).read_text(encoding="utf-8"))
    return con


def reference(out_dir: Path, end: dt.date) -> dict:
    """All reference values, computed from the exported files themselves."""
    paths = [out_dir / name for name in file_names(end)]
    returns, instruments = (pd.read_parquet(p) for p in paths)
    con = databricks_in_duckdb(out_dir, end)
    try:
        broken = con.execute("SELECT * FROM workspace.portfolio.silver_returns_broken").df()
        checks = {}
        for suffix, table in [("", returns), ("_broken", broken)]:
            for name, frame in original_checks(table, instruments).items():
                view = CHECKS[name] + suffix
                ported = con.execute(f"SELECT * FROM workspace.portfolio.{view}").df()
                if frame.astype(str).to_dict("records") != ported.astype(str).to_dict("records"):
                    raise ExportError(f"{view}: the Databricks version does not find the same rows as the original")
                checks[view] = frame.astype(str).to_dict("records")
    finally:
        con.close()
    return {
        "end_date": str(end),
        "sha256": {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in paths},
        "rows": len(returns), "tickers": returns["ticker"].nunique(), "instruments": len(instruments),
        "first_date": str(returns["date"].min()), "last_date": str(returns["date"].max()),
        "source": {k: int(v) for k, v in returns["source"].value_counts().items()},
        "checks": checks, "signal": signal_values(returns, end),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=["export", "reference"])
    parser.add_argument("--market-dir", type=Path)
    parser.add_argument("--out-dir", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "export":
        if args.market_dir is None:
            parser.error("export needs --market-dir")
        returns = build_returns(pd.read_parquet(args.market_dir / "returns_total_eur.parquet"),
                                pd.read_parquet(args.market_dir / "returns_source.parquet"), END_DATE)
        config = pd.read_csv(ROOT / "config" / "instruments.csv", dtype=str, keep_default_na=False)
        instruments, left_out = build_instruments(config, set(returns["ticker"]))
        paths = write_exports(returns, instruments, args.out_dir, END_DATE)
        print(f"left out (separate layer without market data): {left_out}")
        for path in paths:  # what is in the file, not what is in memory
            table = pq.read_table(path)
            print(f"\n{path}: {table.num_rows} rows\n{table.schema.to_string()}\n{table.slice(0, 5).to_pandas().to_string()}")
    else:
        print(json.dumps(reference(args.out_dir, END_DATE), indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
