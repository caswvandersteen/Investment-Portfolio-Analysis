"""Finding and reading the outputs the cockpit shows, with where they came from (D42).

The cockpit computes nothing: everything here is read from files the
`portfolio` commands wrote. Each loader also says where its data came from
(the run that wrote it) and returns notices instead of empty tables: a
missing output, a measurement not done yet, a file that is not the one its
run wrote, or an analysis made on an older download than the market data.

Paths in run.json and the manifests are relative to the project folder;
they are resolved against `Project.root`, never against the installed code,
so the cockpit of one working copy can read the outputs of another.
"""

import datetime as dt
import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

from ..live import report, rules


@dataclass(frozen=True)
class Project:
    """The folder whose outputs are shown (the default folders of the commands)."""

    root: Path

    @property
    def config_dir(self) -> Path:
        return self.root / "config"

    @property
    def reference_dir(self) -> Path:
        return self.root / "data" / "reference"

    @property
    def market_dir(self) -> Path:
        return self.root / "data" / "processed" / "market"

    @property
    def model_dir(self) -> Path:
        return self.root / "data" / "processed" / "model"

    @property
    def live_dir(self) -> Path:
        return self.root / "output" / "live"

    @property
    def runs_dir(self) -> Path:
        return self.root / "output" / "runs"

    @property
    def pricelist_dir(self) -> Path:
        return self.root / "output" / "pricelist"

    @property
    def balance_dir(self) -> Path:
        return self.root / "output" / "balance"

    def resolve(self, path: str) -> Path:
        p = Path(path)
        return p if p.is_absolute() else self.root / p


@dataclass(frozen=True)
class Notice:
    level: str  # "info", "warning" or "error"
    text: str


# ---------------------------------------------------------------------------- runs

@dataclass(frozen=True)
class Run:
    """One output/runs/<name>/manifest.json."""

    name: str
    command: str
    started: dt.datetime
    result: str  # "ok" or "failed"
    findings: list[dict]
    outputs: dict[str, str]  # path relative to the project -> sha256
    inputs: dict[str, str] = field(default_factory=dict)  # idem, the files it read
    download: str | None = None  # the raw market download it used, when the manifest names one

    @property
    def kind(self) -> str:
        """The command without its options: `portfolio live`, `portfolio run`, ..."""
        return " ".join(self.command.split()[:2])

    def problems(self) -> list[dict]:
        return [f for f in self.findings if f["level"] in ("WARN", "ERROR")]


def read_runs(project: Project) -> tuple[list[Run], list[Notice]]:
    """Every run manifest, newest first; a manifest that cannot be read is a notice, not a silent gap."""
    runs, notices = [], []
    if not project.runs_dir.exists():
        return [], [Notice("warning", f"no run manifests in {project.runs_dir}: no `portfolio` command has run in this folder")]
    for path in sorted(project.runs_dir.glob("*/manifest.json")):
        try:
            m = json.loads(path.read_text(encoding="utf-8"))
            download = m.get("market_raw_folder") or (Path(m["raw_folder"]).name if m.get("raw_folder") else None)
            runs.append(Run(path.parent.name, m["command"], dt.datetime.fromisoformat(m["started"]), m["result"],
                            m["findings"], m["outputs_sha256"], m.get("inputs_sha256", {}), download))
        except (OSError, ValueError, KeyError) as exc:
            notices.append(Notice("warning", f"run manifest {path.parent.name} cannot be read: {exc}"))
    runs.sort(key=lambda r: (r.started, r.name), reverse=True)
    return runs, notices


def latest_per_command(runs: list[Run]) -> dict[str, Run]:
    """The newest run of each command (`portfolio data`, `portfolio run`, ...)."""
    out = {}
    for r in runs:  # newest first
        out.setdefault(r.kind, r)
    return out


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def writer_of(runs: list[Run], project: Project, folder: Path, marker: str) -> tuple[Run | None, set[str], list[Notice]]:
    """The newest successful run that wrote `folder/marker`, the names of the files it wrote there, and whether they are unchanged."""
    rel = folder.resolve().relative_to(project.root.resolve()).as_posix()
    run = next((r for r in runs if r.result == "ok" and f"{rel}/{marker}" in r.outputs), None)
    if run is None:
        return None, set(), [Notice("warning", f"no run manifest names {rel}/{marker}; where it came from cannot be shown")]
    written, changed = set(), []
    for name, digest in run.outputs.items():
        if name.startswith(f"{rel}/") and "/" not in name[len(rel) + 1:]:
            written.add(name[len(rel) + 1:])
            path = project.resolve(name)
            if not path.exists() or _sha256(path) != digest:
                changed.append(name)
    notices = [Notice("error", f"{changed} are not the files run {run.name} wrote; run the command again")] if changed else []
    return run, written, notices


CONFIG_FILES = ["config/instruments.csv", "config/portfolio.yaml", "config/analysis.yaml"]


def _same_text(path: Path, digest: str) -> bool:
    """Whether a text file has the content the digest was made of, with LF or CRLF line endings.

    Git with core.autocrlf rewrites the line endings of tracked files when a
    branch is checked out; that is not a change of content.
    """
    if not path.exists():
        return False
    lf = path.read_bytes().replace(b"\r\n", b"\n")
    return digest in {hashlib.sha256(lf).hexdigest(), hashlib.sha256(lf.replace(b"\n", b"\r\n")).hexdigest()}


def changed_config(project: Project, run: Run) -> list[str]:
    """The config files whose content differs from what the run read (other inputs grow every month, so they are not compared)."""
    return [name for name in CONFIG_FILES if name in run.inputs and not _same_text(project.resolve(name), run.inputs[name])]


# ---------------------------------------------------------------------------- market data and model

@dataclass(frozen=True)
class MarketInfo:
    raw_folder: str  # e.g. 20261214-1937
    downloaded_at: pd.Timestamp
    as_of: dt.date
    last_dates: dict[str, str]
    run: str
    model_raw_folder: str | None  # the download the model analysis was made on (None: no model analysis)
    notices: list[Notice] = field(default_factory=list)


def read_market_info(project: Project) -> tuple[MarketInfo | None, list[Notice]]:
    path = project.market_dir / "run.json"
    if not path.exists():
        return None, [Notice("error", f"no market data in {project.market_dir}; run `portfolio data`")]
    try:
        info = json.loads(path.read_text(encoding="utf-8"))
        raw = project.resolve(info["raw_folder"])
        download = raw / "download.json"
        if not download.exists():
            return None, [Notice("error", f"the raw download {raw.name} has no download.json; run `portfolio data`")]
        downloaded_at = pd.Timestamp(json.loads(download.read_text(encoding="utf-8"))["downloaded_at"])
        as_of, run = dt.date.fromisoformat(info["as_of"]), Path(info.get("run", "unknown")).name
    except (OSError, ValueError, KeyError) as exc:
        return None, [Notice("error", f"the market data in {project.market_dir} cannot be read ({exc!r}); run `portfolio data`")]
    notices, model_raw = [], None
    model_path = project.model_dir / "run.json"
    try:
        if model_path.exists():
            model_raw = Path(json.loads(model_path.read_text(encoding="utf-8"))["raw_folder"]).name
            if model_raw != raw.name:
                notices.append(Notice("warning", f"the model analysis is made on download {model_raw}, the market data is "
                                                 f"download {raw.name}; run `portfolio run` to bring them together"))
        else:
            notices.append(Notice("warning", f"no model analysis in {project.model_dir}; run `portfolio run`"))
    except (OSError, ValueError, KeyError) as exc:
        notices.append(Notice("error", f"the model analysis in {project.model_dir} cannot be read ({exc!r}); run `portfolio run`"))
    return MarketInfo(raw.name, downloaded_at, as_of, info.get("last_dates", {}), run, model_raw, notices), notices


# ---------------------------------------------------------------------------- live record

def measurement_dates(project: Project) -> list[dt.date]:
    """The final measurements in output/live/, oldest first: folders named after a measurement date (no drafts or backups)."""
    if not project.live_dir.exists():
        return []
    out = []
    for p in project.live_dir.iterdir():
        try:
            d = dt.date.fromisoformat(p.name)
        except ValueError:
            continue  # e.g. 2026-11-30_before_correction
        if d.isoformat() != p.name:
            continue  # fromisoformat also reads 20261130: only the folder names `portfolio live` writes count
        if p.is_dir() and rules.is_month_end(d) and d >= rules.FIRST_MEASUREMENT and (p / "daily.parquet").exists():
            out.append(d)
    return sorted(out)


def next_measurement_date(after: dt.date) -> dt.date:
    """The calendar month-end after `after`."""
    return (pd.Timestamp(after) + pd.offsets.MonthEnd(1)).date()


@dataclass
class LiveRecord:
    date: dt.date
    daily: pd.DataFrame  # positions, cash, total, external_flow, daily_return per day (amounts)
    monthly: pd.DataFrame  # start, end, twr, mwr, main_benchmark, model
    reconciliation: pd.DataFrame
    values: pd.DataFrame  # value per instrument per day (amounts)
    pie_monthly: pd.DataFrame | None  # from rules v1.2 (31 December 2026)
    report: report.ReportData | None  # report.json, written from the cockpit build on
    position_weights: pd.DataFrame | None  # idem
    run: Run | None
    notices: list[Notice]


class OutputError(Exception):
    """An output that is missing or cannot be read; the page shows it instead of the data."""


REQUIRED_LIVE = ["daily.parquet", "monthly.parquet", "reconciliation.parquet", "values.parquet"]


def read_live(project: Project, date: dt.date, runs: list[Run]) -> LiveRecord:
    """One final measurement. A file its run did not write is not shown (it would be credited to the wrong run)."""
    folder = project.live_dir / date.isoformat()
    missing = [n for n in REQUIRED_LIVE if not (folder / n).exists()]
    if missing:
        raise OutputError(f"{folder} misses {missing}; run `portfolio live --date {date}` again")
    run, written, notices = writer_of(runs, project, folder, "daily.parquet")
    if run is not None:
        notices += [Notice("warning", f"{name} changed since run {run.name} measured this date; the measurement may not "
                                      f"follow the current configuration") for name in changed_config(project, run)]

    def optional(name: str, what: str):
        path = folder / name
        if not path.exists():
            if name != "pie_monthly.parquet":
                notices.append(Notice("info", f"{what} is not in {folder.name}: that file is written by `portfolio live` from "
                                              "the cockpit build on (D42, D43), so measurements made before it do not have it"))
            return None
        if run is not None and name not in written:
            notices.append(Notice("error", f"{name} in {folder.name} was not written by run {run.name}, which made this "
                                           f"measurement; it is left out. Run `portfolio live --date {date}` again"))
            return None
        return path

    weights_path = optional("position_weights.parquet", "the weight per position")
    report_path = optional("report.json", "the report data (pie weights, bands, returns year to date and since inception)")
    pie_monthly_path = optional("pie_monthly.parquet", "")
    try:
        record = LiveRecord(
            date=date,
            daily=pd.read_parquet(folder / "daily.parquet"),
            monthly=pd.read_parquet(folder / "monthly.parquet"),
            reconciliation=pd.read_parquet(folder / "reconciliation.parquet"),
            values=pd.read_parquet(folder / "values.parquet"),
            pie_monthly=pd.read_parquet(pie_monthly_path) if pie_monthly_path else None,
            report=report.from_json(report_path.read_text(encoding="utf-8")) if report_path else None,
            position_weights=pd.read_parquet(weights_path) if weights_path else None,
            run=run, notices=notices)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise OutputError(f"{folder} cannot be read ({exc!r}); run `portfolio live --date {date}` again") from exc
    if record.daily.index.max() != pd.Timestamp(date):
        raise OutputError(f"{folder}: the daily values end on {record.daily.index.max().date()}, not on {date}")
    return record


def live_status(dates: list[dt.date], today: dt.date) -> list[Notice]:
    """Whether a measurement that could have been made is missing (it can be made the day after a month-end, after 22:30)."""
    if not dates:
        return [Notice("warning", "no final live measurement in output/live/ yet; run `portfolio live --date <month-end>`")]
    due = next_measurement_date(dates[-1])
    if today > due + dt.timedelta(days=1):
        return [Notice("warning", f"the measurement of {due} is not in output/live/ yet: record the app values, "
                                  f"run `portfolio data` after 22:30 the next day and then `portfolio live --date {due}`")]
    return [Notice("info", f"next measurement date: {due}")]


# ---------------------------------------------------------------------------- reference files and price lists

REFERENCE_FILES = {
    "price_overrides.csv": "Price corrections (each checked against a third source)",
    "price_flags_reviewed.csv": "Suspicious prices that were reviewed",
    "live_corrections.csv": "Corrections of live data (measurement rules, section 8)",
    "reconciliation_notes.csv": "Causes of reconciliation differences",
}


def read_reference(project: Project) -> dict[str, pd.DataFrame | None]:
    """The tracked reference files, as text (None when a file is missing)."""
    out = {}
    for name in REFERENCE_FILES:
        path = project.reference_dir / name
        out[name] = pd.read_csv(path, dtype="str", keep_default_na=False) if path.exists() else None
    return out


def pricelists(project: Project) -> list[Path]:
    """output/pricelist/<date>.xlsx, newest first."""
    if not project.pricelist_dir.exists():
        return []
    return sorted(project.pricelist_dir.glob("*.xlsx"), reverse=True)


def read_pricelist(path: Path) -> dict[str, pd.DataFrame]:
    return pd.read_excel(path, sheet_name=None)
