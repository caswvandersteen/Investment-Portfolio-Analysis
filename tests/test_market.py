"""The market-data stage (build step 2).

Golden tests: run on the raw downloads of the frozen baseline
(data/processed/baseline_20261129/raw/), the stage must give exactly what
notebook 02 gave: the same EUR returns, sources, prices, exchange rates and
quality flags. They fail, never skip, when the private baseline is missing.

Unit tests use small synthetic tables and fake downloads; no test uses the network.
"""

import dataclasses
import datetime as dt
import hashlib
import io
import json
import shutil
import sqlite3
import subprocess
from pathlib import Path

import pandas as pd
import pytest

from portfolio_analysis import pipeline, sql
from portfolio_analysis.cli import main
from portfolio_analysis.config import build_holdings, load_config
from portfolio_analysis.data import ecb, fred, quality, raw

ROOT = Path(__file__).resolve().parents[1]
BASELINE = ROOT / "data" / "processed" / "baseline_20261129"
BASELINE_AS_OF = dt.date(2026, 11, 29)  # the day the baseline was downloaded
REFERENCE_DIR = ROOT / "data" / "reference"
OVERRIDES = "data/reference/price_overrides.csv"

# The spikes notebook 02 showed on the baseline (0 jumps): (date, symbol, return, next day), rounded to 6 decimals
NB02_SPIKES = [
    ("2020-03-09", "IKSA.L", -0.158692, 0.085754), ("2020-03-12", "ENB", -0.160573, 0.206041),
    ("2020-03-12", "EOG", -0.156521, 0.083884), ("2020-03-12", "HBM.TO", -0.158185, 0.187668),
    ("2020-03-13", "ENB", 0.206041, -0.121233), ("2020-03-13", "INDO.PA", 0.155556, -0.136490),
    ("2020-03-13", "MSFT", 0.156158, -0.151440), ("2020-03-13", "NXE", 0.151604, -0.178125),
    ("2020-03-13", "SIL", -0.160894, 0.124670), ("2020-03-16", "CB", -0.171687, 0.102684),
    ("2020-03-16", "MSFT", -0.151440, 0.099584), ("2020-03-16", "NVDA", -0.188394, 0.123891),
    ("2020-03-18", "AVGO", -0.154895, 0.172600), ("2020-03-18", "CCJ", -0.156619, 0.111704),
    ("2020-03-18", "FCX", -0.176958, 0.094290), ("2020-03-18", "VRT", -0.228351, 0.228589),
    ("2020-03-23", "LNG", -0.152704, 0.116863), ("2025-01-27", "NVDA", -0.174255, 0.100652),
]


def require_baseline() -> None:
    assert BASELINE.exists(), f"Frozen baseline not found: {BASELINE} (private, never tracked)"


def baseline_overrides() -> bytes:
    """price_overrides.csv exactly as the baseline used it: the current file, or the version in Git at the baseline commit.

    A correction added after the baseline must not change the golden test; its effect is reported separately.
    """
    manifest = json.loads((BASELINE / "manifest.json").read_text(encoding="utf-8"))
    expected = manifest["inputs_sha256"][OVERRIDES]
    candidates = [(ROOT / OVERRIDES).read_bytes()]
    committed = subprocess.run(["git", "show", f"{manifest['git_commit']}:{OVERRIDES}"], cwd=ROOT, capture_output=True, check=False).stdout
    candidates += [committed, committed.replace(b"\n", b"\r\n")]
    for data in candidates:
        if hashlib.sha256(data).hexdigest() == expected:
            return data
    raise AssertionError("price_overrides.csv of the baseline cannot be found (current file and Git differ from the manifest hash)")


@pytest.fixture(scope="module")
def cfg():
    """The configuration as the baseline was made with it: without the live symbols (build step 3) and without the
    separate layer (gold, D35), because the baseline download has neither."""
    full = load_config(ROOT / "config")
    inst = full.instruments[full.instruments["instrument_role"] != "separate_layer"].copy()
    inst[["live_symbol", "live_currency"]] = pd.NA
    return dataclasses.replace(full, instruments=inst.astype({"live_symbol": "str", "live_currency": "str"}))


def test_live_symbols_are_downloaded_as_their_own_series():
    series = pipeline.build_series(load_config(ROOT / "config").instruments)
    live = series[series["series"] == "live"]
    assert len(live) == 9 and set(live["currency"]) == {"EUR"}
    assert live.set_index("ticker").loc["IUSS", "yahoo_symbol"] == "IUSS.DE"


@pytest.fixture(scope="module")
def baseline_reference(tmp_path_factory):
    """data/reference/ with price_overrides.csv as the baseline used it."""
    require_baseline()
    folder = tmp_path_factory.mktemp("reference")
    shutil.copy(REFERENCE_DIR / "price_flags_reviewed.csv", folder)
    (folder / "price_overrides.csv").write_bytes(baseline_overrides())
    return folder


@pytest.fixture(scope="module")
def md(cfg, baseline_reference):
    return pipeline.process_market_data(cfg, BASELINE / "raw", baseline_reference, as_of=BASELINE_AS_OF)


@pytest.fixture(scope="module")
def baseline_db():
    """The SQLite database notebook 02 of version 1.0 wrote, frozen in the baseline and only read here (D32)."""
    require_baseline()
    with sqlite3.connect(BASELINE / "processed" / "portfolio.db") as con:
        tables = {t: pd.read_sql(f"SELECT * FROM {t}", con) for t in ["prices_local", "fx_ecb", "returns_eur"]}
    for t in tables.values():
        t["date"] = pd.to_datetime(t["date"])
    return tables


def long(wide: pd.DataFrame, value: str, key: str) -> pd.DataFrame:
    out = wide.stack().dropna().rename(value).reset_index()
    out.columns = ["date", key, value]
    out["date"] = pd.to_datetime(out["date"]).astype("datetime64[ns]")
    return out.sort_values(["date", key], ignore_index=True)


def same_rows(ours: pd.DataFrame, theirs: pd.DataFrame, keys: list[str]) -> None:
    theirs = theirs[ours.columns].assign(date=lambda d: d["date"].astype("datetime64[ns]")).sort_values(keys, ignore_index=True)
    pd.testing.assert_frame_equal(ours.sort_values(keys, ignore_index=True), theirs, check_exact=True, check_dtype=False)


# ---------------------------------------------------------------------------- golden tests

@pytest.mark.parametrize("name", ["returns_total", "returns_price"])
def test_eur_returns_equal_the_baseline(md, name):
    expected = pd.read_parquet(BASELINE / "processed" / f"{name}_eur.parquet")
    pd.testing.assert_frame_equal(getattr(md, name), expected, check_exact=True)


def test_written_returns_equal_the_baseline(md, tmp_path):
    pipeline.write_market_data(_without_pending_flags(md), tmp_path)
    for name in ["returns_total", "returns_price"]:
        expected = pd.read_parquet(BASELINE / "processed" / f"{name}_eur.parquet")
        pd.testing.assert_frame_equal(pd.read_parquet(tmp_path / f"{name}_eur.parquet"), expected, check_exact=True)


def test_returns_and_sources_equal_the_baseline_database(md, baseline_db):
    ours = (long(md.returns_total, "return_total", "ticker")
            .merge(long(md.returns_price, "return_price", "ticker"), on=["date", "ticker"], how="left")
            .merge(long(md.returns_source, "source", "ticker"), on=["date", "ticker"], how="left"))
    same_rows(ours, baseline_db["returns_eur"], ["date", "ticker"])
    assert set(ours["source"]) == {"actual", "proxy"}


def test_prices_after_overrides_equal_the_baseline_database(md, baseline_db):
    ours = long(md.close, "close", "yahoo_symbol").merge(long(md.adj_close, "adj_close", "yahoo_symbol"), on=["date", "yahoo_symbol"], how="left")
    same_rows(ours, baseline_db["prices_local"], ["date", "yahoo_symbol"])


def test_exchange_rates_equal_the_baseline_database(md, baseline_db):
    same_rows(long(md.fx, "eur_rate", "currency"), baseline_db["fx_ecb"], ["date", "currency"])


def test_quality_flags_equal_notebook_02(md):
    adj = md.flags[md.flags["series"] == "adj_close"]
    assert set(adj["check"]) == {"spike"}, "notebook 02 found no jumps on the baseline"
    ours = [(str(d.date()), s, round(r, 6), round(n, 6)) for d, s, r, n in zip(adj["date"], adj["yahoo_symbol"], adj["return"], adj["next_day"])]
    assert sorted(ours) == sorted(NB02_SPIKES)
    close = md.flags[md.flags["series"] == "close"]
    assert set(zip(close["date"], close["yahoo_symbol"])) == set(zip(adj["date"], adj["yahoo_symbol"])), "Close flags the same moves"


def test_coverage_equals_notebook_02(md):
    holdings = pd.read_parquet(BASELINE / "processed" / "holdings.parquet")
    returns = pd.read_parquet(BASELINE / "processed" / "returns_total_eur.parquet")
    weights = holdings.set_index("ticker")["weight_in_portfolio"]
    expected = returns[weights.index].notna().mul(weights, axis=1).sum(axis=1)
    pd.testing.assert_series_equal(md.coverage, expected.rename("coverage"), check_exact=True)


def test_other_sources_parse_like_notebooks_04_and_05(md):
    """The parsers repeat the notebook lines; the real proof for these series comes in step 4 (performance and risk tables)."""
    data = {n: (BASELINE / "raw" / f"{n}.csv").read_bytes() for n in ["estr", "hicp", "fred_dfii10"]}
    estr_raw = pd.read_csv(io.BytesIO(data["estr"]))
    estr = estr_raw.set_index(pd.to_datetime(estr_raw["TIME_PERIOD"]))["OBS_VALUE"].sort_index()
    hicp_raw = pd.read_csv(io.BytesIO(data["hicp"]))
    hicp = hicp_raw.set_index(pd.PeriodIndex(hicp_raw["TIME_PERIOD"], freq="M"))["OBS_VALUE"].sort_index()
    fred_raw = pd.read_csv(io.BytesIO(data["fred_dfii10"]), na_values=".")
    dfii10 = fred_raw.set_index(pd.to_datetime(fred_raw.iloc[:, 0]))["DFII10"].astype(float)
    pd.testing.assert_series_equal(md.estr, estr, check_exact=True)
    pd.testing.assert_series_equal(md.hicp, hicp, check_exact=True)
    pd.testing.assert_series_equal(md.real_yield, dfii10, check_exact=True)

    nb04 = (BASELINE / "notebooks" / "04_performance.ipynb").read_text(encoding="utf-8")  # the notebooks of version 1.0, as run (D31)
    nb05 = (BASELINE / "notebooks" / "05_risk.ipynb").read_text(encoding="utf-8")
    assert 'estr_raw.set_index(pd.to_datetime(estr_raw[\\"TIME_PERIOD\\"]))[\\"OBS_VALUE\\"].sort_index()' in nb04
    assert 'hicp_raw.set_index(pd.PeriodIndex(hicp_raw[\\"TIME_PERIOD\\"], freq=\\"M\\"))[\\"OBS_VALUE\\"].sort_index()' in nb04
    assert 'fred.set_index(pd.to_datetime(fred.iloc[:, 0]))[\\"DFII10\\"].astype(float)' in nb05


def test_urls_equal_the_baseline_downloads(cfg):
    start = cfg.analysis["backtest"]["start"]
    stored = {n: (BASELINE / "raw" / f"{n}.csv.url").read_text(encoding="utf-8") for n in ["estr", "hicp", "fred_dfii10", "ecb_fx"]}
    assert ecb.estr_url(start) == stored["estr"]
    assert ecb.hicp_url(start) == stored["hicp"]
    assert fred.DFII10_URL == stored["fred_dfii10"]
    # notebook 02 listed the currencies by hand; the tool derives them (sorted), so only the order differs
    assert ecb.fx_url(["USD", "GBP", "CHF", "CAD", "SEK"], start) == stored["ecb_fx"]


def test_baseline_findings(md):
    """On the baseline: every SQL check passes, flags need a review, and HICP is stale (ECB discontinued it)."""
    assert all(c.violations.empty for c in md.sql_checks) and len(md.sql_checks) == 6
    for f in md.errors:
        assert f.location.startswith("Price ") and "flagged" in f.message, f
    assert [f.location for f in md.findings if f.level == "WARN"] == ["HICP"]
    assert md.last_dates == {"yahoo": "2026-11-27", "ECB exchange rates": "2026-11-27", "EUR STR": "2026-11-26",
                             "FRED DFII10": "2026-11-25", "HICP": "2025-12"}
    assert int(md.gaps.sum()) == 0


def test_every_reviewed_flag_is_on_the_baseline(md):
    reviewed = pd.read_csv(REFERENCE_DIR / "price_flags_reviewed.csv")
    reviewed = reviewed[reviewed["yahoo_symbol"].isin(md.close.columns)]  # the live symbols of step 3 are not in the baseline download
    assert len(reviewed) == 17
    flagged = {(s, str(d.date())) for s, d in zip(md.flags["yahoo_symbol"], md.flags["date"])}
    assert set(zip(reviewed["yahoo_symbol"], reviewed["date"])) <= flagged
    for row in reviewed.itertuples():
        f = md.flags[(md.flags["yahoo_symbol"] == row.yahoo_symbol) & (md.flags["date"] == pd.Timestamp(row.date)) & (md.flags["series"] == "adj_close")]
        assert abs(f["return"].iloc[0] - row[3]) < 5e-5, row.yahoo_symbol


@pytest.fixture(scope="module")
def md_current(cfg):
    """The baseline raw data processed with the current data/reference/ files."""
    require_baseline()
    return pipeline.process_market_data(cfg, BASELINE / "raw", REFERENCE_DIR, as_of=BASELINE_AS_OF)


# The corrections added after the baseline (price_overrides.csv, decided by Cas in build step 2) and the
# returns they change: the dropped price is forward-filled, so the move is spread differently over the days
CORRECTED = {"LYXI": ("2020-03-12", "2020-03-16", ["2020-03-13", "2020-03-16"]),
             "IUSS": ("2020-03-13", "2020-03-17", ["2020-03-16", "2020-03-17"])}


def test_current_corrections_change_only_the_corrected_days(md_current):
    """The explained difference from the baseline: only the days around the two dropped prices change."""
    assert not md_current.errors, [str(f) for f in md_current.errors]
    assert [f.location for f in md_current.findings if f.level == "WARN"] == ["HICP"]
    assert not ((md_current.flags["yahoo_symbol"] == "INDO.PA") & (md_current.flags["date"] == pd.Timestamp("2020-03-13"))).any()
    for name in ["returns_total", "returns_price"]:
        base = pd.read_parquet(BASELINE / "processed" / f"{name}_eur.parquet")
        ours = getattr(md_current, name)
        assert ours.index.equals(base.index) and list(ours.columns) == list(base.columns)
        differs = ((ours != base) & ~(ours.isna() & base.isna())).stack()
        changed = {(t, str(d.date())) for d, t in differs[differs].index}
        assert changed == {(t, d) for t, (_, _, days) in CORRECTED.items() for d in days}, name
        for ticker, (start, end, days) in CORRECTED.items():
            window = slice(pd.Timestamp(start) + pd.Timedelta(days=1), pd.Timestamp(end))
            # the return over the window is unchanged; only its split over the days differs
            assert (1 + ours.loc[window, ticker]).prod() == pytest.approx((1 + base.loc[window, ticker]).prod(), abs=1e-12)
        assert ours.loc["2020-03-13", "LYXI"] == 0.0  # INDO.PA is in EUR: the filled price gives exactly 0
        assert ours.loc["2020-03-16", "LYXI"] == pytest.approx(89.805 / 90.0 - 1, abs=1e-6)
        assert not md_current.returns_source.loc["2020-03-12":"2020-03-17", ["LYXI", "IUSS"]].isin(["proxy"]).any().any()


def _without_pending_flags(md: pipeline.MarketData) -> pipeline.MarketData:
    """A copy without the flag error the baseline overrides leave open (INDO.PA), so the writer can be tested."""
    import copy
    clone = copy.copy(md)
    clone.findings = [f for f in md.findings if not (f.level == "ERROR" and f.location.startswith("Price "))]
    return clone


# ---------------------------------------------------------------------------- fake download (no network)

@pytest.fixture
def fake_sources():
    require_baseline()
    close = pd.read_parquet(BASELINE / "raw" / "yahoo_close.parquet")
    adj = pd.read_parquet(BASELINE / "raw" / "yahoo_adj_close.parquet")
    check = pd.read_parquet(BASELINE / "raw" / "yahoo_symbol_check.parquet").drop_duplicates("yahoo_symbol").set_index("yahoo_symbol")
    by_key = {"/EXR/": "ecb_fx", "/EST/": "estr", "/ICP/": "hicp", "prc_hicp_minr": "hicp", "fredgraph": "fred_dfii10"}  # the baseline HICP stands in for Eurostat

    def check_symbol(symbol, start):
        r = check.loc[symbol]
        return {"available": True, "yahoo_currency": r["yahoo_currency"], "first_date": r["first_date"].date(), "n_obs": int(r["n_obs"])}

    def download_prices(symbols, start):
        return close[symbols], adj[symbols]

    def fetch(url):
        name = next(n for k, n in by_key.items() if k in url)
        return (BASELINE / "raw" / f"{name}.csv").read_bytes()

    return {"check_symbol": check_symbol, "download_prices": download_prices, "fetch": fetch, "pause": 0, "log": lambda m: None}


NOW = dt.datetime(2026, 11, 29, 21, 0, tzinfo=dt.timezone(dt.timedelta(hours=1)))


def test_download_stores_everything_and_processes_like_the_baseline(cfg, baseline_reference, fake_sources, tmp_path):
    folder = pipeline.download_market_data(cfg, tmp_path / "raw", NOW, **fake_sources)
    assert folder == tmp_path / "raw" / "20261129-2100"  # local date and time the download started (Cas, B7)
    assert set(raw.REQUIRED_FILES) | {"download.json"} <= {p.name for p in folder.iterdir()}
    info = json.loads((folder / "download.json").read_text(encoding="utf-8"))
    assert info["downloaded_at"].startswith("2026-11-29") and len(info["symbols"]) == 66
    md = pipeline.process_market_data(cfg, folder, baseline_reference)  # as_of from download.json
    assert md.as_of == dt.date(2026, 11, 29)
    expected = pd.read_parquet(BASELINE / "processed" / "returns_total_eur.parquet")
    pd.testing.assert_frame_equal(md.returns_total, expected, check_exact=True)


def test_download_never_overwrites(cfg, fake_sources, tmp_path):
    pipeline.download_market_data(cfg, tmp_path / "raw", NOW, **fake_sources)
    with pytest.raises(raw.RawDataError, match="never overwritten"):
        pipeline.download_market_data(cfg, tmp_path / "raw", NOW, **fake_sources)


def test_failed_symbol_check_stores_nothing(cfg, fake_sources, tmp_path):
    good = fake_sources["check_symbol"]
    fake_sources["check_symbol"] = lambda s, start: {**good(s, start), "yahoo_currency": "GBP"} if s == "MSFT" else good(s, start)
    with pytest.raises(raw.RawDataError, match="MSFT .*Yahoo GBP, config USD"):
        pipeline.download_market_data(cfg, tmp_path / "raw", NOW, **fake_sources)
    assert not (tmp_path / "raw" / "20261129-2100").exists()
    pipeline.download_market_data(cfg, tmp_path / "raw", NOW, **{**fake_sources, "check_symbol": good})  # the partial folder is replaced


@pytest.mark.parametrize("fault, message", [
    ("empty_symbol", "no Close prices at all for ['MSFT']"),
    ("empty_csv", "EUR STR: the download cannot be read"),
    ("network", "download failed (URLError"),
    ("old_data", "business days before the download date 2026-12-31"),
])
def test_bad_download_stays_partial_and_can_be_repeated(cfg, fake_sources, tmp_path, fault, message):
    import urllib.error
    bad, now = dict(fake_sources), NOW
    if fault == "empty_symbol":
        good = fake_sources["download_prices"]
        bad["download_prices"] = lambda s, start: tuple(f.assign(MSFT=float("nan")) for f in good(s, start))
    elif fault in ("empty_csv", "network"):
        def fetch(url):
            if fault == "network":
                raise urllib.error.URLError("no connection")
            return b"" if "/EST/" in url else fake_sources["fetch"](url)
        bad["fetch"] = fetch
    else:
        now = dt.datetime(2026, 12, 31, 21, 0, tzinfo=NOW.tzinfo)
    with pytest.raises(raw.RawDataError, match=message.replace("(", r"\(").replace("[", r"\[").replace("]", r"\]")):
        pipeline.download_market_data(cfg, tmp_path / "raw", now, **bad)
    label = now.strftime(raw.LABEL_FORMAT)
    assert not (tmp_path / "raw" / label).exists() and (tmp_path / "raw" / f"{label}.partial").exists()
    if fault != "old_data":
        later = now + dt.timedelta(minutes=90)  # a new attempt on the same day gets its own folder
        assert pipeline.download_market_data(cfg, tmp_path / "raw", later, **fake_sources) == tmp_path / "raw" / later.strftime(raw.LABEL_FORMAT)
        assert sorted(p.name for p in (tmp_path / "raw").iterdir()) == ["20261129-2230"]  # the failed partial is gone


# ---------------------------------------------------------------------------- changed raw data and reference files

def seal(folder: Path, start: str = "2019-01-01") -> Path:
    """Write download.json for a raw folder a test has changed, as a download would (hashes of the current files)."""
    (folder / "download.json").unlink(missing_ok=True)
    hashes = {p.name: raw.sha256(p) for p in sorted(folder.iterdir()) if p.is_file()}
    info = {"downloaded_at": "2026-11-29T21:00:00+01:00", "backtest_start": start, "files_sha256": hashes}
    (folder / "download.json").write_text(json.dumps(info), encoding="utf-8")
    return folder


@pytest.fixture
def raw_copy(tmp_path):
    """A copy of the baseline raw folder that a test may change; call seal() after changing it."""
    require_baseline()
    shutil.copytree(BASELINE / "raw", tmp_path / "raw")
    return seal(tmp_path / "raw")


def levels(md: pipeline.MarketData, level: str) -> list[str]:
    return [f"{f.location}: {f.message}" for f in md.findings if f.level == level]


def test_unreviewed_flag_is_an_error(cfg, baseline_reference, raw_copy, tmp_path):
    reference = tmp_path / "reference"
    shutil.copytree(baseline_reference, reference)
    path = reference / "price_flags_reviewed.csv"
    path.write_text("".join(line for line in path.read_text(encoding="utf-8").splitlines(keepends=True) if not line.startswith("VRT,")), encoding="utf-8")
    md = pipeline.process_market_data(cfg, raw_copy, reference, as_of=BASELINE_AS_OF)
    assert any(m.startswith("Price VRT 2020-03-18: flagged: spike in adj_close (-22.8%") for m in levels(md, "ERROR"))


def test_review_that_matches_nothing_warns_and_changed_move_is_an_error(cfg, baseline_reference, raw_copy, tmp_path):
    reference = tmp_path / "reference"
    shutil.copytree(baseline_reference, reference)
    path = reference / "price_flags_reviewed.csv"
    text = path.read_text(encoding="utf-8").replace("VRT,2020-03-18,-0.2284", "VRT,2020-03-18,-0.2000")
    path.write_text(text + 'MSFT,2021-06-01,0.2,real,"test"\n', encoding="utf-8")
    md = pipeline.process_market_data(cfg, raw_copy, reference, as_of=BASELINE_AS_OF)
    assert "price_flags_reviewed.csv MSFT 2021-06-01: matches no flagged move any more" in levels(md, "WARN")
    assert any(m.startswith("Price VRT 2020-03-18: reviewed as real at -20.00%, but the data now shows -22.84%") for m in levels(md, "ERROR"))


def test_flag_only_in_close(cfg, baseline_reference, raw_copy):
    close = pd.read_parquet(raw_copy / "yahoo_close.parquet")
    close.loc["2021-06-01", "MSFT"] *= 1.3  # a bad print in Close only; Adj Close is unchanged
    close.to_parquet(raw_copy / "yahoo_close.parquet")
    md = pipeline.process_market_data(cfg, seal(raw_copy), baseline_reference, as_of=BASELINE_AS_OF)
    assert any(m.startswith("Price MSFT 2021-06-01: flagged: spike in close (+") for m in levels(md, "ERROR")), levels(md, "ERROR")
    assert md.flags[(md.flags["yahoo_symbol"] == "MSFT") & (md.flags["date"] == "2021-06-01")]["series"].tolist() == ["close"]


@pytest.mark.parametrize("change, message", [
    ("drop_adj_column", "Yahoo download: no Adj Close column for ['MSFT']"),
    ("empty_adj_with_proxy", "Yahoo download: no Adj Close prices at all for ['SILV.MI']"),
    ("empty_estr", "EUR STR: the download cannot be read (EmptyDataError"),
    ("html_fred", "FRED DFII10: the download cannot be read"),
    ("stale_sek", "ECB exchange rates: the latest SEK rate is of 2026-10-30"),
    ("stale_estr", "EUR STR: the latest value is of 2026-11-02"),
    ("no_sek", "ECB exchange rates: no rates for ['SEK']"),
])
def test_incomplete_or_stale_download_is_an_error(cfg, baseline_reference, raw_copy, change, message):
    if change in ("drop_adj_column", "empty_adj_with_proxy"):
        adj = pd.read_parquet(raw_copy / "yahoo_adj_close.parquet")
        if change == "drop_adj_column":
            adj = adj.drop(columns="MSFT")
        else:
            adj["SILV.MI"] = float("nan")
        adj.to_parquet(raw_copy / "yahoo_adj_close.parquet")
    elif change == "empty_estr":
        (raw_copy / "estr.csv").write_bytes(b"")
    elif change == "html_fred":
        (raw_copy / "fred_dfii10.csv").write_bytes(b"<html><body>Service unavailable</body></html>")
    elif change == "stale_estr":
        estr = pd.read_csv(raw_copy / "estr.csv")
        estr[estr["TIME_PERIOD"] <= "2026-11-02"].to_csv(raw_copy / "estr.csv", index=False)
    elif change in ("stale_sek", "no_sek"):
        fx = pd.read_csv(raw_copy / "ecb_fx.csv")
        drop = (fx["CURRENCY"] == "SEK") & ((change == "no_sek") | (fx["TIME_PERIOD"] >= "2026-11-01"))
        fx[~drop].to_csv(raw_copy / "ecb_fx.csv", index=False)
    md = pipeline.process_market_data(cfg, seal(raw_copy), baseline_reference, as_of=BASELINE_AS_OF)
    assert any(m.startswith(message) for m in levels(md, "ERROR")), levels(md, "ERROR")
    assert md.returns_total is None, "nothing is calculated from an incomplete download"


def test_as_of_before_the_data_is_an_error(cfg, baseline_reference, raw_copy):
    md = pipeline.process_market_data(cfg, raw_copy, baseline_reference, as_of=dt.date(2026, 11, 1))
    assert "Yahoo download: the latest price is of 2026-11-27, after the download date 2026-11-01" in levels(md, "ERROR")


def test_hicp_only_warns(cfg, baseline_reference, raw_copy):
    import dataclasses
    for months, warned in [(11, False), (10, True)]:
        analysis = {**cfg.analysis, "data_checks": {**cfg.analysis["data_checks"], "hicp_max_stale_months": months}}
        md = pipeline.process_market_data(dataclasses.replace(cfg, analysis=analysis), raw_copy, baseline_reference, as_of=BASELINE_AS_OF)
        assert any(f.location == "HICP" and f.level == "WARN" for f in md.findings) == warned
        assert not any(f.location == "HICP" and f.level == "ERROR" for f in md.findings)


def test_raw_file_changed_after_download(cfg, baseline_reference, raw_copy):
    (raw_copy / "estr.csv").write_bytes((raw_copy / "estr.csv").read_bytes() + b"\n")
    with pytest.raises(raw.RawDataError, match=r"\['estr.csv'\] changed since the download"):
        pipeline.process_market_data(cfg, raw_copy, baseline_reference)


def test_backtest_start_differs_from_download(cfg, baseline_reference, raw_copy):
    md = pipeline.process_market_data(cfg, seal(raw_copy, start="2018-01-01"), baseline_reference, as_of=BASELINE_AS_OF)
    assert "Raw download: downloaded from 2018-01-01, but the backtest start in analysis.yaml is 2019-01-01; download again" in levels(md, "ERROR")


def test_override_that_matches_no_price_warns(cfg, baseline_reference, raw_copy, tmp_path):
    reference = tmp_path / "reference"
    shutil.copytree(baseline_reference, reference)
    path = reference / "price_overrides.csv"
    path.write_text(path.read_text(encoding="utf-8").rstrip("\r\n") + '\nMSFT,2020-03-14,2020-03-15,drop,"weekend"\n', encoding="utf-8")
    md = pipeline.process_market_data(cfg, raw_copy, reference, as_of=BASELINE_AS_OF)
    assert "price_overrides.csv MSFT 2020-03-14: matches no downloaded price any more; check whether the correction is still needed" in levels(md, "WARN")


def test_stale_symbol_and_stale_download_are_errors(cfg, baseline_reference, raw_copy):
    close = pd.read_parquet(raw_copy / "yahoo_close.parquet")
    close.loc[close.index > "2026-11-13", "MSFT"] = float("nan")
    close.to_parquet(raw_copy / "yahoo_close.parquet")
    md = pipeline.process_market_data(cfg, seal(raw_copy), baseline_reference, as_of=dt.date(2026, 12, 15))
    errors = levels(md, "ERROR")
    assert any("no price in the last 5 business days before 2026-11-27 for {'MSFT': '2026-11-13'}" in m for m in errors)
    assert any("the latest price is of 2026-11-27, 12 business days before the download date 2026-12-15" in m for m in errors)


def test_wrong_currency_in_symbol_check_is_an_error(cfg, baseline_reference, raw_copy):
    check = pd.read_parquet(raw_copy / "yahoo_symbol_check.parquet")
    check.loc[check["yahoo_symbol"] == "RIO.L", "yahoo_currency"] = "GBP"
    check.to_parquet(raw_copy / "yahoo_symbol_check.parquet", index=False)
    md = pipeline.process_market_data(cfg, seal(raw_copy), baseline_reference, as_of=BASELINE_AS_OF)
    assert levels(md, "ERROR") == ["Yahoo RIO.L: Yahoo quotes it in GBP, instruments.csv says GBp"]
    assert md.returns_total is None


def test_missing_raw_file_and_partial_folder(cfg, baseline_reference, raw_copy, tmp_path):
    (raw_copy / "estr.csv").unlink()
    with pytest.raises(raw.RawDataError, match=r"missing \['estr.csv'\]"):
        pipeline.process_market_data(cfg, raw_copy, baseline_reference, as_of=BASELINE_AS_OF)
    partial = tmp_path / "20261129-2100.partial"
    partial.mkdir()
    with pytest.raises(raw.RawDataError, match="incomplete download"):
        raw.load(partial)


def test_baseline_folder_needs_an_as_of_date(cfg, baseline_reference):
    with pytest.raises(raw.RawDataError, match="no download.json, so its download date is unknown"):
        pipeline.process_market_data(cfg, BASELINE / "raw", baseline_reference)


def test_folder_without_download_json_is_refused(raw_copy):
    (raw_copy / "download.json").unlink()
    with pytest.raises(raw.RawDataError, match="cannot be checked for changes"):
        raw.load(raw_copy)


def test_market_data_with_errors_is_never_written(md, tmp_path):
    # With the baseline overrides, INDO.PA 2020-03-13 is flagged and not reviewed (the current overrides drop it)
    assert [f.location for f in md.errors] == ["Price INDO.PA 2020-03-13"]
    with pytest.raises(ValueError, match="never written"):
        pipeline.write_market_data(md, tmp_path / "market")
    assert not (tmp_path / "market").exists()


def test_market_folder_is_replaced_as_a_whole(md, tmp_path):
    out = tmp_path / "market"
    out.mkdir()
    (out / "left_from_an_old_run.parquet").write_bytes(b"x")
    written = pipeline.write_market_data(_without_pending_flags(md), out, {"run": "test"})
    assert sorted(p.name for p in out.iterdir()) == sorted([*pipeline.MARKET_FILES.values(), "run.json"])
    assert len(written) == len(pipeline.MARKET_FILES) + 1
    assert json.loads((out / "run.json").read_text(encoding="utf-8"))["run"] == "test"
    assert not out.with_name("market.tmp").exists() and not out.with_name("market.old").exists()


# ---------------------------------------------------------------------------- unit tests on synthetic data

def frame(values: dict) -> pd.DataFrame:
    return pd.DataFrame(values, index=pd.bdate_range("2024-01-01", periods=len(next(iter(values.values())))))


def test_flag_moves_rules():
    r = frame({
        "JUMP": [0.0, 0.41, 0.0, 0.0],      # above 40%: jump (and a spike? no: not reversed)
        "EDGE": [0.0, 0.40, -0.40, 0.0],    # exactly 40%: no jump; +40% then -40% undoes all of it: spike
        "SPIKE": [0.0, 0.16, -0.10, 0.0],   # +16% then -10%: |0.16 - 0.10| = 0.06 < 0.08, spike
        "REAL": [0.0, 0.16, -0.07, 0.0],    # +16% then -7%: |0.09| >= 0.08, not a spike
        "SMALL": [0.0, 0.15, -0.15, 0.0],   # exactly 15%: not above the threshold
    })
    flags = quality.flag_moves(r, 0.40, 0.15, 0.5)
    got = {(s, c) for s, c in zip(flags["yahoo_symbol"], flags["check"])}
    assert got == {("JUMP", "jump"), ("EDGE", "spike"), ("SPIKE", "spike")}
    assert list(flags.columns) == quality.FLAG_COLUMNS
    assert quality.flag_moves(frame({"A": [0.0, 0.01]}), 0.4, 0.15, 0.5).empty


def test_business_days_and_gaps():
    assert quality.business_days_between(dt.date(2026, 11, 27), dt.date(2026, 11, 30)) == 1  # Friday to Monday
    assert quality.business_days_between(dt.date(2026, 11, 27), dt.date(2026, 11, 29)) == 1
    gaps = quality.gaps_after_start(frame({"A": [None, 0.1, None, 0.2], "B": [None, None, 0.1, 0.1]}))
    assert gaps.to_dict() == {"A": 1, "B": 0}


def test_parsers():
    fx = ecb.parse_fx(b"KEY,CURRENCY,TIME_PERIOD,OBS_VALUE\nx,USD,2024-01-03,1.09\nx,GBP,2024-01-02,0.86\nx,USD,2024-01-02,1.10\n")
    assert list(fx.columns) == ["GBP", "USD"] and fx.loc["2024-01-02", "USD"] == 1.10 and fx.index.is_monotonic_increasing
    real = fred.parse_dfii10(b"observation_date,DFII10\n2024-01-01,.\n2024-01-02,1.75\n")
    assert real.isna().iloc[0] and real.iloc[1] == 1.75
    hicp = ecb.parse_hicp(b"TIME_PERIOD,OBS_VALUE\n2024-02,120.5\n2024-01,120.0\n")
    assert str(hicp.index[0]) == "2024-01"
    assert ecb.hicp_url(dt.date(2019, 1, 1)).endswith("startPeriod=2018-12")


def test_raw_folder_rules(tmp_path):
    partial = raw.start_download(tmp_path, "20261129-1530")
    with pytest.raises(raw.RawDataError, match="download incomplete"):
        raw.finish_download(partial, {})
    (tmp_path / "20261130-2240").mkdir()
    with pytest.raises(raw.RawDataError, match="never overwritten"):
        raw.start_download(tmp_path, "20261130-2240")
    # a later download on the same day gets its own folder and removes the failed partial one
    raw.start_download(tmp_path, "20261129-2300")
    assert sorted(p.name for p in tmp_path.iterdir()) == ["20261129-2300.partial", "20261130-2240"]


def returns_table(rows):
    return pd.DataFrame(rows, columns=["date", "ticker", "return_total", "return_price", "source"]).assign(date=lambda d: pd.to_datetime(d["date"]))


GOOD = [("2024-01-02", "A", 0.01, 0.01, "proxy"), ("2024-01-03", "A", 0.01, 0.01, "actual"), ("2024-01-03", "B", 0.0, 0.0, "actual")]


@pytest.mark.parametrize("bad_rows, fx_rate, failing", [
    ([], 1.1, set()),
    ([("2024-01-03", "B", 0.0, 0.0, "actual")], 1.1, {"01_returns_unique"}),
    ([("2024-01-04", "A", 0.0, 0.0, "actual"), ("2024-01-04", "B", 0.0, 0.0, "guess")], 1.1, {"02_source_values"}),
    ([("2024-01-04", "A", 0.0, 0.0, "proxy"), ("2024-01-04", "B", 0.0, 0.0, "actual")], 1.1, {"03_proxy_only_before_actual"}),
    ([("2023-12-29", "B", 0.0, 0.0, "actual")], 1.1, {"04_no_return_before_start"}),
    ([("2024-01-04", "A", 0.0, 0.0, "actual")], 1.1, {"05_every_instrument_has_returns"}),
    ([], -1.0, {"06_fx_valid"}),
])
def test_sql_checks(bad_rows, fx_rate, failing):
    tables = {
        "returns": returns_table(GOOD + bad_rows),
        "fx": pd.DataFrame({"date": pd.to_datetime(["2024-01-02"]), "currency": ["USD"], "eur_rate": [fx_rate]}),
        "instruments": pd.DataFrame({"ticker": ["A", "B"]}),
        "params": pd.DataFrame({"backtest_start": [pd.Timestamp("2024-01-01")]}),
    }
    results = sql.run_checks("market", tables)
    assert {r.name for r in results if not r.violations.empty} == failing
    assert all(r.description for r in results)


# ---------------------------------------------------------------------------- command line

def config_without_live(folder: Path) -> Path:
    """A copy of config/ like the configuration the baseline was made with: the live symbols left empty and the
    separate layer (gold, D35) and the theses (D46, which need their Git history) left out."""
    import csv
    shutil.copytree(ROOT / "config", folder, ignore=shutil.ignore_patterns("theses.yaml"))
    path = folder / "instruments.csv"
    rows = list(csv.reader(io.StringIO(path.read_text(encoding="utf-8"), newline="")))
    cols = [rows[0].index("live_symbol"), rows[0].index("live_currency")]
    role = rows[0].index("instrument_role")
    rows = [rows[0]] + [row for row in rows[1:] if row[role] != "separate_layer"]
    for row in rows[1:]:
        for c in cols:
            row[c] = ""
    buf = io.StringIO(newline="")
    csv.writer(buf, lineterminator="\n").writerows(rows)
    path.write_text(buf.getvalue(), encoding="utf-8")
    return folder


def reference_without_live(source: Path, folder: Path) -> Path:
    """A copy of a reference folder without the reviews of live symbols, which a configuration without them rejects."""
    shutil.copytree(source, folder)
    reviewed = pd.read_csv(folder / "price_flags_reviewed.csv", dtype="str", keep_default_na=False)
    live = set(load_config(ROOT / "config").instruments["live_symbol"].dropna())
    reviewed[~reviewed["yahoo_symbol"].isin(live)].to_csv(folder / "price_flags_reviewed.csv", index=False, lineterminator="\n")
    for name in ["reconciliation_notes.csv", "live_corrections.csv"]:
        if not (folder / name).exists():
            shutil.copy(REFERENCE_DIR / name, folder)
    return folder


def test_cli_offline_ok_and_failed(cfg, fake_sources, baseline_reference, tmp_path, capsys):
    pipeline.download_market_data(cfg, tmp_path / "processed" / "raw", NOW, **fake_sources)
    config_dir = config_without_live(tmp_path / "config")
    args = ["data", "--offline", "20261129-2100", "--processed-dir", str(tmp_path / "processed"), "--runs-dir", str(tmp_path / "runs"),
            "--config-dir", str(config_dir)]

    # With the baseline overrides: the INDO.PA flag is neither corrected nor reviewed, so nothing is written
    code = main(args + ["--reference-dir", str(reference_without_live(baseline_reference, tmp_path / "ref_baseline"))])
    out = capsys.readouterr().out
    assert code == 1
    assert "ERROR  Price INDO.PA 2020-03-13: flagged" in out and "Nothing was written" in out
    assert not (tmp_path / "processed" / "market").exists()
    manifest = json.loads(next((tmp_path / "runs").glob("*/manifest.json")).read_text(encoding="utf-8"))
    assert manifest["result"] == "failed" and manifest["outputs_sha256"] == {}
    shutil.rmtree(tmp_path / "runs")

    # With the current reference files (INDO.PA 2020-03-13 dropped): OK, files and manifest written
    assert main(args + ["--reference-dir", str(reference_without_live(REFERENCE_DIR, tmp_path / "ref_current"))]) == 0
    out = capsys.readouterr().out
    assert "Result: OK, 1 warning. Market data written to" in out and "WARN   HICP:" in out
    assert len(list((tmp_path / "processed" / "market").glob("*.parquet"))) == len(pipeline.MARKET_FILES)
    manifest = json.loads(next((tmp_path / "runs").glob("*/manifest.json")).read_text(encoding="utf-8"))
    assert manifest["result"] == "ok" and manifest["as_of"] == "2026-11-29" and manifest["portfolio_version"] == 1
    assert set(manifest["raw_sha256"]) >= set(raw.REQUIRED_FILES)
    assert len(manifest["outputs_sha256"]) == len(pipeline.MARKET_FILES) + 1  # with run.json


def test_cli_offline_folder_not_found_writes_a_manifest(tmp_path, capsys):
    code = main(["data", "--offline", "20200101-0000", "--processed-dir", str(tmp_path), "--runs-dir", str(tmp_path / "runs")])
    assert code == 1 and "raw folder not found" in capsys.readouterr().out
    manifest = json.loads(next((tmp_path / "runs").glob("*/manifest.json")).read_text(encoding="utf-8"))
    assert manifest["result"] == "failed" and manifest["findings"][0]["location"] == "Raw data"


def test_two_runs_in_one_second_get_their_own_folder(tmp_path):
    started = dt.datetime(2026, 11, 29, 21, 0, 0)
    assert pipeline.new_run_dir(tmp_path, started).name == "20261129-210000"
    assert pipeline.new_run_dir(tmp_path, started).name == "20261129-210000-2"


@pytest.mark.parametrize("label", ["2026-11-29", "20261129", "20261129-2500", "20261129-930"])
def test_cli_rejects_a_bad_label(label, capsys):
    with pytest.raises(SystemExit):
        main(["data", "--offline", label])
    assert "is not a raw folder name in the form YYYYMMDD-HHMM" in capsys.readouterr().err
