"""Raw downloads in data/processed/raw/<YYYYMMDD-HHMM>/, stored once and never overwritten.

Each download has its own folder, named after the local date and time it
started, so a download made too early (before the US close, for example) does
not block a later one on the same day (Cas, build step 2).

Yahoo rescales Adj Close backwards after every dividend, so the full history is
downloaded every run and each run's raw download is kept (docs/tool_design.md,
section 4). The folder has the same files as raw/ in a frozen baseline, so a
baseline can be processed the same way:

    yahoo_close.parquet, yahoo_adj_close.parquet   prices as downloaded, before overrides
    yahoo_symbol_check.parquet                     currency and first date per symbol
    ecb_fx.csv, estr.csv, hicp.csv, fred_dfii10.csv   exact bytes of the download
    <name>.csv.url                                 the URL each CSV came from
    download.json                                  when and with what it was downloaded, and a
                                                   SHA-256 per file (checked on every load)

Yahoo is the one source whose exact bytes cannot be kept: yfinance returns a
table, which is stored as it arrived.

A download is written to <label>.partial and renamed to <label> only when every
file is there and the data passed the download checks (pipeline.py), so a
failed or incomplete download never leaves a folder that looks valid, and can
simply be downloaded again.
"""

import datetime as dt
import hashlib
import json
import shutil
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

CSV_SOURCES = ["ecb_fx", "estr", "hicp", "fred_dfii10"]
YAHOO_FILES = ["yahoo_close.parquet", "yahoo_adj_close.parquet", "yahoo_symbol_check.parquet"]
REQUIRED_FILES = YAHOO_FILES + [f"{n}.csv" for n in CSV_SOURCES]
LABEL_FORMAT = "%Y%m%d-%H%M"  # the folder name: local date and time the download started


class RawDataError(Exception):
    """A raw folder that cannot be used: missing, incomplete or already present."""


def sha256(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def start_download(raw_root: Path, label: str) -> Path:
    """An empty <label>.partial folder; refuses a label that already has a complete download.

    Partial folders of earlier failed downloads are removed first: they were
    never complete or used.
    """
    final = Path(raw_root) / label
    if final.exists():
        raise RawDataError(
            f"{final} already exists; a raw download is never overwritten. "
            f"Run `portfolio data --offline {label}` to process it again, or download again in a minute."
        )
    if Path(raw_root).is_dir():
        for old in Path(raw_root).glob("*.partial"):
            if old.is_dir():
                shutil.rmtree(old)
    partial = Path(raw_root) / f"{label}.partial"
    partial.mkdir(parents=True)
    return partial


def save_csv(folder: Path, name: str, url: str, data: bytes) -> None:
    (Path(folder) / f"{name}.csv").write_bytes(data)
    (Path(folder) / f"{name}.csv.url").write_text(url, encoding="utf-8")


def finish_download(partial: Path, info: dict) -> Path:
    """Write download.json with a hash per file and rename <label>.partial to <label>."""
    partial = Path(partial)
    missing = [n for n in REQUIRED_FILES if not (partial / n).exists()]
    if missing:
        raise RawDataError(f"download incomplete, missing {missing}; it stays in {partial} and is replaced by the next download")
    info = {**info, "files_sha256": {p.name: sha256(p) for p in sorted(partial.iterdir()) if p.is_file()}}
    (partial / "download.json").write_text(json.dumps(info, indent=2, ensure_ascii=False), encoding="utf-8")
    final = partial.with_name(partial.name.removesuffix(".partial"))
    partial.rename(final)
    return final


@dataclass
class RawData:
    folder: Path
    close: pd.DataFrame
    adj_close: pd.DataFrame
    symbol_check: pd.DataFrame
    csv: dict[str, bytes]
    urls: dict[str, str]
    downloaded_on: dt.date | None  # from download.json; None for a baseline folder, which has no such file
    backtest_start: dt.date | None = None  # the start the prices were downloaded from (download.json)
    hashes: dict[str, str] = field(default_factory=dict)


def load(folder: Path, allow_partial: bool = False) -> RawData:
    """Every file of one raw folder; raises RawDataError if one is missing or changed since the download.

    `allow_partial` is only used to check a download before it is made final.
    """
    folder = Path(folder)
    if not folder.is_dir():
        raise RawDataError(f"raw folder not found: {folder}")
    if folder.name.endswith(".partial") and not allow_partial:
        raise RawDataError(f"{folder} is an incomplete download and cannot be used")
    missing = [n for n in REQUIRED_FILES if not (folder / n).exists()]
    if missing:
        raise RawDataError(f"{folder} is incomplete, missing {missing}")
    downloaded_on, backtest_start = None, None
    info_path = folder / "download.json"
    if info_path.exists():
        info = json.loads(info_path.read_text(encoding="utf-8"))
        downloaded_on = dt.date.fromisoformat(info["downloaded_at"][:10])
        backtest_start = dt.date.fromisoformat(info["backtest_start"])
        if "files_sha256" not in info:
            raise RawDataError(f"{folder}: download.json has no file hashes (made before they were added), "
                               "so the files cannot be checked for changes; download again")
        changed = sorted(n for n, h in info["files_sha256"].items() if not (folder / n).exists() or sha256(folder / n) != h)
        if changed:
            raise RawDataError(f"{folder}: {changed} changed since the download (the SHA-256 differs from download.json). "
                               "A raw download is never edited; download again")
    elif (folder.parent / "manifest.json").exists():  # a frozen baseline: its manifest has the hashes
        frozen = json.loads((folder.parent / "manifest.json").read_text(encoding="utf-8")).get("files_sha256", {})
        changed = sorted(n for n in REQUIRED_FILES if frozen.get(f"{folder.name}/{n}") != sha256(folder / n))
        if changed:
            raise RawDataError(f"{folder}: {changed} differ from the hashes in {folder.parent / 'manifest.json'}")
    elif not allow_partial:
        raise RawDataError(f"{folder} has no download.json, so it cannot be checked for changes")
    urls = {}
    for name in CSV_SOURCES:
        url_path = folder / f"{name}.csv.url"
        urls[name] = url_path.read_text(encoding="utf-8").strip() if url_path.exists() else ""
    return RawData(
        folder=folder,
        close=pd.read_parquet(folder / "yahoo_close.parquet"),
        adj_close=pd.read_parquet(folder / "yahoo_adj_close.parquet"),
        symbol_check=pd.read_parquet(folder / "yahoo_symbol_check.parquet"),
        csv={name: (folder / f"{name}.csv").read_bytes() for name in CSV_SOURCES},
        urls=urls,
        downloaded_on=downloaded_on,
        backtest_start=backtest_start,
        hashes={p.name: sha256(p) for p in sorted(folder.iterdir()) if p.is_file()},
    )
