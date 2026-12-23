"""The Power BI export and `portfolio run` (build step 4b).

Golden tests: the export of notebook 06 gives the 18 Power BI tables of the
frozen baseline exactly, both from the baseline's own model and risk tables and
end to end from its raw downloads (market, model, risk and export in one go).
They fail, never skip, when the private baseline is missing. The tables added
after version 1.0 (D33) are not in the baseline; they are tested against the
risk stage they come from.
"""

import json

import pandas as pd
import pytest

from portfolio_analysis import pipeline
from portfolio_analysis.cli import main
from portfolio_analysis.export.powerbi import ADDED_TABLES, TABLES, V1_TABLES, build_added, build_powerbi
from portfolio_analysis.model.layer_stage import COLUMNS as LAYER_COLUMNS
from portfolio_analysis.model.layer_stage import LAYER_TABLES
from portfolio_analysis.model.risk_stage import EXTRA_TABLES
from portfolio_analysis.monitor.stage import MONITOR_TABLES
from portfolio_analysis.model.risk_stage import TABLES as RISK_TABLES
from test_market import (NOW, BASELINE, BASELINE_AS_OF, REFERENCE_DIR, baseline_reference, cfg, config_without_live,  # noqa: F401  (fixtures)
                         fake_sources, reference_without_live)
from test_model import NB04_TABLES


NO_LAYERS = {name: pd.DataFrame(columns=columns) for name, columns in LAYER_COLUMNS.items()}


def baseline_table(folder: str, name: str) -> pd.DataFrame:
    return pd.read_parquet(BASELINE / folder / f"{name}.parquet")


# D50: the drawdown counts the starting value as a peak. Of the baseline's exported tables this changes one value:
# the drawdown of MSCI World (IWDA) on its first day, which fell, from 0 to the fall (its growth minus 1).
D50_CHANGES = [("fact_returns", "MSCI World (IWDA)", pd.Timestamp("2019-01-03"))]


def expected_powerbi(name: str) -> pd.DataFrame:
    """The baseline's Power BI table with the changes decided after it, each named; nothing else may differ."""
    table = baseline_table("powerbi", name)
    for changed, series, date in D50_CHANGES:
        if changed == name:
            row = (table["series"] == series) & (table["date"] == date)
            assert row.sum() == 1 and table.loc[row, "drawdown"].iloc[0] == 0.0, "the baseline value D50 changes"
            table.loc[row, "drawdown"] = table.loc[row, "growth"] - 1
    return table


@pytest.fixture(scope="module")
def analysis(cfg, baseline_reference):
    md = pipeline.process_market_data(cfg, BASELINE / "raw", baseline_reference, as_of=BASELINE_AS_OF)
    return pipeline.analyse(cfg, md)


# ---------------------------------------------------------------------------- golden tests

@pytest.mark.parametrize("name", V1_TABLES)
def test_export_of_the_baseline_tables_equals_notebook_06(cfg, name):
    model_tables = {n: baseline_table("processed", n) for n in NB04_TABLES}
    risk_tables = {n: baseline_table("processed", n) for n in RISK_TABLES}
    ours = build_powerbi(cfg, model_tables, risk_tables)[name]
    pd.testing.assert_frame_equal(ours, expected_powerbi(name), check_exact=True)


@pytest.mark.parametrize("name", V1_TABLES)
def test_end_to_end_from_the_raw_downloads_equals_the_baseline(analysis, name):
    pd.testing.assert_frame_equal(analysis.powerbi[name], expected_powerbi(name), check_exact=True)


def test_d50_changes_exactly_the_named_value():
    """The one exported value D50 changes differs from the baseline by the fall of the first day, -0.65%."""
    changed = expected_powerbi("fact_returns").compare(baseline_table("powerbi", "fact_returns"))
    assert len(changed) == 1
    assert changed.iloc[0][("drawdown", "self")] == pytest.approx(-0.006481228816759388, rel=1e-12)


def test_every_power_bi_table_of_the_baseline_is_made():
    assert {p.stem for p in (BASELINE / "powerbi").glob("*.parquet")} == set(V1_TABLES)
    assert not set(ADDED_TABLES) & set(V1_TABLES)


# ---------------------------------------------------------------------------- tables added after version 1.0 (D33)

def test_block_correlation_is_the_risk_stage_value_unchanged(analysis):
    exported = analysis.powerbi["fact_block_correlation"]
    pd.testing.assert_frame_equal(exported, analysis.extras["block_correlation"], check_exact=True)
    full = exported.loc[exported["period"] == "full period", "correlation"]
    assert len(full) == 1 and round(full.iloc[0], 3) == 0.630  # the baseline value in docs/baseline_differences.md


def test_block_correlation_is_that_of_the_weekly_blocks_the_chart_draws(cfg, analysis):
    # Recomputed here from the pie returns and the target weights: the reference line and the rolling
    # 52-week line of the chart must come from the same weekly returns of block A and block B
    pies = analysis.model.pie_returns.dropna()
    weights = analysis.model.holdings.groupby("pie")["weight_in_portfolio"].sum()
    blocks = pd.DataFrame({b: pies[p].mul(weights[p]).sum(axis=1) / weights[p].sum() for b, p in cfg.portfolio.latest.blocks.items()})
    weekly = ((1 + blocks).resample("W-FRI").prod(min_count=1) - 1).dropna()
    exported = analysis.powerbi["fact_block_correlation"].set_index("period")["correlation"]
    assert exported["full period"] == pytest.approx(weekly["A"].corr(weekly["B"]), abs=1e-12)
    rolling = analysis.powerbi["fact_rolling"].query("series == 'corr A-B (52w)'").set_index("date")["value"]
    ours = weekly["A"].rolling(52).corr(weekly["B"]).dropna()
    assert len(rolling) == len(ours) and (rolling.index == ours.index).all()
    assert (rolling - ours).abs().max() < 1e-12


@pytest.mark.parametrize("change, message", [
    (lambda d: d[d["period"] != "full period"], "exactly one 'full period' row"),
    (lambda d: pd.concat([d, d.head(1)], ignore_index=True), "exactly one 'full period' row"),
    (lambda d: d.assign(correlation=float("nan")), "empty or outside"),
    (lambda d: d.rename(columns={"correlation": "value"}), "other columns"),
])
def test_block_correlation_that_cannot_be_drawn_stops_the_export(change, message):
    good = pd.DataFrame({"period": ["full period", "2019-2021"], "correlation": [0.63, 0.7]})
    assert list(build_added({"block_correlation": good}, NO_LAYERS)) == ADDED_TABLES
    with pytest.raises(AssertionError, match=message):
        build_added({"block_correlation": change(good)}, NO_LAYERS)


# ---------------------------------------------------------------------------- writing

def test_written_tables_read_back_equal(analysis, tmp_path):
    outputs = pipeline.write_analysis(analysis, tmp_path / "model", tmp_path / "powerbi", {"run": "test"})
    names = {p.name for p in (tmp_path / "model").iterdir()}
    assert names == {f"{n}.parquet" for n in [*NB04_TABLES, *RISK_TABLES, "real_returns_subperiods", *EXTRA_TABLES, *LAYER_TABLES]} | {"run.json"}
    assert {p.name for p in (tmp_path / "powerbi").iterdir()} == {f"{n}.parquet" for n in TABLES} | {"run.json"}
    assert len(outputs) == len(names) + len(TABLES) + 1
    for name in NB04_TABLES + RISK_TABLES:  # the form notebooks 04 and 05 wrote, so the new notebooks read what the old ones did
        pd.testing.assert_frame_equal(pd.read_parquet(tmp_path / "model" / f"{name}.parquet"), baseline_table("processed", name), check_exact=True)
    for name in V1_TABLES:
        pd.testing.assert_frame_equal(pd.read_parquet(tmp_path / "powerbi" / f"{name}.parquet"), expected_powerbi(name), check_exact=True)
    for name in ADDED_TABLES:
        pd.testing.assert_frame_equal(pd.read_parquet(tmp_path / "powerbi" / f"{name}.parquet"), analysis.powerbi[name], check_exact=True)
    assert json.loads((tmp_path / "model" / "run.json").read_text(encoding="utf-8"))["hicp_last"] == "2025-12"


def test_a_new_run_replaces_the_folders_as_a_whole(analysis, tmp_path):
    for folder in ["model", "powerbi"]:
        (tmp_path / folder).mkdir()
        (tmp_path / folder / "left_over.parquet").write_bytes(b"old")
    pipeline.write_analysis(analysis, tmp_path / "model", tmp_path / "powerbi", {"run": "test"})
    assert not (tmp_path / "model" / "left_over.parquet").exists() and not (tmp_path / "powerbi" / "left_over.parquet").exists()
    assert not list(tmp_path.glob("*.tmp")) and not list(tmp_path.glob("*.old"))


def test_a_folder_held_for_a_moment_is_renamed_after_a_retry(tmp_path, monkeypatch):
    from pathlib import Path
    real_rename, calls = Path.rename, []

    def held_twice(self, target):
        calls.append(self.name)
        if len(calls) <= 2:
            raise PermissionError("[WinError 5] Access is denied")
        return real_rename(self, target)
    monkeypatch.setattr(Path, "rename", held_twice)
    (tmp_path / "a").mkdir()
    pipeline._rename(tmp_path / "a", tmp_path / "b", wait=0)
    assert (tmp_path / "b").is_dir() and len(calls) == 3
    with pytest.raises(PermissionError):  # held longer than the attempts: the error reaches the command, which reports it
        calls.clear()
        monkeypatch.setattr(Path, "rename", lambda self, target: (_ for _ in ()).throw(PermissionError("held")))
        pipeline._rename(tmp_path / "b", tmp_path / "c", attempts=3, wait=0)


# ---------------------------------------------------------------------------- command line

@pytest.fixture
def run_args(cfg, fake_sources, tmp_path):
    pipeline.download_market_data(cfg, tmp_path / "processed" / "raw", NOW, **fake_sources)
    config_dir = config_without_live(tmp_path / "config")
    return ["run", "--offline", "20261129-2100", "--processed-dir", str(tmp_path / "processed"), "--runs-dir", str(tmp_path / "runs"),
            "--powerbi-dir", str(tmp_path / "powerbi"), "--config-dir", str(config_dir)]


def manifest(tmp_path) -> dict:
    return json.loads(next((tmp_path / "runs").glob("*/manifest.json")).read_text(encoding="utf-8"))


def test_cli_run_writes_everything(run_args, tmp_path, capsys):
    code = main(run_args + ["--reference-dir", str(reference_without_live(REFERENCE_DIR, tmp_path / "ref_current"))])
    out = capsys.readouterr().out
    assert code == 0, out
    assert "Result: OK, 3 warnings. Written: market data to" in out and f"{len(TABLES)} Power BI tables" in out
    assert out.count("WARN   Thesis monitor: no ea_") == 2  # the baseline's ECB HICP ends in December 2025 (D46)
    assert "Thesis monitor: signals up to 2026-10-31; no theses recorded yet." in out
    assert "Scenarios (context only: before the limit was fixed): 3m " in out and "; 12m " in out
    assert "Portfolio (monthly rebalanced):" in out and "Real returns up to 2025-12" in out
    assert len(list((tmp_path / "processed" / "market").glob("*.parquet"))) == len(pipeline.MARKET_FILES)
    assert len(list((tmp_path / "processed" / "model").glob("*.parquet"))) == len(NB04_TABLES) + len(RISK_TABLES) + 1 + len(EXTRA_TABLES) + len(LAYER_TABLES)
    assert len(list((tmp_path / "powerbi").glob("*.parquet"))) == len(TABLES)
    assert sorted(p.stem for p in (tmp_path / "processed" / "monitor").glob("*.parquet")) == sorted(MONITOR_TABLES)
    m = manifest(tmp_path)
    assert m["result"] == "ok" and m["command"] == "portfolio run --offline 20261129-2100"
    assert len(m["outputs_sha256"]) == len(pipeline.MARKET_FILES) + len(NB04_TABLES) + len(RISK_TABLES) + 1 + len(EXTRA_TABLES) + len(LAYER_TABLES) + len(TABLES) + len(MONITOR_TABLES) + 4
    run_info = json.loads((tmp_path / "powerbi" / "run.json").read_text(encoding="utf-8"))
    assert run_info["raw_folder"].endswith("20261129-2100") and run_info["as_of"] == "2026-11-29"


def test_cli_run_with_a_market_error_writes_nothing(run_args, baseline_reference, tmp_path, capsys):
    # With the baseline overrides the INDO.PA flag is neither corrected nor reviewed
    code = main(run_args + ["--reference-dir", str(reference_without_live(baseline_reference, tmp_path / "ref_baseline"))])
    out = capsys.readouterr().out
    assert code == 1 and "ERROR  Price INDO.PA 2020-03-13: flagged" in out and "Nothing was written to" in out
    assert not any((tmp_path / p).exists() for p in ["processed/market", "processed/model", "processed/monitor", "powerbi"])
    assert manifest(tmp_path)["result"] == "failed" and manifest(tmp_path)["outputs_sha256"] == {}


def test_cli_run_with_an_analysis_error_writes_nothing(run_args, tmp_path, capsys, monkeypatch):
    def broken(cfg, md):
        raise ValueError("the HICP misses the months ['2024-05']; download again")
    monkeypatch.setattr(pipeline, "analyse", broken)
    code = main(run_args + ["--reference-dir", str(reference_without_live(REFERENCE_DIR, tmp_path / "ref_current"))])
    out = capsys.readouterr().out
    assert code == 1 and "ERROR  Analysis: ValueError: the HICP misses the months" in out and "Nothing was written to" in out
    assert not any((tmp_path / p).exists() for p in ["processed/market", "processed/model", "processed/monitor", "powerbi"])


def test_cli_run_with_a_monitor_error_writes_nothing(run_args, tmp_path, capsys, monkeypatch):
    from portfolio_analysis import cli
    from portfolio_analysis.monitor.signals import MonitorError

    def broken(cfg, md, model, config_dir):
        raise MonitorError("thesis t: no value for block_b_vs_a at 2027-03-31")
    monkeypatch.setattr(cli, "run_monitor", broken)
    code = main(run_args + ["--reference-dir", str(reference_without_live(REFERENCE_DIR, tmp_path / "ref_current"))])
    out = capsys.readouterr().out
    assert code == 1 and "ERROR  Thesis monitor: MonitorError: thesis t: no value" in out and "Nothing was written to" in out
    assert not any((tmp_path / p).exists() for p in ["processed/market", "processed/model", "processed/monitor", "powerbi"])


def held(prefix: str, real_rename):
    """_rename that fails for every folder whose name starts with prefix, as if a program held it."""
    def rename(source, target, attempts=10, wait=0.5):
        if source.name.startswith(prefix) or target.name.startswith(prefix):
            raise PermissionError(f"[WinError 5] Access is denied: '{source}'")
        return real_rename(source, target, attempts, wait)
    return rename


def test_cli_run_with_power_bi_held_writes_nothing(run_args, tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(pipeline, "_rename", held("powerbi", pipeline._rename))
    code = main(run_args + ["--reference-dir", str(reference_without_live(REFERENCE_DIR, tmp_path / "ref_current"))])
    out = capsys.readouterr().out
    assert code == 1 and "ERROR  Writing results:" in out and "close it and run again" in out and "Nothing was written to" in out
    assert not any((tmp_path / p).exists() for p in ["processed/market", "processed/model", "processed/monitor", "powerbi"])
    assert not list(tmp_path.rglob("*.tmp"))  # the staged copies are removed
    m = manifest(tmp_path)
    assert m["result"] == "failed" and m["outputs_sha256"] == {}


def test_cli_run_that_stops_halfway_lists_what_was_written(run_args, tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(pipeline, "_rename", held("model", pipeline._rename))
    code = main(run_args + ["--reference-dir", str(reference_without_live(REFERENCE_DIR, tmp_path / "ref_current"))])
    out = capsys.readouterr().out
    assert code == 1 and "Not every folder was written; see the manifest" in out
    assert (tmp_path / "powerbi").is_dir() and not (tmp_path / "processed" / "model").exists() and not (tmp_path / "processed" / "market").exists()
    m = manifest(tmp_path)
    assert len(m["outputs_sha256"]) == len(TABLES) + 1 and all("powerbi" in k for k in m["outputs_sha256"])


def test_a_folder_that_cannot_be_replaced_is_restored(tmp_path, monkeypatch):
    out_dir = tmp_path / "model"
    out_dir.mkdir()
    (out_dir / "previous.parquet").write_bytes(b"previous run")
    staged = pipeline._stage(out_dir, {"new.parquet": (pd.DataFrame({"a": [1]}), False)}, {"run": "new"})
    real = pipeline._rename

    def tmp_held(source, target, attempts=10, wait=0.5):
        if source.name == "model.tmp":
            raise PermissionError("held")
        return real(source, target, attempts, wait)
    monkeypatch.setattr(pipeline, "_rename", tmp_held)
    with pytest.raises(pipeline.WriteError, match="it is unchanged") as err:
        pipeline._swap([staged])
    assert err.value.outputs == {}
    assert [p.name for p in out_dir.iterdir()] == ["previous.parquet"] and not (tmp_path / "model.old").exists()
