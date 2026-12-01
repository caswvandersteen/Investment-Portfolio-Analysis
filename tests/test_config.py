"""The configuration in config/ against its sources: the frozen baseline, yahoo_symbols.csv and the notebooks.

These tests prove the one-off migration (scripts/migrate_workbook.py) copied
everything unchanged. The baseline is private (data/processed/ is never
tracked); when it is missing the holdings test fails instead of being skipped.
"""

import ast
import csv
import datetime as dt
import io
from pathlib import Path

import nbformat
import pandas as pd
import pytest

from portfolio_analysis.config import (
    INSTRUMENT_COLUMNS,
    ConfigError,
    build_holdings,
    ecb_currencies,
    load_config,
    read_instruments,
)

ROOT = Path(__file__).resolve().parents[1]
CONFIG_DIR = ROOT / "config"
BASELINE = ROOT / "data" / "processed" / "baseline_20261129"
NOT_IN_CONFIG = {"pie_sheet"}  # workbook sheet name, e.g. "1) Kwaliteit"; not part of the configuration

# The migration tests compare version 1 and the migrated instruments with their sources. A later
# portfolio version or a new instrument must not make them fail (and must never be "fixed" here).


@pytest.fixture(scope="module")
def cfg():
    return load_config(CONFIG_DIR)


def notebook_constants(name: str) -> dict:
    """Every literal assigned to a name in the code cells of a notebook."""
    nb = nbformat.read(ROOT / "notebooks" / "v1" / name, as_version=4)
    found = {}
    for cell in nb.cells:
        if cell.cell_type != "code":
            continue
        for node in ast.parse(cell.source).body:
            if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                try:
                    found[node.targets[0].id] = ast.literal_eval(node.value)
                except ValueError:
                    pass
    return found


def to_dates(window):
    return tuple(dt.date.fromisoformat(d) for d in window)


# ---------------------------------------------------------------------------- holdings versus the baseline

def test_holdings_equal_baseline_column_by_column(cfg):
    path = BASELINE / "processed" / "holdings.parquet"
    assert path.exists(), f"Baseline not found: {path}. Run scripts/freeze_baseline.py first."
    baseline = pd.read_parquet(path)
    built = build_holdings(cfg.instruments, cfg.portfolio.versions[0])

    expected_columns = [c for c in baseline.columns if c not in NOT_IN_CONFIG]
    assert set(NOT_IN_CONFIG) <= set(baseline.columns), "An excluded column no longer exists in the baseline"
    assert list(built.columns) == expected_columns
    assert len(built) == len(baseline)
    for col in expected_columns:
        pd.testing.assert_series_equal(built[col], baseline[col], check_exact=True, obj=f"holdings column {col!r}")


def test_version_1_is_at_inception(cfg):
    first = cfg.portfolio.versions[0]
    assert first.version == 1
    assert first.valid_from == dt.date(2026, 10, 31)
    assert cfg.portfolio.version_on(dt.date(2026, 10, 31)) is first
    with pytest.raises(ValueError):
        cfg.portfolio.version_on(dt.date(2026, 10, 30))


# ---------------------------------------------------------------------------- instruments versus yahoo_symbols.csv

def test_instruments_match_yahoo_symbols(cfg):
    symbols = pd.read_csv(ROOT / "data" / "reference" / "yahoo_symbols.csv", keep_default_na=False, na_values=[""], dtype="str")
    migrated = cfg.instruments[cfg.instruments["instrument_id"].isin(symbols["ticker"])]
    inst = migrated.set_index("instrument_id")
    assert list(inst.index) == list(symbols["ticker"]), "Every row of yahoo_symbols.csv is migrated, in the same order"
    mapping = {
        "role": "instrument_role", "yahoo_symbol": "price_symbol", "series_type": "series_type",
        "expected_currency": "price_currency", "note": "note", "proxy_symbol": "proxy_symbol", "proxy_currency": "proxy_currency",
    }
    assert set(mapping) == set(symbols.columns) - {"ticker"}, "Every column of yahoo_symbols.csv is migrated"
    for source, target in mapping.items():
        pd.testing.assert_series_equal(inst[target].reset_index(drop=True), symbols[source], check_names=False, obj=f"{source} -> {target}")
    assert (inst["price_source"] == "yahoo").all()


def test_ecb_currencies_derived_as_in_notebook_02(cfg):
    assert set(ecb_currencies(cfg.instruments)) == set(notebook_constants("02_market_data.ipynb")["ECB_CURRENCIES"])


def test_benchmark_rows_have_name_and_isin(cfg):
    benchmarks = cfg.instruments[cfg.instruments["instrument_role"] == "benchmark"]
    assert len(benchmarks) == 8
    assert benchmarks["isin"].notna().all() and benchmarks["name"].notna().all()


# ---------------------------------------------------------------------------- constants versus the notebooks

def test_benchmarks_match_notebook_04(cfg):
    nb04 = notebook_constants("04_performance.ipynb")
    assert cfg.portfolio.main_benchmark == nb04["MAIN_BENCHMARK"]
    for version in cfg.portfolio.versions:
        assert {name: pie.benchmark for name, pie in version.pies.items()} == nb04["PIE_BENCHMARKS"]


def test_taiwan_values_match_notebook_05(cfg):
    nb05 = notebook_constants("05_risk.ipynb")
    version_1 = [h for pie in cfg.portfolio.versions[0].pies.values() for h in pie.holdings]
    holdings = cfg.instruments.set_index("instrument_id").loc[version_1]
    for ticker, row in holdings.iterrows():
        explicit = ticker in nb05["TAIWAN"]
        expected = nb05["TAIWAN"][ticker] if explicit else nb05["TAIWAN_DEFAULT"]
        assert (row["taiwan_blockade"], row["taiwan_invasion"]) == expected, ticker
        assert row["taiwan_source"] == ("explicit" if explicit else "default_v1"), ticker
    assert (holdings["taiwan_source"] == "default_v1").sum() == len(version_1) - len(nb05["TAIWAN"])


def test_analysis_settings_match_notebooks(cfg):
    a = cfg.analysis
    nb01, nb02 = notebook_constants("01_load_holdings.ipynb"), notebook_constants("02_market_data.ipynb")
    nb04, nb05 = notebook_constants("04_performance.ipynb"), notebook_constants("05_risk.ipynb")
    nb06 = notebook_constants("06_powerbi_export.ipynb")

    assert a["backtest"]["start"] == dt.date.fromisoformat(nb02["START"])
    for nb in (nb04, nb05):
        assert a["subperiods"] == {k: to_dates(w) for k, w in nb["SUBPERIODS"].items()}
    assert a["stress_windows"] == {k: to_dates(w) for k, w in nb05["STRESS_WINDOWS"].items()}
    assert a["scenarios"] == nb05["WORLDS"]
    assert a["taiwan"]["usd_move"] == nb05["USD_MOVE"]
    migrated = ["max_fill_days", "jump_threshold", "spike_threshold", "spike_reversal_share"]  # the rest was added in step 2
    assert {k: a["data_checks"][k] for k in migrated} == {"max_fill_days": nb02["MAX_FILL_DAYS"], "jump_threshold": nb02["JUMP_THRESHOLD"],
                                                          "spike_threshold": nb02["SPIKE_THRESHOLD"], "spike_reversal_share": 0.5}
    var = a["var"]
    assert (var["month_days"], var["confidence"], var["n_simulations"], var["seed"]) == (
        nb05["MONTH_DAYS"], nb05["CONFIDENCE"], nb05["N_SIMULATIONS"], nb05["SEED"])
    assert var["recent_days"] == 2 * 252
    assert a["drivers"]["map"] == nb01["DRIVER_MAP"]
    assert a["drivers"]["pies"] == ["Energie", "Mijnbouw"]
    assert a["display"]["econ_labels"] == nb01["ECON_LABELS"] == nb06["ECON_LABELS"] == nb05["econ_columns"]
    assert a["display"]["pie_benchmark_labels"] == nb06["PIE_BENCHMARK_LABELS"]
    assert a["display"]["country_names"] == nb06["COUNTRY_EN"]
    assert a["display"]["coverage_dates"] == [dt.date.fromisoformat(d) for d in nb02["key_dates"]]


def test_values_hard_coded_in_notebook_05_and_risk_module(cfg):
    """Settings that were literals in code, not named constants: check they still read the same."""
    import inspect

    from portfolio_analysis import risk

    params = inspect.signature(risk.ewma_volatility).parameters
    assert cfg.analysis["var"]["ewma_lambda"] == params["lam"].default
    assert cfg.analysis["var"]["ewma_seed_days"] == params["seed_days"].default
    source = "\n".join(c.source for c in nbformat.read(ROOT / "notebooks" / "v1" / "05_risk.ipynb", as_version=4).cells)
    assert "rolling(250)" in source and "rolling(52)" in source and "rolling(63)" in source
    assert "np.sqrt(0.94 *" in source
    assert "level = 0.99" in source and cfg.analysis["var"]["backtest_confidence"] == 0.99


# ---------------------------------------------------------------------------- reading instruments.csv

def test_instruments_file_has_the_schema_columns():
    header = (CONFIG_DIR / "instruments.csv").read_text(encoding="utf-8").splitlines()[0]
    assert header.split(",") == INSTRUMENT_COLUMNS


def test_floats_read_back_exactly():
    text = (CONFIG_DIR / "instruments.csv").read_text(encoding="utf-8")
    table = read_instruments(CONFIG_DIR / "instruments.csv")
    assert table.loc[table["instrument_id"] == "V", "econ_usd"].item() == 1.0
    # repr() of every float in the file reproduces the text in the file
    for value in table["ter"].dropna():
        assert repr(value) in text


def test_semicolon_file_is_rejected(tmp_path):
    path = tmp_path / "instruments.csv"
    path.write_text(";".join(INSTRUMENT_COLUMNS) + "\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="semicolon"):
        read_instruments(path)


def test_byte_order_mark_is_rejected(tmp_path):
    path = tmp_path / "instruments.csv"
    path.write_bytes(b"\xef\xbb\xbf" + (CONFIG_DIR / "instruments.csv").read_bytes())
    with pytest.raises(ConfigError, match="byte-order mark"):
        read_instruments(path)


def test_decimal_comma_is_rejected(tmp_path):
    path = tmp_path / "instruments.csv"
    lines = (CONFIG_DIR / "instruments.csv").read_text(encoding="utf-8").splitlines()
    header = lines[0].split(",")
    row = next(csv.reader([lines[1]]))
    row[header.index("score")] = "8,9"
    buf = io.StringIO()
    csv.writer(buf, lineterminator="\n").writerows([header, row])
    path.write_text(buf.getvalue(), encoding="utf-8")
    with pytest.raises(ConfigError, match="not a number"):
        read_instruments(path)
