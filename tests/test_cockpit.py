"""The private cockpit (D42): its loaders, figures, command and pages, on the synthetic live record of test_live.

The project folder is built the way the commands leave it: output/live/<date>/
written by write_private, a run manifest naming those files, market and model
run.json files and the reference files.
"""

import datetime as dt
import hashlib
import json
import re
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


WRITES = ("to_parquet", "to_excel", "to_csv", "write_text", "write_bytes", "mkdir", "unlink", "open(", "shutil",
          "os.remove", "os.replace", "os.rename", "rmdir", "touch(", "json.dump(", "ExcelWriter", "persist", "subprocess")
WHATIF = ROOT / "src" / "portfolio_analysis" / "whatif"


def test_the_cockpit_never_writes():
    """The cockpit only reads (D42), and the what-if lab it calls keeps its calculation in memory (D47, point 5)."""
    for path in [*COCKPIT.rglob("*.py"), *WHATIF.rglob("*.py")]:
        text = path.read_text(encoding="utf-8")
        for call in WRITES:
            if path == WHATIF / "basis.py" and call == "subprocess":
                continue  # Git, to compare the code with the run's commit: only commands that read (checked below)
            assert call not in text, f"{path.name} uses {call}"
    commands = re.findall(r'subprocess\.run\(\["git", "([a-z-]+)"', (WHATIF / "basis.py").read_text(encoding="utf-8"))
    assert sorted(commands) == ["diff", "ls-files"]
    assert (WHATIF / "basis.py").read_text(encoding="utf-8").count("subprocess.run(") == 2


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


# ---------------------------------------------------------------------------- part 2: model analysis, separate layer, balance sheet

RUN = "20261201-231701"


def write_model(root: Path, layer: bool = True, export_run: str = RUN) -> None:
    """data/processed/model/ and output/powerbi/ of one `portfolio run`, with small tables of the right columns."""
    model, powerbi = root / "data" / "processed" / "model", root / "output" / "powerbi"
    model.mkdir(parents=True, exist_ok=True)
    powerbi.mkdir(parents=True, exist_ok=True)
    days = pd.date_range("2026-10-28", "2026-11-03", freq="B")
    tables = {name: pd.DataFrame({"series": ["Portfolio"], "value": [0.1]}) for name in data.MODEL_TABLES}
    # the tables the page formats, with the columns and labels the model stages write (model/analysis.py, risk_stage.py)
    perf = {"start": ["2019-01-04"], "ann_return": [0.2], "ann_vol": [0.15], "sharpe": [1.1], "sortino": [1.5],
            "max_drawdown": [-0.3], "beta": [0.9], "tracking_error": [0.05], "information_ratio": [0.4]}
    tables["performance_full"] = pd.DataFrame({"series": ["Portfolio (monthly rebalanced)"], **perf})
    tables["performance_subperiods"] = pd.DataFrame({"series": ["Portfolio (monthly rebalanced)"], "period": ["2022"], **perf})
    tables["real_returns"] = pd.DataFrame({"series": ["Portfolio"], "nominal": [0.2], "inflation": [0.03], "real": [0.17]})
    tables["risk_var_backtest"] = pd.DataFrame({"model": ["historical"], "days": [1500], "exceedances": [17], "rate": [0.0113],
                                                "expected": [15.0], "kupiec_LR": [0.25]})
    tables["risk_summary"] = pd.DataFrame({"measure": ["EWMA volatility for the next trading day (annualised)",
                                                       "Effective USD exposure (regression coefficient)", "USD regression R2",
                                                       "USD regression weeks", "Share without a modelled exchange rate (listing)"],
                                           "value": [0.14, 0.3, 0.2, 400.0, 0.05]})
    tables["risk_contribution"] = pd.DataFrame({"pie": ["Kwaliteit"], "capital weight": [0.2], "full period": [0.15], "2022": [0.1]})
    tables["risk_real_rate"] = pd.DataFrame({"series": ["Portfolio"], "per +10bp (simple)": [-0.002], "t (simple)": [-2.0],
                                             "per +10bp (market-controlled)": [-0.001], "t (controlled)": [-1.0],
                                             "market beta": [0.9], "n_weeks": [400]})
    tables["risk_factor_betas"] = pd.DataFrame({"pie": ["Kwaliteit"], "USD": [0.3], "R2": [0.5]})
    tables["risk_scenarios"] = pd.DataFrame({"series": ["Block A", "Portfolio"], "Repression": [0.04, 0.05], "Discipline": [-0.03, -0.04]})
    tables["risk_stress"] = pd.DataFrame({"series": ["Portfolio", "coverage at start"], "Covid crash": [-0.35, 0.9]})
    tables["risk_rolling"] = pd.concat([pd.DataFrame({"date": days, "series": s, "value": v})
                                        for s, v in [("vol Portfolio (3m)", 0.15), ("corr A-B (52w)", 0.4)]], ignore_index=True)
    if layer:
        tables.update({
            "layer_performance": pd.DataFrame({"layer": ["GOLD"], "period": ["full period"], "ann_return": [0.14]}),
            "layer_correlation": pd.DataFrame({"layer": ["GOLD"], "series": ["Block A"], "correlation": [0.16]}),
            "layer_rolling": pd.DataFrame({"date": days, "layer": "GOLD", "series": "Block A", "value": 0.2}),
            "layer_real_rate": pd.DataFrame({"layer": ["GOLD"], "per +10bp (simple)": [-0.005]}),
            "layer_factor_betas": pd.DataFrame({"layer": ["GOLD"], "USD": [0.31]}),
            "layer_scenarios": pd.DataFrame({"layer": ["GOLD", "GOLD"], "scenario": ["Repression", "Discipline"], "return": [0.095, -0.086]}),
            "layer_stress": pd.DataFrame({"layer": ["GOLD"], "window": ["Covid crash"], "return": [-0.033]}),
        })
    outputs = {}
    for name, frame in tables.items():
        frame.to_parquet(model / f"{name}.parquet")
        outputs[f"data/processed/model/{name}.parquet"] = sha(model / f"{name}.parquet")
    info = {"run": f"output/runs/{RUN}", "raw_folder": "data/processed/raw/20261130-2330"}
    (model / "run.json").write_text(json.dumps(info), encoding="utf-8")
    (powerbi / "run.json").write_text(json.dumps({**info, "run": f"output/runs/{export_run}"}), encoding="utf-8")
    returns = pd.concat([pd.DataFrame({"date": days, "series": s, "return": 0.001, "growth": [1.001 ** (i + 1) for i in range(len(days))],
                                       "drawdown": 0.0}) for s in ["Portfolio (monthly rebalanced)", "Main benchmark (monthly)"]],
                        ignore_index=True)
    returns.to_parquet(powerbi / "fact_returns.parquet")
    pd.DataFrame({"series": ["Portfolio (monthly rebalanced)", "Main benchmark (monthly)"], "group": ["Portfolio", "Benchmark"]}
                 ).to_parquet(powerbi / "dim_series.parquet")
    for path in [model / "run.json", powerbi / "run.json", powerbi / "fact_returns.parquet", powerbi / "dim_series.parquet"]:
        outputs[path.relative_to(root).as_posix()] = sha(path)
    write_manifest(root, RUN, "portfolio run", outputs)


def test_read_model_with_its_run_and_return_series(project):
    p, _ = project
    write_model(p.root)
    model = data.read_model(p, data.read_runs(p)[0])
    assert model.run.name == RUN and model.download == "20261130-2330" and model.notices == []
    assert set(model.tables) == set(data.MODEL_TABLES + data.LAYER_TABLES) and model.layers() == ["GOLD"]
    assert model.groups["Main benchmark (monthly)"] == "Benchmark" and len(model.returns) == 10


def test_read_model_says_what_is_missing_or_of_another_run(project, tmp_path):
    p, _ = project
    (p.model_dir / "run.json").unlink()  # the fixture's market data names a model run; here there is none
    with pytest.raises(data.OutputError, match="run `portfolio run`"):
        data.read_model(p, [])
    write_model(p.root, layer=False, export_run="20261101-000000")
    (p.model_dir / "risk_var.parquet").unlink()
    model = data.read_model(p, data.read_runs(p)[0])
    assert model.layers() == [] and model.returns is None
    texts = " | ".join(n.text for n in model.notices)
    assert "misses ['risk_var']" in texts and "written by another run" in texts and "are not the files run" in texts


def test_backtest_figures_mark_inception_and_draw_what_they_are_given(project):
    p, _ = project
    write_model(p.root)
    model = data.read_model(p, data.read_runs(p)[0])
    fig = charts.growth(model.returns, ["Portfolio (monthly rebalanced)", "Main benchmark (monthly)"])
    assert charts.record_of(fig) == charts.BACKTEST
    assert pd.Timestamp(fig.layout.shapes[0].x0) == pd.Timestamp(dt.date(2026, 10, 31))  # rules section 7
    first = model.returns[model.returns["series"] == "Portfolio (monthly rebalanced)"]
    # the model portfolio has the colour it has in the live charts (colour follows the entity)
    assert list(fig.data[0].y) == list(first["growth"]) and fig.data[0].line.color == charts.MODEL
    # a series keeps its style whatever else is selected
    frame = pd.DataFrame({"date": pd.Timestamp("2026-11-02"), "series": ["Kwaliteit", "Thematisch", "AI Boom"], "growth": 1.0})
    alone = charts.growth(frame, ["AI Boom"]).data[0].line
    together = charts.growth(frame, ["Thematisch", "AI Boom"]).data[1].line
    assert (alone.color, alone.dash) == (together.color, together.dash)
    assert charts.record_of(charts.drawdown(model.returns, ["Main benchmark (monthly)"])) == charts.BACKTEST
    with pytest.raises(AssertionError, match="no growth for"):
        charts.growth(model.returns, ["Block A"])
    bars = charts.scenario_bars(["a", "b"], [0.1, -0.2], "t")
    assert list(bars.data[0].x) == [0.1, -0.2] and charts.record_of(bars) == charts.BACKTEST


def write_balance(root: Path, date=DATE, run="20261202-100000") -> Path:
    folder = root / "output" / "balance" / date.isoformat()
    folder.mkdir(parents=True)
    path = folder / "balance.xlsx"
    with pd.ExcelWriter(path) as writer:
        for view, column in [("Asset class", "asset_class"), ("Currency", "currency"), ("Financial system", "in_financial_system"),
                             ("Jurisdiction", "jurisdiction")]:
            pd.DataFrame({column: ["a", "b"], "value_eur": [600.0, 400.0], "share": [0.6, 0.4]}).to_excel(writer, sheet_name=view, index=False)
        for sheet in ["Items", "Precious metals", "About"]:
            pd.DataFrame({"item": ["x"], "value_eur": [1.0]}).to_excel(writer, sheet_name=sheet, index=False)
    write_manifest(root, run, f"portfolio balance --date {date}", {f"output/balance/{date}/balance.xlsx": sha(path)})
    return path


def test_balance_sheets_and_a_measurement_made_again_after_them(project):
    p, _ = project
    assert data.balance_dates(p) == []
    write_balance(p.root)
    (p.balance_dir / "20261130").mkdir()  # not a name `portfolio balance` writes
    assert data.balance_dates(p) == [DATE]
    sheet = data.read_balance(p, DATE, data.read_runs(p)[0])
    assert sheet.run.name == "20261202-100000" and sheet.notices == [] and sheet.sheets["Currency"]["share"].tolist() == [0.6, 0.4]
    live = {f"output/live/{DATE}/{n}": sha(p.live_dir / DATE.isoformat() / n) for n in data.REQUIRED_LIVE}
    write_manifest(p.root, "20261203-100000", f"portfolio live --date {DATE}", live)  # measured again afterwards
    sheet = data.read_balance(p, DATE, data.read_runs(p)[0])
    assert [n.level for n in sheet.notices] == ["warning"] and "made again after this balance sheet" in sheet.notices[0].text


def test_a_balance_sheet_without_its_sheets_is_an_output_error(project):
    p, _ = project
    path = write_balance(p.root)
    pd.DataFrame({"x": [1]}).to_excel(path, sheet_name="Asset class", index=False)
    with pytest.raises(data.OutputError, match="misses the sheets"):
        data.read_balance(p, DATE, [])


@pytest.mark.parametrize("module", ["model", "layer", "balance"])
def test_analysis_pages_run_on_a_project_and_on_an_empty_folder(project, tmp_path, module):
    p, _ = project
    write_model(p.root)
    write_balance(p.root)
    at = page(module, p.root)
    assert not at.exception, at.exception
    assert not at.error, [e.value for e in at.error]
    assert at.get("plotly_chart"), "the page draws its charts"
    empty = page(module, tmp_path / "empty")
    assert not empty.exception, empty.exception
    assert empty.error or empty.info


def test_layer_page_without_a_layer_says_so(project):
    p, _ = project
    write_model(p.root, layer=False)
    at = page("layer", p.root)
    assert not at.exception and any("has no separate layer" in i.value for i in at.info)


def formats(at: AppTest) -> dict[tuple, set]:
    """Per table on the page (its columns), the columns shown as percentages."""
    out = {}
    for df in at.dataframe:
        config = json.loads(df.proto.columns)
        out[tuple(df.value.columns)] = {c for c, v in config.items() if v.get("type_config", {}).get("format") == "percent"}
    return out


def test_model_page_shows_fractions_as_percentages_and_nothing_else(project):
    p, _ = project
    write_model(p.root)
    at = page("model", p.root)
    assert not at.exception and not at.error, [e.value for e in at.error]
    f = formats(at)
    by_first = {cols: pct for cols, pct in f.items()}
    perf = next(v for k, v in by_first.items() if "sharpe" in k and "period" not in k)
    assert perf == {"ann_return", "ann_vol", "max_drawdown", "tracking_error"}  # not Sharpe, Sortino, beta, IR
    assert next(v for k, v in by_first.items() if "kupiec_LR" in k) == {"rate"}  # expected and days are counts
    assert next(v for k, v in by_first.items() if "real" in k) == {"nominal", "inflation", "real"}
    assert next(v for k, v in by_first.items() if "capital weight" in k) == {"capital weight", "full period", "2022"}
    assert next(v for k, v in by_first.items() if "t (simple)" in k) == {"per +10bp (simple)", "per +10bp (market-controlled)"}
    assert next(v for k, v in by_first.items() if "R2" in k) == set()
    assert next(v for k, v in by_first.items() if "Covid crash" in k) == {"Covid crash"}
    summaries = [df.value for df in at.dataframe if list(df.value.columns) == ["measure", "value"]]
    assert [list(s["measure"]) for s in summaries] == [
        ["EWMA volatility for the next trading day (annualised)", "Share without a modelled exchange rate (listing)"],
        ["Effective USD exposure (regression coefficient)", "USD regression R2", "USD regression weeks"]]
    summary_formats = [{c for c, v in json.loads(df.proto.columns).items() if v.get("type_config", {}).get("format") == "percent"}
                       for df in at.dataframe if list(df.value.columns) == ["measure", "value"]]
    assert summary_formats == [{"value"}, set()]  # percentages for the volatilities and shares only


def test_model_page_draws_the_portfolio_scenarios_and_one_unit_per_rolling_chart(project):
    p, _ = project
    write_model(p.root)
    at = page("model", p.root)
    figures = [json.loads(c.proto.spec) for c in at.get("plotly_chart")]
    titles = [f["layout"]["title"]["text"] for f in figures]
    assert "Scenarios: the portfolio" in titles
    scenario = figures[titles.index("Scenarios: the portfolio")]
    assert scenario["data"][0]["x"] == [0.05, -0.04]  # the row "Portfolio", not Block A
    vol, corr = figures[titles.index("Backtest: rolling volatility (annualised)")], figures[titles.index("Backtest: rolling correlation")]
    assert [d["name"] for d in vol["data"]] == ["vol Portfolio (3m)"] and vol["layout"]["yaxis"]["tickformat"] == ".0%"
    assert [d["name"] for d in corr["data"]] == ["corr A-B (52w)"] and corr["layout"]["yaxis"]["tickformat"] == ".2f"


def test_model_page_without_the_portfolio_row_says_so(project):
    p, _ = project
    write_model(p.root)
    pd.read_parquet(p.model_dir / "risk_scenarios.parquet").iloc[[0]].to_parquet(p.model_dir / "risk_scenarios.parquet")
    at = page("model", p.root)
    assert any("has no row 'Portfolio'" in w.value for w in at.warning)


def test_model_analysis_out_of_date(project):
    p, _ = project
    write_model(p.root)
    (p.market_dir / "run.json").write_text(json.dumps({"raw_folder": "data/processed/raw/20261214-1937", "as_of": "2026-12-14",
                                                        "run": "output/runs/x"}), encoding="utf-8")
    write_manifest(p.root, "20261201-235900", "portfolio run", {})  # no outputs: not the writer
    texts = [n.text for n in data.read_model(p, data.read_runs(p)[0]).notices]
    assert any("market data is download 20261214-1937" in t for t in texts)


def test_a_changed_configuration_marks_the_model_analysis(project):
    p, _ = project
    write_model(p.root)
    manifest = p.runs_dir / RUN / "manifest.json"
    m = json.loads(manifest.read_text(encoding="utf-8"))
    m["inputs_sha256"] = {"config/portfolio.yaml": "0" * 64}
    manifest.write_text(json.dumps(m), encoding="utf-8")
    texts = [n.text for n in data.read_model(p, data.read_runs(p)[0]).notices]
    assert any("config/portfolio.yaml changed since run" in t for t in texts)


def test_an_export_that_is_not_its_runs_leaves_the_growth_chart_out(project):
    p, _ = project
    write_model(p.root)
    m = json.loads((p.runs_dir / RUN / "manifest.json").read_text(encoding="utf-8"))
    m["outputs_sha256"]["output/powerbi/fact_returns.parquet"] = "0" * 64
    (p.runs_dir / RUN / "manifest.json").write_text(json.dumps(m), encoding="utf-8")
    model = data.read_model(p, data.read_runs(p)[0])
    assert model.returns is None and any("growth chart is left out" in n.text for n in model.notices)
    (p.powerbi_dir / "run.json").write_text(json.dumps({"raw_folder": "x"}), encoding="utf-8")  # no run named
    assert data.read_model(p, data.read_runs(p)[0]).returns is None


def test_a_balance_view_with_other_columns_is_an_output_error(project):
    p, _ = project
    path = write_balance(p.root)
    sheets = pd.read_excel(path, sheet_name=None)
    sheets["Currency"] = sheets["Currency"].drop(columns="share")
    with pd.ExcelWriter(path) as writer:
        for name, frame in sheets.items():
            frame.to_excel(writer, sheet_name=name, index=False)
    with pytest.raises(data.OutputError, match="sheet Currency has columns"):
        data.read_balance(p, DATE, [])
    at = page("balance", p.root)
    assert not at.exception and any("sheet Currency" in e.value for e in at.error)


def test_layer_with_rows_missing_in_a_table_says_so(project):
    p, _ = project
    write_model(p.root)
    pd.read_parquet(p.model_dir / "layer_scenarios.parquet").iloc[0:0].to_parquet(p.model_dir / "layer_scenarios.parquet")
    at = page("layer", p.root)
    assert not at.exception and any("misses its rows in ['layer_scenarios']" in e.value for e in at.error)


# ---------------------------------------------------------------------------- the thesis monitor (D46, M2)

MONITOR_RUN = "20261216-090000"
CRITERIA = ("          - {signal: block_b_vs_a, window: since, below: -0.05, for_months: 2}\n"
            "          - {signal: us_real_yield, window: 3m, above: 5.0, for_months: 1}")


def write_monitor(root: Path, tmp_path: Path) -> dict:
    """data/processed/monitor/ of one `portfolio run`, made by the monitor itself on the hand-made month-ends of
    test_monitor: thesis `t` starts on 31 December 2026 and its first criterion triggers on 31 March 2027."""
    from portfolio_analysis.monitor import evaluate as ev
    from portfolio_analysis.monitor import scenarios as sc
    from portfolio_analysis.monitor import signals as sg
    from test_monitor import SHOCKS, hand_data, recorded_on, theses_with
    d = hand_data()
    d.weekly["backtest"] = d.weekly["versions"]
    theses = theses_with(tmp_path, CRITERIA)
    tables = {"signals": sg.signal_table(d), **ev.evaluate(theses, recorded_on(theses, dt.date(2026, 12, 20)), d),
              **sc.scenario_tables(d, SHOCKS, 0.7, 2, dt.date(2027, 1, 1), dt.date(2026, 12, 16))}
    folder = root / "data" / "processed" / "monitor"
    folder.mkdir(parents=True, exist_ok=True)
    (root / "config" / "theses.yaml").write_bytes((tmp_path / "theses.yaml").read_bytes())
    outputs = {}
    for name, frame in tables.items():
        frame.to_parquet(folder / f"{name}.parquet", index=False)
        outputs[f"data/processed/monitor/{name}.parquet"] = sha(folder / f"{name}.parquet")
    (folder / "run.json").write_text(json.dumps({"run": f"output/runs/{MONITOR_RUN}",
                                                 "raw_folder": "data/processed/raw/20261130-2330"}), encoding="utf-8")
    outputs["data/processed/monitor/run.json"] = sha(folder / "run.json")
    write_manifest(root, MONITOR_RUN, "portfolio run", outputs,
                   inputs={name: sha(root / name) for name in data.MONITOR_INPUTS})
    return tables


def test_read_monitor_with_its_run(project, tmp_path):
    p, _ = project
    tables = write_monitor(p.root, tmp_path)
    m = data.read_monitor(p, data.read_runs(p)[0])
    from portfolio_analysis.monitor.stage import MONITOR_TABLES
    assert set(m.tables) == set(MONITOR_TABLES) == set(tables)
    assert m.run.name == MONITOR_RUN and m.download == "20261130-2330" and m.notices == []
    assert m.review_due() == ["t"]


def test_read_monitor_says_what_is_missing_or_changed(project, tmp_path):
    p, _ = project
    with pytest.raises(data.OutputError, match="no thesis monitor"):
        data.read_monitor(p, [])
    write_monitor(p.root, tmp_path)
    path = p.config_dir / "theses.yaml"
    path.write_text(path.read_text(encoding="utf-8") + "\n# a new line\n", encoding="utf-8")
    m = data.read_monitor(p, data.read_runs(p)[0])
    assert [n.level for n in m.notices] == ["warning"] and "config/theses.yaml changed since run" in m.notices[0].text
    fit = pd.read_parquet(p.monitor_dir / "scenario_fit.parquet")
    fit.drop(columns="fixed_on").to_parquet(p.monitor_dir / "scenario_fit.parquet")  # written before the date existed
    with pytest.raises(data.OutputError, match=r"lacks \['fixed_on'\]: it was written by an older version"):
        data.read_monitor(p, [])
    (p.monitor_dir / "scenario_fit.parquet").unlink()
    with pytest.raises(data.OutputError, match=r"misses \['scenario_fit'\]"):
        data.read_monitor(p, [])


def test_monitor_figures_draw_what_they_are_given(project, tmp_path):
    p, _ = project
    tables = write_monitor(p.root, tmp_path)
    ev = tables["evaluations"]
    evaluated = ev[ev["criterion"] == 1].set_index("month_end")["value"]
    context = pd.Series([0.1, 0.2], index=pd.to_datetime(["2026-10-31", "2026-11-30"]))
    fig = charts.criterion_history(context, evaluated, -0.05, pd.Timestamp("2026-12-31"), "t", ".0%")
    assert charts.record_of(fig) == charts.MONITOR
    assert list(fig.data[0].y) == [0.1, 0.2] and list(fig.data[1].y) == list(evaluated)
    assert any(s.y0 == -0.05 for s in fig.layout.shapes)  # the limit
    fit = tables["scenario_fit"]
    latest = fit[fit["month_end"] == fit["month_end"].max()].sort_values("rank")
    bars = charts.scenario_cosines(latest, 0.7, "t")
    assert list(bars.data[0].x) == list(latest["cosine"]) and charts.record_of(bars) == charts.MONITOR
    history = charts.scenario_history(fit, ["Down", "Up"], 0.7, pd.Timestamp("2026-12-16"), "t")
    assert [t.name for t in history.data] == ["Down", "Up"]
    # the colour follows the scenario, not its rank
    alone = charts.scenario_history(fit, ["Down", "Up"], 0.7, pd.Timestamp("2026-12-16"), "t").data[1].line.color
    assert alone == history.data[1].line.color


def test_monitor_page_shows_the_review_due_and_the_scenarios(project, tmp_path):
    p, _ = project
    write_monitor(p.root, tmp_path)
    at = page("monitor", p.root)
    assert not at.exception, at.exception
    assert not at.error, [e.value for e in at.error]
    assert any("t: criterion met: review due since 2027-03-31" in w.value for w in at.warning)
    assert any("decision: kept" in c.value for c in at.code)  # how to record the review
    # two criteria, and for 3 months the bars and the history; seven month-ends have no 12-month comparison
    assert len(at.get("plotly_chart")) == 2 + 2
    assert any("No scenario comparison over 12 months yet" in w.value for w in at.warning)
    criteria = next(df.value for df in at.dataframe if "met in a row" in df.value.columns)
    assert list(criteria["met in a row"]) == [5, 0] and list(criteria["triggers at"]) == [2, 1]
    assert list(criteria["value"])[0] == "-14.2%"
    assert any("over 3 months" in t.value for t in [*at.success, *at.info])
    empty = page("monitor", tmp_path / "empty")
    assert not empty.exception and any("no thesis monitor" in e.value for e in empty.error)


def test_overview_says_when_a_review_is_due(project, tmp_path):
    p, _ = project
    at = page("overview", p.root, dt.date(2026, 12, 14))
    assert any("no thesis monitor" in i.value for i in at.info)
    write_monitor(p.root, tmp_path)
    at = page("overview", p.root, dt.date(2026, 12, 14))
    assert any("Review due for 1 thesis(es): t" in w.value for w in at.warning)
