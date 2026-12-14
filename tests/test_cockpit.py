"""The private cockpit (D42): its loaders, figures, command and pages, on the synthetic live record of test_live.

The project folder is built the way the commands leave it: output/live/<date>/
written by write_private, a run manifest naming those files, market and model
run.json files and the reference files.
"""

import datetime as dt
import hashlib
import json
from pathlib import Path

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from portfolio_analysis import cli
from portfolio_analysis.cockpit import charts, data
from portfolio_analysis.live import report
from portfolio_analysis.live.run import write_private
from test_live import DATE, measured, setup  # noqa: F401  (the synthetic live record)

ROOT = Path(__file__).resolve().parents[1]
COCKPIT = ROOT / "src" / "portfolio_analysis" / "cockpit"


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_manifest(project: Path, name: str, command: str, outputs: dict, result="ok", findings=(), inputs=None,
                   download="20261130-2330") -> None:
    folder = project / "output" / "runs" / name
    folder.mkdir(parents=True)
    started = dt.datetime.strptime(name, "%Y%m%d-%H%M%S").astimezone()
    (folder / "manifest.json").write_text(json.dumps({
        "command": command, "started": started.isoformat(), "result": result, "findings": list(findings),
        "outputs_sha256": outputs, "inputs_sha256": inputs or {}, "market_raw_folder": download}), encoding="utf-8")


def write_market(project: Path, raw="20261130-2330", model_raw="20261130-2330") -> None:
    (project / "data" / "processed" / "raw" / raw).mkdir(parents=True)
    (project / "data" / "processed" / "raw" / raw / "download.json").write_text(
        json.dumps({"downloaded_at": "2026-11-30T23:30:00+01:00"}), encoding="utf-8")
    for sub, folder in [("market", raw), ("model", model_raw)]:
        (project / "data" / "processed" / sub).mkdir(parents=True)
        (project / "data" / "processed" / sub / "run.json").write_text(json.dumps({
            "raw_folder": f"data/processed/raw/{folder}", "as_of": "2026-11-30", "last_dates": {"yahoo": "2026-11-30"},
            "run": "output/runs/20261130-233500"}), encoding="utf-8")


@pytest.fixture
def project(setup, tmp_path):
    """A project folder as the commands leave it after the measurement of 30 November."""
    root = tmp_path / "project"
    _, _, reference = setup
    (root / "config").mkdir(parents=True)
    for p in (tmp_path / "config").iterdir():
        (root / "config" / p.name).write_bytes(p.read_bytes())
    result = measured(setup)
    assert not result.errors, result.errors
    folder = root / "output" / "live" / DATE.isoformat()
    hashes = write_private(result, folder)
    write_manifest(root, "20261201-171851", f"portfolio live --date {DATE}",
                   {f"output/live/{DATE}/{k}": v for k, v in hashes.items()},
                   findings=[{"level": "WARN", "location": "Prices", "message": "an old price"}],
                   inputs={name: sha(root / name) for name in data.CONFIG_FILES})
    write_private(result, folder / "draft")  # a draft and a backup are never shown as measurements
    write_private(result, root / "output" / "live" / f"{DATE}_before_correction")
    write_market(root)
    (root / "data" / "reference").mkdir(parents=True)
    for p in reference.iterdir():
        (root / "data" / "reference" / p.name).write_bytes(p.read_bytes())
    return data.Project(root), result


# ---------------------------------------------------------------------------- loaders

def test_measurement_dates_are_final_month_ends_only(project, tmp_path):
    p, _ = project
    (p.live_dir / "2026-12-15").mkdir()  # not a month-end
    (p.live_dir / "2026-12-31").mkdir()  # no daily.parquet: not a measurement
    (p.live_dir / "20261130").mkdir()  # fromisoformat reads it, but `portfolio live` never writes that name
    (p.live_dir / "20261130" / "daily.parquet").write_bytes((p.live_dir / DATE.isoformat() / "daily.parquet").read_bytes())
    assert data.measurement_dates(p) == [DATE]
    assert data.measurement_dates(data.Project(tmp_path / "empty")) == []


def test_read_live_returns_the_files_and_their_run(project):
    p, result = project
    runs, notices = data.read_runs(p)
    rec = data.read_live(p, DATE, runs)
    assert not notices and rec.run.name == "20261201-171851" and rec.notices == []
    assert rec.run.download == "20261130-2330"
    assert rec.report == result.report_data
    pd.testing.assert_frame_equal(rec.position_weights, result.position_weights)
    pd.testing.assert_frame_equal(rec.monthly, result.monthly)
    assert rec.daily["total"].iloc[-1] == pytest.approx(3534.35)


def test_a_changed_file_is_an_error_notice(project):
    p, _ = project
    path = p.live_dir / DATE.isoformat() / "monthly.parquet"
    pd.read_parquet(path).assign(twr=0.5).to_parquet(path)
    rec = data.read_live(p, DATE, data.read_runs(p)[0])
    assert [n.level for n in rec.notices] == ["error"] and "monthly.parquet" in rec.notices[0].text


def test_the_writer_is_the_newest_successful_run_that_names_the_folder(project):
    p, _ = project
    live = {f"output/live/{DATE}/{n}": sha(p.live_dir / DATE.isoformat() / n) for n in data.REQUIRED_LIVE}
    write_manifest(p.root, "20261130-120000", f"portfolio live --date {DATE}", live)  # older, ok
    write_manifest(p.root, "20261212-120000", f"portfolio live --date {DATE}", live, result="failed")  # newer, failed
    write_manifest(p.root, "20261213-120000", "portfolio data", {})  # newer, another folder
    rec = data.read_live(p, DATE, data.read_runs(p)[0])
    assert rec.run.name == "20261201-171851"
    write_manifest(p.root, "20261214-120000", f"portfolio live --date {DATE}", live)  # newest, ok, without report.json
    rec = data.read_live(p, DATE, data.read_runs(p)[0])
    assert rec.run.name == "20261214-120000"
    # report.json and position_weights.parquet are older than this run: they are not shown under its name
    assert rec.report is None and rec.position_weights is None
    errors = [n.text for n in rec.notices if n.level == "error"]
    assert len(errors) == 2 and all("was not written by run 20261214-120000" in t for t in errors)


def test_a_changed_configuration_is_a_warning(project):
    p, _ = project
    path = p.config_dir / "analysis.yaml"
    # other line endings only (Git rewrites them when a branch is checked out): not a change
    raw = path.read_bytes().replace(b"\r\n", b"\n")
    path.write_bytes(raw.replace(b"\n", b"\r\n"))
    assert not [n for n in data.read_live(p, DATE, data.read_runs(p)[0]).notices if n.level == "warning"]
    path.write_text(path.read_text(encoding="utf-8") + "\n# changed\n", encoding="utf-8")
    rec = data.read_live(p, DATE, data.read_runs(p)[0])
    assert [n.text for n in rec.notices if n.level == "warning"] == [
        "config/analysis.yaml changed since run 20261201-171851 measured this date; the measurement may not follow the "
        "current configuration"]


def test_a_broken_output_is_an_output_error(project):
    p, _ = project
    folder = p.live_dir / DATE.isoformat()
    (folder / "values.parquet").unlink()
    with pytest.raises(data.OutputError, match="misses"):
        data.read_live(p, DATE, [])
    (folder / "values.parquet").write_text("not parquet", encoding="utf-8")
    with pytest.raises(data.OutputError, match="cannot be read"):
        data.read_live(p, DATE, [])
    at = page("live", p.root)
    assert not at.exception and any("cannot be read" in e.value for e in at.error)
    (p.market_dir / "run.json").write_text("{}", encoding="utf-8")
    info, notices = data.read_market_info(p)
    assert info is None and "cannot be read" in notices[0].text


def test_a_measurement_from_before_the_cockpit_says_what_it_lacks(project):
    p, _ = project
    folder = p.live_dir / DATE.isoformat()
    (folder / "report.json").unlink()
    (folder / "position_weights.parquet").unlink()
    rec = data.read_live(p, DATE, [])  # and no manifest names it
    assert rec.report is None and rec.position_weights is None
    texts = [n.text for n in rec.notices]
    assert any("no run manifest names" in t for t in texts)
    assert sum("written by `portfolio live` from the cockpit build on" in t for t in texts) == 2


def test_live_status():
    assert data.live_status([], dt.date(2026, 12, 14))[0].level == "warning"
    assert data.live_status([DATE], dt.date(2026, 12, 14)) == [data.Notice("info", "next measurement date: 2026-12-31")]
    assert data.live_status([DATE], dt.date(2027, 1, 1))[0].level == "info"  # it can be made on the evening of 1 January
    late = data.live_status([DATE], dt.date(2027, 1, 2))[0]
    assert late.level == "warning" and "2026-12-31" in late.text
    assert data.next_measurement_date(dt.date(2027, 1, 31)) == dt.date(2027, 2, 28)


def test_market_info_and_a_model_on_another_download(project):
    p, _ = project
    info, notices = data.read_market_info(p)
    assert info.raw_folder == "20261130-2330" and info.model_raw_folder == "20261130-2330" and notices == []
    run_json = p.model_dir / "run.json"
    run_json.write_text(json.dumps({"raw_folder": "data/processed/raw/20261101-2300"}), encoding="utf-8")
    info, notices = data.read_market_info(p)
    assert [n.level for n in notices] == ["warning"] and "run `portfolio run`" in notices[0].text
    run_json.unlink()
    assert "no model analysis" in data.read_market_info(p)[1][0].text
    (p.market_dir / "run.json").unlink()
    assert data.read_market_info(p) == (None, [data.Notice("error", f"no market data in {p.market_dir}; run `portfolio data`")])


def test_runs_newest_first_and_an_unreadable_manifest(project):
    p, _ = project
    write_manifest(p.root, "20261202-090000", "portfolio data", {})
    (p.runs_dir / "20261203-090000").mkdir()
    (p.runs_dir / "20261203-090000" / "manifest.json").write_text("{not json", encoding="utf-8")
    runs, notices = data.read_runs(p)
    assert [r.name for r in runs] == ["20261202-090000", "20261201-171851"]
    assert len(notices) == 1 and "20261203-090000" in notices[0].text
    latest = data.latest_per_command(runs)
    assert set(latest) == {"portfolio data", "portfolio live"} and latest["portfolio live"].problems()[0]["message"] == "an old price"


def test_reference_files_are_read_as_text(project):
    p, _ = project
    ref = data.read_reference(p)
    assert set(ref) == set(data.REFERENCE_FILES)
    assert ref["price_overrides.csv"] is None  # not in the synthetic reference folder: shown as missing
    assert list(ref["live_corrections.csv"].columns) == ["date", "measurement_date", "what", "why"]


# ---------------------------------------------------------------------------- figures

def test_figures_draw_what_they_are_given_and_say_which_record(project):
    p, result = project
    rec = data.read_live(p, DATE, data.read_runs(p)[0])
    figs = [charts.value_history(rec.daily), charts.monthly_returns(rec.monthly), charts.pie_weights(rec.report),
            charts.position_deviation(rec.position_weights, "P1")]
    assert {charts.record_of(f) for f in figs} == {charts.LIVE}
    assert list(figs[0].data[0].y) == list(rec.daily["total"])
    assert [t.y[0] for t in figs[1].data] == [rec.monthly["twr"].iloc[0], rec.monthly["main_benchmark"].iloc[0], rec.monthly["model"].iloc[0]]
    weights = next(t for t in figs[2].data if t.name == "Weight")
    assert list(weights.x) == [x.weight for x in result.report_data.pies]
    p1 = rec.position_weights[rec.position_weights["pie"] == "P1"]
    assert list(figs[3].data[0].x) == list(p1["deviation_in_pie"])


def test_a_live_figure_refuses_data_from_before_inception(project):
    p, _ = project
    rec = data.read_live(p, DATE, [])
    older = pd.concat([rec.daily.iloc[[0]].set_axis([pd.Timestamp("2026-10-30")]), rec.daily])
    with pytest.raises(AssertionError, match="before inception"):
        charts.value_history(older)
    with pytest.raises(AssertionError, match="before inception"):
        charts.monthly_returns(rec.monthly.assign(start=dt.date(2026, 9, 30)))


# ---------------------------------------------------------------------------- the command

def test_cockpit_listens_on_localhost_only_without_usage_statistics():
    command = cli.cockpit_command(8501)
    options = dict(zip(command[5::2], command[6::2]))
    assert command[1:4] == ["-m", "streamlit", "run"] and Path(command[4]) == COCKPIT / "app.py"
    assert options == {"--server.address": "localhost", "--browser.serverAddress": "localhost",
                       "--browser.gatherUsageStats": "false", "--server.headless": "true", "--client.toolbarMode": "viewer",
                       "--server.port": "8501"}


def test_cockpit_command_passes_the_project_and_refuses_a_folder_without_config(project, tmp_path, monkeypatch, capsys):
    p, _ = project
    called = {}
    monkeypatch.setattr("subprocess.call", lambda cmd, env: called.update(cmd=cmd, env=env) or 0)
    assert cli.main(["cockpit", "--project-dir", str(p.root), "--port", "8600"]) == 0
    assert called["env"]["PORTFOLIO_COCKPIT_PROJECT"] == str(p.root.resolve()) and "8600" in called["cmd"]
    assert "http://localhost:8600" in capsys.readouterr().out
    assert cli.main(["cockpit", "--project-dir", str(tmp_path / "nowhere")]) == 1


def test_the_cockpit_never_writes():
    """The cockpit only reads (D42): no file writes anywhere in its code."""
    for path in COCKPIT.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        for call in ("to_parquet", "to_excel", "to_csv", "write_text", "write_bytes", "mkdir", "unlink", "open(", "shutil",
                     "os.remove", "os.replace", "os.rename", "rmdir", "touch(", "json.dump(", "ExcelWriter", "persist",
                     "subprocess"):
            assert call not in text, f"{path.name} uses {call}"


# ---------------------------------------------------------------------------- the pages

def page(module: str, root: Path, today: dt.date | None = None) -> AppTest:
    def script(module, root, today):
        import importlib
        from pathlib import Path

        from portfolio_analysis.cockpit.data import Project
        render = importlib.import_module(f"portfolio_analysis.cockpit.pages.{module}").render
        render(Project(Path(root)), **({"today": today} if today else {}))

    at = AppTest.from_function(script, kwargs={"module": module, "root": str(root), "today": today}, default_timeout=60)
    return at.run()


@pytest.mark.parametrize("module", ["overview", "live", "checks"])
def test_pages_run_on_a_project_and_on_an_empty_folder(project, tmp_path, module):
    p, _ = project
    at = page(module, p.root, dt.date(2026, 12, 14) if module == "overview" else None)
    assert not at.exception, at.exception
    empty = page(module, tmp_path / "empty", dt.date(2026, 12, 14) if module == "overview" else None)
    assert not empty.exception, empty.exception
    assert empty.warning or empty.error or empty.info


def test_overview_shows_the_measurement_and_the_open_warnings(project):
    p, result = project
    at = page("overview", p.root, dt.date(2026, 12, 14))
    metrics = {m.label: m.value for m in at.metric}
    assert metrics["Value"] == "€ 3,534.35" and metrics["Since inception (TWR)"] == f"{result.report_data.portfolio_twr.since_inception:+.2%}"
    assert any("next measurement date: 2026-12-31" in i.value for i in at.info)
    assert any("an old price" in str(df.value.to_dict()) for df in at.dataframe)


def test_live_page_shows_the_position_weights_of_the_chosen_pie(project):
    p, _ = project
    at = page("live", p.root)
    tables = [df.value for df in at.dataframe]
    weights = next(t for t in tables if "weight_in_pie" in t.columns)
    assert list(weights["instrument_id"]) == ["MSFT", "RIO"]
    at.selectbox[1].select("P2").run()
    weights = next(df.value for df in at.dataframe if "weight_in_pie" in df.value.columns)
    assert list(weights["instrument_id"]) == ["IUSS"]
    assert any("market download 20261130-2330" in c.value for c in at.caption)


def test_live_page_with_a_pie_without_positions(project):
    """A pie without positions has no weight in the pie (NaN): the page shows its table, not a chart."""
    p, _ = project
    path = p.live_dir / DATE.isoformat() / "position_weights.parquet"
    w = pd.read_parquet(path)
    w.loc[w["pie"] == "P2", ["value_eur", "weight_in_pie", "deviation_in_pie"]] = [0.0, float("nan"), float("nan")]
    w.to_parquet(path)
    at = page("live", p.root)
    at.selectbox[1].select("P2").run()
    assert not at.exception, at.exception
