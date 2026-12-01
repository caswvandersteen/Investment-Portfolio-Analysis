"""Explain the differences between the frozen baseline and the current analysis (build step 4b).

The same analysis (`pipeline.analyse`) runs in four states, each changing one
thing, so every difference has one cause:

    S0  baseline raw download, price corrections and HICP as the baseline used them
        (equal to the baseline, exactly: the golden tests prove it)
    S1  S0 with the current price corrections (INDO.PA and IKSA.L, March 2020; build step 2)
    S2  S1 on the current raw download, but with the baseline HICP (ECB, up to December 2025)
    S3  S2 with the HICP of the current download (Eurostat, D23)

It prints the key figures of each state and the changes between them, in
percent and percentage points only, and compares the daily returns of the two
raw downloads on the days both contain. Nothing is written.

Usage (from the repository root, with the virtual environment active):
    python scripts/explain_differences.py 20261201-2223 > output/differences.md

This script is temporary and is removed in build step 5.
"""

import dataclasses
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pandas as pd

from portfolio_analysis import pipeline
from portfolio_analysis.config import load_config
from portfolio_analysis.model.analysis import SERIES

ROOT = Path(__file__).resolve().parents[1]
BASELINE = ROOT / "data" / "processed" / "baseline_20261129"
BASELINE_AS_OF = pd.Timestamp("2026-11-29").date()
REFERENCE = ROOT / "data" / "reference"
OVERRIDES = "data/reference/price_overrides.csv"


def baseline_reference(folder: Path) -> Path:
    """data/reference/ with price_overrides.csv exactly as the baseline used it (checked by its SHA-256 in the manifest)."""
    manifest = json.loads((BASELINE / "manifest.json").read_text(encoding="utf-8"))
    committed = subprocess.run(["git", "show", f"{manifest['git_commit']}:{OVERRIDES}"], cwd=ROOT, capture_output=True, check=True).stdout
    for data in [committed, committed.replace(b"\n", b"\r\n")]:
        if hashlib.sha256(data).hexdigest() == manifest["inputs_sha256"][OVERRIDES]:
            shutil.copy(REFERENCE / "price_flags_reviewed.csv", folder)
            (folder / "price_overrides.csv").write_bytes(data)
            return folder
    raise SystemExit("price_overrides.csv of the baseline cannot be found")


def key_figures(a: pipeline.Analysis) -> pd.Series:
    """The figures the report shows, as (section, item) -> number."""
    m = a.model
    rows = {}
    for name in SERIES.values():
        p = m.performance_full.loc[name]
        for k in ["ann_return", "ann_vol", "sharpe", "max_drawdown"]:
            rows[("Performance 2019-now", f"{name}: {k}")] = p[k]
    p = m.performance_full.loc[SERIES["monthly"]]
    for k in ["beta", "tracking_error", "information_ratio"]:
        rows[("Performance 2019-now", f"{SERIES['monthly']}: {k}")] = p[k]
    for (series, period), p in m.performance_subperiods.iterrows():
        for k in ["ann_return", "ann_vol", "sharpe"]:
            rows[("Sub-periods", f"{series} {period}: {k}")] = p[k]
    for pie, p in m.performance_pies.iterrows():
        for k in ["ann_return", "bench_ann_return", "ann_vol", "information_ratio"]:
            rows[("Pies", f"{pie}: {k}")] = p[k]
    for series, p in m.real_returns.iterrows():
        rows[("Real returns", f"{series}: real")] = p["real"]
    rows[("Real returns", "inflation (HICP)")] = m.real_returns["inflation"].iloc[0]
    sub = m.real_returns_subperiods
    for _, r in sub.iterrows():
        rows[("Real returns per sub-period", f"{r['series']} {r['period']}: real")] = r["real"]
    for period, r in sub.drop_duplicates("period").set_index("period").iterrows():
        rows[("Real returns per sub-period", f"inflation (HICP) {period}")] = r["inflation"]
    t = a.tables
    var = t["risk_var"].set_index(["window", "confidence", "method"])
    for (window, level, method), v in var.iterrows():
        if level == 0.99 and not method.startswith("Monte Carlo (t"):
            for k in ["VaR 1d", "ES 1d", "VaR 1m"]:
                rows[("VaR and ES", f"{window} {level:.0%} {method}: {k}")] = v[k]
    for model, v in t["risk_var_backtest"].set_index("model").iterrows():
        rows[("VaR backtest", f"{model}: exceedances")] = v["exceedances"]
        rows[("VaR backtest", f"{model}: days")] = v["days"]
    x = a.extras
    for _, r in x["block_correlation"].iterrows():
        rows[("Correlation", f"block A with block B, {r['period']}")] = r["correlation"]
    rc = t["risk_contribution"].set_index("pie")["full period"]
    for pie, v in rc.items():
        rows[("Risk contribution", f"{pie}, full period")] = v
    for _, r in t["risk_stress"].set_index("series").loc[["Portfolio", "Main benchmark"]].iterrows():
        for col, v in r.items():
            rows[("Stress", f"{r.name}: {col}")] = v
    for world, v in t["risk_scenarios"].set_index("series").loc["Portfolio"].items():
        rows[("Scenarios", f"Portfolio: {world}")] = v
    for _, r in x["taiwan_totals"].iterrows():
        rows[("Taiwan", f"{r['series']}: Invasion")] = r["Invasion"]
    s = x["risk_summary"].set_index("measure")["value"]
    rows[("Currency", "Effective USD exposure")] = s["Effective USD exposure (regression coefficient)"]
    rows[("Risk now", "EWMA volatility for the next trading day")] = s["EWMA volatility for the next trading day (annualised)"]
    for _, r in x["var_next_day"].iterrows():
        rows[("Risk now", f"99% VaR next day: {r['model']}")] = r["VaR 1d"]
    return pd.Series(rows)


def main(label: str) -> None:
    full = load_config(ROOT / "config")
    inst = full.instruments.copy()
    inst[["live_symbol", "live_currency"]] = pd.NA  # the baseline download has no live series
    cfg_baseline = dataclasses.replace(full, instruments=inst.astype({"live_symbol": "str", "live_currency": "str"}))
    current = ROOT / "data" / "processed" / "raw" / label

    with tempfile.TemporaryDirectory() as tmp:
        md0 = pipeline.process_market_data(cfg_baseline, BASELINE / "raw", baseline_reference(Path(tmp)), as_of=BASELINE_AS_OF)
    md1 = pipeline.process_market_data(cfg_baseline, BASELINE / "raw", REFERENCE, as_of=BASELINE_AS_OF)
    md3 = pipeline.process_market_data(full, current, REFERENCE)
    for name, md in [("S1", md1), ("S3", md3)]:
        assert not md.errors, (name, [str(f) for f in md.errors])
    md2 = dataclasses.replace(md3, hicp=md0.hicp)

    states = {}
    for name, cfg, md in [("S0", cfg_baseline, md0), ("S1", cfg_baseline, md1), ("S2", full, md2), ("S3", full, md3)]:
        print(f"analysing {name} ...", file=sys.stderr)
        states[name] = key_figures(pipeline.analyse(cfg, md))
    figures = pd.DataFrame(states)
    figures["S1-S0"] = figures["S1"] - figures["S0"]
    figures["S2-S1"] = figures["S2"] - figures["S1"]
    figures["S3-S2"] = figures["S3"] - figures["S2"]
    figures["S3-S0"] = figures["S3"] - figures["S0"]

    print(f"# Differences: baseline 20261129 against raw download {label}\n")
    print(f"Backtest end: S0/S1 {md0.returns_total.index.max().date()}, S2/S3 {md3.returns_total.index.max().date()}; "
          f"HICP last month: S0-S2 {md0.hicp.dropna().index.max()}, S3 {md3.hicp.dropna().index.max()}\n")

    # Daily returns of the two downloads on the days and instruments both contain (Adj Close is rescaled after dividends)
    base, new = md1.returns_total, md3.returns_total
    common = base.index.intersection(new.index)
    cols = base.columns.intersection(new.columns)
    diff = (new.loc[common, cols] - base.loc[common, cols]).abs()
    changed = (diff > 1e-12).sum()
    print("## Daily returns on common days (S1 against S3)\n")
    print(f"{len(common)} common days, {len(cols)} instruments; returns that differ by more than 1e-12: {int(changed.sum())} "
          f"in {int((changed > 0).sum())} instruments; largest difference {diff.max().max():.2e}\n")
    top = diff.max().sort_values(ascending=False).head(10)
    print("| instrument | largest difference | days changed |\n|---|---|---|")
    for ticker, v in top.items():
        print(f"| {ticker} | {v:.2e} | {int(changed[ticker])} |")
    print()

    pd.set_option("display.width", 250)
    for section, group in figures.groupby(level=0, sort=False):
        print(f"## {section}\n")
        print("| item | S0 | S1 | S2 | S3 | S1-S0 | S2-S1 | S3-S2 | S3-S0 |\n|---|---|---|---|---|---|---|---|---|")
        count = section == "VaR backtest"
        for (_, item), r in group.iterrows():
            if count:
                cells = [f"{r[c]:.0f}" for c in ["S0", "S1", "S2", "S3"]] + [f"{r[c]:+.0f}" for c in ["S1-S0", "S2-S1", "S3-S2", "S3-S0"]]
            elif "sharpe" in item or "information_ratio" in item or "beta" in item or "exposure" in item.lower() or section == "Correlation":
                cells = [f"{r[c]:.3f}" for c in ["S0", "S1", "S2", "S3"]] + [f"{r[c]:+.3f}" for c in ["S1-S0", "S2-S1", "S3-S2", "S3-S0"]]
            else:  # percent and percentage points
                cells = [f"{r[c]:.2%}" for c in ["S0", "S1", "S2", "S3"]] + [f"{r[c] * 100:+.2f}" for c in ["S1-S0", "S2-S1", "S3-S2", "S3-S0"]]
            print(f"| {item} | " + " | ".join(cells) + " |")
        print()


if __name__ == "__main__":
    main(sys.argv[1])
