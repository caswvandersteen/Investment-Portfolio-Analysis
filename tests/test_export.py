"""The Power BI export and `portfolio run` (build step 4b).

Golden tests: the export of notebook 06 gives the 18 Power BI tables of the
frozen baseline exactly, both from the baseline's own model and risk tables and
end to end from its raw downloads (market, model, risk and export in one go).
They fail, never skip, when the private baseline is missing.
"""

import json

import pandas as pd
import pytest

from portfolio_analysis import pipeline
from portfolio_analysis.cli import main
from portfolio_analysis.export.powerbi import TABLES, build_powerbi
from portfolio_analysis.model.risk_stage import EXTRA_TABLES
from portfolio_analysis.model.risk_stage import TABLES as RISK_TABLES
from test_market import (NOW, BASELINE, BASELINE_AS_OF, REFERENCE_DIR, baseline_reference, cfg, config_without_live,  # noqa: F401  (fixtures)
                         fake_sources, reference_without_live)
from test_model import NB04_TABLES


def baseline_table(folder: str, name: str) -> pd.DataFrame:
    return pd.read_parquet(BASELINE / folder / f"{name}.parquet")


@pytest.fixture(scope="module")
def analysis(cfg, baseline_reference):
    md = pipeline.process_market_data(cfg, BASELINE / "raw", baseline_reference, as_of=BASELINE_AS_OF)
    return pipeline.analyse(cfg, md)


# ---------------------------------------------------------------------------- golden tests

@pytest.mark.parametrize("name", TABLES)
def test_export_of_the_baseline_tables_equals_notebook_06(cfg, name):
    model_tables = {n: baseline_table("processed", n) for n in NB04_TABLES}
    risk_tables = {n: baseline_table("processed", n) for n in RISK_TABLES}
    ours = build_powerbi(cfg, model_tables, risk_tables)[name]
    pd.testing.assert_frame_equal(ours, baseline_table("powerbi", name), check_exact=True)


@pytest.mark.parametrize("name", TABLES)
def test_end_to_end_from_the_raw_downloads_equals_the_baseline(analysis, name):
    pd.testing.assert_frame_equal(analysis.powerbi[name], baseline_table("powerbi", name), check_exact=True)


def test_every_power_bi_table_of_the_baseline_is_made():
    assert {p.stem for p in (BASELINE / "powerbi").glob("*.parquet")} == set(TABLES)


# ---------------------------------------------------------------------------- writing

def test_written_tables_read_back_equal(analysis, tmp_path):
    outputs = pipeline.write_analysis(analysis, tmp_path / "model", tmp_path / "powerbi", {"run": "test"})
    names = {p.name for p in (tmp_path / "model").iterdir()}
    assert names == {f"{n}.parquet" for n in [*NB04_TABLES, *RISK_TABLES, "real_returns_subperiods", *EXTRA_TABLES]} | {"run.json"}
    assert {p.name for p in (tmp_path / "powerbi").iterdir()} == {f"{n}.parquet" for n in TABLES} | {"run.json"}
    assert len(outputs) == len(names) + len(TABLES) + 1
    for name in NB04_TABLES + RISK_TABLES:  # the form notebooks 04 and 05 wrote, so the new notebooks read what the old ones did
        pd.testing.assert_frame_equal(pd.read_parquet(tmp_path / "model" / f"{name}.parquet"), baseline_table("processed", name), check_exact=True)
    for name in TABLES:
        pd.testing.assert_frame_equal(pd.read_parquet(tmp_path / "powerbi" / f"{name}.parquet"), baseline_table("powerbi", name), check_exact=True)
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
    assert "Result: OK, 1 warning. Written: market data to" in out and "18 Power BI tables" in out
    assert "Portfolio (monthly rebalanced):" in out and "Real returns up to 2025-12" in out
    assert len(list((tmp_path / "processed" / "market").glob("*.parquet"))) == len(pipeline.MARKET_FILES)
    assert len(list((tmp_path / "processed" / "model").glob("*.parquet"))) == len(NB04_TABLES) + len(RISK_TABLES) + 1 + len(EXTRA_TABLES)
    assert len(list((tmp_path / "powerbi").glob("*.parquet"))) == len(TABLES)
    m = manifest(tmp_path)
    assert m["result"] == "ok" and m["command"] == "portfolio run --offline 20261129-2100"
    assert len(m["outputs_sha256"]) == len(pipeline.MARKET_FILES) + len(NB04_TABLES) + len(RISK_TABLES) + 1 + len(EXTRA_TABLES) + len(TABLES) + 3
    run_info = json.loads((tmp_path / "powerbi" / "run.json").read_text(encoding="utf-8"))
    assert run_info["raw_folder"].endswith("20261129-2100") and run_info["as_of"] == "2026-11-29"


def test_cli_run_with_a_market_error_writes_nothing(run_args, baseline_reference, tmp_path, capsys):
    # With the baseline overrides the INDO.PA flag is neither corrected nor reviewed
    code = main(run_args + ["--reference-dir", str(reference_without_live(baseline_reference, tmp_path / "ref_baseline"))])
    out = capsys.readouterr().out
    assert code == 1 and "ERROR  Price INDO.PA 2020-03-13: flagged" in out and "Nothing was written to" in out
    assert not any((tmp_path / p).exists() for p in ["processed/market", "processed/model", "powerbi"])
    assert manifest(tmp_path)["result"] == "failed" and manifest(tmp_path)["outputs_sha256"] == {}


def test_cli_run_with_an_analysis_error_writes_nothing(run_args, tmp_path, capsys, monkeypatch):
    def broken(cfg, md):
        raise ValueError("the HICP misses the months ['2024-05']; download again")
    monkeypatch.setattr(pipeline, "analyse", broken)
    code = main(run_args + ["--reference-dir", str(reference_without_live(REFERENCE_DIR, tmp_path / "ref_current"))])
    out = capsys.readouterr().out
    assert code == 1 and "ERROR  Analysis: ValueError: the HICP misses the months" in out and "Nothing was written to" in out
    assert not any((tmp_path / p).exists() for p in ["processed/market", "processed/model", "powerbi"])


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
    assert not any((tmp_path / p).exists() for p in ["processed/market", "processed/model", "powerbi"])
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
