"""`portfolio refcheck` (D51): instruments.csv against the Finance Database.

The tests use made-up database rows; they need neither the network nor the
financedatabase package. The command's own test builds the database from the
configuration itself, so it agrees with it, and then changes one value.
"""

import shutil
import sys
from pathlib import Path

import pandas as pd
import pytest

from portfolio_analysis import cli, refcheck
from portfolio_analysis.config import load_config
from portfolio_analysis.refcheck import DIFFERENCE_COLUMNS, RefcheckError, compare, read_accepted, symbols

ROOT = Path(__file__).resolve().parents[1]
NAMES = {"VS": "United States", "Ierland": "Ireland"}


def instruments(changes: dict | None = None) -> pd.DataFrame:
    rows = [
        {"instrument_id": "AAA", "isin": "US0000000001", "asset_class": "equity", "country": "VS",
         "price_symbol": "AAA", "price_currency": "USD", "live_symbol": None, "live_currency": None,
         "proxy_symbol": None, "proxy_currency": None},
        {"instrument_id": "FND", "isin": "IE0000000002", "asset_class": "fund", "country": "Ierland",
         "price_symbol": "FND.L", "price_currency": "GBp", "live_symbol": "FND.DE", "live_currency": "EUR",
         "proxy_symbol": "PRX", "proxy_currency": "USD"},
        {"instrument_id": "GOLD", "isin": None, "asset_class": "precious_metal", "country": None,
         "price_symbol": "4GLD.DE", "price_currency": "EUR", "live_symbol": None, "live_currency": None,
         "proxy_symbol": None, "proxy_currency": None},
    ]
    frame = pd.DataFrame(rows)
    for (instrument, column), value in (changes or {}).items():
        frame.loc[frame["instrument_id"] == instrument, column] = value
    return frame


def database(changes: dict | None = None, drop=()) -> pd.DataFrame:
    rows = [
        {"symbol": "AAA", "isin": "US0000000001", "currency": "USD", "country": "United States", "delisted": False},
        {"symbol": "FND.L", "isin": "IE0000000002", "currency": "GBP", "country": None, "delisted": False},
        {"symbol": "FND.DE", "isin": "IE0000000002", "currency": "EUR", "country": None, "delisted": False},
        {"symbol": "FND.SW", "isin": "IE0000000002", "currency": "CHF", "country": None, "delisted": False},
        {"symbol": "PRX", "isin": "US9999999999", "currency": "USD", "country": None, "delisted": False},
    ]
    frame = pd.DataFrame([r for r in rows if r["symbol"] not in drop])
    for (symbol, column), value in (changes or {}).items():
        frame.loc[frame["symbol"] == symbol, column] = value
    return frame


def accepted(*rows) -> pd.DataFrame:
    return pd.DataFrame(list(rows), columns=DIFFERENCE_COLUMNS)


def run(inst=None, db=None, acc=None):
    checked, skipped = symbols(instruments() if inst is None else inst, NAMES)
    found, report = compare(checked, database() if db is None else db, accepted() if acc is None else acc)
    return found, report, skipped


def only(found):
    assert len(found) == 1, found
    return found[0]


def test_agreeing_instruments_give_no_difference_and_the_gold_layer_is_left_out():
    found, report, skipped = run()
    assert found == []
    assert skipped == ["GOLD"]
    assert list(report["symbol"]) == ["AAA", "FND.L", "FND.DE", "PRX"]
    assert set(report["result"]) == {"ok"}


def test_a_symbol_of_another_isin_is_an_error_for_price_and_live_symbols():
    for symbol, kind in (("AAA", "price"), ("FND.DE", "live")):
        d = only(run(db=database({(symbol, "isin"): "XS1111111111"}))[0])
        assert (d.symbol, d.field, d.level, d.database_value) == (symbol, "isin", "ERROR", "XS1111111111")
        assert d.message.startswith(f"{kind} symbol belongs to XS1111111111")


def test_the_isin_of_a_proxy_is_not_checked_but_its_currency_is():
    found, report, _ = run()
    assert "PRX" in set(report["symbol"]) and found == []  # its ISIN is that of another fund, on purpose
    d = only(run(db=database({("PRX", "currency"): "CAD"}))[0])
    assert (d.symbol, d.field, d.level) == ("PRX", "currency", "WARN")


def test_a_missing_isin_in_the_database_is_a_warning():
    d = only(run(db=database({("AAA", "isin"): None}))[0])
    assert (d.field, d.level, d.database_value) == ("isin", "WARN", "missing")


def test_currency_is_compared_without_case_so_pence_match_the_database():
    found, _, _ = run()
    assert found == []  # GBp in instruments.csv, GBP in the database
    d = only(run(inst=instruments({("AAA", "price_currency"): "EUR"}))[0])
    assert (d.field, d.ours, d.database_value, d.level) == ("currency", "EUR", "USD", "WARN")


def test_the_country_of_a_share_is_compared_through_its_english_name_and_not_for_a_fund():
    d = only(run(db=database({("AAA", "country"): "Canada"}))[0])
    assert (d.field, d.ours, d.database_value, d.level) == ("country", "United States", "Canada", "WARN")
    assert run(db=database({("FND.L", "country"): "Luxembourg"}))[0] == []


def test_a_country_without_an_english_name_stops_the_check():
    with pytest.raises(RefcheckError, match="no English name"):
        symbols(instruments({("AAA", "country"): "Belgie"}), NAMES)


def test_a_symbol_not_in_the_database_is_a_warning_that_names_the_other_listings_of_its_isin():
    d = only(run(db=database(drop=["FND.L"]))[0])
    assert (d.symbol, d.field, d.database_value, d.level) == ("FND.L", "listing", "not found", "WARN")
    assert d.message.endswith("2 other listing(s): FND.DE, FND.SW")
    d = only(run(db=database(drop=["AAA"]))[0])
    assert (d.database_value, d.message) == ("not found, nor the ISIN", "price symbol not in the Finance Database, nor is the ISIN")


def test_a_record_of_a_missing_listing_goes_stale_when_the_isin_disappears_too():
    record = ("FND", "FND.L", "listing", "not found", "the fund is in it by its ISIN on other listings")
    found, _, _ = run(db=database(drop=["FND.L"]), acc=accepted(record))
    assert only(found).level == "INFO"
    db = database(drop=["FND.L"], changes={("FND.DE", "isin"): "XS2", ("FND.SW", "isin"): "XS2"})
    found, _, _ = run(db=db, acc=accepted(record))
    levels = {(d.symbol, d.field, d.level, d.database_value) for d in found}
    assert ("FND.L", "listing", "WARN", "not found, nor the ISIN") in levels
    assert ("FND.L", "listing", "WARN", "not found") in levels  # the stale record


def test_a_proxy_not_in_the_database_is_not_described_by_the_instrument_isin():
    d = only(run(db=database(drop=["PRX"]))[0])
    assert (d.symbol, d.database_value, d.message) == ("PRX", "not found", "proxy symbol not in the Finance Database")


def test_a_symbol_twice_in_the_database_stops_the_check():
    db = pd.concat([database(), database().iloc[[0]]], ignore_index=True)
    with pytest.raises(RefcheckError, match="more than once"):
        run(db=db)


def test_a_missing_value_in_the_database_can_be_accepted_as_nan():
    found, _, _ = run(db=database({("AAA", "currency"): None}))
    d = only(found)
    assert (d.field, d.database_value, d.level) == ("currency", "nan", "WARN")
    record = ("AAA", "AAA", "currency", "nan", "checked against the exchange")
    assert only(run(db=database({("AAA", "currency"): None}), acc=accepted(record))[0]).level == "INFO"


def test_the_report_names_the_checks_of_each_symbol():
    report = run()[1].set_index("symbol")["checks"]
    assert report["AAA"] == "listing, currency, isin, country"
    assert report["FND.DE"] == "listing, currency, isin"
    assert report["PRX"] == "listing, currency"


def test_a_delisted_symbol_is_a_warning():
    d = only(run(db=database({("AAA", "delisted"): True}))[0])
    assert (d.field, d.level) == ("delisted", "WARN")


def test_a_recorded_difference_is_accepted_only_for_the_same_database_value():
    record = ("AAA", "AAA", "country", "Canada", "domicile, not the headquarters")
    found, report, _ = run(db=database({("AAA", "country"): "Canada"}), acc=accepted(record))
    d = only(found)
    assert (d.level, d.message) == ("INFO", "accepted: domicile, not the headquarters")
    assert report.set_index("symbol").loc["AAA", "result"] == "accepted"
    found, _, _ = run(db=database({("AAA", "country"): "Mexico"}), acc=accepted(record))
    assert {(d.level, d.database_value) for d in found} == {("WARN", "Mexico"), ("WARN", "Canada")}  # new, and the stale record


def test_an_accepted_isin_difference_is_no_longer_an_error():
    record = ("AAA", "AAA", "isin", "XS1111111111", "database error, checked against the issuer's factsheet")
    d = only(run(db=database({("AAA", "isin"): "XS1111111111"}), acc=accepted(record))[0])
    assert d.level == "INFO"


def test_a_recorded_difference_that_no_longer_occurs_is_a_warning():
    d = only(run(acc=accepted(("AAA", "AAA", "country", "Canada", "old reason")))[0])
    assert d.level == "WARN" and "no longer a difference" in d.message


def test_the_report_marks_errors_before_warnings():
    db = database({("AAA", "isin"): "XS1111111111", ("AAA", "currency"): "EUR"})
    _, report, _ = run(db=db)
    assert report.set_index("symbol").loc["AAA", "result"] == "error"


def write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / refcheck.DIFFERENCES_FILE
    path.write_text(text, encoding="utf-8")
    return path


HEADER = ",".join(DIFFERENCE_COLUMNS) + "\n"


@pytest.mark.parametrize("body, problem", [
    ("AAA,AAA,country,Canada,\n", "empty reason"),
    ("AAA,AAA,sector,Tech,why\n", "field 'sector'"),
    ("ZZZ,ZZZ,country,Canada,why\n", "instrument 'ZZZ'"),
    ("AAA,AAA,country,Canada,why\nAAA,AAA,country,Canada,again\n", "more than once"),
])
def test_the_file_of_accepted_differences_is_validated(tmp_path, body, problem):
    with pytest.raises(RefcheckError, match=problem):
        read_accepted(write(tmp_path, HEADER + body), {"AAA"})


def test_the_file_of_accepted_differences_must_exist_with_its_columns(tmp_path):
    with pytest.raises(RefcheckError, match="not found"):
        read_accepted(tmp_path / "missing.csv", {"AAA"})
    with pytest.raises(RefcheckError, match="the columns must be"):
        read_accepted(write(tmp_path, "instrument_id,symbol,reason\n"), {"AAA"})


def test_the_committed_file_of_accepted_differences_is_valid():
    cfg = load_config(ROOT / "config")
    accepted = read_accepted(ROOT / "data" / "reference" / refcheck.DIFFERENCES_FILE, set(cfg.instruments["instrument_id"]))
    checked, _ = symbols(cfg.instruments, cfg.analysis["display"]["country_names"])
    assert set(zip(accepted["instrument_id"], accepted["symbol"])) <= set(zip(checked["instrument_id"], checked["symbol"]))


class FakeDatabase:
    """Stands in for financedatabase: two asset classes whose select() gives the frames given."""

    def __init__(self, equities: pd.DataFrame, etfs: pd.DataFrame, cache_dir: Path):
        self.Equities = lambda: type("E", (), {"select": lambda self, exclude_delisted: equities})()
        self.ETFs = lambda: type("T", (), {"select": lambda self, exclude_delisted: etfs})()
        self.cache_model = type("C", (), {"get_cache_directory": staticmethod(lambda: cache_dir), "REFRESH_SECONDS": 86400})


def fake(monkeypatch, tmp_path, equities, etfs):
    module = FakeDatabase(equities, etfs, tmp_path)
    monkeypatch.setitem(sys.modules, "financedatabase", module)
    monkeypatch.setitem(sys.modules, "financedatabase.cache_model", module.cache_model)
    monkeypatch.setattr(refcheck.metadata, "version", lambda name: "9.9")


EQUITIES = pd.DataFrame({"isin": ["US0000000001"], "currency": ["USD"], "country": ["United States"], "delisted": [False]},
                        index=pd.Index(["AAA"], name="symbol"))
ETFS = pd.DataFrame({"isin": ["IE0000000002"], "currency": ["GBP"], "delisted": [True]}, index=pd.Index(["FND.L"], name="symbol"))


def test_the_database_is_loaded_with_both_asset_classes_and_a_record_of_what_was_loaded(monkeypatch, tmp_path):
    fake(monkeypatch, tmp_path, EQUITIES, ETFS)
    db, info = refcheck.load_database()
    assert list(db["symbol"]) == ["AAA", "FND.L"] and list(db["delisted"]) == [False, True]
    assert db.loc[1, "country"] != db.loc[1, "country"]  # ETFs have no country
    assert info["version"] == "9.9" and len(info["data_sha256"]) == 64 and info["files"] == [] and info["stale"] == []


@pytest.mark.parametrize("equities, etfs, problem", [
    (EQUITIES.drop(columns="delisted"), ETFS, "Equities of the Finance Database have no column delisted"),
    (EQUITIES, ETFS.drop(columns="isin"), "ETFs of the Finance Database have no column isin"),
    (EQUITIES.assign(delisted=[None]), ETFS, "without a symbol or a delisted flag"),
])
def test_a_database_without_a_needed_column_or_flag_stops_the_check(monkeypatch, tmp_path, equities, etfs, problem):
    fake(monkeypatch, tmp_path, equities, etfs)
    with pytest.raises(RefcheckError, match=problem):
        refcheck.load_database()


def test_a_database_file_not_refreshed_by_this_run_is_named(tmp_path):
    import json
    (tmp_path / "remote-a.json").write_text(json.dumps({"url": "https://x/compression/etfs.parquet", "etag": "e1", "checked": 1000.0}))
    (tmp_path / "remote-b.json").write_text(json.dumps({"url": "https://x/compression/equities.parquet", "etag": "e2", "checked": 90000.0}))
    (tmp_path / "remote-c.json").write_text(json.dumps({"url": "https://x/compression/funds.parquet", "checked": 0.0}))
    files, stale = refcheck.database_files(tmp_path, now=100000.0, refresh_seconds=86400)
    assert [f["file"] for f in files] == ["etfs.parquet", "equities.parquet"]
    assert files[0] == {"file": "etfs.parquet", "etag": "e1", "checked": "1970-01-01T00:16:40+00:00"}
    assert stale == ["etfs.parquet was last checked on GitHub at 1970-01-01T00:16:40+00:00: this run used an older copy"]


def test_without_the_package_the_command_says_how_to_install_it(monkeypatch):
    monkeypatch.setitem(sys.modules, "financedatabase", None)
    with pytest.raises(RefcheckError, match=r'pip install -e "\.\[reference\]"'):
        refcheck.load_database()


NAMES_OF_CONFIG = load_config(ROOT / "config").analysis["display"]["country_names"]


INFO = {"version": "test", "data_sha256": "0" * 64, "files": [], "stale": []}


def from_config(cfg) -> pd.DataFrame:
    """A database that agrees with the configuration: every symbol with its ISIN, currency and country."""
    checked, _ = symbols(cfg.instruments, cfg.analysis["display"]["country_names"])
    # WNRG.L is a proxy of WENS and the price symbol of the benchmark WNRG: the database has it with the benchmark's ISIN
    checked = checked.sort_values("kind", key=lambda k: k == "proxy", kind="stable")
    db = checked.drop_duplicates("symbol")[["symbol", "isin", "currency", "country"]].copy()
    db["delisted"] = False
    return db


def test_the_command_writes_its_report_and_fails_on_an_isin_error(tmp_path, monkeypatch, capsys):
    reference = tmp_path / "reference"
    shutil.copytree(ROOT / "data" / "reference", reference)
    write(reference, HEADER)
    db = from_config(load_config(ROOT / "config"))
    monkeypatch.setattr(refcheck, "load_database", lambda: (db, INFO))
    args = ["refcheck", "--config-dir", str(ROOT / "config"), "--reference-dir", str(reference),
            "--output-dir", str(tmp_path / "out"), "--runs-dir", str(tmp_path / "runs")]
    assert cli.main(args) == 0
    out = capsys.readouterr().out
    assert "Result: OK, 0 warnings." in out and "Left out (no ISIN): GOLD." in out
    report = pd.read_csv(next((tmp_path / "out").glob("*.csv")))
    assert len(report) == len(symbols(load_config(ROOT / "config").instruments, NAMES_OF_CONFIG)[0]) and set(report["result"]) == {"ok"}
    assert len(list((tmp_path / "runs").glob("*/manifest.json"))) == 1

    db.loc[db["symbol"] == "V", "isin"] = "XS1111111111"
    assert cli.main(args) == 1
    out = capsys.readouterr().out
    assert "ERROR  V V: price symbol belongs to XS1111111111" in out and "Result: 1 error" in out


def test_the_command_stops_on_an_invalid_file_of_accepted_differences(tmp_path, monkeypatch, capsys):
    reference = tmp_path / "reference"
    shutil.copytree(ROOT / "data" / "reference", reference)
    write(reference, HEADER + "V,V,country,Canada,\n")
    monkeypatch.setattr(refcheck, "load_database", lambda: pytest.fail("the database must not be loaded"))
    args = ["refcheck", "--config-dir", str(ROOT / "config"), "--reference-dir", str(reference),
            "--output-dir", str(tmp_path / "out"), "--runs-dir", str(tmp_path / "runs")]
    assert cli.main(args) == 1
    assert "empty reason" in capsys.readouterr().out
    assert not (tmp_path / "out").exists()


def test_the_command_writes_its_manifest_and_stops_when_the_database_cannot_be_loaded(tmp_path, monkeypatch, capsys):
    import json
    reference = tmp_path / "reference"
    shutil.copytree(ROOT / "data" / "reference", reference)

    def fail():
        raise RefcheckError("the Finance Database could not be loaded: offline")
    monkeypatch.setattr(refcheck, "load_database", fail)
    args = ["refcheck", "--config-dir", str(ROOT / "config"), "--reference-dir", str(reference),
            "--output-dir", str(tmp_path / "out"), "--runs-dir", str(tmp_path / "runs")]
    assert cli.main(args) == 1
    out = capsys.readouterr().out
    assert "could not be loaded: offline" in out and "Result: 1 error. Nothing was checked." in out
    manifest = json.loads(next((tmp_path / "runs").glob("*/manifest.json")).read_text(encoding="utf-8"))
    assert any("could not be loaded" in str(f) for f in manifest["findings"])
    assert not (tmp_path / "out").exists()


def test_the_command_warns_when_the_database_is_an_older_copy(tmp_path, monkeypatch, capsys):
    reference = tmp_path / "reference"
    shutil.copytree(ROOT / "data" / "reference", reference)
    db = from_config(load_config(ROOT / "config"))
    info = dict(INFO, stale=["etfs.parquet was last checked on GitHub at 2026-01-01T00:00:00+00:00: this run used an older copy"])
    monkeypatch.setattr(refcheck, "load_database", lambda: (db, info))
    args = ["refcheck", "--config-dir", str(ROOT / "config"), "--reference-dir", str(reference),
            "--output-dir", str(tmp_path / "out"), "--runs-dir", str(tmp_path / "runs")]
    assert cli.main(args) == 0  # the accepted differences no longer occur on this database, and the copy is old
    out = capsys.readouterr().out
    assert "WARN   Finance Database: etfs.parquet was last checked" in out
