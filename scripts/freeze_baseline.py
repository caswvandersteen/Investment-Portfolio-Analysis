"""Freeze a baseline: run notebooks 01-06 as they are and keep their outputs and raw inputs.

Build step 1 of docs/tool_design.md. Later steps must reproduce these results
exactly from the same raw data (golden tests), so this script stores:

- raw/                     raw downloads as they were used: Yahoo Close and Adj Close
                           (before price overrides), the Yahoo symbol check, and the
                           exact bytes of every CSV read from a URL (ECB FX, EUR STR,
                           HICP, FRED)
- processed/               every file the notebooks write to data/processed/
- powerbi/                 every file notebook 06 writes to output/powerbi/
- workbook_reconciliation/ results of the comparisons with the workbook (Archief,
                           Koersdata, Blootstellingsmatrix), kept as a frozen record
- notebooks/               the executed notebooks, with their output
- workbook/                a copy of the workbook the notebooks read
- manifest.json            time, git state, package versions and a SHA-256 per file

The tracked notebooks are not changed. Each notebook is loaded in memory, a few
cells that only save data are added (marked with the tag "baseline-injected"),
and the result is executed with nbclient from the notebooks/ folder.

Usage (from the repository root, with the virtual environment active):
    python scripts/freeze_baseline.py            # folder baseline_<today>
    python scripts/freeze_baseline.py 20261129   # explicit date label

This script is temporary and is removed in build step 5.
"""

import datetime as dt
import hashlib
import json
import platform
import shutil
import subprocess
import sys
import time
from importlib.metadata import version
from pathlib import Path

import nbformat
from nbclient import NotebookClient

ROOT = Path(__file__).resolve().parents[1]
NOTEBOOK_DIR = ROOT / "notebooks"
PROCESSED_DIR = ROOT / "data" / "processed"
POWERBI_DIR = ROOT / "output" / "powerbi"
NOTEBOOKS = [
    "01_load_holdings.ipynb",
    "02_market_data.ipynb",
    "03_sql_basics.ipynb",
    "04_performance.ipynb",
    "05_risk.ipynb",
    "06_powerbi_export.ipynb",
]
CELL_TIMEOUT = 3600  # seconds; the Monte Carlo cells and the downloads are the slow ones


def prelude(baseline: Path) -> str:
    """First cell of every notebook: save the exact bytes of every CSV read from a URL."""
    return f'''
# baseline-injected: save every CSV read from a URL, then parse it from the saved bytes
import io as _io
import urllib.request as _urlrequest
from pathlib import Path as _Path

import pandas as _pd

BASELINE_DIR = _Path(r"{baseline}")
_RAW_NAMES = {{
    "data-api.ecb.europa.eu/service/data/EXR/": "ecb_fx.csv",
    "data-api.ecb.europa.eu/service/data/EST/": "estr.csv",
    "data-api.ecb.europa.eu/service/data/ICP/": "hicp.csv",
    "fred.stlouisfed.org/graph/fredgraph.csv?id=DFII10": "fred_dfii10.csv",
}}
_original_read_csv = _pd.read_csv


def _read_csv_and_save(source, *args, **kwargs):
    if not (isinstance(source, str) and source.startswith(("http://", "https://"))):
        return _original_read_csv(source, *args, **kwargs)
    names = [name for key, name in _RAW_NAMES.items() if key in source]
    assert len(names) == 1, f"Unknown URL, add it to _RAW_NAMES: {{source}}"
    target = BASELINE_DIR / "raw" / names[0]
    assert not target.exists(), f"Already saved in this baseline: {{target}}"
    with _urlrequest.urlopen(source) as response:
        data = response.read()
    target.write_bytes(data)
    (target.parent / (target.name + ".url")).write_text(source, encoding="utf-8")
    return _original_read_csv(_io.BytesIO(data), *args, **kwargs)


_pd.read_csv = _read_csv_and_save
'''


# Cells added after the cell that contains the given text: (notebook, anchor, code).
AFTER = [
    (
        "01_load_holdings.ipynb",
        "fx_diff = (fx_by_block - excel_fx).abs()",
        """
# baseline-injected: frozen record of the comparison with the Blootstellingsmatrix (currencies)
_pd.DataFrame({"python": fx_by_block.infer_objects().stack(), "excel": excel_fx.stack()}).assign(difference=lambda d: d["python"] - d["excel"]) \\
    .rename_axis(["currency", "block"]).reset_index().to_parquet(BASELINE_DIR / "workbook_reconciliation" / "blootstellingsmatrix_fx.parquet", index=False)
""",
    ),
    (
        "01_load_holdings.ipynb",
        'excel_drivers = read_table(DATA_PATH, "Blootstellingsmatrix", "Drijfveer")',
        """
# baseline-injected: frozen record of the comparison with the Blootstellingsmatrix (drivers)
_pd.DataFrame({"python": drivers, "excel": excel_drivers}).assign(difference=lambda d: d["python"] - d["excel"]) \\
    .reset_index(names="driver").to_parquet(BASELINE_DIR / "workbook_reconciliation" / "blootstellingsmatrix_drivers.parquet", index=False)
""",
    ),
    (
        "02_market_data.ipynb",
        'symbol_check["currency_match"] =',
        """
# baseline-injected: Yahoo symbol check (availability, currency, first date)
symbol_check.astype({"first_date": "datetime64[ns]"}).to_parquet(BASELINE_DIR / "raw" / "yahoo_symbol_check.parquet", index=False)
""",
    ),
    (
        "02_market_data.ipynb",
        "close_raw, adj_close_raw = download_prices(yahoo_symbols, START)",
        """
# baseline-injected: raw Yahoo prices as downloaded, before the price overrides are applied
close_raw.to_parquet(BASELINE_DIR / "raw" / "yahoo_close.parquet")
adj_close_raw.to_parquet(BASELINE_DIR / "raw" / "yahoo_adj_close.parquet")
""",
    ),
    (
        "04_performance.ipynb",
        "mismatches = pd.concat(mismatch_frames).reset_index()",
        """
# baseline-injected: frozen record of the comparison with Koersdata (EUR), per ticker and period
mismatches.to_parquet(BASELINE_DIR / "workbook_reconciliation" / "koersdata_mismatches.parquet", index=False)
""",
    ),
]


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()


def injected(code: str) -> nbformat.NotebookNode:
    return nbformat.v4.new_code_cell(code.strip(), metadata={"tags": ["baseline-injected"]})


def prepare(name: str, baseline: Path) -> nbformat.NotebookNode:
    """The notebook with the save cells added; the file on disk is not changed."""
    nb = nbformat.read(NOTEBOOK_DIR / name, as_version=4)
    for _, anchor, code in reversed([a for a in AFTER if a[0] == name]):
        hits = [i for i, c in enumerate(nb.cells) if c.cell_type == "code" and anchor in c.source]
        assert len(hits) == 1, f"{name}: expected one cell containing {anchor!r}, found {len(hits)}"
        nb.cells.insert(hits[0] + 1, injected(code))
    first_code = next(i for i, c in enumerate(nb.cells) if c.cell_type == "code")
    nb.cells.insert(first_code, injected(prelude(baseline)))
    return nb


def main() -> None:
    label = sys.argv[1] if len(sys.argv) > 1 else dt.date.today().strftime("%Y%m%d")
    baseline = PROCESSED_DIR / f"baseline_{label}"
    assert not baseline.exists(), f"{baseline} already exists; a baseline is never overwritten"
    for sub in ["raw", "processed", "powerbi", "workbook_reconciliation", "notebooks"]:
        (baseline / sub).mkdir(parents=True)

    started = time.time()
    git_status = git("status", "--porcelain")
    for name in NOTEBOOKS:
        print(f"Running {name} ...", flush=True)
        nb = prepare(name, baseline)
        NotebookClient(nb, timeout=CELL_TIMEOUT, kernel_name="python3", resources={"metadata": {"path": str(NOTEBOOK_DIR)}}).execute()
        nbformat.write(nb, baseline / "notebooks" / name)

    # Copy the outputs; every copied file must have been written during this run
    copies = [(p, baseline / "processed" / p.name) for p in sorted(PROCESSED_DIR.iterdir()) if p.is_file()]
    copies += [(p, baseline / "powerbi" / p.name) for p in sorted(POWERBI_DIR.iterdir()) if p.is_file()]
    stale = [str(src) for src, _ in copies if src.stat().st_mtime < started]
    assert not stale, f"Not written by this run (stale outputs): {stale}"
    for src, dst in copies:
        shutil.copy2(src, dst)
    shutil.copy2(PROCESSED_DIR / "archief_reconciliation.parquet", baseline / "workbook_reconciliation" / "archief_reconciliation.parquet")
    # The workbook itself, so the notebooks can be re-run on this baseline even after the workbook changes
    (baseline / "workbook").mkdir()
    shutil.copy2(ROOT / "data" / "raw" / "portfolio_20261031.xlsx", baseline / "workbook" / "portfolio_20261031.xlsx")

    inputs = [ROOT / "data" / "raw" / "portfolio_20261031.xlsx", *sorted((ROOT / "data" / "reference").glob("*.csv"))]
    inputs += [NOTEBOOK_DIR / n for n in NOTEBOOKS] + sorted((ROOT / "src" / "portfolio_analysis").glob("*.py"))
    manifest = {
        "created": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        "duration_seconds": round(time.time() - started),
        "git_commit": git("rev-parse", "HEAD"),
        "git_clean": git_status == "",
        "git_status": git_status.splitlines(),
        "python": platform.python_version(),
        "python_executable": sys.executable,  # the kernel runs on this interpreter (native python3 kernel)
        "packages": {p: version(p) for p in ["pandas", "numpy", "pyarrow", "yfinance", "openpyxl", "matplotlib", "nbclient", "ipykernel"]},
        "injected_cells": {"prelude": prelude(baseline).strip(), **{f"{n} after {a!r}": c.strip() for n, a, c in AFTER}},
        "inputs_sha256": {str(p.relative_to(ROOT)).replace("\\", "/"): sha256(p) for p in inputs},
        "files_sha256": {str(p.relative_to(baseline)).replace("\\", "/"): sha256(p) for p in sorted(baseline.rglob("*")) if p.is_file()},
    }
    (baseline / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Baseline frozen in {baseline} ({len(manifest['files_sha256'])} files, {manifest['duration_seconds']} s)")


if __name__ == "__main__":
    main()
