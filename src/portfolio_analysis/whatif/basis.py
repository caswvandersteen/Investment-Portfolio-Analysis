"""What the lab calculates on: the stored market data and model tables of the latest `portfolio run` (D47).

The current version is read from the stored tables, and the what-if is
calculated on the stored market data of the same run, so both sides rest on
the same data. That only holds when the files are still those the run wrote
and the configuration is the one it read; otherwise the lab refuses and asks
for `portfolio run`, because the current version would rest on other data or
another selection than the what-if.

The same holds for the code (decided by Cas after the independent review of
L1): the lab refuses when the code that calculates (the model and risk stages,
the configuration and its checks) differs from the commit the run was made
with, when the run was made with uncommitted changes to it, or when pandas,
numpy or pyarrow have another version than the run used. A change to other
files, such as docs/, does not stop it.
"""

import hashlib
import json
import subprocess
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from ..cockpit.data import CONFIG_FILES, Project, Run, _same_text, read_runs
from ..config import Config, ConfigError, load_config
from ..pipeline import ROOT, _package_version

# the stored market data the model and risk stages read (pipeline.MARKET_FILES), and its one column where it is a series
MARKET_FILES = {"returns_total": "returns_total_eur.parquet", "estr": "estr.parquet", "hicp": "hicp.parquet",
                "fx": "fx_ecb.parquet", "real_yield": "real_yield_us.parquet"}
SERIES_COLUMNS = {"estr": "estr", "hicp": "hicp", "real_yield": "dfii10"}
# the stored model tables the comparison reads (backtest_returns is stored with its date index)
# the code the lab calculates with, relative to the code folder, and the packages whose version can change a result
CODE_PATHS = ["src/portfolio_analysis/model", "src/portfolio_analysis/config.py", "src/portfolio_analysis/check.py"]
CODE_PACKAGES = ["pandas", "numpy", "pyarrow"]
CURRENT_TABLES = ["backtest_returns", "performance_full", "performance_subperiods", "real_returns", "block_correlation",
                  "risk_contribution", "risk_var", "risk_scenarios", "risk_stress", "currency_exposure", "risk_factor_betas"]


class BasisError(Exception):
    """The lab cannot calculate on the stored outputs; the message says what to run."""


@dataclass(frozen=True)
class Market:
    returns_total: pd.DataFrame
    estr: pd.Series
    hicp: pd.Series
    fx: pd.DataFrame
    real_yield: pd.Series


@dataclass(frozen=True)
class Basis:
    cfg: Config
    market: Market
    current: dict[str, pd.DataFrame]  # the stored tables of the current version, by name
    run: str  # the `portfolio run` that wrote them, e.g. 20261216-001637
    download: str | None  # the raw market download that run used
    notices: list[str]  # what the page should say about the basis (a newer run that failed)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _writer(runs: list[Run], project: Project, path: Path) -> Run | None:
    """The newest successful `portfolio run` that names `path` among its outputs (relative or absolute)."""
    target = path.resolve()
    for run in runs:  # newest first
        if run.result == "ok" and run.kind == "portfolio run" and any(
                project.resolve(name).resolve() == target for name in run.outputs):
            return run
    return None


def _check_written(run: Run, project: Project, paths: list[Path]) -> None:
    written = {project.resolve(name).resolve(): digest for name, digest in run.outputs.items()}
    for path in paths:
        digest = written.get(path.resolve())
        if digest is None:
            raise BasisError(f"{path.name} in {path.parent} was not written by run {run.name}; run `portfolio run`")
        if not path.exists() or _sha256(path) != digest:
            raise BasisError(f"{path.name} in {path.parent} is not the file run {run.name} wrote (a later `portfolio data`?); "
                             "run `portfolio run`")


def _check_inputs(run: Run, project: Project, paths: list[Path]) -> None:
    """The files are those the run wrote, and the configuration is the one it read."""
    _check_written(run, project, paths)
    # the configuration the run read, matched like its outputs (a manifest path is relative to the project or absolute)
    read = {project.resolve(name).resolve(): digest for name, digest in run.inputs.items()}
    missing, changed = [], []
    for name in CONFIG_FILES:
        path = project.resolve(name)
        digest = read.get(path.resolve())
        if digest is None:
            missing.append(name)
        elif not _same_text(path, digest):
            changed.append(name)
    if missing:
        raise BasisError(f"run {run.name} does not record the configuration it read ({missing}); run `portfolio run`")
    if changed:
        raise BasisError(f"{changed} changed since run {run.name}; the stored tables may not show the current version. "
                         "Run `portfolio run`")


def _touches_code(path: str) -> bool:
    path = path.strip().strip('"').rstrip("/")
    return any(path == c or path.startswith(c + "/") or c.startswith(path + "/") for c in CODE_PATHS)


def code_differences(manifest: dict, run: str, code_root: Path) -> list[str]:
    """Why the code calculating now is not the code of the run; empty when it is the same."""
    problems = []
    commit = manifest.get("git_commit")
    if not commit or commit == "unknown":
        problems.append(f"run {run} does not record the commit of its code")
    else:
        dirty = [line[3:] for line in manifest.get("git_status", [])
                 if any(_touches_code(part) for part in line[3:].split(" -> "))]
        if dirty:
            problems.append(f"run {run} was made with uncommitted changes to the code that calculates ({dirty})")
        try:
            changed = subprocess.run(["git", "diff", "--name-only", commit, "--", *CODE_PATHS], cwd=code_root,
                                     capture_output=True, text=True, check=True).stdout.split()
            new = subprocess.run(["git", "ls-files", "--others", "--exclude-standard", "--", *CODE_PATHS], cwd=code_root,
                                 capture_output=True, text=True, check=True).stdout.split()
        except (OSError, subprocess.CalledProcessError) as exc:
            problems.append(f"the code cannot be compared with that of run {run} ({exc})")
        else:
            if changed or new:
                problems.append(f"the code that calculates changed since run {run} ({sorted(set(changed + new))})")
    recorded = manifest.get("packages") or {}
    for package in CODE_PACKAGES:
        if recorded.get(package) != _package_version(package):
            problems.append(f"{package} is {_package_version(package)}, run {run} used {recorded.get(package)}")
    return problems


def load_basis(project: Project, runs: list[Run] | None = None, code_root: Path = ROOT) -> Basis:
    """The basis of the lab; raises BasisError when the stored outputs do not belong together."""
    if runs is None:
        runs, _ = read_runs(project)
    model_files = [project.model_dir / f"{name}.parquet" for name in CURRENT_TABLES]
    market_files = [project.market_dir / name for name in MARKET_FILES.values()]
    run = _writer(runs, project, project.model_dir / "performance_full.parquet")
    if run is None:
        raise BasisError(f"no successful `portfolio run` wrote the model analysis in {project.model_dir}; run `portfolio run`")
    newest = next((r for r in runs if r.kind == "portfolio run"), None)  # runs are newest first
    notices = []
    if newest is not run and newest.result != "ok":
        notices.append(f"the newest `portfolio run` ({newest.name}) failed; the lab uses run {run.name}, the latest that succeeded.")
    try:
        _check_inputs(run, project, model_files + market_files)
        manifest = json.loads((project.runs_dir / run.name / "manifest.json").read_text(encoding="utf-8"))
        problems = code_differences(manifest, run.name, code_root)
        if problems:
            raise BasisError("; ".join(problems) + ". The current version would rest on other code than the what-if: "
                             "run `portfolio run`")
    except BasisError as exc:
        raise BasisError(" ".join([*notices, str(exc)])) from None
    try:
        cfg = load_config(project.config_dir)
    except ConfigError as exc:
        raise BasisError(f"the configuration cannot be read: {exc.problems}") from None

    frames = {key: pd.read_parquet(project.market_dir / name) for key, name in MARKET_FILES.items()}
    market = Market(**{key: frame[SERIES_COLUMNS[key]] if key in SERIES_COLUMNS else frame for key, frame in frames.items()})
    current = {path.stem: pd.read_parquet(path) for path in model_files}
    return Basis(cfg, market, current, run.name, run.download, notices)
