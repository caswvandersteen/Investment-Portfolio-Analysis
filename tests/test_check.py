"""`portfolio check`: the real configuration passes, and every kind of mistake is reported.

Each test copies config/ to a temporary folder, introduces one mistake and
checks that the expected message appears.
"""

import csv
import datetime as dt
import io
import shutil
from pathlib import Path

import pandas as pd
import pytest

from portfolio_analysis.check import isin_check_digit, isin_problem, run_checks
from portfolio_analysis.cli import main

ROOT = Path(__file__).resolve().parents[1]
CONFIG_DIR = ROOT / "config"
REFERENCE_DIR = ROOT / "data" / "reference"


@pytest.fixture
def config_copy(tmp_path):
    """A copy of config/ and data/reference/ that a test may change.

    Without theses.yaml: outside the Git repository its history cannot be read, which `portfolio check` rightly
    reports; the theses are tested in test_monitor.py, in a repository of their own."""
    shutil.copytree(CONFIG_DIR, tmp_path / "config", ignore=shutil.ignore_patterns("theses.yaml"))
    shutil.copytree(REFERENCE_DIR, tmp_path / "reference")
    return tmp_path


def edit(path: Path, old: str, new: str, count: int = 1) -> None:
    text = path.read_text(encoding="utf-8")
    assert text.count(old) >= 1, f"{old!r} not found in {path.name}"
    path.write_text(text.replace(old, new, count), encoding="utf-8", newline="\n")


def messages(root: Path, level: str = "ERROR") -> list[str]:
    result = run_checks(root / "config", root / "reference")
    return [f"{f.location}: {f.message}" for f in result.findings if f.level == level]


def assert_reported(root: Path, text: str, level: str = "ERROR") -> None:
    found = messages(root, level)
    assert any(text in m for m in found), f"{text!r} not in {found}"


# ---------------------------------------------------------------------------- the real configuration

def test_real_config_has_no_errors_or_warnings():
    result = run_checks(CONFIG_DIR, REFERENCE_DIR)
    assert [f for f in result.findings if f.level in ("ERROR", "WARN")] == []


# ---------------------------------------------------------------------------- ISIN

@pytest.mark.parametrize("isin", ["US0378331005", "IE00B4L5Y983", "NL0010273215", "CH0012032048"])
def test_valid_isins(isin):
    assert isin_check_digit(isin) == int(isin[-1])
    assert isin_problem(isin) is None


def test_invalid_isins():
    assert "check digit" in isin_problem("US0378331006")
    assert "form" in isin_problem("US037833100")
    assert "form" in isin_problem("us0378331005")


# ---------------------------------------------------------------------------- instruments.csv

def test_wrong_isin_check_digit(config_copy):
    edit(config_copy / "config" / "instruments.csv", "US92826C8394", "US92826C8395")  # Visa
    assert_reported(config_copy, "(V): ISIN US92826C8395 has an invalid check digit (expected 4, found 5)")


def test_duplicate_instrument_id(config_copy):
    edit(config_copy / "config" / "instruments.csv", "\nMCO,", "\nV,")
    assert_reported(config_copy, "instrument_id 'V' appears more than once")


def test_currency_split_not_summing_to_one(config_copy):
    path = config_copy / "config" / "instruments.csv"
    lines = path.read_text(encoding="utf-8").split("\n")
    header = lines[0].split(",")
    rows = list(csv.reader(io.StringIO("\n".join(lines[1:]))))
    rows[0][header.index("econ_usd")] = "0.9"
    buf = io.StringIO()
    csv.writer(buf, lineterminator="\n").writerows([header, *rows])
    path.write_text(buf.getvalue(), encoding="utf-8", newline="\n")
    assert_reported(config_copy, "(V): currency split sums to 0.900000 (expected 1)")


def test_missing_taiwan_value(config_copy):
    path = config_copy / "config" / "instruments.csv"
    rows = list(csv.reader(io.StringIO(path.read_text(encoding="utf-8"))))
    header = rows[0]
    nvda = next(r for r in rows if r[0] == "NVDA")
    nvda[header.index("taiwan_invasion")] = ""
    buf = io.StringIO()
    csv.writer(buf, lineterminator="\n").writerows(rows)
    path.write_text(buf.getvalue(), encoding="utf-8", newline="\n")
    assert_reported(config_copy, "(NVDA): Taiwan values are empty")


def test_private_column_is_refused(config_copy):
    path = config_copy / "config" / "instruments.csv"
    lines = path.read_text(encoding="utf-8").split("\n")
    lines = [lines[0] + ",quantity"] + [line + "," if line else line for line in lines[1:]]
    path.write_text("\n".join(lines), encoding="utf-8", newline="\n")
    assert_reported(config_copy, "column 'quantity' looks like a quantity or amount")


def test_semicolon_file_is_refused(config_copy):
    path = config_copy / "config" / "instruments.csv"
    path.write_text(path.read_text(encoding="utf-8").replace(",", ";"), encoding="utf-8")
    assert_reported(config_copy, "semicolon-separated")


def set_cell(root: Path, instrument_id: str, column: str, value: str) -> None:
    path = root / "config" / "instruments.csv"
    rows = list(csv.reader(io.StringIO(path.read_text(encoding="utf-8"))))
    row = next(r for r in rows if r[0] == instrument_id)
    row[rows[0].index(column)] = value
    buf = io.StringIO()
    csv.writer(buf, lineterminator="\n").writerows(rows)
    path.write_text(buf.getvalue(), encoding="utf-8", newline="\n")


def test_text_with_spaces(config_copy):
    set_cell(config_copy, "RIO", "price_symbol", "RIO.L ")
    assert_reported(config_copy, "(RIO): price_symbol 'RIO.L ' has spaces at the start or end")


def test_asset_class_must_match_type(config_copy):
    set_cell(config_copy, "NVDA", "asset_class", "fund")
    assert_reported(config_copy, "(NVDA): instrument_type Aandeel belongs to asset_class equity, not fund")


@pytest.mark.parametrize("value", ["nan", "inf", " 0.5", "1_0"])
def test_number_must_be_plain(config_copy, value):
    set_cell(config_copy, "V", "ter", value)
    assert_reported(config_copy, "is not a number (use a decimal point, no spaces)")


def test_blank_line_is_reported(config_copy):
    path = config_copy / "config" / "instruments.csv"
    path.write_text(path.read_text(encoding="utf-8") + "\n", encoding="utf-8", newline="\n")
    assert_reported(config_copy, "is empty; remove the blank line")


def test_prepared_column_must_stay_empty(config_copy):
    path = config_copy / "config" / "instruments.csv"
    rows = list(csv.reader(io.StringIO(path.read_text(encoding="utf-8"))))
    rows[1][rows[0].index("custody")] = "Trading 212"
    buf = io.StringIO()
    csv.writer(buf, lineterminator="\n").writerows(rows)
    path.write_text(buf.getvalue(), encoding="utf-8", newline="\n")
    assert_reported(config_copy, "custody must be empty: custody is per product and kept locally")


# ---------------------------------------------------------------------------- the separate layer (gold, D35 to D38)

@pytest.mark.parametrize("instrument_id, column, value, text", [
    ("GOLD", "isin", "DE000A0S9GB0", "isin must be empty for the separate layer (physical metal has no ISIN"),
    ("GOLD", "asset_class", "fund", "role separate_layer goes with asset_class ['precious_metal'] and only with it"),
    ("V", "asset_class", "precious_metal", "role separate_layer goes with asset_class ['precious_metal'] and only with it"),
    ("GOLD", "unit", "", "unit is empty; asset_class precious_metal needs one of ['gram']"),
    ("GOLD", "unit", "ounce", "unit 'ounce' is not one of ['gram']"),
    ("V", "unit", "gram", "unit must be empty for asset_class equity"),
    ("GOLD", "econ_xau", "0.0", "currency split sums to 0.000000 (expected 1)"),
    ("GOLD", "econ_xau", "", "currency split is incomplete: ['econ_xau'] empty"),
    ("GOLD", "jurisdiction", "NL", "jurisdiction must be empty: custody is per product and kept locally"),
    ("GOLD", "series_type", "alt_listing", "series_type must be listing for the separate layer"),
    ("GOLD", "taiwan_blockade", "-0.1", "taiwan_blockade must be empty for the separate layer"),
    ("GOLD", "category", "", "(GOLD): category is empty"),
    ("V", "econ_xau", "", "currency split is incomplete: ['econ_xau'] empty"),
    ("IWDA", "econ_xau", "0.0", "['econ_xau'] must be empty for a benchmark"),
])
def test_separate_layer_mistakes(config_copy, instrument_id, column, value, text):
    set_cell(config_copy, instrument_id, column, value)
    assert_reported(config_copy, text)


def test_gold_split_in_another_currency_is_reported(config_copy):
    set_cell(config_copy, "GOLD", "econ_xau", "0.0")
    set_cell(config_copy, "GOLD", "econ_usd", "1.0")
    assert_reported(config_copy, "a precious metal counts as its own currency (D38)")


def test_holding_with_a_metal_share_is_reported(config_copy):
    set_cell(config_copy, "V", "econ_usd", "0.5")
    set_cell(config_copy, "V", "econ_xau", "0.5")
    assert_reported(config_copy, "['econ_xau'] must be 0 for a holding")


def test_gold_can_never_be_a_holding_or_benchmark_component(config_copy):
    edit(config_copy / "config" / "portfolio.yaml", '"V":', '"GOLD":')
    assert_reported(config_copy, "GOLD has role separate_layer in instruments.csv, not holding")
    edit(config_copy / "config" / "portfolio.yaml", '"IWQU": 1.0', '"GOLD": 1.0')
    assert_reported(config_copy, "benchmark component GOLD has role separate_layer")


def test_check_names_the_separate_layer(capsys):
    assert main(["check", "--config-dir", str(CONFIG_DIR), "--reference-dir", str(REFERENCE_DIR)]) == 0
    assert "55 holdings; separate layer: GOLD." in capsys.readouterr().out


# ---------------------------------------------------------------------------- portfolio.yaml

def test_holding_weights_not_summing_to_one(config_copy):
    edit(config_copy / "config" / "portfolio.yaml", '"WENS": 0.27', '"WENS": 0.26')
    assert_reported(config_copy, "pie Energie: holding weights sum to 0.990000 (expected 1)")


def test_target_weights_not_summing_to_one(config_copy):
    edit(config_copy / "config" / "portfolio.yaml", "target_weight: 0.27", "target_weight: 0.28")
    assert_reported(config_copy, "target weights sum to 1.010000 (expected 1)")


def test_unknown_holding(config_copy):
    edit(config_copy / "config" / "portfolio.yaml", '"V":', '"VISA":')
    assert_reported(config_copy, "holding VISA is not in instruments.csv")


def test_holding_in_two_pies(config_copy):
    edit(config_copy / "config" / "portfolio.yaml", '"LOCK":', '"V":')
    assert_reported(config_copy, "holding V is also in pie Kwaliteit")


def test_empty_reason(config_copy):
    edit(config_copy / "config" / "portfolio.yaml", 'reason: "Selection at inception of the live record."', 'reason: ""')
    assert_reported(config_copy, "version 1: reason is empty")


def test_new_version_must_be_later_and_numbered(config_copy):
    path = config_copy / "config" / "portfolio.yaml"
    text = path.read_text(encoding="utf-8")
    start = text.index("  - version: 1")
    second = text[start:].replace("version: 1", "version: 3").replace("2026-10-31", "2026-10-01")
    path.write_text(text + second, encoding="utf-8", newline="\n")
    assert_reported(config_copy, "version numbers are [1, 3]")
    assert_reported(config_copy, "valid_from dates must be strictly increasing")


def test_ticker_read_as_boolean(config_copy):
    edit(config_copy / "config" / "portfolio.yaml", '"V":', "ON:")
    assert_reported(config_copy, "key True is read as bool, not text; put it in quotes")


def test_unknown_key_is_reported(config_copy):
    edit(config_copy / "config" / "portfolio.yaml", "    rules:", "    rulez:")
    assert_reported(config_copy, "unknown key 'rulez'")


def test_duplicate_yaml_key(config_copy):
    edit(config_copy / "config" / "portfolio.yaml", '          "MCO": 0.07\n', '          "MCO": 0.07\n          "MCO": 0.07\n')
    assert_reported(config_copy, "duplicate key 'MCO'")


def test_number_written_as_text_gets_a_hint(config_copy):
    edit(config_copy / "config" / "analysis.yaml", "tolerance: 1.0e-09", "tolerance: 1e-09")
    assert_reported(config_copy, "'1e-09' is read as text, not a number; write it with a decimal point")


def test_main_benchmark_is_fixed_by_the_rules(config_copy):
    edit(config_copy / "config" / "portfolio.yaml", '{"IWDA": 0.5, "CMOD": 0.35, "EIMI": 0.15}', '{"IWDA": 0.6, "CMOD": 0.25, "EIMI": 0.15}')
    assert_reported(config_copy, "main_benchmark: differs from measurement_rules.md v1.2 section 4.1")


def test_pie_benchmark_is_fixed_by_the_rules(config_copy):
    edit(config_copy / "config" / "portfolio.yaml", '{"WNRG": 0.7, "NUCL": 0.3}', '{"WNRG": 0.6, "NUCL": 0.4}')
    assert_reported(config_copy, "pie Energie benchmark: differs from measurement_rules.md v1.2 section 4.1")


def test_data_check_thresholds_are_fixed_by_the_rules(config_copy):
    edit(config_copy / "config" / "analysis.yaml", "jump_threshold: 0.4", "jump_threshold: 0.5")
    assert_reported(config_copy, "data_checks.jump_threshold: must be 0.4, as fixed in measurement_rules.md v1.2 section 2")


@pytest.mark.parametrize("old, new, key", [
    ("pie_band_relative: 0.2", "pie_band_relative: 0.25", "pie_band_relative"),
    ("block_a_range: [0.45, 0.55]", "block_a_range: [0.40, 0.60]", "block_a_range"),
])
def test_bands_are_fixed_by_the_rules(config_copy, old, new, key):
    edit(config_copy / "config" / "portfolio.yaml", old, new)
    assert_reported(config_copy, f"rules.{key}: must be")
    assert_reported(config_copy, "as fixed in measurement_rules.md v1.2 section 4.3")


def test_benchmark_component_must_exist(config_copy):
    edit(config_copy / "config" / "portfolio.yaml", '{"IWQU": 1.0}', '{"XXXX": 1.0}')
    assert_reported(config_copy, "benchmark component XXXX is not in instruments.csv")


def test_position_below_minimum_is_a_warning(config_copy):
    edit(config_copy / "config" / "portfolio.yaml", "min_position_weight: 0.01", "min_position_weight: 0.012")
    assert_reported(config_copy, "weight in portfolio 1.00% is below the minimum of 1.20%", level="WARN")
    assert messages(config_copy) == []


def test_block_outside_range_is_a_warning(config_copy):
    edit(config_copy / "config" / "portfolio.yaml", "block_a_range: [0.45, 0.55]", "block_a_range: [0.45, 0.49]")
    assert_reported(config_copy, "block A target weight 50.00% is outside 45% to 49%", level="WARN")


# ---------------------------------------------------------------------------- analysis.yaml and price_overrides.csv

def test_missing_country_name(config_copy):
    edit(config_copy / "config" / "analysis.yaml", '    "Zweden": "Sweden"\n', "")
    assert_reported(config_copy, "no English name for country 'Zweden' (portfolio version 1)")


def test_missing_driver(config_copy):
    edit(config_copy / "config" / "analysis.yaml", '    "Uranium": "Elektrificatie-gedreven"\n', "")
    assert_reported(config_copy, "no driver for category 'Uranium' (portfolio version 1)")


def test_world_with_missing_factor(config_copy):
    edit(config_copy / "config" / "analysis.yaml", '"commodities (USD)": 0.25}', '"oil": 0.25}')
    assert_reported(config_copy, "scenarios.Repression and inflation: factors must be exactly")


@pytest.mark.parametrize("old, new, text", [
    ("scenario_fit_limit: 0.7", "scenario_fit_limit: 1.2", "monitor.scenario_fit_limit: must be above 0 and below 1"),
    ("scenario_min_months: 24", "scenario_min_months: 1", "monitor.scenario_min_months: must be at least 2"),
])
def test_monitor_settings_out_of_range(config_copy, old, new, text):
    edit(config_copy / "config" / "analysis.yaml", old, new)
    assert_reported(config_copy, text)


def test_world_without_direction(config_copy):
    # all moves 0: no direction, so a cosine with it is not a number (it would otherwise be ranked first)
    edit(config_copy / "config" / "analysis.yaml",
         '"Productivity boom": {"world equity (USD)": 0.25, "real yield (pp)": 0.5, "USD": 0.05, "commodities (USD)": 0.0}',
         '"Productivity boom": {"world equity (USD)": 0.0, "real yield (pp)": 0.0, "USD": 0.0, "commodities (USD)": 0.0}')
    assert_reported(config_copy, "scenarios.Productivity boom: all moves are 0")


def test_monitor_setting_missing(config_copy):
    # no silent default: the limit of the scenario comparison must be written down
    edit(config_copy / "config" / "analysis.yaml", "  scenario_fit_limit: 0.7", "")
    assert_reported(config_copy, "scenario_fit_limit")


@pytest.mark.parametrize("dates", ["2020-01-01,", ",2020-01-01", "2020-01-01,01-02-2020"])
def test_override_with_missing_or_wrong_date(config_copy, dates):
    path = config_copy / "reference" / "price_overrides.csv"
    path.write_text(path.read_text(encoding="utf-8") + f'\nWNRG.L,{dates},drop,"test"\n', encoding="utf-8")
    assert_reported(config_copy, "must both be dates (YYYY-MM-DD); an empty date would make the correction silently do nothing")


def test_malformed_overrides_file(config_copy):
    path = config_copy / "reference" / "price_overrides.csv"
    path.write_text(path.read_text(encoding="utf-8") + '\nWNRG.L,2020-01-01,2020-01-01,drop,"a",extra,fields\n', encoding="utf-8")
    assert_reported(config_copy, "price_overrides.csv: cannot be read")


def test_override_for_unknown_symbol(config_copy):
    path = config_copy / "reference" / "price_overrides.csv"
    path.write_text(path.read_text(encoding="utf-8") + '\nXXX.L,2020-01-01,2020-01-01,drop,"test"\n', encoding="utf-8")
    assert_reported(config_copy, "XXX.L is not a price, proxy or live symbol in instruments.csv")


# ---------------------------------------------------------------------------- price_flags_reviewed.csv

def add_review(root: Path, line: str) -> None:
    path = root / "reference" / "price_flags_reviewed.csv"
    path.write_text(path.read_text(encoding="utf-8") + line + "\n", encoding="utf-8", newline="\n")


@pytest.mark.parametrize("line, text", [
    ('XXX.L,2020-03-13,0.15,real,"test"', "XXX.L is not a price, proxy or live symbol in instruments.csv"),
    ('MSFT,13-03-2020,0.15,real,"test"', "date '13-03-2020' is not a date (YYYY-MM-DD)"),
    ('MSFT,2020-03-13,0.15,real,"test"', "MSFT 2020-03-13 is reviewed twice"),
    ('MSFT,2021-03-13,15%,real,"test"', "return '15%' is not a number"),
    ('MSFT,2021-03-13,0.15,ok,"test"', "verdict 'ok' must be one of ['real']"),
    ("MSFT,2021-03-13,0.15,real,", "reason is empty"),
    ('WNRG.L,2020-03-17,0.45,real,"test"', "WNRG.L 2020-03-17 is also dropped in price_overrides.csv"),
])
def test_reviewed_flag_mistakes(config_copy, line, text):
    add_review(config_copy, line)
    assert_reported(config_copy, text)


def test_symbol_with_two_currencies(config_copy):
    set_cell(config_copy, "WNRG", "price_currency", "GBp")  # WNRG.L is also the proxy of WENS, in USD
    assert_reported(config_copy, "symbol WNRG.L has more than one currency: ['GBp', 'USD']")


def test_reviewed_flags_file_is_required(config_copy):
    (config_copy / "reference" / "price_flags_reviewed.csv").unlink()
    assert_reported(config_copy, "price_flags_reviewed.csv: file not found")


def test_new_data_checks_must_be_positive(config_copy):
    edit(config_copy / "config" / "analysis.yaml", "max_stale_days: 5", "max_stale_days: 0")
    assert_reported(config_copy, "data_checks.max_stale_days: must be above 0")


# ---------------------------------------------------------------------------- --online, with a fake Yahoo

def fake_yahoo(overrides: dict | None = None):
    """check_symbol that answers from the configuration itself, with optional changes per symbol."""
    inst = pd.read_csv(CONFIG_DIR / "instruments.csv", dtype="str", keep_default_na=False, na_values=[""])
    currency = dict(zip(inst["price_symbol"], inst["price_currency"])) | dict(zip(inst["proxy_symbol"].dropna(), inst["proxy_currency"].dropna()))
    currency |= dict(zip(inst["live_symbol"].dropna(), inst["live_currency"].dropna()))

    def check_symbol(symbol, start):
        answer = {"available": True, "yahoo_currency": currency[symbol], "first_date": dt.date(2018, 1, 2), "n_obs": 2000}
        answer.update((overrides or {}).get(symbol, {}))
        return answer

    return check_symbol


def test_online_all_symbols_found():
    result = run_checks(CONFIG_DIR, REFERENCE_DIR, online=True, check_symbol=fake_yahoo(), pause=0)
    assert result.errors == []
    assert result.symbols["symbol"].nunique() == result.symbols.drop_duplicates("symbol").shape[0]


def test_online_reports_missing_symbol_and_wrong_currency():
    fake = fake_yahoo({"RIO.L": {"yahoo_currency": "GBP"}, "NVDA": {"available": False, "error": "no data"},
                       "LLY": {"available": False, "error": "connection refused"}})
    result = run_checks(CONFIG_DIR, REFERENCE_DIR, online=True, check_symbol=fake, pause=0)
    text = [f"{f.location}: {f.message}" for f in result.errors]
    assert any("RIO.L (price of RIO): Yahoo quotes it in GBP, instruments.csv says GBp" in t for t in text)
    assert any("NVDA (price of NVDA): no data on Yahoo" in t for t in text)
    assert any("LLY (price of LLY): could not be checked: connection refused" in t for t in text)


@pytest.mark.parametrize("name, line, message", [
    ("reconciliation_notes.csv", "2026-11-29,Total,0.006,cause", "2026-11-29 is not a measurement date"),
    ("reconciliation_notes.csv", "2026-11-30,Goud,0.006,cause", "item 'Goud' must be Total, Cash or a pie"),
    ("reconciliation_notes.csv", "2026-11-30,Total,0.6%,cause", "difference '0.6%' is not a number"),
    ("reconciliation_notes.csv", "2026-11-30,Total,0.006,", "cause is empty"),
    ("live_corrections.csv", "2026-12-01,2026-11-30,Rows swapped,", "why is empty"),
    ("live_corrections.csv", "2026-12-01,30-11-2026,Rows swapped,typo", "measurement_date '30-11-2026' is not a date"),
    ("live_corrections.csv", "2026-12-01,2026-11-30,Value changed to 1234.50 EUR,typo", "seems to contain an amount"),
])
def test_live_reference_file_mistakes(config_copy, name, line, message):
    path = config_copy / "reference" / name
    path.write_text(path.read_text(encoding="utf-8") + line + "\n", encoding="utf-8")
    assert_reported(config_copy, message)


@pytest.mark.parametrize("name", ["reconciliation_notes.csv", "live_corrections.csv"])
def test_live_reference_files_are_required(config_copy, name):
    (config_copy / "reference" / name).unlink()
    assert_reported(config_copy, "file not found; it is required")


def test_online_checks_live_symbols():
    result = run_checks(CONFIG_DIR, REFERENCE_DIR, online=True, check_symbol=fake_yahoo({"IUSS.DE": {"yahoo_currency": "USD"}}), pause=0)
    assert [f"{f.location}: {f.message}" for f in result.errors] == ["Yahoo IUSS.DE (live of IUSS): Yahoo quotes it in USD, instruments.csv says EUR"]


@pytest.mark.parametrize("column, value, message", [
    ("live_currency", "", "live_symbol and live_currency must both be filled or both be empty"),
    ("live_currency", "USD", "live_currency USD differs from listing_currency EUR; the live symbol must be the listing held"),
    ("live_symbol", "IKSA.L", "live_symbol equals price_symbol; leave live_symbol empty"),
])
def test_live_symbol_mistakes(config_copy, column, value, message):
    path = config_copy / "config" / "instruments.csv"
    text = path.read_text(encoding="utf-8")
    old = "IKSA.L,USD,alt_listing,,,IUSS.DE,EUR,"
    new = {"live_currency": f"IKSA.L,USD,alt_listing,,,IUSS.DE,{value},", "live_symbol": f"IKSA.L,USD,alt_listing,,,{value},EUR,"}[column]
    assert old in text
    path.write_text(text.replace(old, new), encoding="utf-8")
    assert_reported(config_copy, message)


def test_live_symbol_only_for_alt_listings(config_copy):
    path = config_copy / "config" / "instruments.csv"
    text = path.read_text(encoding="utf-8")
    old = "MSFT,USD,listing,,,,,"
    assert old in text
    path.write_text(text.replace(old, "MSFT,USD,listing,,,MSF.DE,EUR,"), encoding="utf-8")
    assert_reported(config_copy, "live_symbol is only for series_type alt_listing")


def test_online_first_dates():
    fake = fake_yahoo({"GEV": {"first_date": dt.date(2024, 3, 27)},
                       "WQTM.L": {"first_date": dt.date(2021, 9, 1)},
                       "SILV.MI": {"first_date": dt.date(2022, 1, 3)}, "SIL": {"first_date": dt.date(2022, 6, 1)},
                       "SIKA.SW": {"first_date": dt.date(2019, 1, 3)}})  # first trading day after the holidays
    result = run_checks(CONFIG_DIR, REFERENCE_DIR, online=True, check_symbol=fake, pause=0)
    info = [f.message for f in result.findings if f.level == "INFO"]
    warn = [f.message for f in result.warnings]
    assert not any(f.location.startswith("Yahoo SIKA.SW") for f in result.findings)
    assert any("data starts 2024-03-27, after the backtest start 2019-01-01; without a proxy" in m for m in info)
    assert any("proxy SIL starts 2022-06-01, not earlier than the instrument itself" in m for m in warn)


# ---------------------------------------------------------------------------- the command

def test_command_ok(capsys):
    assert main(["check", "--config-dir", str(CONFIG_DIR), "--reference-dir", str(REFERENCE_DIR)]) == 0
    out = capsys.readouterr().out
    assert "55 holdings" in out and "Result: OK" in out


def test_command_with_errors(config_copy, capsys):
    edit(config_copy / "config" / "portfolio.yaml", '"WENS": 0.27', '"WENS": 0.26')
    assert main(["check", "--config-dir", str(config_copy / "config"), "--reference-dir", str(config_copy / "reference")]) == 1
    out = capsys.readouterr().out
    assert "ERROR  portfolio.yaml version 1 pie Energie: holding weights sum to 0.990000 (expected 1)" in out
    assert "Result: 1 error, 0 warnings. Fix the errors and run again." in out


def test_command_online(monkeypatch, capsys):
    import portfolio_analysis.data.yahoo as yahoo

    # run_checks imports check_symbol from data.yahoo when it runs; patching it there keeps the test off the network
    calls = []
    fake = fake_yahoo()
    monkeypatch.setattr(yahoo, "check_symbol", lambda symbol, start: calls.append(symbol) or fake(symbol, start))
    monkeypatch.setattr("portfolio_analysis.check.time.sleep", lambda s: None)
    assert main(["check", "--online", "--config-dir", str(CONFIG_DIR), "--reference-dir", str(REFERENCE_DIR)]) == 0
    assert "symbols checked" in capsys.readouterr().out
    assert calls, "the fake was used, not Yahoo"


def test_command_without_config_folder(tmp_path, capsys):
    assert main(["check", "--config-dir", str(tmp_path / "nope")]) == 1
    assert "config folder not found" in capsys.readouterr().out
