"""The thesis monitor (D46): theses.yaml, the Git dates, the signals and the evaluation.

The values are calculated by hand from small series, so that each rule of D46 is
tested on its own: a window must lie after the thesis, a criterion triggers after
`for_months` month-ends in a row, a review clears what was known on its date,
and blocks and pies follow the portfolio version in force.
"""

import dataclasses
import datetime as dt
import os
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from portfolio_analysis import pipeline
from portfolio_analysis.check import Collector, run_checks
from portfolio_analysis.config import ConfigError, Pie, Portfolio, build_holdings, load_config
from portfolio_analysis.live.compare import model_return
from portfolio_analysis.model.analysis import run_model
from portfolio_analysis.model.risk_stage import risk_series
from portfolio_analysis.monitor import evaluate as ev
from portfolio_analysis.monitor import signals as sg
from portfolio_analysis.monitor.recorded import recorded
from portfolio_analysis.monitor.stage import MONITOR_TABLES, run_monitor
from portfolio_analysis.monitor.stage import check as stage_check
from portfolio_analysis.monitor.theses import check_theses, read_theses
from test_market import BASELINE, BASELINE_AS_OF, REFERENCE_DIR, baseline_reference, cfg, md  # noqa: F401  (fixtures)

ROOT = Path(__file__).resolve().parents[1]
FULL = load_config(ROOT / "config")


def me(text: str) -> pd.Timestamp:
    return pd.Timestamp(text)


# ---------------------------------------------------------------------------- theses.yaml

THESIS = """
theses:
  - id: complementary_blocks
    scope: portfolio
    versions:
      - valid_from: 2027-01-01
        reason: First version
        statement: Block B protects the portfolio when inflation and real rates hurt block A.
        wrong_if:
          - signal: block_b_vs_a
            window: 3m
            below: -0.05
            for_months: 2
  - id: energy
    scope: pie
    subject: Energie
    versions:
      - valid_from: 2027-01-01
        reason: First version
        statement: Energy beats its benchmark when electricity demand grows.
        wrong_if:
          - signal: pie_vs_benchmark
            pie: Energie
            window: 12m
            below: -0.1
            for_months: 1
"""


def write(folder: Path, text: str) -> Path:
    path = folder / "theses.yaml"
    path.write_text(text, encoding="utf-8")
    return path


def test_read_theses(tmp_path):
    theses = read_theses(write(tmp_path, THESIS))
    assert [t.id for t in theses] == ["complementary_blocks", "energy"]
    c = theses[1].versions[0].wrong_if[0]
    assert (c.signal, c.pie, c.window, c.direction, c.limit, c.for_months) == ("pie_vs_benchmark", "Energie", "12m", "below", -0.1, 1)
    assert theses[1].label == "pie Energie" and theses[0].label == "portfolio"
    assert c.met(-0.11) and not c.met(-0.1)  # strictly below the limit


@pytest.mark.parametrize("change, message", [
    (("            for_months: 2\n", ""), "missing key 'for_months'"),
    (("            below: -0.05\n", "            below: -0.05\n            above: 0.1\n"), "exactly one of above and below"),
    (("        wrong_if:\n          - signal: block_b_vs_a", "        wrong_if: []\n        unused:\n          - signal: block_b_vs_a"), "at least one criterion"),
    (("  - id: energy", "  - id: Energy"), "lower-case"),
    (("  - id: energy", "  - id: complementary_blocks"), "appears more than once"),
    (("    scope: portfolio\n", "    scope: portfolio\n    subject: A\n"), "has no subject"),
    (("    subject: Energie\n", ""), "needs its pie"),
    (("            for_months: 2\n", "            for_months: 0\n"), "at least 1"),
    (("        reason: First version\n        statement: Block B", "        reason: ''\n        statement: Block B"), "non-empty text"),
    (("            below: -0.05\n", "            below: .nan\n"), "not a finite number"),
    (("            below: -0.05\n", "            below: .inf\n"), "not a finite number"),
    (("      - valid_from: 2027-01-01\n        reason: First version\n        statement: Block B",
      "      - valid_from: 2027-01\n        reason: First version\n        statement: Block B"), "not a date"),
])
def test_structural_problems_are_config_errors(tmp_path, change, message):
    old, new = change
    assert THESIS.count(old) >= 1
    with pytest.raises(ConfigError) as err:
        read_theses(write(tmp_path, THESIS.replace(old, new, 1)))
    assert message in str(err.value)


def test_versions_and_reviews_must_be_in_order(tmp_path):
    two = THESIS.replace("  - id: energy", """      - valid_from: 2026-12-01
        reason: Earlier
        statement: Out of order.
        wrong_if:
          - {signal: block_correlation, window: 52w, above: 0.9, for_months: 1}
  - id: energy""")
    with pytest.raises(ConfigError, match="valid_from must increase"):
        read_theses(write(tmp_path, two))


def findings(text: str, tmp_path, config=None) -> list[str]:
    out = Collector()
    check_theses(read_theses(write(tmp_path, text)), config or load_config(ROOT / "config"), out)
    return [f"{f.level} {f.message}" for f in out.findings]


@pytest.mark.parametrize("change, message", [
    (("signal: block_b_vs_a", "signal: block_b_vs_c"), "ERROR unknown signal"),
    (("            window: 3m", "            window: 52w"), "ERROR window '52w' is not one of 3m, 12m, since"),
    (("            pie: Energie\n", ""), "ERROR needs `pie:`"),
    (("            pie: Energie\n", "            pie: Olie\n"), "ERROR needs `pie:`"),
    (("    subject: Energie", "    subject: Olie"), "ERROR pie 'Olie' is not a pie"),
    (("            below: -0.1\n", "            below: -1.5\n"), "ERROR a return cannot be"),
    (("            below: -0.05\n", "            below: 5\n"), "WARN a return is a fraction"),
    (("Energy beats its benchmark", "Energy earns € 500 more than its benchmark"), "ERROR the text looks like it contains an amount"),
    (("Energy beats its benchmark", "Energy beats its benchmark by 0.85"), "ERROR the text looks like it contains an amount"),
])
def test_content_checks(tmp_path, change, message):
    old, new = change
    assert THESIS.count(old) == 1
    assert any(f.startswith(message) for f in findings(THESIS.replace(old, new), tmp_path))


def test_a_good_file_has_no_findings(tmp_path):
    assert findings(THESIS, tmp_path) == []


def test_criteria_on_correlation_level_and_gold(tmp_path):
    text = THESIS.replace("""          - signal: block_b_vs_a
            window: 3m
            below: -0.05
            for_months: 2""", """          - {signal: block_correlation, window: 52w, above: 1.2, for_months: 1}
          - {signal: us_real_yield, window: level, above: 3.0, for_months: 3}
          - {signal: gold_vs_world, window: since, below: -0.3, for_months: 1}
          - {signal: block_b_vs_a, window: 3m, pie: Energie, below: -0.3, for_months: 1}""")
    found = findings(text, tmp_path)
    assert any("a correlation lies between -1 and 1" in f for f in found)
    assert any("this signal has no pie" in f for f in found)
    assert not any("gold" in f for f in found)  # the configuration has gold in the separate layer
    full = load_config(ROOT / "config")
    without_gold = dataclasses.replace(full, instruments=full.instruments[full.instruments["instrument_role"] != "separate_layer"])
    assert any("no gold in the separate layer" in f for f in findings(text, tmp_path, without_gold))


def test_a_review_revised_needs_a_new_version(tmp_path):
    text = THESIS + """    reviews:
      - date: 2027-06-30
        decision: revised
        reason: The benchmark changed.
"""
    assert any("needs a new version from that date" in f for f in findings(text, tmp_path))


# ---------------------------------------------------------------------------- Git dates

def git(repo: Path, *args: str, date: str | None = None) -> str:
    env = {**os.environ}
    if date:
        env.update(GIT_AUTHOR_DATE=f"{date}T12:00:00+01:00", GIT_COMMITTER_DATE=f"{date}T12:00:00+01:00")
    done = subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", "-c", "core.autocrlf=false",
                           "-c", "commit.gpgsign=false", *args], cwd=repo, env=env, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    return done.stdout


@pytest.fixture
def repo(tmp_path):
    folder = tmp_path / "repo"
    folder.mkdir()
    git(folder, "init", "-q")
    return folder


def commit(repo: Path, text: str, date: str) -> None:
    write(repo, text)
    git(repo, "add", "theses.yaml")
    git(repo, "commit", "-q", "-m", "theses", date=date)


def test_a_version_counts_from_its_first_commit(repo):
    commit(repo, THESIS, "2026-12-20")
    later = THESIS + """    reviews:
      - {date: 2027-03-05, decision: kept, reason: Noise.}
"""
    commit(repo, later, "2027-03-06")
    rec = recorded(repo / "theses.yaml", read_theses(repo / "theses.yaml"), FULL)
    assert rec.versions == {("complementary_blocks", dt.date(2027, 1, 1)): dt.date(2026, 12, 20),
                            ("energy", dt.date(2027, 1, 1)): dt.date(2026, 12, 20)}
    assert rec.reviews == {("energy", dt.date(2027, 3, 5)): dt.date(2027, 3, 6)}
    assert rec.problems == []


def test_an_uncommitted_version_is_not_recorded(repo):
    commit(repo, THESIS, "2026-12-20")
    write(repo, THESIS.replace("  - id: energy", """      - valid_from: 2027-06-01
        reason: Second
        statement: Changed.
        wrong_if:
          - {signal: block_correlation, window: 52w, above: 0.9, for_months: 1}
  - id: energy"""))
    rec = recorded(repo / "theses.yaml", read_theses(repo / "theses.yaml"), FULL)
    assert ("complementary_blocks", dt.date(2027, 6, 1)) not in rec.versions
    assert len(rec.versions) == 2 and rec.problems == []


@pytest.mark.parametrize("edit, word", [
    (("below: -0.05", "below: -0.08"), "has been changed since"),
    (("Energy beats", "Energy usually beats"), "has been changed since"),
])
def test_a_committed_version_may_not_change(repo, edit, word):
    commit(repo, THESIS, "2026-12-20")
    commit(repo, THESIS.replace(*edit), "2027-02-01")  # committed or not, the file now differs from what was recorded
    rec = recorded(repo / "theses.yaml", read_theses(repo / "theses.yaml"), FULL)
    assert len(rec.problems) == 1 and word in rec.problems[0][1] and "2026-12-20" in rec.problems[0][1]
    assert len(rec.versions) == 1  # the changed version no longer counts


def test_a_committed_version_may_not_be_removed(repo):
    commit(repo, THESIS, "2026-12-20")
    write(repo, THESIS.split("  - id: energy")[0])
    rec = recorded(repo / "theses.yaml", read_theses(repo / "theses.yaml"), FULL)
    assert len(rec.problems) == 2 and all("has been removed" in m for _, m in rec.problems)  # its version and the thesis


def test_a_version_committed_with_an_error_can_be_corrected(repo):
    commit(repo, THESIS.replace("signal: block_b_vs_a", "signal: block_b_vs_c"), "2026-12-20")
    commit(repo, THESIS, "2026-12-22")
    rec = recorded(repo / "theses.yaml", read_theses(repo / "theses.yaml"), FULL)
    assert rec.problems == []
    assert rec.versions[("complementary_blocks", dt.date(2027, 1, 1))] == dt.date(2026, 12, 22)  # from the correction
    assert rec.versions[("energy", dt.date(2027, 1, 1))] == dt.date(2026, 12, 20)


def test_what_a_thesis_is_about_may_not_change(repo):
    commit(repo, THESIS, "2026-12-20")
    write(repo, THESIS.replace("    subject: Energie", "    subject: Mijnbouw").replace("pie: Energie", "pie: Mijnbouw"))
    rec = recorded(repo / "theses.yaml", read_theses(repo / "theses.yaml"), FULL)
    assert any("scope and subject" in m and "changed since" in m for _, m in rec.problems)


def test_a_commit_dated_before_the_monitor_is_refused(repo):
    commit(repo, THESIS, "2019-01-01")
    rec = recorded(repo / "theses.yaml", read_theses(repo / "theses.yaml"), FULL)
    assert rec.versions == {} and any("before the thesis monitor was decided" in m for _, m in rec.problems)


def stage_findings(folder: Path) -> list[str]:
    out = Collector()
    stage_check(folder, FULL, out)
    return [f"{f.level} {f.message}" for f in out.findings]


def test_a_deleted_file_is_an_error_once_theses_were_committed(repo):
    commit(repo, THESIS, "2026-12-20")
    git(repo, "rm", "-q", "theses.yaml")
    git(repo, "commit", "-q", "-m", "delete", date="2027-01-05")
    found = stage_findings(repo)
    assert found and all(f.startswith("ERROR") and "has been removed" in f for f in found)


def test_theses_outside_git_are_an_error(tmp_path):
    folder = tmp_path / "not_a_repo"
    folder.mkdir()
    write(folder, THESIS)
    assert any(f.startswith("ERROR the Git history cannot be read") for f in stage_findings(folder))


def test_a_comment_with_an_amount_is_an_error(repo):
    write(repo, THESIS.replace("    scope: portfolio\n", "    scope: portfolio   # I hold EUR 50,000 here\n"))
    assert any(f.startswith("ERROR the comment looks like it contains an amount") for f in stage_findings(repo))


def test_portfolio_check_reports_the_theses(tmp_path):
    project = tmp_path / "project"
    shutil.copytree(ROOT / "config", project / "config")
    git(project, "init", "-q")
    commit_dir = project / "config"
    # the scenario settings stay uncommitted here; dated after any day the test runs, they are accepted (settings.py)
    analysis = commit_dir / "analysis.yaml"
    text = analysis.read_text(encoding="utf-8")
    assert text.count("scenario_fixed_on: 2026-12-16") == 1
    analysis.write_text(text.replace("scenario_fixed_on: 2026-12-16", "scenario_fixed_on: 2099-12-31"), encoding="utf-8")
    write(commit_dir, THESIS)
    result = run_checks(commit_dir, REFERENCE_DIR)
    assert not result.errors
    assert sum("not committed yet" in f.message for f in result.findings if f.location.startswith("theses.yaml")) == 2
    assert any(f.level == "INFO" and "scenario settings are not committed yet" in f.message for f in result.findings)
    git(project, "add", "config/theses.yaml")
    git(project, "commit", "-q", "-m", "theses", date="2026-12-20")
    write(commit_dir, THESIS.replace("below: -0.05", "below: -0.08"))
    result = run_checks(commit_dir, REFERENCE_DIR)
    assert [f.message for f in result.errors if "changed since" in f.message]


def test_portfolio_check_without_theses(tmp_path):
    shutil.copytree(ROOT / "config", tmp_path / "config")
    (tmp_path / "config" / "theses.yaml").unlink(missing_ok=True)
    result = run_checks(tmp_path / "config", REFERENCE_DIR)
    assert any("no theses yet" in f.message for f in result.findings)


# ---------------------------------------------------------------------------- the building blocks of the signals

def test_monthly_returns_chain_days_and_leave_an_incomplete_month_empty():
    days = pd.to_datetime(["2026-12-31", "2027-01-04", "2027-01-29", "2027-02-01", "2027-02-26", "2027-03-01"])
    daily = pd.DataFrame({"X": [0.0, 0.1, 0.1, 0.05, np.nan, 0.0], "Y": [0.0, 0.0, 0.0, 0.02, 0.03, 0.0]}, index=days)
    ends = pd.DatetimeIndex([me("2026-12-31"), me("2027-01-31"), me("2027-02-28"), me("2027-03-31"), me("2027-04-30")])
    m = sg.monthly_returns(daily, ends)
    assert m.loc[me("2026-12-31")].isna().all()  # the first month of the data may have begun before its first day
    assert m.at[me("2027-01-31"), "X"] == pytest.approx(1.1 * 1.1 - 1)
    assert pd.isna(m.at[me("2027-02-28"), "X"])  # one day without a return
    assert m.at[me("2027-02-28"), "Y"] == pytest.approx(1.02 * 1.03 - 1)
    assert pd.isna(m.at[me("2027-04-30"), "Y"])  # no days at all


def test_complete_month_ends_need_a_download_after_the_month_end():
    ends = sg.complete_month_ends(me("2026-10-02"), dt.date(2026, 12, 31))
    assert list(ends) == [me("2026-10-31"), me("2026-11-30")]
    assert list(sg.complete_month_ends(me("2026-10-02"), dt.date(2027, 1, 1)))[-1] == me("2026-12-31")


def test_a_level_is_the_last_value_unless_it_is_stale():
    s = pd.Series([1.0, 2.0], index=pd.to_datetime(["2027-01-20", "2027-02-26"]))
    ends = pd.DatetimeIndex([me("2027-01-31"), me("2027-02-28")])
    assert list(sg.at_month_ends(s, ends, max_stale=5).fillna(-1)) == [-1, 2.0]  # 20 Jan is 8 business days before 31 Jan
    assert list(sg.at_month_ends(s, ends, max_stale=8)) == [1.0, 2.0]


def test_inflation_is_the_month_before_over_a_year_earlier():
    hicp = pd.Series([100.0, 101.0, 103.0], index=pd.PeriodIndex(["2025-12", "2026-01", "2026-12"], freq="M"))
    out = sg.inflation(hicp, pd.DatetimeIndex([me("2027-01-31"), me("2027-02-28")]))
    assert out.iloc[0] == pytest.approx(3.0)  # December 2026 over December 2025
    assert pd.isna(out.iloc[1])  # January 2027 is not there: no older month is used


def test_correlation_uses_the_last_52_complete_weeks_after_the_start():
    fridays = pd.date_range("2026-01-02", periods=60, freq="W-FRI")
    rng = np.random.default_rng(1)
    weekly = pd.DataFrame({"block A": rng.normal(size=60), "block B": rng.normal(size=60)}, index=fridays)
    end = fridays[-1]
    expected = weekly.iloc[-52:]["block A"].corr(weekly.iloc[-52:]["block B"])
    assert sg.correlation(weekly, None, end) == pytest.approx(expected)
    assert sg.correlation(weekly, fridays[8] - pd.Timedelta(days=7), end) == pytest.approx(expected)  # exactly 52 after
    assert pd.isna(sg.correlation(weekly, fridays[9] - pd.Timedelta(days=7), end))  # 51 weeks after the start


def hand_data() -> sg.MonthlyData:
    """Six month-ends of 2027 with simple numbers."""
    ends = pd.DatetimeIndex(pd.date_range("2026-12-31", periods=7, freq="ME"))
    market = pd.DataFrame({"IWDA": [np.nan, 0.10, 0.00, -0.05, 0.02, 0.01, 0.0],
                           "EIMI": [np.nan, 0.05, 0.05, 0.05, 0.05, 0.05, 0.05],
                           "CMOD": [np.nan, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
                           "GOLD": [np.nan, 0.02, 0.02, 0.02, 0.02, 0.02, 0.02],
                           "USD": [np.nan, 0.02, -0.01, 0.0, 0.0, 0.0, 0.0]}, index=ends)
    versions = pd.DataFrame({"block A": [np.nan, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
                             "block B": [np.nan, -0.03, -0.03, -0.03, 0.0, 0.0, -0.06],
                             "pie Energie": [np.nan] + [0.01] * 6,
                             "benchmark Energie": [np.nan] + [0.0] * 6}, index=ends)
    levels = pd.DataFrame({"us_real_yield": [1.0, 1.2, 1.5, 1.4, 1.6, 2.0, 2.1],
                           "ea_inflation": [2.0] * 7, "ea_real_rate": [0.5] * 7}, index=ends)
    return sg.MonthlyData(month_ends=ends, levels=levels, market=market, bases={"versions": versions, "backtest": versions},
                          weekly={"versions": pd.DataFrame(columns=["block A", "block B"], index=pd.DatetimeIndex([]), dtype="float64")},
                          gold="GOLD", pies=["Energie"], pies_by_end={m: frozenset({"Energie"}) for m in ends})


def test_values_of_the_signals_by_hand():
    d, start, end = hand_data(), me("2026-12-31"), me("2027-03-31")
    assert sg.value(d, "world_equity_usd", "3m", end, start) == pytest.approx(1.10 * 1.00 * 0.95 / (1.02 * 0.99 * 1.0) - 1)
    assert sg.value(d, "usd_vs_eur", "3m", end, start) == pytest.approx(1.02 * 0.99 - 1)
    assert sg.value(d, "em_vs_world", "since", me("2027-02-28"), start) == pytest.approx(1.05 ** 2 / 1.10 - 1)
    assert sg.value(d, "gold_vs_world", "3m", end, start) == pytest.approx(1.02 ** 3 / (1.10 * 0.95) - 1)
    assert sg.value(d, "commodities_usd", "3m", end, start) == pytest.approx(1 / (1.02 * 0.99) - 1)
    assert sg.value(d, "block_b_vs_a", "3m", end, start) == pytest.approx(0.97 ** 3 - 1)
    assert sg.value(d, "pie_vs_benchmark", "3m", end, start, pie="Energie") == pytest.approx(1.01 ** 3 - 1)
    assert sg.value(d, "us_real_yield", "level", end, start) == pytest.approx(1.4)
    assert sg.value(d, "us_real_yield", "3m", end, start) == pytest.approx(0.4)  # a change in percentage points
    assert sg.value(d, "us_real_yield", "since", me("2027-05-31"), start) == pytest.approx(1.0)
    # a window that reaches back before the start is not computed
    assert pd.isna(sg.value(d, "block_b_vs_a", "3m", end, me("2027-01-31")))
    assert pd.isna(sg.value(d, "block_b_vs_a", "12m", end, None))  # no data that far back


def test_evaluable_windows_lie_after_the_start():
    start = me("2027-01-31")
    assert not ev.evaluable("level", start, start) and ev.evaluable("level", me("2027-02-28"), start)
    assert not ev.evaluable("3m", me("2027-03-31"), start) and ev.evaluable("3m", me("2027-04-30"), start)
    assert not ev.evaluable("12m", me("2027-12-31"), start) and ev.evaluable("12m", me("2028-01-31"), start)
    assert not ev.evaluable("52w", me("2027-12-31"), start) and ev.evaluable("52w", me("2028-02-29"), start)


def test_a_version_starts_at_the_month_end_after_its_commit():
    assert ev.start_of(dt.date(2027, 1, 1), dt.date(2026, 12, 20)) == me("2027-01-31")
    assert ev.start_of(dt.date(2026, 12, 31), dt.date(2026, 12, 20)) == me("2026-12-31")
    assert ev.start_of(dt.date(2026, 12, 1), dt.date(2027, 2, 3)) == me("2027-02-28")


# ---------------------------------------------------------------------------- evaluation

def theses_with(tmp_path, criterion: str, reviews: str = "", valid_from: str = "2026-12-01"):
    text = f"""
theses:
  - id: t
    scope: portfolio
    versions:
      - valid_from: {valid_from}
        reason: First version
        statement: A statement.
        wrong_if:
{criterion}
{reviews}"""
    return read_theses(write(tmp_path, text))


def recorded_on(theses, date: dt.date, reviews: dict | None = None):
    from portfolio_analysis.monitor.recorded import Recorded
    return Recorded(versions={(t.id, v.valid_from): date for t in theses for v in t.versions}, reviews=reviews or {})


def test_a_criterion_triggers_after_its_months_in_a_row(tmp_path):
    theses = theses_with(tmp_path, "          - {signal: block_b_vs_a, window: since, below: -0.05, for_months: 2}")
    out = ev.evaluate(theses, recorded_on(theses, dt.date(2026, 12, 20)), hand_data())
    e = out["evaluations"]
    # start 31 December 2026; block B against A since then: -3%, -5.91%, -8.73%, -8.73%, -8.73%, -14.2%
    assert list(e["met"]) == [False, True, True, True, True, True]
    assert list(e["streak"]) == [0, 1, 2, 3, 4, 5]
    assert list(e["triggered"]) == [False, False, True, False, False, False]
    s = out["status"].iloc[0]
    assert s["status"] == ev.REVIEW_DUE and s["review_due_since"] == me("2027-03-31") and s["met_now"] == 1


def test_a_review_clears_what_was_known_on_its_date(tmp_path):
    criterion = "          - {signal: block_b_vs_a, window: 3m, below: -0.05, for_months: 1}"
    reviews = "    reviews:\n      - {date: 2027-04-05, decision: kept, reason: Noise.}"
    theses = theses_with(tmp_path, criterion, reviews)
    rec = recorded_on(theses, dt.date(2026, 12, 20), {("t", dt.date(2027, 4, 5)): dt.date(2027, 4, 5)})
    out = ev.evaluate(theses, rec, hand_data())
    e = out["evaluations"].set_index("month_end")
    # 3m windows from 31 March: -8.73%, -5.91%, -3%, -6%
    assert list(e["met"]) == [True, True, False, True]
    # the review of 5 April clears the trigger of 31 March; counting starts again, so April triggers again
    assert list(e["triggered"]) == [True, True, False, True]
    s = out["status"].iloc[0]
    assert s["status"] == ev.REVIEW_DUE and s["review_due_since"] == me("2027-04-30")
    assert s["last_review"] == me("2027-04-05")


def test_a_criterion_that_stays_met_triggers_again_after_a_review(tmp_path):
    criterion = "          - {signal: block_b_vs_a, window: since, below: -0.05, for_months: 2}"
    reviews = "    reviews:\n      - {date: 2027-04-05, decision: kept, reason: Noise.}"
    theses = theses_with(tmp_path, criterion, reviews)
    rec = recorded_on(theses, dt.date(2026, 12, 20), {("t", dt.date(2027, 4, 5)): dt.date(2027, 4, 5)})
    out = ev.evaluate(theses, rec, hand_data())
    e = out["evaluations"]
    # met from February on; triggered on 31 March; after the review two more month-ends: 31 May
    assert list(e["streak"]) == [0, 1, 2, 1, 2, 3]
    assert list(e["triggered"]) == [False, False, True, False, True, False]
    assert out["status"].iloc[0]["review_due_since"] == me("2027-05-31")


def test_a_review_counts_up_to_its_commit_not_its_later_date(tmp_path):
    criterion = "          - {signal: block_b_vs_a, window: 3m, below: -0.05, for_months: 1}"
    reviews = "    reviews:\n      - {date: 2030-01-01, decision: kept, reason: Dated ahead.}"
    theses = theses_with(tmp_path, criterion, reviews)
    rec = recorded_on(theses, dt.date(2026, 12, 20), {("t", dt.date(2030, 1, 1)): dt.date(2027, 4, 5)})
    s = ev.evaluate(theses, rec, hand_data())["status"].iloc[0]
    assert s["status"] == ev.REVIEW_DUE and s["review_due_since"] == me("2027-04-30")
    assert s["last_review"] == me("2027-04-05")


def test_an_unrecorded_review_does_not_count(tmp_path):
    criterion = "          - {signal: block_b_vs_a, window: 3m, below: -0.05, for_months: 1}"
    reviews = "    reviews:\n      - {date: 2027-07-05, decision: kept, reason: Noise.}"
    theses = theses_with(tmp_path, criterion, reviews)
    out = ev.evaluate(theses, recorded_on(theses, dt.date(2026, 12, 20)), hand_data())
    assert out["status"].iloc[0]["status"] == ev.REVIEW_DUE
    rec = recorded_on(theses, dt.date(2026, 12, 20), {("t", dt.date(2027, 7, 5)): dt.date(2027, 7, 5)})
    assert ev.evaluate(theses, rec, hand_data())["status"].iloc[0]["status"] == ev.NONE_MET


def test_windows_before_the_thesis_are_not_evaluated(tmp_path):
    theses = theses_with(tmp_path, "          - {signal: us_real_yield, window: level, above: 1.45, for_months: 1}\n"
                                   "          - {signal: em_vs_world, window: 3m, above: 0.5, for_months: 1}",
                         valid_from="2027-02-15")
    out = ev.evaluate(theses, recorded_on(theses, dt.date(2027, 1, 10)), hand_data())
    e = out["evaluations"]
    # start 28 February 2027: the level counts from 31 March, the 3-month window from 31 May
    assert list(e[e["criterion"] == 1]["month_end"]) == [me("2027-03-31"), me("2027-04-30"), me("2027-05-31"), me("2027-06-30")]
    assert list(e[e["criterion"] == 1]["met"]) == [False, True, True, True]
    assert list(e[e["criterion"] == 2]["month_end"]) == [me("2027-05-31"), me("2027-06-30")]
    assert out["status"].iloc[0]["status"] == ev.REVIEW_DUE


def test_not_recorded_and_waiting(tmp_path):
    theses = theses_with(tmp_path, "          - {signal: block_correlation, window: 52w, above: 0.9, for_months: 1}")
    from portfolio_analysis.monitor.recorded import Recorded
    out = ev.evaluate(theses, Recorded(), hand_data())
    assert out["status"].iloc[0]["status"] == ev.NOT_RECORDED and out["evaluations"].empty
    out = ev.evaluate(theses, recorded_on(theses, dt.date(2026, 12, 20)), hand_data())
    assert out["status"].iloc[0]["status"] == ev.WAITING  # 52 weeks have not passed
    assert out["theses"].iloc[0]["start"] == me("2026-12-31")


def test_a_missing_value_stops_the_evaluation(tmp_path):
    d = hand_data()
    d.bases["versions"].loc[me("2027-02-28"), "block B"] = np.nan
    theses = theses_with(tmp_path, "          - {signal: block_b_vs_a, window: since, below: -0.05, for_months: 1}")
    with pytest.raises(sg.MonitorError, match="no value"):
        ev.evaluate(theses, recorded_on(theses, dt.date(2026, 12, 20)), d)


def test_a_new_version_takes_over_at_its_start(tmp_path):
    text = """
theses:
  - id: t
    scope: portfolio
    versions:
      - valid_from: 2026-12-01
        reason: First version
        statement: A statement.
        wrong_if:
          - {signal: block_b_vs_a, window: since, below: -0.05, for_months: 1}
      - valid_from: 2027-03-31
        reason: Revised after review
        statement: A new statement.
        wrong_if:
          - {signal: block_b_vs_a, window: since, below: -0.2, for_months: 1}
"""
    theses = read_theses(write(tmp_path, text))
    out = ev.evaluate(theses, recorded_on(theses, dt.date(2026, 12, 20)), hand_data())
    e = out["evaluations"]
    first = e[e["version_from"] == me("2026-12-01")]
    assert list(first["month_end"]) == [me("2027-01-31"), me("2027-02-28"), me("2027-03-31")]
    second = e[e["version_from"] == me("2027-03-31")]
    assert list(second["month_end"]) == [me("2027-04-30"), me("2027-05-31"), me("2027-06-30")]
    assert second.iloc[-1]["value"] == pytest.approx(0.94 - 1)  # since 31 March: 0, 0, -6%
    # the first version triggered on 28 February; the second was committed before it, so it does not answer it
    s = out["status"].iloc[0]
    assert s["status"] == ev.REVIEW_DUE and s["review_due_since"] == me("2027-02-28")
    assert s["version_from"] == me("2027-03-31")
    # committed after the trigger, the second version is the answer to it
    rec = recorded_on(theses, dt.date(2026, 12, 20))
    rec.versions[("t", dt.date(2027, 3, 31))] = dt.date(2027, 3, 10)
    assert ev.evaluate(theses, rec, hand_data())["status"].iloc[0]["status"] == ev.NONE_MET


def test_the_status_follows_the_version_in_force(tmp_path):
    text = """
theses:
  - id: t
    scope: portfolio
    versions:
      - valid_from: 2026-12-01
        reason: First version
        statement: A statement.
        wrong_if:
          - {signal: block_b_vs_a, window: since, below: -0.05, for_months: 1}
      - valid_from: 2027-12-01
        reason: Prepared for next year
        statement: A new statement.
        wrong_if:
          - {signal: block_b_vs_a, window: since, below: -0.2, for_months: 1}
"""
    theses = read_theses(write(tmp_path, text))
    s = ev.evaluate(theses, recorded_on(theses, dt.date(2026, 12, 20)), hand_data())["status"].iloc[0]
    assert s["status"] == ev.REVIEW_DUE and s["version_from"] == me("2026-12-01") and s["met_now"] == 1


def test_a_later_version_in_the_same_month_replaces_the_earlier(tmp_path):
    text = """
theses:
  - id: t
    scope: portfolio
    versions:
      - valid_from: 2026-12-01
        reason: First version
        statement: A statement.
        wrong_if:
          - {signal: block_b_vs_a, window: since, below: -0.05, for_months: 1}
      - valid_from: 2026-12-10
        reason: Corrected the same month
        statement: A corrected statement.
        wrong_if:
          - {signal: block_b_vs_a, window: since, below: -0.5, for_months: 1}
"""
    theses = read_theses(write(tmp_path, text))
    out = ev.evaluate(theses, recorded_on(theses, dt.date(2026, 12, 20)), hand_data())
    e = out["evaluations"]
    assert set(e["version_from"]) == {me("2026-12-10")} and len(e) == 6  # both start 31 December: the later one counts
    assert out["status"].iloc[0]["status"] == ev.NONE_MET


def pie_thesis(tmp_path, reviews: str = ""):
    text = f"""
theses:
  - id: energy
    scope: pie
    subject: Energie
    versions:
      - valid_from: 2026-12-01
        reason: First version
        statement: Energy beats its benchmark.
        wrong_if:
          - {{signal: pie_vs_benchmark, pie: Energie, window: since, below: -0.5, for_months: 1}}
          - {{signal: us_real_yield, window: level, above: 5.0, for_months: 1}}
{reviews}"""
    return read_theses(write(tmp_path, text))


def test_a_pie_that_leaves_the_portfolio(tmp_path):
    d = hand_data()
    d.bases["versions"].loc[me("2027-05-31"):, ["pie Energie", "benchmark Energie"]] = np.nan  # removed from 30 April
    d.pies_by_end.update({m: frozenset() for m in d.month_ends if m >= me("2027-05-31")})
    theses = pie_thesis(tmp_path)
    out = ev.evaluate(theses, recorded_on(theses, dt.date(2026, 12, 20)), d)
    e = out["evaluations"]
    assert list(e[e["criterion"] == 1]["month_end"]) == [me("2027-01-31"), me("2027-02-28"), me("2027-03-31"), me("2027-04-30")]
    assert len(e[e["criterion"] == 2]) == 6  # the level does not depend on the pie
    assert out["status"].iloc[0]["status"] == ev.PIE_GONE

    retired = "    reviews:\n      - {date: 2027-06-05, decision: retired, reason: The pie was removed.}"
    theses = pie_thesis(tmp_path, retired)
    rec = recorded_on(theses, dt.date(2026, 12, 20), {("energy", dt.date(2027, 6, 5)): dt.date(2027, 6, 5)})
    out = ev.evaluate(theses, rec, d)
    assert out["status"].iloc[0]["status"] == ev.RETIRED
    assert out["evaluations"]["month_end"].max() == me("2027-05-31")  # nothing after the retirement


def test_a_pie_that_just_entered_is_not_gone(tmp_path):
    d = hand_data()
    d.bases["versions"].loc[me("2027-06-30"), ["pie Energie", "benchmark Energie"]] = np.nan  # entered on 15 June
    theses = pie_thesis(tmp_path)
    out = ev.evaluate(theses, recorded_on(theses, dt.date(2026, 12, 20)), d)
    assert out["status"].iloc[0]["status"] == ev.NONE_MET  # the version in force on 30 June has the pie


def test_a_version_committed_after_a_later_one_is_replaced(tmp_path):
    text = """
theses:
  - id: t
    scope: portfolio
    versions:
      - valid_from: 2027-01-01
        reason: First version, corrected later
        statement: A statement.
        wrong_if:
          - {signal: block_b_vs_a, window: since, below: -0.05, for_months: 1}
      - valid_from: 2027-01-02
        reason: Second version
        statement: Another statement.
        wrong_if:
          - {signal: block_b_vs_a, window: since, below: -0.5, for_months: 1}
"""
    theses = read_theses(write(tmp_path, text))
    rec = recorded_on(theses, dt.date(2026, 12, 20))
    rec.versions[("t", dt.date(2027, 1, 1))] = dt.date(2027, 2, 3)  # committed after the second: starts 28 February
    out = ev.evaluate(theses, rec, hand_data())
    assert set(out["evaluations"]["version_from"]) == {me("2027-01-02")}
    assert out["status"].iloc[0]["version_from"] == me("2027-01-02") and out["status"].iloc[0]["status"] == ev.NONE_MET


def test_a_review_on_the_month_end_does_not_answer_its_trigger(tmp_path):
    criterion = "          - {signal: block_b_vs_a, window: since, below: -0.05, for_months: 1}"
    reviews = "    reviews:\n      - {date: 2027-02-28, decision: kept, reason: Too early.}"
    theses = theses_with(tmp_path, criterion, reviews)
    rec = recorded_on(theses, dt.date(2026, 12, 20), {("t", dt.date(2027, 2, 28)): dt.date(2027, 2, 28)})
    s = ev.evaluate(theses, rec, hand_data())["status"].iloc[0]
    assert s["status"] == ev.REVIEW_DUE and s["review_due_since"] == me("2027-02-28")


def test_a_comment_after_a_hash_in_the_text_is_scanned():
    from portfolio_analysis.monitor.theses import comment_amounts
    assert comment_amounts("        reason: Fix#2 for it  # I hold EUR 50,000\n") == [1]
    assert comment_amounts("        reason: Fix#2 for it  # backtest -20% / +5%\n") == []


def test_a_retired_thesis_takes_no_new_version(tmp_path):
    text = THESIS + """    reviews:
      - {date: 2027-06-05, decision: retired, reason: The pie was removed.}
      - {date: 2027-07-05, decision: kept, reason: Too late.}
"""
    assert any("no review can follow" in f for f in findings(text, tmp_path))


def test_the_correlation_is_evaluated_after_52_complete_weeks():
    ends = pd.DatetimeIndex(pd.date_range("2026-12-31", "2028-01-31", freq="ME"))
    fridays = pd.date_range("2027-01-01", "2028-01-28", freq="W-FRI")
    rng = np.random.default_rng(7)
    weekly = pd.DataFrame({"block A": rng.normal(size=len(fridays)), "block B": rng.normal(size=len(fridays))}, index=fridays)
    empty = pd.DataFrame(np.nan, index=ends, columns=["block A", "block B"])
    d = sg.MonthlyData(month_ends=ends, levels=pd.DataFrame(index=ends), market=pd.DataFrame(index=ends),
                       bases={"versions": empty, "backtest": empty}, weekly={"versions": weekly, "backtest": weekly},
                       gold=None, pies=[])
    from portfolio_analysis.monitor.theses import Criterion, Thesis, Version
    c = Criterion("block_correlation", "52w", "above", -1.0, 1)
    thesis = Thesis("t", "portfolio", None, (Version(dt.date(2026, 12, 1), "r", "s", (c,), {}),), ())
    from portfolio_analysis.monitor.recorded import Recorded
    e = ev.evaluate([thesis], Recorded(versions={("t", dt.date(2026, 12, 1)): dt.date(2026, 12, 20)}), d)["evaluations"]
    # start 31 December 2026; the first complete week after it ends on Friday 8 January, the 52nd on 31 December 2027
    assert list(e["month_end"]) == [me("2027-12-31"), me("2028-01-31")]
    year = weekly.loc["2027-01-08":"2027-12-31"]
    assert len(year) == 52 and e.iloc[0]["value"] == pytest.approx(year["block A"].corr(year["block B"]))


# ---------------------------------------------------------------------------- blocks and pies per portfolio version

def test_blocks_and_pies_follow_the_version_in_force():
    full = load_config(ROOT / "config")
    v1 = full.portfolio.versions[0]
    pies = dict(v1.pies)
    pies["Energie"] = dataclasses.replace(pies["Energie"], target_weight=0.08)
    pies["Kwaliteit"] = dataclasses.replace(pies["Kwaliteit"], target_weight=0.37)
    v2 = dataclasses.replace(v1, version=2, valid_from=dt.date(2026, 11, 13), reason="test", pies=pies)
    cfg2 = dataclasses.replace(full, portfolio=Portfolio(full.portfolio.main_benchmark, [v1, v2]))

    days = pd.bdate_range("2026-10-01", "2026-12-31")
    holdings = build_holdings(full.instruments, v1)
    ids = sorted(set(holdings["ticker"]) | {i for p in v1.pies.values() for i in p.benchmark})
    pie_of = holdings.set_index("ticker")["pie"]
    rate = {i: (0.001 if pie_of.get(i) == "Energie" else 0.0005 if pie_of.get(i) == "Kwaliteit" else 0.0) for i in ids}
    returns = pd.DataFrame({i: rate[i] for i in ids}, index=days)
    ends = pd.DatetimeIndex([me("2026-10-31"), me("2026-11-30"), me("2026-12-31")])
    monthly, weekly = sg.versions_basis(cfg2, returns, ends, sorted(v1.pies))

    def grow(r, n):
        return (1 + r) ** n

    # November: version 1 from 31 October to 13 November (10 days), version 2 after it (12 days)
    n1, n2 = len(days[(days > "2026-10-31") & (days <= "2026-11-13")]), len(days[(days > "2026-11-13") & (days <= "2026-11-30")])
    wa1 = {"Kwaliteit": 0.27, "Thematisch": 0.13, "AI Boom": 0.10}
    wa2 = {"Kwaliteit": 0.37, "Thematisch": 0.13, "AI Boom": 0.10}

    def block_a(w, n):
        return (w["Kwaliteit"] * grow(0.0005, n) + w["Thematisch"] + w["AI Boom"]) / sum(w.values()) - 1

    expected = (1 + block_a(wa1, n1)) * (1 + block_a(wa2, n2)) - 1
    assert monthly.at[me("2026-11-30"), "block A"] == pytest.approx(expected, abs=1e-15)
    assert monthly.at[me("2026-11-30"), "pie Energie"] == pytest.approx(grow(0.001, n1 + n2) - 1)
    assert pd.isna(monthly.at[me("2026-10-31"), "block A"])  # before the first version
    # December: version 2 only, so the model portfolio of the live record gives the same as the pies at their weights
    port = sum(p.target_weight * monthly.at[me("2026-12-31"), f"pie {n}"] for n, p in pies.items())
    assert port == pytest.approx(model_return(cfg2, returns, dt.date(2026, 11, 30), dt.date(2026, 12, 31)), abs=1e-15)
    assert (weekly.index - pd.Timedelta(days=7) >= me("2026-10-31")).all() and weekly.index.max() <= me("2026-12-31")


# ---------------------------------------------------------------------------- the stage on the frozen baseline

@pytest.fixture(scope="module")
def baseline_model(cfg, md):  # noqa: F811
    return run_model(cfg, md.returns_total, md.estr, md.hicp)


def test_a_missing_hicp_stays_empty_and_warns(cfg, md, baseline_model, tmp_path):  # noqa: F811
    # the baseline has the ECB HICP, which ends in December 2025; 31 October 2026 needs September 2026
    result = run_monitor(cfg, md, baseline_model, tmp_path)
    warnings = [f.message for f in result.findings if f.level == "WARN"]
    assert len(warnings) == 2 and all("no HICP for 2026-09" in w for w in warnings)  # inflation and the real rate
    signals = result.tables["signals"]
    latest = signals[signals["month_end"] == me("2026-10-31")]
    assert set(latest["signal"]) >= {"us_real_yield", "block_correlation"}
    assert not set(latest["signal"]) & {"ea_inflation", "ea_real_rate"}  # empty, never an older month
    # a criterion that needs the missing value stops the evaluation
    d = sg.monthly_data(cfg, md, baseline_model)
    theses = theses_with(tmp_path, "          - {signal: ea_inflation, window: level, above: 3.0, for_months: 1}",
                         valid_from="2026-08-01")
    with pytest.raises(sg.MonitorError, match="no value"):
        ev.evaluate(theses, recorded_on(theses, dt.date(2026, 8, 20)), d)


def test_signals_on_the_baseline(cfg, md, baseline_model, tmp_path):  # noqa: F811
    # test only: the HICP months the baseline lacks, so that the other signals can be checked on it
    months = pd.period_range("2026-01", "2026-09", freq="M")
    hicp = pd.concat([md.hicp, pd.Series(130.0, index=months)])
    result = run_monitor(cfg, dataclasses.replace(md, hicp=hicp), baseline_model, tmp_path)  # no theses.yaml in tmp_path
    assert set(result.tables) == set(MONITOR_TABLES)
    assert any("no config/theses.yaml" in f.message for f in result.findings)
    signals = result.tables["signals"]
    assert signals["month_end"].max() == me("2026-10-31")  # downloaded 29 November: November is not complete
    assert set(signals["basis"]) == {"market", "backtest"}  # one month of the first version is not yet a window
    assert result.tables["status"].empty

    # every month-end has its market signals once the window fits: the first month of the data (January 2019) does not
    # count, so 3-month windows start at the end of April 2019 and 12-month windows at the end of January 2020
    def months(signal, window):
        return list(signals[(signals["signal"] == signal) & (signals["window"] == window)]["month_end"])
    assert months("usd_vs_eur", "3m") == list(pd.date_range("2019-04-30", "2026-10-31", freq="ME"))
    assert months("world_equity_usd", "12m") == list(pd.date_range("2020-01-31", "2026-10-31", freq="ME"))
    assert months("us_real_yield", "level") == list(pd.date_range("2019-01-31", "2026-10-31", freq="ME"))

    # the dollar and world equity in dollars over 2022, from the ECB rates and the daily returns directly
    def at(series, day):
        return series.loc[:day].iloc[-1]
    usd = at(md.fx["USD"], "2021-12-31") / at(md.fx["USD"], "2022-12-31") - 1
    iwda = (1 + md.returns_total["IWDA"].loc["2022-01-01":"2022-12-31"]).prod() - 1
    def value(signal):
        row = signals[(signals["signal"] == signal) & (signals["window"] == "12m") & (signals["month_end"] == me("2022-12-31"))]
        assert len(row) == 1
        return row["value"].iloc[0]
    assert value("usd_vs_eur") == pytest.approx(usd, abs=1e-12)
    assert value("world_equity_usd") == pytest.approx((1 + iwda) / (1 + usd) - 1, abs=1e-12)

    # the correlation of the blocks equals the 52-week rolling correlation of the risk stage on the last Friday
    rs = risk_series(cfg, baseline_model, md.returns_total, md.fx, md.real_yield)
    rolling = rs.block_weekly["A"].rolling(52).corr(rs.block_weekly["B"]).dropna()
    corr = signals[signals["signal"] == "block_correlation"].set_index("month_end")["value"]
    for end in [me("2022-12-31"), me("2024-06-30"), me("2026-10-31")]:
        friday = rolling.index[rolling.index <= end].max()
        assert corr[end] == pytest.approx(rolling[friday], abs=1e-12)


# ---------------------------------------------------------------------------- the scenario comparison (D46, points 5 and 10)

from portfolio_analysis.monitor import scenarios as sc  # noqa: E402

FACTORS = list(sc.FACTOR_SIGNALS)


def hand_moves() -> dict[pd.Timestamp, list[float]]:
    """The 3-month moves of the four factors in `hand_data`, written out (world, real yield, USD, commodities)."""
    return {
        me("2027-03-31"): [1.10 * 1.00 * 0.95 / (1.02 * 0.99) - 1, 1.4 - 1.0, 1.02 * 0.99 - 1, 1 / (1.02 * 0.99) - 1],
        me("2027-04-30"): [1.00 * 0.95 * 1.02 / 0.99 - 1, 1.6 - 1.2, 0.99 - 1, 1 / 0.99 - 1],
        me("2027-05-31"): [0.95 * 1.02 * 1.01 - 1, 2.0 - 1.5, 0.0, 0.0],
        me("2027-06-30"): [1.02 * 1.01 * 1.00 - 1, 2.1 - 1.4, 0.0, 0.0],
    }


def hand_cosine(a, b) -> float:
    return sum(x * y for x, y in zip(a, b)) / (sum(x * x for x in a) ** 0.5 * sum(y * y for y in b) ** 0.5)


SHOCKS = {"Up": {"world equity (USD)": 0.1, "real yield (pp)": 0.5, "USD": 0.0, "commodities (USD)": 0.0},
          "Down": {"world equity (USD)": -0.2, "real yield (pp)": -1.0, "USD": 0.05, "commodities (USD)": -0.1}}


def test_the_moves_are_scaled_by_their_spread_up_to_the_month_end():
    tables = sc.scenario_tables(hand_data(), SHOCKS, 0.7, 3, dt.date(2027, 1, 1), dt.date(2026, 12, 16))
    moves, fit = tables["scenario_moves"], tables["scenario_fit"]
    assert set(moves["horizon"]) == {"3m"} and set(fit["horizon"]) == {"3m"}  # no 12-month window in seven month-ends
    hand = hand_moves()
    for m, values in hand.items():
        rows = moves[moves["month_end"] == m].set_index("factor").loc[FACTORS]
        assert list(rows["move"]) == pytest.approx(values, abs=1e-12)
    # two moves are not enough with a minimum of three: no scale and no comparison yet
    early = moves[moves["month_end"] == me("2027-04-30")]
    assert early["std"].isna().all() and early["scaled"].isna().all() and list(early["observations"]) == [2] * 4
    assert set(fit["month_end"]) == {me("2027-05-31"), me("2027-06-30")}

    # at the end of May: the spread of the three moves up to then (sample standard deviation), never of later ones
    m = me("2027-05-31")
    history = [hand[d] for d in [me("2027-03-31"), me("2027-04-30"), m]]
    stds = [float(np.std([h[i] for h in history], ddof=1)) for i in range(4)]
    rows = moves[moves["month_end"] == m].set_index("factor").loc[FACTORS]
    assert list(rows["std"]) == pytest.approx(stds, abs=1e-12)
    scaled = [hand[m][i] / stds[i] for i in range(4)]
    assert list(rows["scaled"]) == pytest.approx(scaled, abs=1e-12)
    expected = {name: hand_cosine(scaled, [s[f] / stds[i] for i, f in enumerate(FACTORS)]) for name, s in SHOCKS.items()}
    got = fit[fit["month_end"] == m].set_index("scenario")
    assert got["cosine"].to_dict() == pytest.approx(expected, abs=1e-12)
    best = max(expected, key=expected.get)
    assert got.at[best, "rank"] == 1 and got["rank"].sort_values().tolist() == [1, 2]
    assert got["fits"].to_dict() == {name: c >= 0.7 for name, c in expected.items()}
    assert not got["context"].any()  # after the limit was fixed


def test_a_scenario_in_the_same_direction_fits_whatever_its_size():
    d = hand_data()
    m = me("2027-06-30")
    move = dict(zip(FACTORS, hand_moves()[m]))
    worlds = {"Same": {f: 3 * v for f, v in move.items()}, "Opposite": {f: -0.5 * v for f, v in move.items()}}
    fit = sc.scenario_tables(d, worlds, 0.99, 2, dt.date(2027, 1, 1), dt.date(2026, 12, 16))["scenario_fit"]
    got = fit[fit["month_end"] == m].set_index("scenario")
    assert got.at["Same", "cosine"] == pytest.approx(1.0, abs=1e-12) and got.at["Same", "fits"]
    assert got.at["Opposite", "cosine"] == pytest.approx(-1.0, abs=1e-12) and not got.at["Opposite", "fits"]
    assert got.at["Same", "rank"] == 1


def test_a_factor_without_spread_or_value_is_not_compared():
    d = hand_data()
    d.levels["us_real_yield"] = 1.0  # never moves: no spread to scale by
    tables = sc.scenario_tables(d, SHOCKS, 0.7, 2, dt.date(2027, 1, 1), dt.date(2026, 12, 16))
    assert tables["scenario_fit"].empty
    assert tables["scenario_moves"][tables["scenario_moves"]["factor"] == "real yield (pp)"]["std"].isna().all()
    d = hand_data()
    d.levels.loc[me("2027-06-30"), "us_real_yield"] = np.nan
    fit = sc.scenario_tables(d, SHOCKS, 0.7, 2, dt.date(2027, 1, 1), dt.date(2026, 12, 16))["scenario_fit"]
    assert me("2027-06-30") not in set(fit["month_end"])


def test_a_window_before_the_backtest_does_not_count():
    # with the backtest starting in February 2027, the window from 31 December 2026 to 31 March 2027 is left out
    moves = sc.scenario_tables(hand_data(), SHOCKS, 0.7, 2, dt.date(2027, 2, 1), dt.date(2026, 12, 16))["scenario_moves"]
    assert moves["month_end"].min() == me("2027-04-30")


def test_a_backtest_from_mid_month_counts_from_the_next_month_end():
    # from 15 January 2027 the close of 31 December 2026 is before the backtest: the first 3-month window ends in April
    moves = sc.scenario_tables(hand_data(), SHOCKS, 0.7, 2, dt.date(2027, 1, 15), dt.date(2026, 12, 16))["scenario_moves"]
    assert moves["month_end"].min() == me("2027-04-30")
    moves = sc.scenario_tables(hand_data(), SHOCKS, 0.7, 2, dt.date(2027, 1, 1), dt.date(2026, 12, 16))["scenario_moves"]
    assert moves["month_end"].min() == me("2027-03-31")


def test_a_scenario_without_direction_is_never_ranked():
    zero = {**SHOCKS, "Zero": {f: 0.0 for f in FACTORS}}
    with pytest.raises(AssertionError, match="no direction"):
        sc.scenario_tables(hand_data(), zero, 0.7, 2, dt.date(2027, 1, 1), dt.date(2026, 12, 16))


def test_scenarios_on_the_baseline(cfg, md, baseline_model, tmp_path):  # noqa: F811
    result = run_monitor(cfg, md, baseline_model, tmp_path)
    moves, fit, signals = (result.tables[n] for n in ["scenario_moves", "scenario_fit", "signals"])
    # 24 moves are needed: 3-month moves start at the end of April 2019, 12-month moves at the end of January 2020
    first = fit.groupby("horizon")["month_end"].min()
    assert first.to_dict() == {"3m": me("2021-03-31"), "12m": me("2021-12-31")}
    assert fit["month_end"].max() == me("2026-10-31")
    assert fit["context"].all()  # every baseline month-end lies before the limit was fixed
    per_month = fit.groupby(["month_end", "horizon"])
    assert (per_month.size() == 5).all() and all(sorted(r) == [1, 2, 3, 4, 5] for _, r in per_month["rank"])
    assert (fit["fits"] == (fit["cosine"] >= cfg.analysis["monitor"]["scenario_fit_limit"])).all()
    assert fit["cosine"].between(-1, 1).all()
    # the moves are the monitor's signals
    for factor, signal in sc.FACTOR_SIGNALS.items():
        for horizon in ["3m", "12m"]:
            mine = moves[(moves["factor"] == factor) & (moves["horizon"] == horizon)].set_index("month_end")["move"]
            window = "3m" if horizon == "3m" else "12m"
            theirs = signals[(signals["signal"] == signal) & (signals["window"] == window)].set_index("month_end")["value"]
            assert mine.to_dict() == pytest.approx(theirs.to_dict(), abs=1e-15)
    # the scale at a month-end uses the moves up to it only
    m = me("2023-06-30")
    rows = moves[(moves["horizon"] == "12m") & (moves["factor"] == "USD")].set_index("month_end")
    assert rows.at[m, "std"] == pytest.approx(rows.loc[:m, "move"].std(ddof=1), abs=1e-15)


def test_a_missing_factor_at_the_latest_month_end_warns(cfg, md, baseline_model, tmp_path):  # noqa: F811
    stale = dataclasses.replace(md, real_yield=md.real_yield.loc[:"2026-09-30"])
    result = run_monitor(cfg, stale, baseline_model, tmp_path)
    warnings = [f.message for f in result.findings if f.level == "WARN"]
    assert any("no us_real_yield at the latest month-end 2026-10-31" in w for w in warnings)
    for horizon in ["3m", "12m"]:
        assert any(f"no scenario comparison over {horizon} at the latest month-end 2026-10-31" in w for w in warnings)
    assert me("2026-10-31") not in set(result.tables["scenario_fit"]["month_end"])


# ---------------------------------------------------------------------------- the scenario settings and their date (D46, point 10)

from portfolio_analysis.monitor.settings import check_settings  # noqa: E402

SETTINGS = """scenarios:
  "Up": {"world equity (USD)": 0.1, "real yield (pp)": 0.5, "USD": 0.0, "commodities (USD)": 0.0}
monitor:
  scenario_fit_limit: LIMIT
  scenario_min_months: 24
  scenario_fixed_on: FIXED
"""


def commit_settings(repo: Path, limit: str, fixed: str, date: str | None) -> None:
    (repo / "analysis.yaml").write_text(SETTINGS.replace("LIMIT", limit).replace("FIXED", fixed), encoding="utf-8")
    if date:
        git(repo, "add", "analysis.yaml")
        git(repo, "commit", "-q", "-m", "settings", date=date)


def settings_findings(repo: Path, today=dt.date(2027, 6, 1)) -> list[tuple[str, str]]:
    out = Collector()
    check_settings(repo, out, today)
    return [(f.level, f.message) for f in out.findings]


def test_settings_committed_on_or_after_their_date_are_accepted(repo):
    commit_settings(repo, "0.7", "2026-12-16", None)
    assert [level for level, _ in settings_findings(repo, today=dt.date(2026, 12, 16))] == ["INFO"]  # not committed yet
    commit_settings(repo, "0.7", "2026-12-16", "2026-12-16")
    assert settings_findings(repo) == []
    # a later change with a later date, committed on or before that date
    commit_settings(repo, "0.6", "2027-03-01", "2027-03-01")
    assert settings_findings(repo) == []


def test_settings_dated_before_their_commit_are_refused(repo):
    commit_settings(repo, "0.7", "2026-12-16", "2026-12-20")
    assert any("before they were set on 2026-12-20" in m for level, m in settings_findings(repo) if level == "ERROR")


def test_a_refused_commit_is_corrected_by_a_later_one(repo):
    commit_settings(repo, "0.7", "2026-12-16", "2026-12-17")  # dated before its commit: refused
    commit_settings(repo, "0.7", "2026-12-17", "2026-12-17")  # the correction
    found = settings_findings(repo)
    assert [level for level, _ in found] == ["INFO"] and "a later commit corrected it" in found[0][1]
    # a refused change does not become the base: the next change is compared with the accepted settings
    commit_settings(repo, "0.6", "2026-12-17", "2027-03-01")  # refused (no later date)
    commit_settings(repo, "0.6", "2027-03-01", "2027-03-01")
    assert [level for level, _ in settings_findings(repo)] == ["INFO", "INFO"]


def test_first_settings_dated_before_today_are_refused_before_the_commit(repo):
    commit_settings(repo, "0.7", "2026-12-16", None)
    found = settings_findings(repo, today=dt.date(2026, 12, 17))
    assert [level for level, _ in found] == ["ERROR"] and "not committed yet" in found[0][1]
    assert [level for level, _ in settings_findings(repo, today=dt.date(2026, 12, 16))] == ["INFO"]


def test_a_change_without_a_later_date_is_refused(repo):
    commit_settings(repo, "0.7", "2026-12-16", "2026-12-16")
    commit_settings(repo, "0.6", "2026-12-16", None)  # not committed: refused already
    assert any("without a later scenario_fixed_on" in m for level, m in settings_findings(repo) if level == "ERROR")
    commit_settings(repo, "0.6", "2026-12-16", "2027-02-01")  # and once committed it stays in the history
    assert any("without a later scenario_fixed_on" in m for level, m in settings_findings(repo) if level == "ERROR")


def test_a_new_date_without_a_change_is_refused(repo):
    commit_settings(repo, "0.7", "2026-12-16", "2026-12-16")
    commit_settings(repo, "0.7", "2026-11-01", None)
    assert any("without a change of the settings" in m for level, m in settings_findings(repo) if level == "ERROR")


def test_an_uncommitted_change_dated_before_today_is_refused(repo):
    commit_settings(repo, "0.7", "2026-12-16", "2026-12-16")
    commit_settings(repo, "0.6", "2027-01-10", None)
    assert any("before they were set on 2027-02-01" in m
               for level, m in settings_findings(repo, today=dt.date(2027, 2, 1)) if level == "ERROR")
    assert [level for level, _ in settings_findings(repo, today=dt.date(2027, 1, 5))] == ["INFO"]


def test_a_scenario_change_needs_a_later_date_too(repo):
    commit_settings(repo, "0.7", "2026-12-16", "2026-12-16")
    path = repo / "analysis.yaml"
    path.write_text(path.read_text(encoding="utf-8").replace('"USD": 0.0', '"USD": 0.05'), encoding="utf-8")
    assert any("without a later scenario_fixed_on" in m for level, m in settings_findings(repo) if level == "ERROR")


@pytest.mark.parametrize("old, new", [
    ('scenarios:\n  "Up"', 'backtest:\n  start: 2020-01-01\nscenarios:\n  "Up"'),  # the backtest start moves every scale
    ('  "Up": {"world equity (USD)": 0.1, "real yield (pp)": 0.5, "USD": 0.0, "commodities (USD)": 0.0}\n',
     '  "Down": {"world equity (USD)": -0.1, "real yield (pp)": 0.5, "USD": 0.0, "commodities (USD)": 0.0}\n'
     '  "Up": {"world equity (USD)": 0.1, "real yield (pp)": 0.5, "USD": 0.0, "commodities (USD)": 0.0}\n'),
])
def test_what_decides_a_result_needs_a_later_date(repo, old, new):
    commit_settings(repo, "0.7", "2026-12-16", "2026-12-16")
    path = repo / "analysis.yaml"
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new), encoding="utf-8")
    assert any("without a later scenario_fixed_on" in m for level, m in settings_findings(repo) if level == "ERROR")


def test_the_order_of_the_scenarios_counts(repo):
    two = SETTINGS.replace('scenarios:\n', 'scenarios:\n  "Flat": {"world equity (USD)": 0.2, "real yield (pp)": 1.0, '
                                           '"USD": 0.0, "commodities (USD)": 0.0}\n')
    (repo / "analysis.yaml").write_text(two.replace("LIMIT", "0.7").replace("FIXED", "2026-12-16"), encoding="utf-8")
    git(repo, "add", "analysis.yaml")
    git(repo, "commit", "-q", "-m", "settings", date="2026-12-16")
    lines = (repo / "analysis.yaml").read_text(encoding="utf-8").splitlines(keepends=True)
    lines[1], lines[2] = lines[2], lines[1]  # Up before Flat: a tie would rank differently
    (repo / "analysis.yaml").write_text("".join(lines), encoding="utf-8")
    assert any("without a later scenario_fixed_on" in m for level, m in settings_findings(repo) if level == "ERROR")


def test_settings_outside_git_are_reported_not_refused(tmp_path):
    commit_settings(tmp_path, "0.7", "2026-12-16", None)
    found = settings_findings(tmp_path)
    assert [level for level, _ in found] == ["INFO"] and "cannot be read" in found[0][1]


def test_the_context_follows_the_fixed_date():
    d = hand_data()
    fit = sc.scenario_tables(d, SHOCKS, 0.7, 2, dt.date(2027, 1, 1), dt.date(2027, 5, 10))["scenario_fit"]
    assert set(fit[fit["context"]]["month_end"]) == {me("2027-04-30")}  # before the month-end of 10 May
    assert (fit["fixed_on"] == me("2027-05-10")).all()
