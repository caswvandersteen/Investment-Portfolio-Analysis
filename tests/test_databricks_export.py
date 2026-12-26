"""The export of the Databricks exercise: public columns only, frozen, and SQL that finds what the original finds."""

import datetime as dt
import importlib.util
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow.parquet as pq
import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("export_market", ROOT / "databricks" / "export_market.py")
em = importlib.util.module_from_spec(spec)
spec.loader.exec_module(em)

END = em.END_DATE


@pytest.fixture
def wide():
    """Made-up returns for three tickers; GRID starts with a proxy. One day after END, as in a real download."""
    days = pd.bdate_range("2025-10-01", "2026-12-01")
    rng = np.random.default_rng(1)
    returns = pd.DataFrame(rng.normal(0, 0.01, (len(days), 3)), index=days, columns=["EIMI", "GRID", "IWDA"])
    returns.iloc[0] = np.nan
    source = pd.DataFrame("actual", index=days, columns=returns.columns).where(returns.notna())
    source.loc["2025-10-02":"2025-10-31", "GRID"] = "proxy"
    return returns, source


@pytest.fixture
def config():
    return pd.DataFrame({"instrument_id": ["EIMI", "GRID", "IWDA", "GOLD"], "isin": ["A", "B", "C", ""], "name": ["a", "b", "c", "d"],
                         "instrument_role": ["benchmark", "holding", "benchmark", "separate_layer"], "asset_class": "equity",
                         "price_currency": "USD", "model": "a pie", "score": "9", "rating": "Buy"})


@pytest.fixture
def frames(wide, config):
    returns = em.build_returns(*wide, END)
    return returns, em.build_instruments(config, set(returns["ticker"]))[0]


def test_only_the_public_columns_are_written(frames, tmp_path):
    paths = em.write_exports(*frames, tmp_path, END)
    assert pq.read_schema(paths[0]).names == ["date", "ticker", "return_eur", "source"]
    assert pq.read_schema(paths[1]).names == ["ticker", "isin", "name", "asset_class", "price_currency"]


def test_the_export_ends_on_the_end_date_and_keeps_every_value(frames, wide, tmp_path):
    path = em.write_exports(*frames, tmp_path, END)[0]
    out = pd.read_parquet(path)
    assert out["date"].max() == END
    back = out.assign(date=pd.to_datetime(out["date"])).pivot(index="date", columns="ticker", values="return_eur")
    expected = wide[0].loc[:pd.Timestamp(END)].dropna(how="all")
    assert (back.to_numpy() == expected.to_numpy()).all()


def test_an_extra_column_stops_the_export(frames, tmp_path):
    returns, instruments = frames
    with pytest.raises(em.ExportError, match="allowed are exactly"):
        em.write_exports(returns.assign(weight=0.1), instruments, tmp_path, END)
    with pytest.raises(em.ExportError, match="allowed are exactly"):
        em.write_exports(returns, instruments.assign(score="9"), tmp_path, END)
    assert list(tmp_path.iterdir()) == []


def test_empty_values_and_wrong_dates_stop_the_export(frames):
    returns, instruments = frames
    with pytest.raises(em.ExportError, match="empty values"):
        em.validate(returns, instruments.assign(isin=["A", "", "C"]), END)
    with pytest.raises(em.ExportError, match="empty values"):
        em.validate(returns.assign(source=returns["source"].where(returns.index != 3)), instruments, END)
    with pytest.raises(em.ExportError, match="the last date"):
        em.validate(returns, instruments, END - dt.timedelta(days=1))


def test_the_market_data_must_run_past_the_end_date(wide):
    returns, source = wide
    with pytest.raises(em.ExportError, match="a later day"):
        em.build_returns(returns.iloc[:-1], source.iloc[:-1], END)


def test_a_return_without_a_source_stops_the_export(wide, config):
    returns, source = wide
    source.loc["2026-03-02", "EIMI"] = None
    long = em.build_returns(returns, source, END)
    instruments, _ = em.build_instruments(config, set(long["ticker"]))
    with pytest.raises(em.ExportError, match="empty values"):
        em.validate(long, instruments, END)


def test_only_the_separate_layer_may_be_left_out(config):
    assert em.build_instruments(config, {"EIMI", "GRID", "IWDA"})[1] == ["GOLD"]
    with pytest.raises(em.ExportError, match="no returns for"):
        em.build_instruments(config, {"EIMI", "IWDA"})
    with pytest.raises(em.ExportError, match="not in instruments.csv"):
        em.build_instruments(config, {"EIMI", "GRID", "IWDA", "XXX"})


def test_an_existing_export_is_never_overwritten(frames, tmp_path):
    path = em.write_exports(*frames, tmp_path, END)[0]
    before = path.read_bytes()
    with pytest.raises(em.ExportError, match="never overwritten"):
        em.write_exports(*frames, tmp_path, END)
    assert path.read_bytes() == before


def test_each_check_finds_exactly_its_own_error(frames, tmp_path):
    em.write_exports(*frames, tmp_path, END)
    checks = em.reference(tmp_path, END)["checks"]  # also stops if the Databricks version differs from the original
    assert [len(checks[v]) for v in em.CHECKS.values()] == [0, 0, 0]
    one = {v: checks[f"{v}_broken"] for v in em.CHECKS.values()}
    assert [len(rows) for rows in one.values()] == [1, 1, 1]
    duplicate, proxy, missing = (rows[0] for rows in one.values())
    assert (duplicate["date"], duplicate["ticker"], duplicate["n_rows"]) == ("2026-11-27", "IWDA", "2")
    assert (proxy["date"], proxy["ticker"]) == ("2026-11-25", "GRID")
    assert (missing["ticker"], missing["last_return_date"], missing["last_date"]) == ("EIMI", "2026-11-27", "2026-11-30")


def test_gold_equals_the_monthly_returns_of_the_thesis_monitor(frames, tmp_path):
    returns = frames[0]
    returns = returns[~((returns["ticker"] == "GRID") & (returns["date"] == "2026-05-05"))]  # an incomplete month
    em.write_exports(returns, frames[1], tmp_path, END)
    con = em.databricks_in_duckdb(tmp_path, END)
    gold = con.execute("SELECT * FROM workspace.portfolio.gold_monthly_returns").df()
    con.close()
    actual = gold.assign(month_end=pd.to_datetime(gold["month_end"])).pivot(index="month_end", columns="ticker", values="return_eur")
    daily = returns.pivot(index="date", columns="ticker", values="return_eur")
    ends = em.signals.complete_month_ends(daily.index.min(), END + dt.timedelta(days=1))
    expected = em.signals.monthly_returns(daily, ends)
    assert np.isnan(expected.loc["2026-05-31", "GRID"]) and expected.iloc[0].isna().all()
    assert (actual.isna().to_numpy() == expected.isna().to_numpy()).all()
    assert np.nanmax(np.abs(actual.to_numpy() - expected.to_numpy())) <= 1e-12


def test_the_signal_is_the_product_of_the_days_of_twelve_months(frames):
    returns = frames[0]
    year = returns[(returns["date"] > "2025-11-30") & (returns["date"] <= "2026-11-30")]
    growth = {t: float(np.prod(1 + year.loc[year["ticker"] == t, "return_eur"].to_numpy())) for t in ["EIMI", "IWDA"]}
    out = em.signal_values(returns, END)
    assert out["em_vs_world_12m"] == pytest.approx(growth["EIMI"] / growth["IWDA"] - 1, rel=0, abs=1e-12)
    assert list(out["monthly"]["EIMI"])[0] == "2025-12-31" and len(out["monthly"]["EIMI"]) == 12


def test_the_checks_on_the_broken_table_are_the_checks_on_the_silver_table():
    good, broken = ((em.SQL_DIR / n).read_text(encoding="utf-8") for n in ["04_checks.sql", "05_checks_broken.sql"])
    start = "-- check 01"
    assert broken[broken.index(start):].replace("_broken", "") == good[good.index(start):]


def test_check_05_finds_an_instrument_without_any_return(frames, tmp_path):
    em.write_exports(*frames, tmp_path, END)
    con = em.databricks_in_duckdb(tmp_path, END)
    con.execute("INSERT INTO workspace.portfolio.silver_instruments VALUES ('XXX', 'X', 'x', 'equity', 'USD')")
    rows = con.execute("SELECT ticker, n_returns FROM workspace.portfolio.check_05_every_instrument_has_returns").fetchall()
    con.close()
    assert rows == [("XXX", 0)]


def test_a_total_loss_or_a_double_row_stops_the_export(frames):
    returns, instruments = frames
    with pytest.raises(em.ExportError, match="-100%"):
        em.validate(returns.assign(return_eur=returns["return_eur"].where(returns.index != 5, -1.0)), instruments, END)
    with pytest.raises(em.ExportError, match="appears twice"):
        em.validate(pd.concat([returns, returns.tail(1)], ignore_index=True), instruments, END)


def test_the_files_hold_no_extra_metadata(frames, tmp_path):
    for path in em.write_exports(*frames, tmp_path, END):
        assert pq.read_schema(path).metadata is None
