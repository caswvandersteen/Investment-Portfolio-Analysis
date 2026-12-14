"""The live measurement (build step 3) on a small synthetic portfolio with hand-calculated results.

Portfolio: pie P1 (MSFT in USD, RIO in pence) and pie P2 (IUSS, valued at its
Xetra listing IUSS.DE in EUR). Prices are flat except MSFT, which rises from
100 to 110 USD on 10 November. USD = 1.25 and GBP = 0.80 per EUR throughout.
In EUR: MSFT 80 (88 from 10 Nov), RIO 50 GBP = 62.50, IUSS 10.

Snapshot (27 Nov 22:12): MSFT 10, RIO 4, IUSS 100. Transactions in November:
  3 Nov  deposit 1000; buy 2 MSFT for 160.10 (0.10 fee)
  12 Nov dividend MSFT 2.00
  16 Nov sell 1 RIO (GBX) for 62.40 (0.10 fee)
  28 Nov (Saturday) interest 0.05
Opening position: MSFT 8, RIO 5, IUSS 100. Recorded on 30 Nov: P1 1134.35 with
4.35 cash, P2 1000, cash outside 1400, total 3534.35; so opening cash =
1404.35 - (1000 - 160.10 + 2 + 62.40 + 0.05) = 500.

Daily totals: 31 Oct 2452.50; 3 Nov 3452.40 (flow 1000); 10 Nov 3532.40;
12 Nov 3534.40; 16 Nov 3534.30; 30 Nov 3534.35 (interest of Saturday).
"""

import dataclasses
import datetime as dt
import json
import shutil
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import yaml

from portfolio_analysis.config import Config, load_config
from portfolio_analysis.live import compare, measure, report, rules
from portfolio_analysis.live.broker import read_exports
from portfolio_analysis.live.inputs import LiveInputError, read_pie_values, read_snapshot
from portfolio_analysis.live.run import run_live

ROOT = Path(__file__).resolve().parents[1]
DATE = dt.date(2026, 11, 30)

HEADER = ("Action,Time (UTC),ISIN,Ticker,Name,ID,No. of shares,Price / share,Currency (Price / share),"
          "Exchange rate,Result,Currency (Result),Total,Currency (Total),Withholding tax,"
          "Currency (Withholding tax),Currency conversion fee,Currency (Currency conversion fee)")
MSFT, RIO, IUSS = "US5949181045", "GB0007188757", "IE00BYYR0489"
ROWS = [
    f"Dividend (Dividend),2026-10-30 14:00:00,{MSFT},MSFT,Microsoft,,8,0.80,USD,1.25,,,5.00,EUR,,,,",  # before inception: not measured
    "Deposit,2026-11-03 09:00:00,,,,D1,,,,,,,1000.00,EUR,,,,",
    f"Market buy,2026-11-03 15:00:00,{MSFT},MSFT,Microsoft,O1,2,100.00,USD,1.25,,,160.10,EUR,,,0.10,EUR",
    f"Dividend (Dividend),2026-11-12 13:00:00,{MSFT},MSFT,Microsoft,,10,0.25,USD,1.25,,,2.00,EUR,,,,",
    f"Market sell,2026-11-16 10:00:00,{RIO},RIO,Rio Tinto,O2,1,5000,GBX,80.00,0.00,EUR,62.40,EUR,,,0.10,EUR",
    "Interest on cash,2026-11-27 23:10:00,,,,I1,,,,,,,0.05,EUR,,,,",  # Saturday 00:10 in Amsterdam
]
OPENING = {"MSFT": 8, "RIO": 5, "IUSS": 100}
V0 = 8 * 80 + 5 * 62.5 + 100 * 10 + 500  # 2452.50 on 31 October (prices of Friday 30 October)


def write_config(folder: Path) -> Path:
    """config/ with six instruments and one portfolio version of two pies."""
    folder.mkdir(parents=True)
    lines = (ROOT / "config" / "instruments.csv").read_text(encoding="utf-8").splitlines()
    keep = [lines[0]] + [l for l in lines[1:] if l.split(",")[0] in {"MSFT", "RIO", "IUSS", "IWDA", "CMOD", "EIMI"}]
    (folder / "instruments.csv").write_text("\n".join(keep) + "\n", encoding="utf-8")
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
    return folder


def write_live(folder: Path, rows=ROWS, recorded=None, export_name="from_2026-10-25_to_2026-11-30_X.csv") -> Path:
    (folder / "t212").mkdir(parents=True, exist_ok=True)
    (folder / "t212" / export_name).write_text("\n".join([HEADER, *rows]) + "\n", encoding="utf-8")
    pd.DataFrame({"pie": ["P1", "P1", "P2"], "ticker": ["MSFT", "RIO", "IUSS"], "name": ["Microsoft", "Rio Tinto", "iShares"],
                  "quantity": [10.0, 4.0, 100.0]}).to_excel(folder / rules.SNAPSHOT_FILE, index=False)
    recorded = recorded or {"P1": (1134.35, 4.35), "P2": (1000.0, 0.0)}
    outside = 1400.0
    pv = [{"date": "2026-11-30", "item": p, "value_eur": v, "cash_eur": c, "recorded_at": "22:43"} for p, (v, c) in recorded.items()]
    pv += [{"date": "2026-11-30", "item": rules.CASH_OUTSIDE, "value_eur": outside, "cash_eur": None, "recorded_at": "22:43"},
           {"date": "2026-11-30", "item": rules.TOTAL, "value_eur": sum(v for v, _ in recorded.values()) + outside, "cash_eur": None, "recorded_at": "22:43"}]
    pd.DataFrame(pv).to_excel(folder / "pie_values.xlsx", index=False)
    return folder


def write_reference(folder: Path, notes: list[str] = ()) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "reconciliation_notes.csv").write_text("measurement_date,item,difference,cause\n" + "".join(n + "\n" for n in notes), encoding="utf-8")
    (folder / "live_corrections.csv").write_text("date,measurement_date,what,why\n", encoding="utf-8")
    return folder


def market(downloaded_at="2026-11-30 23:30") -> measure.Market:
    days = pd.bdate_range("2026-10-01", "2026-11-30")
    close = pd.DataFrame({"MSFT": 100.0, "RIO.L": 5000.0, "IUSS.DE": 10.0, "IKSA.L": 12.0}, index=days)
    close.loc["2026-11-10":, "MSFT"] = 110.0
    fx = pd.DataFrame({"USD": 1.25, "GBP": 0.80}, index=days)
    returns = pd.DataFrame(0.0, index=days, columns=["MSFT", "RIO", "IUSS", "IWDA", "CMOD", "EIMI"])
    returns.loc["2026-11-02":, "IWDA"] = 0.001
    returns.loc["2026-11-02", "CMOD"] = -0.002
    returns.loc["2026-11-10", "MSFT"] = 0.10
    return measure.Market(close=close, fx=fx, returns_total=returns, downloaded_at=pd.Timestamp(downloaded_at, tz=rules.TIMEZONE),
                          raw_folder="20261130-2330")


@pytest.fixture
def setup(tmp_path):
    cfg = load_config(write_config(tmp_path / "config"))
    return cfg, write_live(tmp_path / "live"), write_reference(tmp_path / "reference")


def measured(setup, mkt=None):
    cfg, live, reference = setup
    return run_live(cfg, DATE, live, mkt or market(), reference)


# ---------------------------------------------------------------------------- hand-calculated results

@pytest.mark.parametrize("missing", ["", None])
def test_physical_gold_without_isin_takes_no_transactions(setup, tmp_path, monkeypatch, missing):
    # Gold has no ISIN (D35): the deposits, interest and fees without one must not be booked on it, whether the
    # export reader gives their ISIN as empty text (as now) or as a missing value
    from portfolio_analysis.live import run as live_run
    real = live_run.read_exports
    monkeypatch.setattr(live_run, "read_exports", lambda folder: real(folder).assign(
        ISIN=lambda d: d["ISIN"].where(d["ISIN"] != "", missing)))
    cfg, live, reference = setup
    gold = load_config(ROOT / "config").instruments.query("instrument_id == 'GOLD'")
    with_gold = dataclasses.replace(cfg, instruments=pd.concat([cfg.instruments, gold], ignore_index=True))
    plain, result = measured(setup), run_live(with_gold, DATE, live, market(), reference)
    assert not result.errors, result.errors
    assert "GOLD" not in set(result.ledger.transactions["instrument_id"].dropna())
    assert (~result.ledger.transactions["ISIN"].astype(object).fillna("").astype(bool)).sum() > 0, "the export has rows without an ISIN"
    pd.testing.assert_frame_equal(result.monthly, plain.monthly)


def test_opening_position_and_cash(setup):
    result = measured(setup)
    assert not result.errors, result.errors
    assert result.ledger.opening.to_dict() == pytest.approx(OPENING)
    assert result.ledger.opening_cash == pytest.approx(500.0)
    # the dividend of 30 October is before inception: it is in the opening cash, not a transaction of the record
    assert pd.Timestamp("2026-10-30 14:00", tz="UTC") not in set(result.ledger.transactions["time"])


def test_daily_values_flows_and_twr(setup):
    result = measured(setup)
    total = result.valuation.total
    assert total.loc["2026-10-31"] == pytest.approx(V0)
    assert total.loc["2026-11-03"] == pytest.approx(3452.40)
    assert total.loc["2026-11-10"] == pytest.approx(3532.40)
    assert total.loc["2026-11-16"] == pytest.approx(3534.30)
    assert total.loc["2026-11-27"] == pytest.approx(3534.30)  # the interest arrives on Saturday 28 November
    assert total.loc["2026-11-30"] == pytest.approx(3534.35)
    assert result.valuation.flows[result.valuation.flows != 0].to_dict() == {pd.Timestamp("2026-11-03"): pytest.approx(1000.0)}
    # the deposit day: (V - CF) / V_prev - 1 shows only the fee of the buy
    assert result.daily_returns.loc["2026-11-03"] == pytest.approx((3452.40 - 1000) / V0 - 1)
    twr = (2452.40 / 2452.50) * (3534.35 / 3452.40) - 1  # the days in between telescope
    assert result.report_data.portfolio_twr.month == pytest.approx(twr, abs=1e-12)
    assert result.report_data.portfolio_twr.since_inception == pytest.approx(twr, abs=1e-12)


def test_mwr_solves_the_cash_flow_equation(setup):
    result = measured(setup)
    m = result.report_data.portfolio_mwr.month
    x = (1 + m) ** (1 / 30)  # growth per calendar day, 31 Oct to 30 Nov
    assert -V0 - 1000 * x ** -3 + 3534.35 * x ** -30 == pytest.approx(0.0, abs=1e-6)
    assert m != pytest.approx(result.report_data.portfolio_twr.month, abs=1e-6)  # a deposit makes them differ


def test_benchmarks_and_model(setup):
    data = measured(setup).report_data
    n = len(pd.bdate_range("2026-11-02", "2026-11-30"))
    assert data.main_benchmark.month == pytest.approx(0.5 * (1.001 ** n - 1) + 0.35 * -0.002)
    assert data.model.month == pytest.approx(0.3 * 0.10)  # MSFT is 0.6 x 0.5 of the model
    p1 = next(p for p in data.pies if p.pie == "P1")
    assert p1.benchmark_month == pytest.approx(1.001 ** n - 1)


def test_weights_and_reconciliation(setup):
    data = measured(setup).report_data
    p1, p2 = data.pies
    assert p1.weight == pytest.approx(1134.35 / 3534.35) and p2.weight == pytest.approx(1000 / 3534.35)
    assert p1.low == pytest.approx(0.48) and p1.high == pytest.approx(0.72)
    assert data.block_a == pytest.approx(p1.weight)
    assert data.reconciliation_total == pytest.approx(0.0, abs=1e-12)
    assert p1.reconciliation == pytest.approx(0.0, abs=1e-12) and data.reconciliation_cash == pytest.approx(0.0, abs=1e-12)
    assert p1.pie_returns is None and p1.benchmark_returns is None  # rules v1.1: the pie return starts on 31 December 2026


def test_reconciliation_breach_stops_the_report_until_a_note_explains_it(setup, tmp_path):
    cfg, _, reference = setup
    live = write_live(tmp_path / "live2", recorded={"P1": (1134.35, 4.35), "P2": (1020.0, 0.0)})
    result = run_live(cfg, DATE, live, market(), reference)
    messages = [f.message for f in result.errors]
    assert any("P2: reconstructed and recorded differ by -1.96%, more than 1.0%" in m for m in messages)
    assert any("Total: reconstructed and recorded differ by -0.56%, more than 0.5%" in m for m in messages)
    assert result.report_data is not None  # measured, but errors stop the report in the command

    write_reference(reference, ["2026-11-30,P2,-0.0196,test cause", "2026-11-30,Total,-0.0056,test cause"])
    result = run_live(cfg, DATE, live, market(), reference)
    assert not result.errors and "P2: test cause" in result.report_data.reconciliation_notes

    write_reference(reference, ["2026-11-30,P2,-0.05,old cause", "2026-11-30,Total,-0.0056,test cause"])
    result = run_live(cfg, DATE, live, market(), reference)
    assert any("the note explains a difference of -5.00%, but the difference is now -1.96%" in f.message for f in result.errors)


def test_pie_position_return_of_rules_1_2(setup):
    result = measured(setup)
    pie_of = {"MSFT": "P1", "RIO": "P1", "IUSS": "P2"}
    daily = measure.pie_position_returns(result.valuation, result.ledger, pie_of)
    expected = (952.40 / 952.50) * (1192.50 / 1112.50) * (1194.50 / 1192.50) * (1192.40 / 1192.50) - 1
    assert measure.chain(daily["P1"].dropna(), rules.INCEPTION, DATE) == pytest.approx(expected, abs=1e-12)
    assert measure.chain(daily["P2"].dropna(), rules.INCEPTION, DATE) == pytest.approx(0.0, abs=1e-12)


# ---------------------------------------------------------------------------- pie returns over three periods (D34)
#
# The portfolio of November, held without trades up to 31 January 2027. MSFT rises from 110 to 120 USD on
# 10 December (88 -> 96 EUR) and IUSS from 10 to 11 EUR on 11 January. P1 positions: 1130 on 30 November,
# 1210 from 10 December; P2: 1000, and 1100 from 11 January. A dividend of 2.42 on MSFT on 20 January lands
# in the cash of P1 (4.35 -> 6.77) and counts in the return of P1's positions: 2.42 / 1210 = +0.2%.
# Benchmarks: IWDA (P1) +2% on 15 December and -1% on 15 January; EIMI (P2) +3% and +5% on the same days.

DEC, JAN = dt.date(2026, 12, 31), dt.date(2027, 1, 31)
P1_DEC, P1_JAN = 1210 / 1130 - 1, 2.42 / 1210
P1_SINCE = (1 + P1_DEC) * (1 + P1_JAN) - 1
JAN_DIVIDEND = f"Dividend (Dividend),2027-01-20 13:00:00,{MSFT},MSFT,Microsoft,,10,0.3025,USD,1.25,,,2.42,EUR,,,,"


def market_to_january() -> measure.Market:
    days = pd.bdate_range("2026-10-01", "2027-01-29")
    close = pd.DataFrame({"MSFT": 100.0, "RIO.L": 5000.0, "IUSS.DE": 10.0, "IKSA.L": 12.0}, index=days)
    close.loc["2026-11-10":, "MSFT"] = 110.0
    close.loc["2026-12-10":, "MSFT"] = 120.0
    close.loc["2027-01-11":, "IUSS.DE"] = 11.0
    fx = pd.DataFrame({"USD": 1.25, "GBP": 0.80}, index=days)
    returns = pd.DataFrame(0.0, index=days, columns=["MSFT", "RIO", "IUSS", "IWDA", "CMOD", "EIMI"])
    returns.loc["2026-11-02":"2026-11-30", "IWDA"] = 0.001
    returns.loc["2026-11-02", "CMOD"] = -0.002
    returns.loc["2026-11-10", "MSFT"] = 0.10
    returns.loc["2026-12-10", "MSFT"] = 120 / 110 - 1
    returns.loc["2027-01-11", "IUSS"] = 0.10
    returns.loc["2026-12-15", ["IWDA", "EIMI"]] = [0.02, 0.03]
    returns.loc["2027-01-15", ["IWDA", "EIMI"]] = [-0.01, 0.05]
    return measure.Market(close=close, fx=fx, returns_total=returns, downloaded_at=pd.Timestamp("2027-01-31 23:30", tz=rules.TIMEZONE),
                          raw_folder="20270131-2330")


def live_to_january(folder: Path) -> Path:
    write_live(folder, rows=ROWS + [JAN_DIVIDEND], export_name="from_2026-10-25_to_2027-01-31_X.csv")
    pv = []
    for date, p1, cash, p2 in [("2026-11-30", 1134.35, 4.35, 1000.0), ("2026-12-31", 1214.35, 4.35, 1000.0),
                               ("2027-01-31", 1216.77, 6.77, 1100.0)]:
        pv += [{"date": date, "item": "P1", "value_eur": p1, "cash_eur": cash, "recorded_at": "22:43"},
               {"date": date, "item": "P2", "value_eur": p2, "cash_eur": 0.0, "recorded_at": "22:43"},
               {"date": date, "item": rules.CASH_OUTSIDE, "value_eur": 1400.0, "cash_eur": None, "recorded_at": "22:43"},
               {"date": date, "item": rules.TOTAL, "value_eur": p1 + p2 + 1400.0, "cash_eur": None, "recorded_at": "22:43"}]
    pd.DataFrame(pv).to_excel(folder / "pie_values.xlsx", index=False)
    return folder


def measured_on(setup, tmp_path, date, config=None):
    cfg, _, reference = setup
    return run_live(config or cfg, date, live_to_january(tmp_path / "live_jan"), market_to_january(), reference)


def returns_of(line) -> tuple:
    """(month, year to date, since inception) of the pie, then of its benchmark."""
    return tuple(x for r in (line.pie_returns, line.benchmark_returns) for x in (r.month, r.ytd, r.since_inception))


def test_pie_returns_on_31_december_are_the_month_in_all_three_periods(setup, tmp_path):
    result = measured_on(setup, tmp_path, DEC)
    assert not result.errors, result.errors
    data = result.report_data
    p1, p2 = data.pies
    assert data.rules_version == "1.2" and data.pie_months == 1
    assert returns_of(p1) == pytest.approx((P1_DEC,) * 3 + (0.02,) * 3, abs=1e-12)
    assert returns_of(p2) == pytest.approx((0.0,) * 3 + (0.03,) * 3, abs=1e-12)
    text = report.build(data)
    assert "### Pie returns" in text and "| Pie, since 2026-11-30 | Benchmark, since 2026-11-30 |" in text
    assert "| Benchmark, month | Pie, month |" not in text  # the layout of November is not used any more
    assert f"| P1 | IWDA | {P1_DEC:+.2%} | +2.00% |" in text and "No annualised pie returns until they cover 12 months" in text


def test_pie_returns_on_31_january_chain_the_months(setup, tmp_path):
    result = measured_on(setup, tmp_path, JAN)
    assert not result.errors, result.errors
    p1, p2 = result.report_data.pies
    assert result.report_data.pie_months == 2
    # month = January; year to date = January (2027); since 30 November = December and January
    assert returns_of(p1) == pytest.approx((P1_JAN, P1_JAN, P1_SINCE, -0.01, -0.01, 1.02 * 0.99 - 1), abs=1e-12)
    assert returns_of(p2) == pytest.approx((0.10, 0.10, 0.10, 0.05, 0.05, 1.03 * 1.05 - 1), abs=1e-12)
    text = report.build(result.report_data)
    assert f"| P1 | IWDA | +0.20% | -1.00% | +0.20% | -1.00% | {P1_SINCE:+.2%} | {1.02 * 0.99 - 1:+.2%} | " \
           f"{(P1_SINCE - (1.02 * 0.99 - 1)) * 100:+.2f} pp |" in text
    monthly = result.pie_monthly.set_index(["pie", "end"])
    assert len(monthly) == 4 and monthly.loc[("P2", JAN), "pie_return"] == pytest.approx(0.10, abs=1e-12)
    assert monthly.loc[("P1", DEC), "benchmark_return"] == pytest.approx(0.02, abs=1e-12)


def test_private_results_hold_the_pie_months(setup, tmp_path):
    from portfolio_analysis.live.run import write_private
    hashes = write_private(measured_on(setup, tmp_path, JAN), tmp_path / "out")
    assert "pie_monthly.parquet" in hashes
    assert "pie_monthly.parquet" not in write_private(measured(setup), tmp_path / "out_nov")  # no pie returns before v1.2


def test_position_weights_on_the_basis_of_the_pie_weights(setup):
    # At the recording (30 Nov 22:43): MSFT 10 x 88 = 880, RIO 4 x 62.50 = 250 (P1, positions 1130), IUSS 100 x 10 = 1000 (P2);
    # the reconstructed total with cash is 3534.35. Targets: MSFT and RIO 0.5 of P1 (0.6), IUSS 1.0 of P2 (0.4).
    w = measured(setup).position_weights.set_index("instrument_id")
    assert list(w.index) == ["MSFT", "RIO", "IUSS"] and list(w["pie"]) == ["P1", "P1", "P2"]
    assert w["value_eur"].tolist() == pytest.approx([880.0, 250.0, 1000.0])
    assert w["weight_in_pie"].tolist() == pytest.approx([880 / 1130, 250 / 1130, 1.0])
    assert w["deviation_in_pie"].tolist() == pytest.approx([880 / 1130 - 0.5, 250 / 1130 - 0.5, 0.0], abs=1e-12)
    assert w["weight_in_portfolio"].tolist() == pytest.approx([880 / 3534.35, 250 / 3534.35, 1000 / 3534.35])
    assert w["target_in_portfolio"].tolist() == pytest.approx([0.3, 0.3, 0.4])
    assert w["deviation_in_portfolio"].tolist() == pytest.approx([880 / 3534.35 - 0.3, 250 / 3534.35 - 0.3, 1000 / 3534.35 - 0.4])
    assert list(w.reset_index().columns) == compare.POSITION_WEIGHT_COLUMNS
    # D43: they agree with the pie weights of the report: the positions of P1 plus its cash (4.35) are P1's weight
    p1 = next(p for p in measured(setup).report_data.pies if p.pie == "P1")
    assert w.loc[["MSFT", "RIO"], "weight_in_portfolio"].sum() + 4.35 / 3534.35 == pytest.approx(p1.weight, abs=1e-12)


def test_report_json_refuses_a_missing_or_unknown_field(setup):
    text = report.to_json(measured(setup).report_data)
    plain = json.loads(text)
    for broken in ({k: v for k, v in plain.items() if k != "limitations"}, {**plain, "extra": 1},
                   {**plain, "pies": [{k: v for k, v in plain["pies"][0].items() if k != "pie_returns"}]}):
        with pytest.raises(ValueError, match="expected"):
            report.from_json(json.dumps(broken))


def test_position_weights_of_a_holding_not_held_and_a_position_outside_the_pies(setup):
    cfg, live, _ = setup
    recorded = read_pie_values(live / "pie_values.xlsx", cfg)[0][DATE]
    values = pd.Series({"MSFT": 880.0, "IUSS": 1000.0, "IWDA": 100.0})  # RIO not held; IWDA held but in no pie
    recon = compare.Reconstructed({"P1": 880.0, "P2": 1000.0}, 100.0, 50.0)  # total 2030
    w = compare.position_weights(cfg, values, recon, recorded).set_index("instrument_id")
    assert w.loc["RIO", "value_eur"] == 0.0 and w.loc["RIO", "weight_in_pie"] == 0.0 and w.loc["RIO", "deviation_in_pie"] == -0.5
    assert w.loc["MSFT", "weight_in_pie"] == pytest.approx(1.0)
    assert w.loc["IWDA", "pie"] == compare.OUTSIDE_PIES and np.isnan(w.loc["IWDA", "weight_in_pie"])
    assert w.loc["IWDA", "weight_in_portfolio"] == pytest.approx(100 / 2030) and w.loc["IWDA", "target_in_portfolio"] == 0.0
    with pytest.raises(measure.MeasureError, match="do not add up"):  # values that are not those of the reconstruction
        compare.position_weights(cfg, values, compare.Reconstructed({"P1": 880.0, "P2": 1000.0}, 0.0, 50.0), recorded)


@pytest.mark.parametrize("when", ["nov", "jan"])
def test_private_results_hold_the_report_data_and_position_weights(setup, tmp_path, when):
    from portfolio_analysis.live.run import write_private
    result = measured(setup) if when == "nov" else measured_on(setup, tmp_path, JAN)
    hashes = write_private(result, tmp_path / "out")
    assert {"report.json", "position_weights.parquet"} <= set(hashes)
    back = report.from_json((tmp_path / "out" / "report.json").read_text(encoding="utf-8"))
    assert back == result.report_data and report.build(back) == report.build(result.report_data)
    pd.testing.assert_frame_equal(pd.read_parquet(tmp_path / "out" / "position_weights.parquet"), result.position_weights)


def test_report_of_november_keeps_its_layout(setup):
    text = report.build(measured(setup).report_data)
    assert "| Pie | Block | Target weight | Weight | Deviation | Band | In band | Benchmark | Benchmark, month | Pie, month |" in text
    assert "### Pie returns" not in text and "rules v1.1 did not define it" in text


def config_with_version_2(folder: Path, pies: dict, valid_from: dt.date = dt.date(2027, 1, 15)) -> Path:
    path = folder / "portfolio.yaml"
    portfolio = yaml.safe_load(path.read_text(encoding="utf-8"))
    v2 = {**portfolio["versions"][0], "version": 2, "valid_from": valid_from, "reason": "test", "pies": pies}
    portfolio["versions"].append(v2)
    path.write_text(yaml.safe_dump(portfolio, sort_keys=False), encoding="utf-8")
    return folder


def test_a_pie_that_changes_its_holdings_stops_the_pie_returns(setup, tmp_path):
    folder = config_with_version_2(write_config(tmp_path / "config2"), {
        "P1": {"target_weight": 0.6, "benchmark": {"IWDA": 1.0}, "holdings": {"MSFT": 1.0}},
        "P2": {"target_weight": 0.4, "benchmark": {"EIMI": 1.0}, "holdings": {"IUSS": 0.5, "RIO": 0.5}}})
    result = measured_on(setup, tmp_path, JAN, load_config(folder))
    assert any("differ in the holdings or benchmark of a pie" in f.message for f in result.errors)


def test_a_change_of_target_weights_only_keeps_the_pie_returns(setup, tmp_path):
    folder = config_with_version_2(write_config(tmp_path / "config2"), {
        "P1": {"target_weight": 0.55, "benchmark": {"IWDA": 1.0}, "holdings": {"MSFT": 0.4, "RIO": 0.6}},
        "P2": {"target_weight": 0.45, "benchmark": {"EIMI": 1.0}, "holdings": {"IUSS": 1.0}}})
    result = measured_on(setup, tmp_path, JAN, load_config(folder))
    assert not any("differ in the holdings or benchmark" in f.message for f in result.errors), result.errors
    assert returns_of(result.report_data.pies[0])[:3] == pytest.approx((P1_JAN, P1_JAN, P1_SINCE), abs=1e-12)


def config_with_v2_on(tmp_path, valid_from: dt.date, p1: dict) -> Config:
    folder = config_with_version_2(write_config(tmp_path / "config2"), {
        "P1": {"target_weight": 0.6, "benchmark": {"IWDA": 1.0}, "holdings": {"MSFT": 0.5, "RIO": 0.5}, **p1},
        "P2": {"target_weight": 0.4, "benchmark": {"EIMI": 1.0}, "holdings": {"IUSS": 1.0}}}, valid_from)
    return load_config(folder)


def test_a_change_of_benchmark_only_stops_the_pie_returns(setup, tmp_path):
    result = measured_on(setup, tmp_path, JAN, config_with_v2_on(tmp_path, dt.date(2027, 1, 15), {"benchmark": {"IWDA": 0.5, "EIMI": 0.5}}))
    assert any("differ in the holdings or benchmark of a pie" in f.message for f in result.errors)


@pytest.mark.parametrize("valid_from", [dt.date(2026, 11, 30), JAN], ids=["at the start of the pie record", "on the measurement date"])
def test_a_version_outside_the_pie_record_does_not_stop_it(setup, tmp_path, valid_from):
    # From 30 November the new holdings apply to the whole pie record; from 31 January they apply after its close,
    # so January's return is still that of the pies as held (MSFT and RIO in P1)
    result = measured_on(setup, tmp_path, JAN, config_with_v2_on(tmp_path, valid_from, {"holdings": {"MSFT": 1.0}}))
    assert not any("differ in the holdings" in f.message or "other pies" in f.message for f in result.errors), result.errors
    if valid_from == JAN:
        assert returns_of(result.report_data.pies[0])[:3] == pytest.approx((P1_JAN, P1_JAN, P1_SINCE), abs=1e-12)


def test_a_report_with_returns_for_some_pies_only_is_refused(setup, tmp_path):
    data = measured_on(setup, tmp_path, DEC).report_data
    data = dataclasses.replace(data, pies=[data.pies[0], dataclasses.replace(data.pies[1], pie_returns=None)])
    with pytest.raises(ValueError, match="some pies only"):
        report.build(data)


# ---------------------------------------------------------------------------- inputs that stop the measurement

def errors_of(setup, tmp_path, **live_kwargs):
    cfg, _, reference = setup
    return [f"{f.location}: {f.message}" for f in run_live(cfg, DATE, write_live(tmp_path / "other", **live_kwargs), market(), reference).errors]


def test_download_before_the_close_is_refused(setup):
    result = measured(setup, market("2026-11-30 18:00"))
    assert any("before 2026-11-30 22:30 Amsterdam time" in f.message for f in result.errors)


def test_export_that_ends_before_the_measurement_date(setup, tmp_path):
    assert any("the exports run up to 2026-11-29" in e for e in errors_of(setup, tmp_path, export_name="from_2026-10-25_to_2026-11-29_X.csv"))


def test_trade_in_the_snapshot_window(setup, tmp_path):
    rows = ROWS + [f"Market buy,2026-11-28 10:00:00,{MSFT},MSFT,Microsoft,O3,1,100.00,USD,1.25,,,80.00,EUR,,,,"]
    assert any("so the snapshot is not the position at its time" in e for e in errors_of(setup, tmp_path, rows=rows))


def test_buy_of_an_unknown_isin(setup, tmp_path):
    rows = ROWS + ["Market buy,2026-11-20 15:00:00,US0378331005,AAPL,Apple,O4,1,100.00,USD,1.25,,,80.00,EUR,,,,"]
    assert any("not in instruments.csv: ['US0378331005']" in e for e in errors_of(setup, tmp_path, rows=rows))


def test_trade_in_another_listing_currency(setup, tmp_path):
    rows = [r.replace(",5000,GBX,", ",5000,EUR,") for r in ROWS]
    assert any("was traded in EUR, but its listing currency is GBP" in e for e in errors_of(setup, tmp_path, rows=rows))


def test_dividend_of_a_position_no_longer_held_counts_as_income(setup, tmp_path):
    cfg, _, reference = setup
    rows = ROWS + ["Dividend (Dividend),2026-11-13 17:00:00,US5717481023,MRSH,Marsh,,1,1.00,USD,1.25,,,0.80,EUR,,,,"]
    recorded = {"P1": (1135.15, 5.15), "P2": (1000.0, 0.0)}  # the dividend lands in the cash of P1
    result = run_live(cfg, DATE, write_live(tmp_path / "div", rows=rows, recorded=recorded), market(), reference)
    assert not result.errors
    assert any("positions no longer held" in x for x in result.report_data.limitations)
    assert result.valuation.total.loc["2026-11-13"] == pytest.approx(3534.40 + 0.80)


# ---------------------------------------------------------------------------- exports, snapshot and app values

def test_overlapping_exports_are_merged(tmp_path):
    folder = tmp_path / "t212"
    folder.mkdir()
    (folder / "a.csv").write_text("\n".join([HEADER, *ROWS[:4]]) + "\n", encoding="utf-8")
    (folder / "b.csv").write_text("\n".join([HEADER, *ROWS[2:]]) + "\n", encoding="utf-8")
    assert len(read_exports(folder)) == len(ROWS)


def test_identical_rows_without_id_in_one_export_are_refused(tmp_path):
    folder = tmp_path / "t212"
    folder.mkdir()
    (folder / "a.csv").write_text("\n".join([HEADER, ROWS[3], ROWS[3]]) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="identical rows without an ID inside one export"):
        read_exports(folder)


def test_same_id_with_different_contents_is_refused(tmp_path):
    folder = tmp_path / "t212"
    folder.mkdir()
    (folder / "a.csv").write_text("\n".join([HEADER, ROWS[1]]) + "\n", encoding="utf-8")
    (folder / "b.csv").write_text("\n".join([HEADER, ROWS[1].replace("1000.00", "999.00")]) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="transaction ID D1 appears with different contents"):
        read_exports(folder)


def test_amsterdam_day(tmp_path):
    folder = tmp_path / "t212"
    folder.mkdir()
    (folder / "a.csv").write_text("\n".join([HEADER, ROWS[5]]) + "\n", encoding="utf-8")
    assert read_exports(folder)["date"].iloc[0] == pd.Timestamp("2026-11-28")  # 23:10 UTC on Friday is Saturday in Amsterdam


def test_snapshot_must_match_the_portfolio(setup, tmp_path):
    cfg, live, _ = setup
    snap = pd.read_excel(live / rules.SNAPSHOT_FILE)
    snap.loc[1, "pie"] = "P2"
    snap.to_excel(tmp_path / "s.xlsx", index=False)
    with pytest.raises(LiveInputError, match=r"pie differs from portfolio version 1: \['RIO \(P2, version 1 says P1\)'\]"):
        read_snapshot(tmp_path / "s.xlsx", cfg)
    snap.drop(index=2).assign(pie=["P1", "P1"]).to_excel(tmp_path / "s.xlsx", index=False)
    with pytest.raises(LiveInputError, match=r"holdings of version 1 not in the snapshot: \['IUSS'\]"):
        read_snapshot(tmp_path / "s.xlsx", cfg)


@pytest.mark.parametrize("change, message", [
    (lambda pv: pv.assign(value_eur=pv["value_eur"].where(pv["item"] != "Total", 1.0)), "differ from the total by more than one cent"),
    (lambda pv: pv[pv["item"] != "P2"], "items must be exactly"),
    (lambda pv: pv.assign(date="2026-11-29"), "not a calendar month-end"),
    (lambda pv: pv.assign(cash_eur=pv["cash_eur"].where(pv["item"] != "P1", 2000.0)), "cash_eur must be filled, at least 0 and at most the value"),
])
def test_pie_values_mistakes(setup, tmp_path, change, message):
    cfg, live, _ = setup
    change(pd.read_excel(live / "pie_values.xlsx")).to_excel(tmp_path / "pv.xlsx", index=False)
    with pytest.raises(LiveInputError, match=message):
        read_pie_values(tmp_path / "pv.xlsx", cfg)


def test_recording_outside_the_window_warns(setup, tmp_path):
    cfg, live, _ = setup
    pd.read_excel(live / "pie_values.xlsx").assign(recorded_at="23:15").to_excel(tmp_path / "pv.xlsx", index=False)
    _, warnings = read_pie_values(tmp_path / "pv.xlsx", cfg)
    assert warnings and "outside the window of rules section 2" in warnings[0]


# ---------------------------------------------------------------------------- the command

def write_market_dir(folder: Path, cfg, mkt: measure.Market) -> Path:
    """data/processed/ with market/ as `portfolio data` writes it, and the raw folder it points to."""
    from portfolio_analysis.pipeline import build_series
    raw = folder / "raw" / "20261130-2330"
    raw.mkdir(parents=True)
    (raw / "download.json").write_text(json.dumps({"downloaded_at": mkt.downloaded_at.isoformat()}), encoding="utf-8")
    m = folder / "market"
    m.mkdir()
    build_series(cfg.instruments).to_parquet(m / "series.parquet", index=False)
    mkt.close.to_parquet(m / "prices_close_local.parquet")
    mkt.fx.to_parquet(m / "fx_ecb.parquet")
    mkt.returns_total.to_parquet(m / "returns_total_eur.parquet")
    (m / "run.json").write_text(json.dumps({"raw_folder": str(raw), "as_of": "2026-11-30"}), encoding="utf-8")
    return folder


def test_command(setup, tmp_path, monkeypatch, capsys):
    from portfolio_analysis import cli, pipeline
    from portfolio_analysis.check import CheckResult
    cfg, live, reference = setup
    monkeypatch.setattr(cli, "run_checks", lambda *a, **k: CheckResult([], cfg))  # the synthetic config is not the real one
    processed = write_market_dir(tmp_path / "processed", cfg, market())
    args = ["live", "--date", "2026-11-30", "--live-dir", str(live), "--reference-dir", str(reference), "--processed-dir", str(processed),
            "--output-dir", str(tmp_path / "out"), "--docs-dir", str(tmp_path / "docs"), "--runs-dir", str(tmp_path / "runs")]

    monkeypatch.setattr(pipeline, "_git", lambda *a: " M config/portfolio.yaml" if a[0] == "status" else "abc")
    assert cli.main(args) == 1
    assert "uncommitted changes" in capsys.readouterr().out and not (tmp_path / "docs").exists()

    assert cli.main(args + ["--draft"]) == 0
    out = capsys.readouterr().out
    assert "Result: OK" in out and "Month November 2026: portfolio (TWR)" in out
    assert (tmp_path / "out" / "2026-11-30" / "draft" / "report_draft.md").exists() and not (tmp_path / "docs").exists()
    assert (tmp_path / "out" / "2026-11-30" / "draft" / "daily.parquet").exists()

    calls = []

    def git(*a):  # clean when the run starts; afterwards its own new report shows up as untracked
        if a[0] != "status":
            return "abc"
        calls.append(a)
        return "" if len(calls) == 1 else "?? docs/live/"

    monkeypatch.setattr(pipeline, "_git", git)
    assert cli.main(args) == 0
    text = (tmp_path / "docs" / "2026-11.md").read_text(encoding="utf-8")
    assert text.startswith("# Live record: November 2026")
    manifests = [json.loads(p.read_text(encoding="utf-8")) for p in (tmp_path / "runs").glob("*/manifest.json")]
    # the refused run stops before it starts a run folder; the draft and the final run each have a manifest
    assert sorted((m["result"], m["draft"]) for m in manifests) == [("ok", False), ("ok", True)]
    final = next(m for m in manifests if not m["draft"])
    assert final["git_clean"] is True and final["git_status"] == []  # the state at the start, before the report was written


def test_command_refuses_market_data_of_another_configuration(setup, tmp_path, monkeypatch, capsys):
    from portfolio_analysis import cli, pipeline
    from portfolio_analysis.check import CheckResult
    cfg, live, reference = setup
    monkeypatch.setattr(cli, "run_checks", lambda *a, **k: CheckResult([], cfg))
    monkeypatch.setattr(pipeline, "_git", lambda *a: "")
    processed = write_market_dir(tmp_path / "processed", cfg, market())
    series = pd.read_parquet(processed / "market" / "series.parquet")
    series[series["series"] != "live"].to_parquet(processed / "market" / "series.parquet", index=False)
    code = cli.main(["live", "--date", "2026-11-30", "--live-dir", str(live), "--reference-dir", str(reference),
                     "--processed-dir", str(processed), "--runs-dir", str(tmp_path / "runs"), "--docs-dir", str(tmp_path / "docs")])
    assert code == 1 and "made with another instruments.csv" in capsys.readouterr().out


# ---------------------------------------------------------------------------- MWR and the report

def test_mwr_without_flows_is_the_value_change():
    dates = pd.DatetimeIndex(pd.to_datetime(["2026-10-31", "2026-11-30"]))
    assert measure.mwr(pd.Series([100.0, 110.0], index=dates), pd.Series(0.0, index=dates), dates[0].date(), dates[1].date()) == pytest.approx(0.1)


def test_report_has_no_amounts(setup):
    data = measured(setup).report_data
    text = report.build(data)
    for amount in ["3534", "1134", "2452", "1404", "500.0", "1000"]:
        assert amount not in text, amount
    assert "No annualised returns until the live record covers 12 months" in text
    assert "| P1 | A | 60.0% |" in text


def test_report_refuses_a_number_that_is_not_a_fraction(setup):
    data = measured(setup).report_data
    with pytest.raises(ValueError, match="is not a fraction"):
        report.build(dataclasses.replace(data, block_a=3534.35))


def test_rules_version_and_month_ends():
    assert rules.rules_version(DATE) == "1.1" and rules.rules_version(dt.date(2026, 12, 31)) == "1.2"
    assert compare.months(rules.INCEPTION, dt.date(2027, 1, 31)) == [
        (dt.date(2026, 10, 31), dt.date(2026, 11, 30)), (dt.date(2026, 11, 30), dt.date(2026, 12, 31)), (dt.date(2026, 12, 31), dt.date(2027, 1, 31))]
    assert measure.calendar(rules.INCEPTION, DATE)[0] == pd.Timestamp("2026-10-31")
    assert np.all(measure.calendar(rules.INCEPTION, DATE)[1:].dayofweek < 5)

# ---------------------------------------------------------------------------- fixes after the independent review

def test_weekend_month_ends_are_in_the_calendar():
    cal = measure.calendar(rules.INCEPTION, dt.date(2027, 2, 28))
    assert pd.Timestamp("2027-01-31") in cal and pd.Timestamp("2027-02-28") in cal  # a Sunday and a Sunday
    assert cal.is_monotonic_increasing and cal.is_unique


def test_mwr_of_exactly_zero():
    dates = pd.DatetimeIndex(pd.to_datetime(["2026-10-31", "2026-11-03", "2026-11-30"]))
    total = pd.Series([100.0, 150.0, 150.0], index=dates)
    flows = pd.Series([0.0, 50.0, 0.0], index=dates)
    assert measure.mwr(total, flows, dates[0].date(), dates[-1].date()) == pytest.approx(0.0, abs=1e-12)


def test_negative_total_is_refused(tmp_path):
    folder = tmp_path / "t212"
    folder.mkdir()
    (folder / "a.csv").write_text("\n".join([HEADER, "Withdrawal,2026-11-20 09:00:00,,,,W1,,,,,,,-100.00,EUR,,,,"]) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match=r"negative Total for \['Withdrawal'\]"):
        read_exports(folder)


def test_same_buy_with_and_without_id_is_kept_once(tmp_path):
    folder = tmp_path / "t212"
    folder.mkdir()
    (folder / "a.csv").write_text("\n".join([HEADER, ROWS[2]]) + "\n", encoding="utf-8")
    old_header = HEADER.replace(",ID,", ",")
    old_row = ROWS[2].replace(",O1,", ",")
    (folder / "b.csv").write_text("\n".join([old_header, old_row]) + "\n", encoding="utf-8")
    assert len(read_exports(folder)) == 1


@pytest.mark.parametrize("names, problem", [
    (["from_2026-10-25_to_2026-11-30_X.csv"], None),
    (["from_2026-11-01_to_2026-11-15_X.csv", "from_2026-11-16_to_2026-11-30_Y.csv"], None),
    (["from_2026-11-02_to_2026-11-30_X.csv"], "no export covers 2026-11-01 to 2026-11-01"),
    (["from_2026-11-01_to_2026-11-10_X.csv", "from_2026-11-15_to_2026-11-30_Y.csv"], "no export covers 2026-11-11 to 2026-11-14"),
    (["from_2026-11-01_to_2026-11-29_X.csv"], "the exports run up to 2026-11-29"),
    (["export.csv"], "does not say which period it covers"),
])
def test_export_coverage(names, problem):
    from portfolio_analysis.live.run import export_coverage
    found = export_coverage(names, dt.date(2026, 11, 1), DATE)
    assert (found is None) if problem is None else (problem in found)


def test_trades_outside_the_live_record_do_not_block_it(setup, tmp_path):
    cfg, _, reference = setup
    rows = ROWS + ["Market buy,2026-10-20 15:00:00,US0378331005,AAPL,Apple,O9,1,100.00,USD,1.25,,,80.00,EUR,,,,",  # restructuring
                   "Market buy,2026-12-02 15:00:00,US0378331005,AAPL,Apple,O8,1,100.00,USD,1.25,,,80.00,EUR,,,,"]  # after the date
    result = run_live(cfg, DATE, write_live(tmp_path / "outside", rows=rows, export_name="from_2026-10-01_to_2026-12-05_X.csv"), market(), reference)
    assert not result.errors, result.errors


def test_old_price_on_the_measurement_date_warns(setup):
    mkt = market()
    mkt.close.loc["2026-11-30", "IUSS.DE"] = float("nan")
    result = measured(setup, mkt)
    assert any(f.level == "WARN" and "IUSS" in f.message and "2026-11-27" in f.message for f in result.findings)


@pytest.mark.parametrize("text", ["Moved 1,234.56 from P1", "EUR 500 missing", "12 shares too many", "value 250.75 was wrong"])
def test_report_refuses_text_with_an_amount(setup, text):
    data = measured(setup).report_data
    with pytest.raises(ValueError, match="looks like it contains an amount"):
        report.build(dataclasses.replace(data, corrections=[text]))


def test_a_pie_without_positions_on_a_day_stops_the_pie_returns(setup, tmp_path, monkeypatch):
    real = measure.pie_position_returns

    def with_a_gap(valuation, ledger, pie_of):
        daily = real(valuation, ledger, pie_of)
        daily.loc["2027-01-05", "P2"] = np.nan  # as when P2 held nothing on 4 January
        return daily
    monkeypatch.setattr(measure, "pie_position_returns", with_a_gap)
    result = measured_on(setup, tmp_path, JAN)
    assert any("P2: the return of its positions is undefined on 2027-01-05" in f.message for f in result.errors)
