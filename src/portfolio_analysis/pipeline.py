"""Pipeline stages and the run manifest (docs/tool_design.md, section 4).

Build step 2 adds the market-data stage:

    download_market_data   Yahoo, ECB (FX, EUR STR), Eurostat (HICP) and FRED -> data/processed/raw/<YYYYMMDD-HHMM>/
    process_market_data    a raw folder -> checked prices, rates and EUR returns (in memory)
    write_market_data      the results -> data/processed/market/*.parquet
    write_manifest         output/runs/<timestamp>/manifest.json

Build step 4 adds the model, risk and export stages:

    analyse                market data -> model and risk tables and the Power BI tables (in memory)
    write_analysis         -> data/processed/model/*.parquet and output/powerbi/*.parquet

Processing always reads a stored raw folder, also right after a download, so
`portfolio data --offline <YYYYMMDD-HHMM>` gives exactly the result of the original run.
The processing steps are those of notebook 02 in version 1.0; the golden tests
in tests/test_market.py prove that on the frozen baseline.

Two kinds of checks:
- download checks (`download_problems`): is the data complete and recent? They
  run before a download is made final, so a bad download stays partial and can
  simply be repeated, and again on every processing run.
- content checks: price overrides, the Yahoo currency, jump and spike flags,
  SQL checks. A move flagged by the jump or spike check stops the run unless it
  is corrected in data/reference/price_overrides.csv or reviewed as real in
  data/reference/price_flags_reviewed.csv.

Checks flag and stop; they never repair.
"""

import datetime as dt
import json
import platform
import shutil
import subprocess
import sys
import time
import urllib.error
from dataclasses import dataclass, field
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Callable

import pandas as pd

from . import sql
from .check import Collector, Finding
from .config import Config, build_holdings, ecb_currencies, separate_layers
from .data import ecb, eurostat, fred, quality, raw
from .data.eur import apply_overrides, ticker_returns, to_eur
from .export.powerbi import build_added, build_powerbi
from .model.analysis import ModelResult, run_model
from .model.layer_stage import run_layers
from .model.risk_stage import run_risk

ROOT = Path(__file__).resolve().parents[2]
PACKAGES = ["pandas", "numpy", "pyarrow", "yfinance", "duckdb", "pyyaml"]

MARKET_FILES = {
    "series": "series.parquet",
    "close": "prices_close_local.parquet",
    "adj_close": "prices_adj_close_local.parquet",
    "fx": "fx_ecb.parquet",
    "estr": "estr.parquet",
    "hicp": "hicp.parquet",
    "real_yield": "real_yield_us.parquet",
    "returns_total": "returns_total_eur.parquet",
    "returns_price": "returns_price_eur.parquet",
    "returns_source": "returns_source.parquet",
    "coverage": "coverage.parquet",
    "flags": "quality_flags.parquet",
    "gaps": "gaps_after_start.parquet",
}

HICP_NOTE = ("the ECB discontinued this HICP series on 4 February 2026 (Eurostat method change); "
             "real returns end in the last month shown. Since build step 4 a new download takes the HICP from Eurostat")


def _rel(path: Path) -> str:
    path = Path(path).resolve()
    return str(path.relative_to(ROOT) if path.is_relative_to(ROOT) else path).replace("\\", "/")


# ---------------------------------------------------------------------------- series table

def build_series(instruments: pd.DataFrame) -> pd.DataFrame:
    """One row per series to download: the actual series of every instrument, its proxy (notebook 02), and the
    listing actually held where it differs (series "live", used only by the live valuation, build step 3)."""
    actual = pd.DataFrame({
        "ticker": instruments["instrument_id"].values,
        "yahoo_symbol": instruments["price_symbol"].values,
        "currency": instruments["price_currency"].values,
    }).assign(series="actual")
    with_proxy = instruments.dropna(subset=["proxy_symbol"])
    proxy = pd.DataFrame({
        "ticker": with_proxy["instrument_id"].values,
        "yahoo_symbol": with_proxy["proxy_symbol"].values,
        "currency": with_proxy["proxy_currency"].values,
    }).assign(series="proxy")
    with_live = instruments.dropna(subset=["live_symbol"])
    live = pd.DataFrame({
        "ticker": with_live["instrument_id"].values,
        "yahoo_symbol": with_live["live_symbol"].values,
        "currency": with_live["live_currency"].values,
    }).assign(series="live")
    return pd.concat([actual, proxy, live], ignore_index=True).astype("str")


# ---------------------------------------------------------------------------- download checks

@dataclass
class Parsed:
    fx: pd.DataFrame | None = None
    estr: pd.Series | None = None
    hicp: pd.Series | None = None
    real_yield: pd.Series | None = None


def download_problems(cfg: Config, data: raw.RawData, as_of: dt.date) -> tuple[list[tuple[str, str]], Parsed, dict]:
    """Is the downloaded data complete and recent? Returns (problems as (location, message), parsed sources, last dates).

    Everything here can be fixed by downloading again; it runs before a download
    is made final and again on every processing run.
    """
    problems: list[tuple[str, str]] = []
    max_days = cfg.analysis["data_checks"]["max_stale_days"]
    series = build_series(cfg.instruments)
    symbols = sorted(series["yahoo_symbol"].unique())
    parsed, last_dates = Parsed(), {}

    # Yahoo: a column with prices for every symbol, in Close and in Adj Close
    for name, prices in [("Close", data.close), ("Adj Close", data.adj_close)]:
        missing = [s for s in symbols if s not in prices.columns]
        if missing:
            problems.append(("Yahoo download", f"no {name} column for {missing}"))
        empty = [s for s in symbols if s in prices.columns and prices[s].dropna().empty]
        if empty:
            problems.append(("Yahoo download", f"no {name} prices at all for {empty}"))
    usable = [s for s in symbols if s in data.close.columns and not data.close[s].dropna().empty]
    if data.close.dropna(how="all").empty:
        problems.append(("Yahoo download", "no prices at all"))
        return problems, parsed, last_dates
    latest = quality.as_date(data.close.dropna(how="all").index.max())
    last_dates["yahoo"] = str(latest)
    if latest > as_of:
        problems.append(("Yahoo download", f"the latest price is of {latest}, after the download date {as_of}"))
    elif quality.business_days_between(latest, as_of) > max_days:
        problems.append(("Yahoo download", f"the latest price is of {latest}, "
                         f"{quality.business_days_between(latest, as_of)} business days before the download date {as_of}"))
    stale = {s: str(quality.as_date(data.close[s].last_valid_index())) for s in usable
             if quality.business_days_between(quality.as_date(data.close[s].last_valid_index()), latest) > max_days}
    if stale:
        problems.append(("Yahoo download", f"no price in the last {max_days} business days before {latest} for {stale}"))

    # The CSV sources: each must parse and be recent (HICP is monthly; it is checked as a warning in processing)
    parsers = [("ecb_fx", "ECB exchange rates", ecb.parse_fx), ("estr", "EUR STR", ecb.parse_estr),
               ("hicp", "HICP", ecb.parse_hicp), ("fred_dfii10", "FRED DFII10", fred.parse_dfii10)]
    for key, label, parse in parsers:
        try:
            value = parse(data.csv[key])
        except Exception as exc:  # an empty body, an HTML error page, a changed format: reported, never guessed
            problems.append((label, f"the download cannot be read ({type(exc).__name__}: {exc})"))
            continue
        if value.dropna(how="all").empty:
            problems.append((label, "the download has no values"))
            continue
        setattr(parsed, {"ecb_fx": "fx", "fred_dfii10": "real_yield"}.get(key, key), value)

    if parsed.fx is not None:
        needed = ecb_currencies(cfg.instruments)
        missing_fx = [c for c in needed if c not in parsed.fx.columns]
        if missing_fx:
            problems.append(("ECB exchange rates", f"no rates for {missing_fx}"))
        for currency in [c for c in needed if c in parsed.fx.columns]:
            last = quality.as_date(parsed.fx[currency].last_valid_index())
            last_dates.setdefault("ECB exchange rates", str(last))
            last_dates["ECB exchange rates"] = min(last_dates["ECB exchange rates"], str(last))
            if quality.business_days_between(last, latest) > max_days:
                problems.append(("ECB exchange rates", f"the latest {currency} rate is of {last}, "
                                 f"more than {max_days} business days before the latest price ({latest})"))
    for label, value in [("EUR STR", parsed.estr), ("FRED DFII10", parsed.real_yield)]:
        if value is None:
            continue
        last = quality.as_date(value.dropna().index.max())
        last_dates[label] = str(last)
        if quality.business_days_between(last, latest) > max_days:
            problems.append((label, f"the latest value is of {last}, more than {max_days} business days before the latest price ({latest})"))
    if parsed.hicp is not None:
        last_dates["HICP"] = str(parsed.hicp.dropna().index.max())
    return problems, parsed, last_dates


# ---------------------------------------------------------------------------- download

def download_market_data(cfg: Config, raw_root: Path, now: dt.datetime,
                         check_symbol: Callable | None = None, download_prices: Callable | None = None,
                         fetch: Callable[[str], bytes] | None = None, pause: float = 0.5,
                         log: Callable[[str], None] = print) -> Path:
    """Download everything into data/processed/raw/<YYYYMMDD-HHMM>/ and return that folder.

    The label is the local date and time of `now`. The folder is made final
    only when the Yahoo symbol check and the download checks pass. Otherwise
    RawDataError is raised, the files stay in <label>.partial, and the next
    download removes them.
    """
    if check_symbol is None or download_prices is None:
        from .data import yahoo
        check_symbol = check_symbol or yahoo.check_symbol
        download_prices = download_prices or yahoo.download_prices
    fetch = fetch or ecb.fetch
    start = cfg.analysis["backtest"]["start"]
    series = build_series(cfg.instruments)
    symbols = sorted(series["yahoo_symbol"].unique())
    folder = raw.start_download(raw_root, now.strftime(raw.LABEL_FORMAT))
    kept = f"the files stay in {folder} and the next download removes them"

    log(f"Checking {len(symbols)} Yahoo symbols (currency, first date) ...")
    results = []
    for symbol in series["yahoo_symbol"].unique():
        result = check_symbol(symbol, str(start))
        result["yahoo_symbol"] = symbol
        results.append(result)
        time.sleep(pause)
    symbol_check = series.merge(pd.DataFrame(results), on="yahoo_symbol", how="left")
    symbol_check["currency_match"] = symbol_check["yahoo_currency"] == symbol_check["currency"]
    bad = symbol_check[(symbol_check["available"] != True) | ~symbol_check["currency_match"]]  # noqa: E712
    if not bad.empty:
        detail = "; ".join(f"{r.yahoo_symbol} ({r.ticker}): " + (f"Yahoo {r.yahoo_currency}, config {r.currency}"
                           if r.available == True else f"not available ({getattr(r, 'error', '')})")  # noqa: E712
                           for r in bad.itertuples())
        raise raw.RawDataError(f"Yahoo symbol check failed: {detail}. Run `portfolio check --online`; {kept}.")
    symbol_check = symbol_check.drop(columns=[c for c in ["error"] if c in symbol_check])
    symbol_check.astype({"first_date": "datetime64[ns]"}).to_parquet(folder / "yahoo_symbol_check.parquet", index=False)

    try:
        log(f"Downloading daily prices from {start} ...")
        close, adj_close = download_prices(symbols, str(start))
        close.to_parquet(folder / "yahoo_close.parquet")
        adj_close.to_parquet(folder / "yahoo_adj_close.parquet")

        log("Downloading ECB exchange rates and EUR STR, the Eurostat HICP and the FRED real yield ...")
        urls = {
            "ecb_fx": ecb.fx_url(ecb_currencies(cfg.instruments), start),
            "estr": ecb.estr_url(start),
            "hicp": eurostat.hicp_url(start),  # the ECB series ended in December 2025 (Cas, build step 4, E1)
            "fred_dfii10": fred.DFII10_URL,
        }
        for name, url in urls.items():
            raw.save_csv(folder, name, url, fetch(url))
    except (urllib.error.URLError, OSError, KeyError, ValueError) as exc:
        raise raw.RawDataError(f"download failed ({type(exc).__name__}: {exc}); {kept}") from None

    problems, _, _ = download_problems(cfg, raw.load(folder, allow_partial=True), now.date())
    if problems:
        raise raw.RawDataError("the download did not pass the download checks: "
                               + "; ".join(f"{loc}: {msg}" for loc, msg in problems) + f". Try again later; {kept}.")
    return raw.finish_download(folder, {
        "downloaded_at": now.isoformat(timespec="seconds"),
        "backtest_start": start.isoformat(),
        "symbols": symbols,
        "yfinance": _package_version("yfinance"),
    })


# ---------------------------------------------------------------------------- processing

@dataclass
class MarketData:
    raw_folder: Path
    as_of: dt.date
    series: pd.DataFrame
    close: pd.DataFrame | None = None
    adj_close: pd.DataFrame | None = None
    fx: pd.DataFrame | None = None
    estr: pd.Series | None = None
    hicp: pd.Series | None = None
    real_yield: pd.Series | None = None
    returns_total: pd.DataFrame | None = None
    returns_price: pd.DataFrame | None = None
    returns_source: pd.DataFrame | None = None
    coverage: pd.Series | None = None
    flags: pd.DataFrame | None = None
    gaps: pd.Series | None = None
    last_dates: dict = field(default_factory=dict)
    sql_checks: list = field(default_factory=list)
    raw_hashes: dict = field(default_factory=dict)
    findings: list[Finding] = field(default_factory=list)

    @property
    def errors(self) -> list[Finding]:
        return [f for f in self.findings if f.level == "ERROR"]


def read_overrides(path: Path) -> pd.DataFrame:
    """price_overrides.csv as notebook 02 reads it (content is validated by `portfolio check`)."""
    overrides = pd.read_csv(path, parse_dates=["start_date", "end_date"])
    assert set(overrides["action"]) <= {"drop"}, "Only 'drop' overrides are supported"
    return overrides


def read_reviewed_flags(path: Path) -> pd.DataFrame:
    """price_flags_reviewed.csv: flagged moves that were checked and are real (content validated by `portfolio check`)."""
    reviewed = pd.read_csv(path, keep_default_na=False, na_values=[""], dtype="str")
    reviewed["date"] = pd.to_datetime(reviewed["date"])
    reviewed["return"] = reviewed["return"].astype("float64")
    return reviewed


def _long(wide: pd.DataFrame, value_name: str, key: str) -> pd.DataFrame:
    """A wide date x column table in long format without empty rows (notebook 02)."""
    long = wide.stack().dropna().rename(value_name).reset_index()
    long.columns = ["date", key, value_name]
    return long


def _sample(frame: pd.DataFrame, n: int = 5) -> str:
    rows = frame.head(n).astype(str).to_dict("records")
    more = f" and {len(frame) - n} more" if len(frame) > n else ""
    return "; ".join(", ".join(f"{k}={v}" for k, v in r.items()) for r in rows) + more


def process_market_data(cfg: Config, raw_folder: Path, reference_dir: Path, as_of: dt.date | None = None) -> MarketData:
    """Checked prices, rates and EUR returns from one raw folder.

    `as_of` is the date of the download; the stale-data checks compare the data
    with it. It is read from download.json; only a frozen baseline folder, which
    has no download.json, needs it given (the tests do that).
    """
    data = raw.load(raw_folder)
    as_of = as_of or data.downloaded_on
    if as_of is None:
        raise raw.RawDataError(f"{raw_folder} has no download.json, so its download date is unknown")
    a, inst = cfg.analysis, cfg.instruments
    checks = a["data_checks"]
    start = pd.Timestamp(a["backtest"]["start"])
    out = Collector()
    series = build_series(inst)
    md = MarketData(raw_folder=Path(raw_folder), as_of=as_of, series=series, raw_hashes=data.hashes, findings=out.findings)
    yahoo_symbols = sorted(series["yahoo_symbol"].unique())

    if data.backtest_start is not None and data.backtest_start != a["backtest"]["start"]:
        out.error("Raw download", f"downloaded from {data.backtest_start}, but the backtest start in analysis.yaml is "
                                  f"{a['backtest']['start']}; download again")

    # Yahoo symbol check stored with the download: available, and quoted in the configured currency
    sc = data.symbol_check.drop_duplicates("yahoo_symbol").set_index("yahoo_symbol")
    for symbol, currency in series.drop_duplicates("yahoo_symbol")[["yahoo_symbol", "currency"]].itertuples(index=False):
        loc = f"Yahoo {symbol}"
        if symbol not in sc.index:
            out.error(loc, "not in the stored symbol check of this download; download again")
        elif not bool(sc.loc[symbol, "available"]):
            out.error(loc, "was not available on Yahoo when downloaded")
        elif sc.loc[symbol, "yahoo_currency"] != currency:
            out.error(loc, f"Yahoo quotes it in {sc.loc[symbol, 'yahoo_currency']}, instruments.csv says {currency}")

    # Complete and recent (the same checks a download must pass before it is stored)
    problems, parsed, md.last_dates = download_problems(cfg, data, as_of)
    for location, message in problems:
        out.error(location, message)
    if md.errors:
        return md
    md.fx, md.estr, md.hicp, md.real_yield = parsed.fx, parsed.estr, parsed.hicp, parsed.real_yield
    months = quality.months_between(md.hicp.dropna().index.max(), pd.Period(md.last_dates["yahoo"], freq="M"))
    if months > checks["hicp_max_stale_months"]:
        note = HICP_NOTE if not eurostat.is_eurostat(data.urls.get("hicp", "")) else "Eurostat publishes the HICP about a month after the month ends; check the download"
        out.warn("HICP", f"the latest month is {md.hicp.dropna().index.max()}, {months} months before the latest price; {note}")

    # Price overrides (documented corrections), applied before any calculation
    overrides = read_overrides(Path(reference_dir) / "price_overrides.csv")
    for row in overrides.itertuples(index=False):
        hit = data.close.loc[(data.close.index >= row.start_date) & (data.close.index <= row.end_date), row.yahoo_symbol]
        if hit.dropna().empty:
            out.warn(f"price_overrides.csv {row.yahoo_symbol} {row.start_date.date()}",
                     "matches no downloaded price any more; check whether the correction is still needed")
    close = apply_overrides(data.close, overrides)
    adj_close = apply_overrides(data.adj_close, overrides)

    # The separate layer (D35) may not change the model: a day on which only it has a price would add a day to the
    # calendar of the backtest (with forward-filled prices for everything else). Stopped, never repaired.
    own_days = layer_only_days(close, series, inst)
    if len(own_days):
        out.error("Separate layer", f"the separate layer has prices on days no other series has "
                                    f"({[str(d.date()) for d in own_days[:5]]}); they would add days to the model calendar")

    # EUR conversion, quality flags and returns (notebook 02)
    fx = md.fx
    currency_by_symbol = series.drop_duplicates("yahoo_symbol").set_index("yahoo_symbol")["currency"]
    close_eur = to_eur(close[yahoo_symbols], currency_by_symbol, fx, checks["max_fill_days"])
    adj_close_eur = to_eur(adj_close[yahoo_symbols], currency_by_symbol, fx, checks["max_fill_days"])
    md.flags = _review_flags(adj_close_eur, close_eur, Path(reference_dir), checks, out)

    returns_total, returns_source = ticker_returns(adj_close_eur, series)
    returns_price, _ = ticker_returns(close_eur, series)
    md.close, md.adj_close = close[yahoo_symbols], adj_close[yahoo_symbols]
    md.returns_total, md.returns_price, md.returns_source = returns_total, returns_price, returns_source

    holdings = build_holdings(inst, cfg.portfolio.latest)
    md.coverage = quality.coverage(returns_total, holdings.set_index("ticker")["weight_in_portfolio"]).rename("coverage")
    md.gaps = quality.gaps_after_start(returns_total).rename("days_without_return")
    with_gaps = md.gaps[md.gaps > 0]
    if not with_gaps.empty:
        out.info("Returns", f"days without a return after the series started (they become 0 in the backtest): {with_gaps.to_dict()}")

    # SQL checks (DuckDB) on the long tables
    returns_long = (
        _long(returns_total, "return_total", "ticker")
        .merge(_long(returns_price, "return_price", "ticker"), on=["date", "ticker"], how="left")
        .merge(_long(returns_source, "source", "ticker"), on=["date", "ticker"], how="left")
    )
    md.sql_checks = sql.run_checks("market", {
        "returns": returns_long,
        "fx": _long(fx, "eur_rate", "currency"),
        "instruments": pd.DataFrame({"ticker": inst["instrument_id"].values}),
        "params": pd.DataFrame({"backtest_start": [start]}),
    })
    for check in md.sql_checks:
        if not check.violations.empty:
            out.error(f"SQL check {check.name}", f"{check.description}: {len(check.violations)} rows break it, e.g. {_sample(check.violations)}")
    return md


def layer_only_days(close: pd.DataFrame, series: pd.DataFrame, instruments: pd.DataFrame) -> pd.DatetimeIndex:
    """Days on which only a series of the separate layer (D35) has a price: they would add days to the model calendar."""
    layer_symbols = sorted(set(series.loc[series["ticker"].isin(separate_layers(instruments)), "yahoo_symbol"]))
    if not layer_symbols:
        return pd.DatetimeIndex([])
    others = [s for s in series["yahoo_symbol"].unique() if s not in layer_symbols]
    return close.index[close[others].isna().all(axis=1) & close[layer_symbols].notna().any(axis=1)]


def _review_flags(adj_close_eur: pd.DataFrame, close_eur: pd.DataFrame, reference_dir: Path, checks: dict, out: Collector) -> pd.DataFrame:
    """Jump and spike flags on Adj Close and Close in EUR, each marked reviewed or not.

    An unreviewed flag is an error. So is a reviewed one whose return has changed by
    more than the tolerance: the review was about a different number.
    """
    args = (checks["jump_threshold"], checks["spike_threshold"], checks["spike_reversal_share"])
    flags = pd.concat([
        quality.flag_moves(adj_close_eur.pct_change(fill_method=None), *args).assign(series="adj_close"),
        quality.flag_moves(close_eur.pct_change(fill_method=None), *args).assign(series="close"),
    ], ignore_index=True)
    reviewed = read_reviewed_flags(reference_dir / "price_flags_reviewed.csv")
    keys = dict(zip(zip(reviewed["yahoo_symbol"], reviewed["date"]), reviewed["return"]))
    flags["reviewed"] = [(s, d) in keys for s, d in zip(flags["yahoo_symbol"], flags["date"])]

    for (symbol, date), group in flags.groupby(["yahoo_symbol", "date"], sort=True):
        loc = f"Price {symbol} {pd.Timestamp(date).date()}"
        first = group.sort_values("series").iloc[0]  # adj_close before close
        what = ", ".join(f"{c} in {s} ({r:+.1%}, next day {n:+.1%})"
                         for c, s, r, n in zip(group["check"], group["series"], group["return"], group["next_day"]))
        if not first["reviewed"]:
            out.error(loc, f"flagged: {what}. Check it against a second source; then add a correction to price_overrides.csv "
                           "or, if the move is real, a row to price_flags_reviewed.csv")
        elif abs(keys[(symbol, date)] - first["return"]) > checks["review_return_tolerance"]:
            out.error(loc, f"reviewed as real at {keys[(symbol, date)]:+.2%}, but the data now shows {first['return']:+.2%}; "
                           "review it again and update the return in price_flags_reviewed.csv")
    flagged = set(zip(flags["yahoo_symbol"], flags["date"]))
    processed = set(adj_close_eur.columns)
    for (symbol, date) in keys:
        if symbol in processed and (symbol, date) not in flagged:  # a symbol that is not processed is checked by `portfolio check`
            out.warn(f"price_flags_reviewed.csv {symbol} {pd.Timestamp(date).date()}", "matches no flagged move any more")
    if not flags.empty:
        n = flags.drop_duplicates(["yahoo_symbol", "date"])
        out.info("Quality flags", f"{len(n)} flagged moves, {int(n['reviewed'].sum())} reviewed as real in price_flags_reviewed.csv")
    return flags


# ---------------------------------------------------------------------------- outputs and manifest

# Every output folder is written in two steps: _stage writes file name -> (table, keep index) and run.json to
# <folder>.tmp; _swap then replaces the folder as a whole. So a folder never mixes two runs, and run.json says
# which run its files come from.

@dataclass
class Staged:
    out_dir: Path
    tmp: Path
    hashes: dict[str, str]


class WriteError(OSError):
    """A folder could not be replaced; `outputs` holds the files of the folders that were replaced before it."""

    def __init__(self, message: str, outputs: dict[str, str]):
        super().__init__(message)
        self.outputs = outputs


def _stage(out_dir: Path, frames: dict[str, tuple[pd.DataFrame, bool]], info: dict) -> Staged:
    """Write the files and run.json to <out_dir>.tmp; nothing in out_dir changes yet."""
    out_dir = Path(out_dir)
    tmp, old = out_dir.with_name(out_dir.name + ".tmp"), out_dir.with_name(out_dir.name + ".old")
    for folder in (tmp, old):
        if folder.exists():
            shutil.rmtree(folder)
    tmp.mkdir(parents=True)
    for name, (frame, index) in frames.items():
        frame.to_parquet(tmp / name, index=index)
    (tmp / "run.json").write_text(json.dumps(info, indent=2, ensure_ascii=False), encoding="utf-8")
    return Staged(out_dir, tmp, {name: raw.sha256(tmp / name) for name in [*frames, "run.json"]})


def _swap(staged: list[Staged]) -> dict[str, str]:
    """Replace each folder by its staged copy, in order. A folder that cannot be replaced is restored as it was and
    stops the swap with a WriteError that lists the folders replaced before it."""
    outputs: dict[str, str] = {}
    for s in staged:
        old = s.out_dir.with_name(s.out_dir.name + ".old")
        try:
            if s.out_dir.exists():
                _rename(s.out_dir, old)
            try:
                _rename(s.tmp, s.out_dir)
            except OSError:
                if old.exists():
                    _rename(old, s.out_dir)  # put the previous results back
                raise
        except OSError as exc:
            for rest in staged[staged.index(s):]:
                shutil.rmtree(rest.tmp, ignore_errors=True)
            raise WriteError(f"{s.out_dir} could not be replaced ({exc}); it is unchanged", outputs) from exc
        if old.exists():
            shutil.rmtree(old, ignore_errors=True)  # a leftover is removed by the next run before it writes
        outputs.update({f"{_rel(s.out_dir)}/{name}": h for name, h in s.hashes.items()})
    return outputs


def _rename(source: Path, target: Path, attempts: int = 10, wait: float = 0.5) -> None:
    """Rename a folder; on Windows a virus scanner or file watcher can hold new files for a moment, so retry before giving up."""
    for attempt in range(attempts):
        try:
            source.rename(target)
            return
        except PermissionError:
            if attempt == attempts - 1:
                raise
            time.sleep(wait)


def write_market_data(md: MarketData, out_dir: Path, run_info: dict | None = None) -> dict[str, str]:
    """Write the results to data/processed/market/ for a run without errors; returns file -> SHA-256.

    The files are written to a temporary folder that replaces market/ only when
    every file is written, so market/ never mixes two runs. market/run.json says
    which raw folder and run they come from.
    """
    return _swap([_stage_market(md, out_dir, run_info)])


def _stage_market(md: MarketData, out_dir: Path, run_info: dict | None) -> Staged:
    if md.errors:
        raise ValueError("market data with errors is never written")
    frames = {
        "series": md.series,
        "close": md.close,
        "adj_close": md.adj_close,
        "fx": md.fx,
        "estr": md.estr.rename("estr").to_frame(),
        "hicp": md.hicp.rename("hicp").to_frame(),
        "real_yield": md.real_yield.rename("dfii10").to_frame(),
        "returns_total": md.returns_total,
        "returns_price": md.returns_price,
        "returns_source": md.returns_source,
        "coverage": md.coverage.to_frame(),
        "flags": md.flags,
        "gaps": md.gaps.rename_axis("ticker").reset_index(),
    }
    info = {"raw_folder": _rel(md.raw_folder), "as_of": md.as_of.isoformat(), "last_dates": md.last_dates, **(run_info or {})}
    return _stage(out_dir, {MARKET_FILES[key]: (frame, key not in ("series", "flags", "gaps")) for key, frame in frames.items()}, info)


# ---------------------------------------------------------------------------- model, risk and export (build step 4)

# Tables notebook 04 stored with their date index; every other table is stored without index
INDEXED_TABLES = {"backtest_returns", "pie_returns"}


@dataclass
class Analysis:
    model: ModelResult
    tables: dict[str, pd.DataFrame]  # the 16 tables of notebooks 04 and 05
    extras: dict[str, pd.DataFrame]  # the values those notebooks only displayed (D26)
    powerbi: dict[str, pd.DataFrame]  # the 18 tables of notebook 06 and those added after version 1.0 (D33, D35)
    layers: dict[str, pd.DataFrame] = field(default_factory=dict)  # the separate layer (D35, model/layer_stage.py)


def analyse(cfg: Config, md: MarketData) -> Analysis:
    """Stages 3 to 5 on the market data: model, risk, the separate layer and the Power BI export (in memory).

    The caller decides whether market data with errors may be used; the golden
    tests run this on the frozen baseline, whose price corrections leave one flag open.
    """
    model = run_model(cfg, md.returns_total, md.estr, md.hicp)
    risk_tables, risk_extras = run_risk(cfg, model, md.returns_total, md.fx, md.real_yield)
    layers = run_layers(cfg, model, md.returns_total, md.fx, md.real_yield)
    tables = {**model.tables(), **risk_tables}
    powerbi = {**build_powerbi(cfg, model.tables(), risk_tables), **build_added(risk_extras, layers)}
    return Analysis(model, tables, {**model.extra_tables(), **risk_extras}, powerbi, layers)


def _stage_analysis(analysis: Analysis, model_dir: Path, powerbi_dir: Path, run_info: dict) -> list[Staged]:
    """Power BI first: the folder most likely to be held (by Power BI Desktop) is swapped before any other."""
    model_frames = {f"{name}.parquet": (frame, name in INDEXED_TABLES)
                    for name, frame in {**analysis.tables, **analysis.extras, **analysis.layers}.items()}
    info = {**run_info, "hicp_last": str(analysis.model.hicp_last)}
    return [_stage(powerbi_dir, {f"{name}.parquet": (frame, False) for name, frame in analysis.powerbi.items()}, info),
            _stage(model_dir, model_frames, info)]


def write_analysis(analysis: Analysis, model_dir: Path, powerbi_dir: Path, run_info: dict) -> dict[str, str]:
    """data/processed/model/ (16 tables, the extras and the separate layer) and output/powerbi/ (the 18 tables and those
    added, D33 and D35), each replaced as a whole."""
    return _swap(_stage_analysis(analysis, model_dir, powerbi_dir, run_info))


def write_run(md: MarketData, analysis: Analysis, market_dir: Path, model_dir: Path, powerbi_dir: Path, run_info: dict,
              monitor: dict[str, pd.DataFrame] | None = None, monitor_dir: Path | None = None) -> dict[str, str]:
    """`portfolio run`: all folders are written in full first, then swapped (Power BI, model, monitor, market).

    If a folder cannot be replaced, it and the folders after it stay as they were;
    the WriteError lists what was replaced before it."""
    info = {**run_info, "raw_folder": _rel(md.raw_folder), "as_of": md.as_of.isoformat()}
    staged = _stage_analysis(analysis, model_dir, powerbi_dir, info)
    if monitor is not None:
        assert monitor_dir is not None, "the monitor tables need their folder"
        staged.append(_stage(monitor_dir, {f"{name}.parquet": (frame, False) for name, frame in monitor.items()}, info))
    return _swap([*staged, _stage_market(md, market_dir, run_info)])


def _package_version(name: str) -> str | None:
    try:
        return version(name)
    except PackageNotFoundError:
        return None


def _git(*args: str) -> str:
    try:
        return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=True).stdout.rstrip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def new_run_dir(runs_dir: Path, started: dt.datetime) -> Path:
    """output/runs/<YYYYMMDD-HHMMSS>/, with a suffix if two runs start in the same second."""
    base = Path(runs_dir) / started.strftime("%Y%m%d-%H%M%S")
    run_dir, n = base, 1
    while run_dir.exists():
        n += 1
        run_dir = base.with_name(f"{base.name}-{n}")
    run_dir.mkdir(parents=True)
    return run_dir


def write_manifest(run_dir: Path, command: str, cfg: Config | None, inputs: list[Path], md: MarketData | None,
                   outputs: dict[str, str], started: dt.datetime, findings: list[Finding], extra: dict | None = None) -> Path:
    """<run dir>/manifest.json: what was run, on which code, config and data, with what result."""
    status = _git("status", "--porcelain")
    manifest = {
        "command": command,
        "started": started.isoformat(timespec="seconds"),
        "finished": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        "result": "failed" if any(f.level == "ERROR" for f in findings) else "ok",
        "git_commit": _git("rev-parse", "HEAD"),
        "git_clean": status == "",
        "git_status": status.splitlines(),
        "portfolio_version": cfg.portfolio.latest.version if cfg else None,
        "inputs_sha256": {_rel(p): raw.sha256(p) for p in inputs if Path(p).exists()},
        "python": platform.python_version(),
        "python_executable": sys.executable,
        "packages": {p: _package_version(p) for p in PACKAGES},
        "findings": [{"level": f.level, "location": f.location, "message": f.message} for f in findings],
        "outputs_sha256": outputs,
    }
    if md is not None:
        manifest["raw_folder"] = _rel(md.raw_folder)
        manifest["raw_sha256"] = md.raw_hashes
        manifest["as_of"] = md.as_of.isoformat()
        manifest["last_dates"] = md.last_dates
    manifest.update(extra or {})
    path = Path(run_dir) / "manifest.json"
    path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    return path
