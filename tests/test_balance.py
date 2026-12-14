"""The local balance sheet (`portfolio balance`, D36 to D38) on synthetic data with hand-calculated results.

The live results on 30 November 2026: MSFT worth 600 (all USD), RIO worth 400
(30% GBP, 70% other developed markets) and cash of 100 at Trading 212 (inside
the financial system, CY). Gold at 100 per gram: a bar product of 2 pieces of
50 g at fineness 0.5 (50 g fine, 5000, in a vault: inside, CH) and a coin of
10 g at fineness 1.0 (10 g fine, 1000, at home: outside, NL). Total 7100.
"""

import datetime as dt
import json

import pandas as pd
import pytest

from portfolio_analysis import cli
from portfolio_analysis.balance import BalanceError, build_balance, read_input, template
from portfolio_analysis.check import CheckResult
from portfolio_analysis.config import looks_like_amount
from portfolio_analysis.pipeline import build_series
from test_pricelist import cfg, market  # noqa: F401  (the synthetic configuration with GOLD)

DATE = dt.date(2026, 11, 30)
METALS = [["GOLD", "Bar", 2, 50, 0.5, "Bank vault", "yes", "CH"],
          ["GOLD", "Coin", 1, 10, 1.0, "Home", "no", "NL"]]
ACCOUNTS = [["Trading 212", "yes", "CY"]]


def write_input(path, metals=METALS, accounts=ACCOUNTS):
    template(path)
    with pd.ExcelWriter(path) as writer:
        pd.DataFrame(metals, columns=["instrument_id", "product", "pieces", "gross_weight_g", "fineness", "custody",
                                      "in_financial_system", "jurisdiction"]).to_excel(writer, sheet_name="precious_metals", index=False)
        pd.DataFrame(accounts, columns=["account", "in_financial_system", "jurisdiction"]).to_excel(writer, sheet_name="accounts", index=False)
    return path


def write_live(folder, date=DATE):
    days = pd.DatetimeIndex([pd.Timestamp("2026-11-27"), pd.Timestamp(date)], name="date")
    values = pd.DataFrame({"MSFT": [590.0, 600.0], "RIO": [390.0, 400.0], "IUSS": [0.0, 0.0]}, index=days)
    daily = pd.DataFrame({"positions": values.sum(axis=1), "cash": [100.0, 100.0]}, index=days)
    daily["total"] = daily["positions"] + daily["cash"]
    out = folder / date.isoformat()
    out.mkdir(parents=True)
    values.to_parquet(out / "values.parquet")
    daily.to_parquet(out / "daily.parquet")
    return folder


def gold_market(cfg):
    mkt = market(cfg)
    mkt.close["4GLD.DE"] = 100.0
    return mkt


@pytest.fixture
def balance(cfg, tmp_path):
    metals, accounts = read_input(write_input(tmp_path / "balance.xlsx"), cfg)
    return build_balance(cfg, DATE, write_live(tmp_path / "live"), gold_market(cfg), metals, accounts)


def view(balance, column):
    return balance.view(column).set_index(column)["value_eur"].to_dict()


def test_views_by_hand(balance):
    assert balance.total == pytest.approx(7100.0)
    assert view(balance, "asset_class") == pytest.approx({"cash": 100.0, "equity": 1000.0, "precious_metal": 6000.0})
    assert view(balance, "currency") == pytest.approx({"USD": 600.0, "EUR": 100.0, "GBP": 120.0, "Other DM": 280.0, "XAU": 6000.0})
    assert view(balance, "in_financial_system") == pytest.approx({"inside": 6100.0, "outside": 1000.0})
    assert view(balance, "jurisdiction") == pytest.approx({"CH": 5000.0, "CY": 1100.0, "NL": 1000.0})
    assert balance.view("asset_class")["share"].sum() == pytest.approx(1.0)


def test_gold_is_valued_per_gram_fine(balance):
    metals = balance.metals.set_index("product")
    assert metals.loc["Bar", "fine_weight_g"] == pytest.approx(50.0) and metals.loc["Coin", "fine_weight_g"] == pytest.approx(10.0)
    assert (metals["price_eur_per_g"] == 100.0).all() and (metals["price_date"] == DATE).all()
    assert metals["value_eur"].tolist() == pytest.approx([5000.0, 1000.0])


@pytest.mark.parametrize("metals, accounts, message", [
    ([["GOLD", "Bar", 2, 50, 1.2, "Vault", "yes", "CH"]], ACCOUNTS, "fineness must be above 0 and at most 1"),
    ([["GOLD", "Bar", 1.5, 50, 0.5, "Vault", "yes", "CH"]], ACCOUNTS, "pieces must be a whole number above 0"),
    ([["GOLD", "Bar", 2, 0, 0.5, "Vault", "yes", "CH"]], ACCOUNTS, "gross_weight_g must be a number above 0"),
    ([["GOLD", "Bar", 2, 50, 0.5, "Vault", "ja", "CH"]], ACCOUNTS, "in_financial_system must be yes or no"),
    ([["GOLD", "Bar", 2, 50, 0.5, "Vault", "yes", "ch"]], ACCOUNTS, "jurisdiction must be two capitals"),
    ([["SILVER", "Bar", 2, 50, 0.5, "Vault", "yes", "CH"]], ACCOUNTS, "'SILVER' is not in the separate layer"),
    ([["GOLD", "Bar", 2, 50, None, "Vault", "yes", "CH"]], ACCOUNTS, "['fineness'] empty"),
    ([], ACCOUNTS, "precious_metals has no rows"),
    (METALS, [["Bank", "yes", "NL"]], "exactly one row, for 'Trading 212'"),
    (METALS, [*ACCOUNTS, ["Savings bank", "yes", "NL"]], "other accounts are not part of the overview yet"),
])
def test_bad_input_is_rejected(cfg, tmp_path, metals, accounts, message):
    path = write_input(tmp_path / "balance.xlsx", metals, accounts)
    with pytest.raises(BalanceError, match=message.replace("[", r"\[").replace("]", r"\]").replace("(", r"\(")):
        read_input(path, cfg)


def test_pieces_written_as_text_are_read(cfg, tmp_path):
    metals, _ = read_input(write_input(tmp_path / "balance.xlsx", [["GOLD", "Bar", "2.0", "50", "0.5", "Vault", "Yes", "CH"]]), cfg)
    assert metals["pieces"].tolist() == [2] and metals["in_financial_system"].tolist() == [True]


def test_a_sheet_with_other_columns_is_rejected(cfg, tmp_path):
    path = tmp_path / "balance.xlsx"
    with pd.ExcelWriter(path) as writer:
        pd.DataFrame({"product": ["Bar"]}).to_excel(writer, sheet_name="precious_metals", index=False)
        pd.DataFrame(ACCOUNTS, columns=["account", "in_financial_system", "jurisdiction"]).to_excel(writer, sheet_name="accounts", index=False)
    with pytest.raises(BalanceError, match="sheet precious_metals must have the columns"):
        read_input(path, cfg)


def test_without_final_live_results_or_on_another_date_nothing_is_made(cfg, tmp_path):
    metals, accounts = read_input(write_input(tmp_path / "balance.xlsx"), cfg)
    with pytest.raises(BalanceError, match="no final live results for 2026-11-30"):
        build_balance(cfg, DATE, tmp_path / "empty", gold_market(cfg), metals, accounts)
    with pytest.raises(BalanceError, match="is not a measurement date"):
        build_balance(cfg, dt.date(2026, 11, 27), write_live(tmp_path / "live"), gold_market(cfg), metals, accounts)
    early = gold_market(cfg)
    early.downloaded_at = pd.Timestamp("2026-11-30 18:00", tz="Europe/Amsterdam")
    with pytest.raises(BalanceError, match="before 2026-11-30 22:30"):
        build_balance(cfg, DATE, tmp_path / "live", early, metals, accounts)


def test_command(cfg, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli, "run_checks", lambda *a, **k: CheckResult([], cfg))  # the synthetic config is not the real one
    mkt = gold_market(cfg)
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
    write_live(tmp_path / "live")
    args = ["balance", "--date", "2026-11-30", "--raw-dir", str(tmp_path / "raw"), "--processed-dir", str(processed),
            "--live-dir", str(tmp_path / "live"), "--output-dir", str(tmp_path / "out"), "--runs-dir", str(tmp_path / "runs")]

    # Without balance.xlsx: an empty template is made, and nothing else
    assert cli.main(args) == 1
    assert "an empty one is made" in capsys.readouterr().out
    assert (tmp_path / "raw" / "balance.xlsx").exists() and not (tmp_path / "out").exists()

    write_input(tmp_path / "raw" / "balance.xlsx")
    assert cli.main(args) == 0
    out = capsys.readouterr().out
    assert "Result: OK" in out and (tmp_path / "out" / "2026-11-30" / "balance.xlsx").exists()
    # The terminal shows no shares and no amounts: the balance sheet stays in the private file only
    assert "%" not in out
    for line in out.splitlines():
        if not line.startswith(("Run manifest", "Result")):
            assert not looks_like_amount(line) and "7100" not in line and "6000" not in line, line
    for word in ("precious_metal", "XAU", "inside", "outside", "CH", "CY"):
        assert word not in out, word
    sheets = pd.read_excel(tmp_path / "out" / "2026-11-30" / "balance.xlsx", sheet_name=None)
    assert {"Asset class", "Currency", "Financial system", "Jurisdiction", "Items", "Precious metals", "About"} == set(sheets)
    assert sheets["Currency"].set_index("currency").loc["XAU", "value_eur"] == pytest.approx(6000.0)
