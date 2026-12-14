"""The price list (build step 5) on a small synthetic configuration with hand-calculated prices.

Instruments: MSFT (USD), RIO (London, in pence), IUSS (valued at its Xetra
listing IUSS.DE in EUR), ASSA B (held on Gettex, which is not on Yahoo, so
priced on Stockholm in SEK; not in the portfolio version), physical gold (the
separate layer, priced per gram by Xetra-Gold in EUR) and three benchmarks. USD = 1.25, GBP = 0.80 and SEK = 11.00 per EUR. MSFT closes at
100 USD and at 110 USD from 27 November.
"""

import datetime as dt
import json
import shutil
from pathlib import Path

import pandas as pd
import pytest
import yaml

from portfolio_analysis.config import ecb_currencies, load_config
from portfolio_analysis.export.pricelist import OTHER_LISTING, PRICE_COLUMNS, build_pricelist, write_pricelist
from portfolio_analysis.live import rules
from portfolio_analysis.live.measure import Market, MeasureError, valuation_symbols

ROOT = Path(__file__).resolve().parents[1]
IDS = ["MSFT", "RIO", "IUSS", "ASSA B", "IWDA", "CMOD", "EIMI", "GOLD"]


@pytest.fixture(scope="module")
def cfg(tmp_path_factory):
    folder = tmp_path_factory.mktemp("config")
    inst = pd.read_csv(ROOT / "config" / "instruments.csv", dtype=str, keep_default_na=False)
    inst = inst[inst["instrument_id"].isin(IDS)]
    inst.to_csv(folder / "instruments.csv", index=False, lineterminator="\n")
    shutil.copy(ROOT / "config" / "analysis.yaml", folder)
    portfolio = {
        "main_benchmark": {"IWDA": 0.5, "CMOD": 0.35, "EIMI": 0.15},
        "versions": [{
            "version": 1, "valid_from": dt.date(2026, 10, 31), "reason": "test",
            "blocks": {"A": ["P1"], "B": ["P2"]},
            "rules": {"pie_band_relative": 0.2, "block_a_range": [0.45, 0.55], "max_position_multiple": 2.0, "min_position_weight": 0.01},
            "pies": {"P1": {"target_weight": 0.6, "benchmark": {"IWDA": 1.0}, "holdings": {"MSFT": 0.5, "RIO": 0.5}},
                     "P2": {"target_weight": 0.4, "benchmark": {"EIMI": 1.0}, "holdings": {"IUSS": 1.0}}},
        }],
    }
    (folder / "portfolio.yaml").write_text(yaml.safe_dump(portfolio, sort_keys=False), encoding="utf-8")
    return load_config(folder)


def market(cfg, downloaded_at="2026-11-30 23:30", end="2026-11-30") -> Market:
    days = pd.bdate_range("2026-10-01", end)
    symbols = valuation_symbols(cfg.instruments)["symbol"]
    close = pd.DataFrame({s: 20.0 for s in symbols}, index=days)
    close["MSFT"], close["RIO.L"], close["IUSS.DE"], close["ASSA-B.ST"] = 100.0, 5000.0, 10.0, 330.0
    close.loc["2026-11-27":, "MSFT"] = 110.0
    fx = pd.DataFrame({c: 1.5 for c in ecb_currencies(cfg.instruments)}, index=days)
    fx["USD"], fx["GBP"], fx["SEK"] = 1.25, 0.80, 11.0
    return Market(close=close, fx=fx, returns_total=pd.DataFrame(index=days),
                  downloaded_at=pd.Timestamp(downloaded_at, tz=rules.TIMEZONE), raw_folder="20261130-2330")


def test_gold_is_listed_as_the_separate_layer(cfg):
    gold = row(build_pricelist(cfg, market(cfg), dt.date(2026, 11, 30)), "GOLD")
    assert gold["pie"] == "Separate layer" and gold["note"] == "price per gram" and gold["role"] == "separate_layer"
    assert gold["symbol"] == "4GLD.DE" and gold["currency"] == "EUR" and gold["price_eur"] == 20.0


def row(pl, instrument_id):
    return pl.prices.set_index("instrument_id").loc[instrument_id]


def test_prices_by_hand(cfg):
    pl = build_pricelist(cfg, market(cfg), dt.date(2026, 11, 30))
    assert list(pl.prices.columns) == PRICE_COLUMNS
    assert list(pl.prices["instrument_id"]) == list(cfg.instruments["instrument_id"]), "the order of instruments.csv"

    msft = row(pl, "MSFT")
    assert (msft["symbol"], msft["currency"], msft["price"], msft["fx_rate"]) == ("MSFT", "USD", 110.0, 1.25)
    assert msft["price_eur"] == pytest.approx(88.0) and msft["pie"] == "P1" and msft["note"] == ""
    rio = row(pl, "RIO")
    assert (rio["currency"], rio["price"], rio["fx_rate"]) == ("GBP", 50.0, 0.80), "pence become pounds"
    assert rio["price_eur"] == pytest.approx(62.5)
    iuss = row(pl, "IUSS")
    assert (iuss["symbol"], iuss["currency"], iuss["price"], iuss["fx_rate"], iuss["price_eur"]) == ("IUSS.DE", "EUR", 10.0, 1.0, 10.0)
    assert iuss["fx_date"] is None and iuss["pie"] == "P2"
    assa = row(pl, "ASSA B")
    assert (assa["symbol"], assa["currency"], assa["price"]) == ("ASSA-B.ST", "SEK", 330.0)
    assert assa["price_eur"] == pytest.approx(30.0)
    assert assa["note"] == OTHER_LISTING and assa["pie"] == "not in version 1"
    assert set(pl.prices.loc[pl.prices["role"] == "benchmark", "pie"]) == {"Benchmark"}
    assert (pl.prices.loc[pl.prices["role"] == "benchmark", "note"] == "").all()
    assert (pl.prices["price_date"] == dt.date(2026, 11, 30)).all()
    used = sorted(set(pl.prices["currency"]) - {"EUR"})
    assert list(pl.fx["currency"]) == used, "only the currencies of the listings priced"
    mkt = market(cfg)
    mkt.fx["CHF"] = float("nan")  # a currency no listing here is priced in: its rate does not matter
    assert list(build_pricelist(cfg, mkt, dt.date(2026, 11, 30)).fx["currency"]) == used
    assert pl.fx.set_index("currency").loc["SEK", "rate"] == 11.0


def test_weekend_date_takes_the_last_trading_day(cfg):
    pl = build_pricelist(cfg, market(cfg), dt.date(2026, 11, 29))  # a Sunday
    assert (pl.prices["price_date"] == dt.date(2026, 11, 27)).all()
    assert (pl.prices["fx_date"].dropna() == dt.date(2026, 11, 27)).all()
    assert row(pl, "MSFT")["price"] == 110.0


def test_download_before_the_close_is_refused(cfg):
    with pytest.raises(MeasureError, match="before 2026-11-30 22:30"):
        build_pricelist(cfg, market(cfg, downloaded_at="2026-11-30 22:29"), dt.date(2026, 11, 30))
    build_pricelist(cfg, market(cfg, downloaded_at="2026-11-30 22:30"), dt.date(2026, 11, 30))


def test_date_after_the_download_is_refused(cfg):
    with pytest.raises(MeasureError, match="before 2026-12-01 22:30"):
        build_pricelist(cfg, market(cfg), dt.date(2026, 12, 1))


def test_old_price_is_refused(cfg):
    mkt = market(cfg)
    mkt.close.loc["2026-11-20":, "RIO.L"] = float("nan")  # 6 business days before 30 November
    with pytest.raises(MeasureError, match=r"price RIO.L \(RIO\).*more than 5 business days"):
        build_pricelist(cfg, mkt, dt.date(2026, 11, 30))
    mkt = market(cfg)
    mkt.fx.loc["2026-11-20":, "SEK"] = float("nan")
    with pytest.raises(MeasureError, match="ECB rate SEK"):
        build_pricelist(cfg, mkt, dt.date(2026, 11, 30))


def test_missing_symbol_or_rate_is_refused(cfg):
    mkt = market(cfg)
    mkt.close = mkt.close.drop(columns="MSFT")
    with pytest.raises(MeasureError, match="MSFT: no prices for MSFT"):
        build_pricelist(cfg, mkt, dt.date(2026, 11, 30))
    mkt = market(cfg)
    mkt.fx = mkt.fx.drop(columns="GBP")
    with pytest.raises(MeasureError, match="no ECB rate for GBP"):
        build_pricelist(cfg, mkt, dt.date(2026, 11, 30))


def test_date_before_the_first_version_is_refused(cfg):
    with pytest.raises(MeasureError, match="No portfolio version is valid on 2026-10-30"):
        build_pricelist(cfg, market(cfg), dt.date(2026, 10, 30))


def test_written_file_reads_back(cfg, tmp_path):
    pl = build_pricelist(cfg, market(cfg), dt.date(2026, 11, 30))
    path = write_pricelist(pl, tmp_path, "output/runs/20261130-233000")
    assert path.name == "2026-11-30.xlsx" and list(tmp_path.iterdir()) == [path], "no temporary file left behind"
    sheets = pd.read_excel(path, sheet_name=None)
    assert list(sheets) == ["Prices", "FX rates", "About"]
    back = sheets["Prices"]
    assert list(back["instrument_id"]) == list(pl.prices["instrument_id"])
    assert back["price"].tolist() == pl.prices["price"].tolist(), "full precision, not the displayed four decimals"
    assert back["price_eur"].tolist() == pl.prices["price_eur"].tolist()
    about = sheets["About"].set_index("item")["value"]
    assert about["market data written by"] == "output/runs/20261130-233000"


def test_a_file_that_cannot_be_replaced_leaves_the_old_one(cfg, tmp_path, monkeypatch):
    import portfolio_analysis.export.pricelist as module
    pl = build_pricelist(cfg, market(cfg), dt.date(2026, 11, 30))
    old = write_pricelist(pl, tmp_path, "run 1")
    before = old.read_bytes()

    def locked(src, dst):  # Excel holds the file open
        raise PermissionError(13, "The process cannot access the file because it is being used by another process")

    monkeypatch.setattr(module.os, "replace", locked)
    with pytest.raises(PermissionError):
        write_pricelist(pl, tmp_path, "run 2")
    assert old.read_bytes() == before and list(tmp_path.iterdir()) == [old], "old file intact, no temporary file left"


def test_download_time_in_another_offset(cfg):
    # 21:45 UTC is 22:45 in Amsterdam in winter: after the close
    build_pricelist(cfg, market(cfg, downloaded_at="2026-11-30 22:45"), dt.date(2026, 11, 30))
    mkt = market(cfg)
    mkt.downloaded_at = pd.Timestamp("2026-11-30 21:45", tz="UTC")
    build_pricelist(cfg, mkt, dt.date(2026, 11, 30))
    mkt.downloaded_at = pd.Timestamp("2026-11-30 21:15", tz="UTC")  # 22:15 in Amsterdam
    with pytest.raises(MeasureError, match="before 2026-11-30 22:30"):
        build_pricelist(cfg, mkt, dt.date(2026, 11, 30))


def test_holiday_on_one_exchange(cfg):
    mkt = market(cfg)
    mkt.close.loc["2026-11-26", "MSFT"] = float("nan")  # Thanksgiving: no US close
    pl = build_pricelist(cfg, mkt, dt.date(2026, 11, 26))
    assert row(pl, "MSFT")["price_date"] == dt.date(2026, 11, 25) and row(pl, "MSFT")["price"] == 100.0
    assert row(pl, "RIO")["price_date"] == dt.date(2026, 11, 26)


def test_command(cfg, tmp_path, monkeypatch, capsys):
    from portfolio_analysis import cli
    from portfolio_analysis.check import CheckResult
    from portfolio_analysis.pipeline import build_series
    monkeypatch.setattr(cli, "run_checks", lambda *a, **k: CheckResult([], cfg))  # the synthetic config is not the real one
    mkt = market(cfg)
    processed = tmp_path / "processed"
    raw = processed / "raw" / "20261130-2330"
    raw.mkdir(parents=True)
    (raw / "download.json").write_text(json.dumps({"downloaded_at": mkt.downloaded_at.isoformat()}), encoding="utf-8")
    m = processed / "market"
    m.mkdir()
    build_series(cfg.instruments).to_parquet(m / "series.parquet", index=False)
    mkt.close.to_parquet(m / "prices_close_local.parquet")
    mkt.fx.to_parquet(m / "fx_ecb.parquet")
    pd.DataFrame(index=mkt.close.index).to_parquet(m / "returns_total_eur.parquet")
    (m / "run.json").write_text(json.dumps({"raw_folder": str(raw), "run": "output/runs/20261130-233000"}), encoding="utf-8")
    args = ["pricelist", "--processed-dir", str(processed), "--output-dir", str(tmp_path / "out"), "--runs-dir", str(tmp_path / "runs")]

    assert cli.main(args + ["--date", "2026-11-30"]) == 0
    out = capsys.readouterr().out
    assert "8 prices; price dates: 2026-11-30 (8)" in out and "another listing than the one held (not on Yahoo): ASSA B\n" in out
    assert "Result: OK" in out and (tmp_path / "out" / "2026-11-30.xlsx").exists()

    assert cli.main(args + ["--date", "2026-12-31"]) == 1
    out = capsys.readouterr().out
    assert "before 2026-12-31 22:30" in out and "No price list was written" in out
    assert not (tmp_path / "out" / "2026-12-31.xlsx").exists()
    manifests = sorted((json.loads(p.read_text(encoding="utf-8")) for p in (tmp_path / "runs").glob("*/manifest.json")), key=lambda m: m["result"])
    assert [m["result"] for m in manifests] == ["failed", "ok"]
    ok = manifests[1]
    assert ok["market_run"] == "output/runs/20261130-233000" and set(ok["market_sha256"]) == {"prices_close_local.parquet", "fx_ecb.parquet"}
