"""The public site (D44): its privacy layers, the pages and `portfolio site`, on the synthetic live record of test_live.

Every privacy layer gets a test that shows it stops an amount: the synthetic
record has a total of 3534.35, positions of 880, 250 and 1000, and cash.
"""

import dataclasses
import datetime as dt
import json
from pathlib import Path

import pandas as pd
import pytest
import yaml

from portfolio_analysis import cli, pipeline
from portfolio_analysis.check import CheckResult
from portfolio_analysis.cockpit import charts
from portfolio_analysis.live import report
from portfolio_analysis.site import build, public
from test_cockpit import project  # noqa: F401  (a project folder as the commands leave it)
from test_live import DATE, setup  # noqa: F401

ROOT = Path(__file__).resolve().parents[1]
AMOUNTS = ["3534", "3,534", "1404", "1130.0", "880.0", "250.0", "1000.0"]  # not "1130": it is in 20261130


def gathered(p) -> public.PublicData:
    (p.root / "docs" / "live").mkdir(parents=True, exist_ok=True)
    (p.root / "docs" / "live" / "2026-11.md").write_text("# November\n", encoding="utf-8")
    return public.gather(p.live_dir, p.root / "docs" / "live", [DATE], "20261201-171851", "20261130-2330")


# ---------------------------------------------------------------------------- layers 1 and 2

def test_only_allowed_tables_and_columns_reach_the_site():
    monthly = pd.DataFrame({"start": [dt.date(2026, 10, 31)], "end": [DATE], "twr": [0.01], "mwr": [0.011],
                            "main_benchmark": [0.02], "model": [0.03], "total": [3534.35]})
    out = public.select("live_monthly", monthly)
    assert list(out.columns) == ["start", "end", "twr", "mwr", "main_benchmark", "model"]  # total is left behind
    with pytest.raises(public.PrivacyError, match="not on the allowlist"):
        public.select("daily", monthly)
    with pytest.raises(public.PrivacyError, match="misses the allowed columns"):
        public.select("live_monthly", monthly.drop(columns="mwr"))


@pytest.mark.parametrize("kind, value, message", [
    (public.FRACTION, 3534.35, "too large"),
    (public.FRACTION, float("nan"), "not a finite number"),
    (public.FRACTION, "0.1", "not a number"),
    (public.INDEX, 0.0, "not an index"),
    (public.INDEX, 250.0, "not an index"),
    (public.STATISTIC, 400, "too large"),  # a count of weeks cannot be told from an amount
    (public.LABEL, "MSFT 880.00", "looks like an amount"),
    (public.LABEL, "€ 12", "looks like an amount"),
    (public.LABEL, "3534 euros", "looks like an amount"),
    (public.LABEL, "cash 3534", "looks like an amount"),
    (public.LABEL, "3.5k", "looks like an amount"),
    (public.DATE, "30/11/2026", "not a date"),
])
def test_every_value_is_checked(kind, value, message):
    with pytest.raises(public.PrivacyError, match=message):
        public._check_value("t.c[0]", kind, value)


def test_report_data_with_an_amount_is_refused(project):
    p, result = project
    bad = dataclasses.replace(result.report_data, limitations=["cash of 1404.35 outside the pies"])
    with pytest.raises(public.PrivacyError, match="looks like it contains an amount"):
        public.check_report(bad, "report.json")
    with pytest.raises(public.PrivacyError, match="is not a fraction"):
        public.check_report(dataclasses.replace(result.report_data, block_a=1134.35), "report.json")
    # a whole number is skipped by the report's own check; the site refuses it (it would show as +353400.00%)
    with pytest.raises(public.PrivacyError, match="is not a float"):
        public.check_report(dataclasses.replace(result.report_data, reconciliation_total=3534), "report.json")
    pie = dataclasses.replace(result.report_data.pies[0], reconciliation=3534)
    with pytest.raises(public.PrivacyError, match="is not a float"):
        public.check_report(dataclasses.replace(result.report_data, pies=[pie, *result.report_data.pies[1:]]), "report.json")
    with pytest.raises(public.PrivacyError, match="looks like an amount"):
        public.check_report(dataclasses.replace(result.report_data, main_benchmark_label="IWDA 3534"), "report.json")
    some = dataclasses.replace(result.report_data.pies[0], pie_returns=report.Returns(0.01, 0.01, 0.01),
                               benchmark_returns=report.Returns(0.02, 0.02, 0.02))
    with pytest.raises(public.PrivacyError, match="some pies only"):
        public.check_report(dataclasses.replace(result.report_data, pies=[some, *result.report_data.pies[1:]]), "report.json")


def test_gather_reads_monthly_and_report_data_only(project, monkeypatch):
    p, result = project
    read = []
    real = pd.read_parquet
    monkeypatch.setattr(pd, "read_parquet", lambda path, *a, **k: read.append(Path(path).name) or real(path, *a, **k))
    data = gathered(p)
    assert read == ["monthly.parquet"]  # never daily, values, positions or position weights
    assert data.latest == DATE and data.reports[DATE] == result.report_data and data.monthly_reports == ["2026-11"]
    pd.testing.assert_frame_equal(data.monthly, result.monthly[list(public.ALLOWED["live_monthly"])])


def test_gather_refuses_report_data_of_another_date(project):
    p, result = project
    path = p.live_dir / DATE.isoformat() / "report.json"
    path.write_text(json.dumps({**json.loads(path.read_text(encoding="utf-8")), "measurement_date": "2026-12-31"}), encoding="utf-8")
    with pytest.raises(public.PrivacyError, match="not of 2026-11-30"):
        gathered(p)


# ---------------------------------------------------------------------------- the pages and layer 3

def test_the_site_shows_percentages_and_no_amount(project):
    p, result = project
    files = build.build_site(gathered(p))
    assert {"index.html", "live.html", "method.html", "assets/style.css", "assets/plotly.min.js", ".nojekyll"} == set(files)
    pages = {n: files[n].decode("utf-8") for n in files if n.endswith(".html")}
    r = result.report_data
    assert f"{r.portfolio_twr.since_inception:+.2%}" in pages["index.html"] and build.NOTICE.split(".")[0] in pages["index.html"]
    assert "Pie weights" in pages["live.html"]
    assert "/blob/main/docs/live/2026-11.md" in pages["live.html"]
    for name, page in pages.items():
        assert not public.looks_like_an_amount(public.visible_text(page)), name
        for amount in AMOUNTS:
            assert amount not in page, (name, amount)
        assert "assets/plotly.min.js" in page and "cdn" not in page.lower()  # no third party sees the visitors
    assert build.build_site(gathered(p)) == files  # a rebuild of the same data is identical (no random ids, no build date)
    # measurement rules section 3: the MWR is never compared with a benchmark, so it is not in their tables
    live = pages["live.html"]
    assert "<th>Portfolio (MWR)</th><th>Main benchmark</th>" not in live and "never compared with a benchmark" in live
    assert "<th>Portfolio (TWR)</th><th>Main benchmark</th><th>Model portfolio</th>" in live
    assert f"{r.pies[0].weight:.1%}" in live and f"Block A: {r.block_a:.1%}" in live  # the precision of the monthly report


def test_without_report_data_the_live_page_links_the_monthly_report(project):
    p, _ = project
    (p.live_dir / DATE.isoformat() / "report.json").unlink()
    pages = build.build_site(gathered(p))
    assert "are in the monthly report" in pages["live.html"].decode("utf-8")


@pytest.mark.parametrize("leak", ["<p>Total value € 3,534.35</p>", "<td>3534.35</td>", "<p>MSFT 880.00</p>",
                                  '<script>var x = {"value_eur": 1}</script>', "<p>see data/raw/balance.xlsx</p>",
                                  '<td class="pct">+353435.00%</td>', "<p>cash 3534</p>"])
def test_the_page_scan_stops_a_leak(leak):
    with pytest.raises(public.PrivacyError):
        public.scan_pages({"x.html": f"<html><body><p>Fine +1.23%</p>{leak}</body></html>"})


def test_a_statistic_cell_passes_the_scan_but_not_elsewhere():
    public.scan_pages({"x.html": '<table><tr><td class="stat">0.85</td></tr></table>'})
    with pytest.raises(public.PrivacyError):
        public.scan_pages({"x.html": '<table><tr><td class="stat">3534.35</td></tr></table>'})


def test_the_figure_check_stops_the_value_chart(project):
    p, result = project
    from portfolio_analysis.cockpit.data import read_live
    rec = read_live(p, DATE, [])
    fig = charts.value_history(rec.daily)  # amounts, in Plotly's binary arrays
    assert "bdata" in json.dumps(public.figure_json(fig)), "the test must cover binary arrays"
    with pytest.raises(public.PrivacyError, match="could be an amount"):
        public.check_figure("value", public.figure_json(fig), public.INDEX)
    public.check_figure("monthly", public.figure_json(charts.monthly_returns(rec.monthly)), public.FRACTION)
    # a fraction figure refuses a small amount that an index figure would let pass
    with pytest.raises(public.PrivacyError, match="range of a fraction"):
        public.check_figure("cash", public.figure_json(charts.scenario_bars(["cash"], [50.0], "t")), public.FRACTION)


@pytest.mark.parametrize("where", ["hovertext", "title", "annotation"])
def test_the_figure_check_reads_its_texts(where):
    fig = charts.scenario_bars(["a"], [0.1], "fine")
    if where == "hovertext":
        fig.data[0].hovertext = ["€ 3,534.35"]
    elif where == "title":
        fig.update_layout(title="value 3534")
    else:
        fig.add_annotation(x=0.1, y="a", text="cash 1404.35")
    with pytest.raises(public.PrivacyError, match="looks like an amount"):
        public.check_figure("f", public.figure_json(fig), public.FRACTION)


# ---------------------------------------------------------------------------- the command and the workflow

def run_site(p, monkeypatch, *extra, status=""):
    monkeypatch.chdir(p.root)
    monkeypatch.setattr(cli, "run_checks", lambda *a, **k: CheckResult([], None))
    monkeypatch.setattr(pipeline, "_git", lambda *a: status if a[0] == "status" else "abc1234")
    (p.root / "docs" / "live").mkdir(parents=True, exist_ok=True)
    (p.root / "docs" / "live" / "2026-11.md").write_text("# November\n", encoding="utf-8")
    return cli.main(["site", *extra])


def test_command_builds_the_site_from_committed_code_only(project, monkeypatch, capsys):
    p, _ = project
    assert run_site(p, monkeypatch, status=" M config/portfolio.yaml") == 1
    assert "uncommitted changes" in capsys.readouterr().out and not (p.root / "site").exists()
    assert run_site(p, monkeypatch, "--draft", status=" M config/portfolio.yaml") == 0
    assert (p.root / "output" / "site_draft" / "live.html").exists() and not (p.root / "site").exists()
    (p.root / "site").mkdir()
    (p.root / "site" / "old.html").write_text("old", encoding="utf-8")  # an earlier site: replaced as a whole
    (p.root / "site" / ".nojekyll").write_bytes(b"")
    assert run_site(p, monkeypatch) == 0
    out = capsys.readouterr().out
    assert "3 pages written to site" in out and "git diff --stat site/" in out
    assert (p.root / "site" / "index.html").exists() and not (p.root / "site" / "old.html").exists()
    manifest = json.loads(sorted((p.runs_dir).glob("*/manifest.json"))[-1].read_text(encoding="utf-8"))
    assert manifest["command"] == "portfolio site" and any(k.endswith("site/index.html") for k in manifest["outputs_sha256"])


def test_command_refuses_a_report_json_its_run_did_not_write(project, monkeypatch, capsys):
    p, _ = project
    manifest = p.runs_dir / "20261201-171851" / "manifest.json"
    m = json.loads(manifest.read_text(encoding="utf-8"))
    del m["outputs_sha256"][f"output/live/{DATE}/report.json"]
    manifest.write_text(json.dumps(m), encoding="utf-8")
    assert run_site(p, monkeypatch) == 1
    assert "['report.json']" in capsys.readouterr().out and not (p.root / "site").exists()


def test_the_site_folder_is_only_replaced_when_it_holds_a_site(tmp_path):
    files = {"index.html": b"new", "assets/style.css": b"css", ".nojekyll": b""}
    private = tmp_path / "output"
    (private / "live").mkdir(parents=True)
    (private / "live" / "daily.parquet").write_bytes(b"amounts")
    with pytest.raises(OSError, match="not replaced"):
        cli.write_folder(files, private)  # a mistyped --output-dir never deletes private outputs
    assert (private / "live" / "daily.parquet").exists()
    site = tmp_path / "site"
    cli.write_folder(files, site)
    cli.write_folder({**files, "index.html": b"newer"}, site)
    assert (site / "index.html").read_bytes() == b"newer" and not (tmp_path / "site.old").exists()


def test_command_refuses_a_measurement_that_is_not_its_runs(project, monkeypatch, capsys):
    p, _ = project
    path = p.live_dir / DATE.isoformat() / "monthly.parquet"
    pd.read_parquet(path).assign(twr=0.5).to_parquet(path)
    assert run_site(p, monkeypatch) == 1
    assert "not the one its run wrote" in capsys.readouterr().out and not (p.root / "site").exists()


def test_the_workflow_only_publishes_the_committed_folder():
    flow = yaml.safe_load((ROOT / ".github" / "workflows" / "pages.yml").read_text(encoding="utf-8"))
    steps = flow["jobs"]["deploy"]["steps"]
    assert not any("run" in s for s in steps), "the workflow builds nothing: no data is online"
    assert flow["permissions"] == {"contents": "read", "pages": "write", "id-token": "write"}
    for step in steps:
        action, _, ref = step["uses"].partition("@")
        assert action.startswith("actions/") and len(ref) == 40 and int(ref, 16) >= 0, step["uses"]  # pinned to a commit
    assert steps[0]["with"]["persist-credentials"] is False
    assert next(s for s in steps if s.get("uses", "").startswith("actions/upload-pages-artifact"))["with"]["path"] == "site"
    assert flow[True]["push"]["paths"] == ["site/**"]  # YAML reads the key `on` as True
