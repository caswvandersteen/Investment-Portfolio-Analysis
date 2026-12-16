"""The monitor stage of `portfolio run` and its part of `portfolio check` (D46, point 7).

The stage computes the signals on the market data and the model portfolio of the
run, evaluates the recorded theses and compares the market with the scenarios
(scenarios.py); `portfolio run` writes its seven tables to data/processed/monitor/
with the other folders, or nothing when a stage fails.
Without config/theses.yaml the signals are still computed and no thesis is
evaluated, which the run reports.
"""

from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from ..check import Collector, Finding
from ..config import Config, ConfigError
from ..model.analysis import ModelResult
from .evaluate import PIE_GONE, REVIEW_DUE, evaluate, start_of
from .recorded import HistoryError, Recorded, recorded
from .scenarios import HORIZONS, scenario_tables
from .signals import MonitorError, monthly_data, signal_table
from .theses import AMOUNT_HINT, FILE, check_theses, comment_amounts, read_theses

MONITOR_TABLES = ["signals", "theses", "criteria", "evaluations", "status", "scenario_moves", "scenario_fit"]


def _deleted(path: Path, cfg: Config) -> list[tuple[str, str]]:
    """Without the file: what its Git history recorded and is now missing (nothing outside a Git repository)."""
    try:
        return recorded(path, [], cfg).problems
    except HistoryError:
        return []


def check(config_dir: Path, cfg: Config, out: Collector) -> None:
    """`portfolio check` on config/theses.yaml: structure, content and what changed after it was committed."""
    path = Path(config_dir) / FILE
    if not path.exists():
        problems = _deleted(path, cfg)
        for location, message in problems:
            out.error(location, message)
        if not problems:
            out.info(FILE, "no theses yet: the thesis monitor computes the signals only")
        return
    try:
        theses = read_theses(path)
    except ConfigError as exc:
        for location, message in exc.problems:
            out.error(location, message)
        return
    check_theses(theses, cfg, out)
    for line in comment_amounts(path.read_text(encoding="utf-8")):
        out.error(f"{FILE} line {line}", f"the comment looks like it contains an amount; {AMOUNT_HINT}")
    try:
        rec = recorded(path, theses, cfg)
    except HistoryError as exc:
        out.error(FILE, f"the Git history cannot be read ({exc}); without it no thesis can be dated or protected")
        return
    for location, message in rec.problems:
        out.error(location, message)
    for location, message in rec.notes:
        out.info(location, message)
    for t in theses:
        starts = [start_of(v.valid_from, rec.versions[(t.id, v.valid_from)]) for v in t.versions
                  if (t.id, v.valid_from) in rec.versions]
        dates = [v.valid_from for v in t.versions if (t.id, v.valid_from) in rec.versions]
        for i, (valid_from, start) in enumerate(zip(dates, starts)):
            if any(later <= start for later in starts[i + 1:]):
                out.info(f"{FILE} {t.id} version from {valid_from}", "replaced by a later version that starts at the same "
                                                                     "month-end or earlier: it is never evaluated")
        for v in t.versions:
            if (t.id, v.valid_from) not in rec.versions:
                out.info(f"{FILE} {t.id} version from {v.valid_from}", "not committed yet: not evaluated until it is")
        for r in t.reviews:
            on = rec.reviews.get((t.id, r.date))
            if on is None:
                out.info(f"{FILE} {t.id} review of {r.date}", "not committed yet: it counts once it is")
            elif on < r.date:
                out.info(f"{FILE} {t.id} review of {r.date}", f"dated after its commit on {on}: it counts up to {on}")


@dataclass
class MonitorResult:
    tables: dict[str, pd.DataFrame]
    findings: list[Finding]

    @property
    def status(self) -> pd.DataFrame:
        return self.tables["status"]


def run_monitor(cfg: Config, md, model: ModelResult, config_dir: Path) -> MonitorResult:
    """The signals and, when theses are recorded, their evaluation. Raises MonitorError when a value is missing."""
    out = Collector()
    data = monthly_data(cfg, md, model)
    for note in data.notes:
        out.warn("Thesis monitor", note)
    path = Path(config_dir) / FILE
    theses, rec = [], Recorded()
    if not path.exists():
        if _deleted(path, cfg):
            raise MonitorError("config/theses.yaml was committed with theses and has been deleted; see `portfolio check`")
        out.info("Thesis monitor", "no config/theses.yaml yet: the signals are computed, no thesis is evaluated")
    else:
        theses = read_theses(path)
        try:
            rec = recorded(path, theses, cfg)
        except HistoryError as exc:
            raise MonitorError(f"the Git history of config/theses.yaml cannot be read ({exc})") from None
        if rec.problems:
            raise MonitorError("; ".join(f"{loc} {msg}" for loc, msg in rec.problems))
    settings = cfg.analysis["monitor"]
    tables = {"signals": signal_table(data), **evaluate(theses, rec, data),
              **scenario_tables(data, cfg.analysis["scenarios"], settings["scenario_fit_limit"],
                                settings["scenario_min_months"], cfg.analysis["backtest"]["start"],
                                settings["scenario_fixed_on"])}
    latest, fit = data.month_ends[-1], tables["scenario_fit"]
    for horizon in HORIZONS:
        if not ((fit["month_end"] == latest) & (fit["horizon"] == horizon)).any():
            out.warn("Thesis monitor", f"no scenario comparison over {horizon} at the latest month-end {latest.date()}: a "
                                       "factor move is missing or has too little history to be scaled")
    due = tables["status"][tables["status"]["status"].isin([REVIEW_DUE, PIE_GONE])]["thesis"].tolist()
    if due:
        out.warn("Thesis monitor", f"a criterion was met; review due for {', '.join(due)} (record the review in theses.yaml)")
    return MonitorResult(tables, out.findings)
