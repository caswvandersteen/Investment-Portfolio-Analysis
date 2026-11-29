"""One-off migration: build config/ from the workbook, yahoo_symbols.csv and the notebook constants.

Build step 1 of docs/tool_design.md. After this migration the files in config/
are the single source of the portfolio (decision D1); the workbook is no
longer an input. This script is kept to show how config/ was derived, and is
removed in build step 5. Since the migration, config/ is edited by hand (step 2
added three data checks to analysis.yaml), so running it again no longer
reproduces config/ and would overwrite those changes.

Sources:
- the six pie sheets and the Portfolio sheet of data/raw/portfolio_20261031.xlsx
  (holdings, weights, attributes, target weights, blocks, rule parameters)
- the Benchmarks sheet (name and ISIN of the benchmark ETFs)
- data/reference/yahoo_symbols.csv (pricing)
- constants in notebooks 01, 02, 04, 05 and 06, read from the notebook source
  with ast.literal_eval so that nothing is retyped

Values are copied unchanged. Floats are written with repr(), which reads back
to exactly the same number. Nothing with quantities or amounts is read.

Usage (from the repository root): python scripts/migrate_workbook.py
"""

import ast
import csv
import json
from pathlib import Path

import nbformat
import pandas as pd

from portfolio_analysis.config import INSTRUMENT_COLUMNS
from portfolio_analysis.workbook import load_holdings, load_targets, read_table

ROOT = Path(__file__).resolve().parents[1]
WORKBOOK = ROOT / "data" / "raw" / "portfolio_20261031.xlsx"
SYMBOLS = ROOT / "data" / "reference" / "yahoo_symbols.csv"
CONFIG_DIR = ROOT / "config"

ASSET_CLASS = {"Aandeel": "equity", "ETF": "fund"}
DRIVER_PIES = ["Energie", "Mijnbouw"]  # notebook 01, the cell that applies DRIVER_MAP (a literal, not a named constant)
PORTFOLIO_PARAMETERS = {  # Portfolio sheet, "Parameters": label -> key in portfolio.yaml
    "Herbalanceringsband per pie (relatief)": "pie_band_relative",
    "Blok A minimaal": "block_a_min",
    "Blok A maximaal": "block_a_max",
    "Maximum positie t.o.v. doelweging": "max_position_multiple",
    "Minimum per positie (portefeuille)": "min_position_weight",
}


def notebook_constants(name: str, wanted: set[str]) -> dict:
    """Literal values assigned to the given names in the code cells of a notebook."""
    nb = nbformat.read(ROOT / "notebooks" / name, as_version=4)
    found = {}
    for cell in nb.cells:
        if cell.cell_type != "code":
            continue
        for node in ast.parse(cell.source).body:
            if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                target = node.targets[0].id
                if target in wanted:
                    assert target not in found, f"{name}: {target} assigned twice"
                    found[target] = ast.literal_eval(node.value)
    missing = wanted - set(found)
    assert not missing, f"{name}: not found: {missing}"
    return found


def q(value) -> str:
    """A YAML scalar: strings double-quoted (JSON is valid YAML), floats with repr()."""
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, float):
        text = repr(value)
        mantissa, _, exponent = text.partition("e")
        if exponent and "." not in mantissa:  # PyYAML (YAML 1.1) reads 1e-09 as text, 1.0e-09 as a number
            text = f"{mantissa}.0e{exponent}"
        return text
    if isinstance(value, bool) or value is None:
        raise TypeError(f"Unexpected value {value!r}")
    return str(value)


def flow_map(d: dict) -> str:
    return "{" + ", ".join(f"{q(k)}: {q(v)}" for k, v in d.items()) + "}"


def flow_list(items) -> str:
    return "[" + ", ".join(q(v) for v in items) + "]"


def build_instruments(holdings: pd.DataFrame, symbols: pd.DataFrame, taiwan: dict, taiwan_default: tuple) -> pd.DataFrame:
    benchmarks_sheet = read_table(WORKBOOK, "Benchmarks", "Benchmark")
    benchmark_etfs = benchmarks_sheet.dropna(subset=["Ticker"]).set_index("Ticker")[["ETF-proxy", "ISIN"]]  # drops the note below the table

    sym = symbols.set_index("ticker")
    assert set(holdings["ticker"]) == set(sym.index[sym["role"] == "holding"]), "Holdings and yahoo_symbols.csv differ"
    unknown_taiwan = set(taiwan) - set(holdings["ticker"])
    assert not unknown_taiwan, f"TAIWAN has tickers that are not holdings: {unknown_taiwan}"

    rows = []
    for h in holdings.itertuples(index=False):
        s = sym.loc[h.ticker]
        explicit = h.ticker in taiwan
        blockade, invasion = taiwan[h.ticker] if explicit else taiwan_default
        rows.append({
            "instrument_id": h.ticker, "isin": h.isin, "name": h.name, "instrument_role": s["role"],
            "asset_class": ASSET_CLASS[h.asset_type], "instrument_type": h.asset_type, "category": h.category,
            "model": h.model, "country": h.country, "exchange": h.exchange, "listing_currency": h.listing_currency,
            "ter": h.ter, "replication": h.replication, "distribution": h.distribution,
            "price_source": "yahoo", "price_symbol": s["yahoo_symbol"], "price_currency": s["expected_currency"],
            "series_type": s["series_type"], "proxy_symbol": s["proxy_symbol"], "proxy_currency": s["proxy_currency"],
            "econ_usd": h.econ_usd, "econ_eur": h.econ_eur, "econ_gbp": h.econ_gbp, "econ_chf": h.econ_chf,
            "econ_cad": h.econ_cad, "econ_other_dm": h.econ_other_dm, "econ_em": h.econ_em,
            "taiwan_blockade": blockade, "taiwan_invasion": invasion,
            "taiwan_source": "explicit" if explicit else "default_v1",
            "dividend_yield": h.dividend_yield, "score": h.score, "rating": h.rating, "rationale": h.role,
            "note": s["note"],
        })
    for ticker, s in sym[sym["role"] == "benchmark"].iterrows():
        rows.append({
            "instrument_id": ticker, "isin": benchmark_etfs.loc[ticker, "ISIN"], "name": benchmark_etfs.loc[ticker, "ETF-proxy"],
            "instrument_role": "benchmark", "asset_class": "fund", "instrument_type": "ETF",
            "price_source": "yahoo", "price_symbol": s["yahoo_symbol"], "price_currency": s["expected_currency"],
            "series_type": s["series_type"], "proxy_symbol": s["proxy_symbol"], "proxy_currency": s["proxy_currency"],
            "note": s["note"],
        })
    # GDX is a holding and a benchmark component: one row, its ISIN must agree with the Benchmarks sheet
    for ticker in set(benchmark_etfs.index) - set(sym.index[sym["role"] == "benchmark"]):
        isin = holdings.set_index("ticker").loc[ticker, "isin"]
        assert isin == benchmark_etfs.loc[ticker, "ISIN"], f"{ticker}: ISIN differs between pie sheet and Benchmarks"
    return pd.DataFrame(rows).reindex(columns=INSTRUMENT_COLUMNS)


def write_instruments(instruments: pd.DataFrame, path: Path) -> None:
    def cell(v):
        if v is None or (isinstance(v, float) and pd.isna(v)) or v is pd.NA:
            return ""
        return repr(float(v)) if isinstance(v, float) else str(v)

    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(instruments.columns)
        for row in instruments.itertuples(index=False):
            writer.writerow([cell(v) for v in row])


def portfolio_yaml(holdings: pd.DataFrame, targets: pd.DataFrame, parameters: dict, main_benchmark: dict, pie_benchmarks: dict, blocks: dict) -> str:
    lines = [
        "# Portfolio definition: the main benchmark and the dated portfolio versions.",
        "# Public file: weights and attributes only, never quantities or amounts.",
        "# A change of holdings or target weights is a new version with valid_from and",
        "# reason, committed before the analysis is run on it (docs/tool_design.md, D13).",
        "",
        "main_benchmark: " + flow_map(main_benchmark) + "   # rebalanced monthly",
        "",
        "versions:",
        "  - version: 1",
        "    valid_from: 2026-10-31   # weights apply from the close of this date",
        "    reason: \"Selection at inception of the live record.\"",
        "    blocks:",
        *[f"      {block}: {flow_list(pies)}" for block, pies in blocks.items()],
        "    rules:   # copied unchanged from the workbook (Portfolio sheet, Parameters)",
        f"      pie_band_relative: {q(parameters['pie_band_relative'])}   # a pie is outside its band if |weight / target_weight - 1| > this",
        f"      block_a_range: {flow_list([parameters['block_a_min'], parameters['block_a_max']])}   # weight of block A; block B = 1 - block A",
        f"      max_position_multiple: {q(parameters['max_position_multiple'])}   # a position above this multiple of its target weight is reduced",
        f"      min_position_weight: {q(parameters['min_position_weight'])}   # minimum weight of a position in the portfolio",
        "    pies:",
    ]
    target = targets.set_index("pie")
    for pie in [p for pies in blocks.values() for p in pies]:
        assert target.loc[pie, "block"] == next(b for b, ps in blocks.items() if pie in ps), f"{pie}: block differs"
        lines += [
            f"      {q(pie)}:",
            f"        target_weight: {q(float(target.loc[pie, 'target_weight']))}",
            f"        benchmark: {flow_map(pie_benchmarks[pie])}   # look-through benchmark, rebalanced monthly",
            "        holdings:   # weight in the pie; sums to 1",
            *[f"          {q(h.ticker)}: {q(float(h.weight_in_pie))}" for h in holdings[holdings["pie"] == pie].itertuples()],
        ]
    return "\n".join(lines) + "\n"


def yaml_dates(window: tuple[str, str]) -> str:
    return f"[{window[0]}, {window[1]}]"


def analysis_yaml(c: dict) -> str:
    assert c["SUBPERIODS_04"] == c["SUBPERIODS_05"], "SUBPERIODS differ between notebooks 04 and 05"
    assert c["ECON_LABELS_01"] == c["ECON_LABELS_06"] == c["econ_columns_05"], "Currency labels differ between notebooks"
    assert c["TRADING_DAYS"] == 252, "RECENT_DAYS below is written as 2 x 252"
    worlds = c["WORLDS"]
    lines = [
        "# Analysis settings, copied unchanged from notebooks 01, 02, 04, 05 and 06.",
        "# The ECB currency list is not set here: it is derived from config/instruments.csv.",
        "",
        "backtest:",
        f"  start: {c['START']}",
        "",
        "subperiods:   # end 2100-01-01 means: up to the last available date",
        *[f"  {q(label)}: {yaml_dates(window)}" for label, window in c["SUBPERIODS_04"].items()],
        "",
        "stress_windows:",
        *[f"  {q(label)}: {yaml_dates(window)}" for label, window in c["STRESS_WINDOWS"].items()],
        "",
        "data_checks:",
        f"  max_fill_days: {c['MAX_FILL_DAYS']}   # longest gap (holidays) that is forward-filled",
        f"  jump_threshold: {q(c['JUMP_THRESHOLD'])}   # daily move that is flagged for review",
        f"  spike_threshold: {q(c['SPIKE_THRESHOLD'])}   # move that is flagged if it reverses the next day",
        "  spike_reversal_share: 0.5   # ... by more than this share of the move",
        "",
        "checks:",
        f"  tolerance: {q(c['TOLERANCE'])}   # sums of weights and currency splits",
        "",
        "var:",
        f"  month_days: {c['MONTH_DAYS']}",
        f"  confidence: {flow_list(c['CONFIDENCE'])}",
        "  recent_days: 504   # 2 x 252 trading days",
        f"  n_simulations: {c['N_SIMULATIONS']}",
        f"  seed: {c['SEED']}",
        "  rolling_window_days: 250",
        "  ewma_lambda: 0.94",
        "  ewma_seed_days: 30",
        "  backtest_confidence: 0.99   # VaR backtest and next-day VaR (notebook 05)",
        "",
        "rolling:",
        "  correlation_weeks: 52",
        "  volatility_days: 63",
        "",
        "scenarios:   # factor moves per world",
        *[f"  {q(world)}: {flow_map(shocks)}" for world, shocks in worlds.items()],
        "",
        "taiwan:",
        f"  usd_move: {q(c['USD_MOVE'])}   # dollar appreciation versus the euro assumed in a geopolitical shock",
        "",
        "drivers:   # shared drivers of energy and mining (notebook 01)",
        f"  pies: {flow_list(DRIVER_PIES)}",
        "  map:   # category -> driver",
        *[f"    {q(k)}: {q(v)}" for k, v in c["DRIVER_MAP"].items()],
        "",
        "display:",
        "  econ_labels:",
        *[f"    {k}: {q(v)}" for k, v in c["ECON_LABELS_01"].items()],
        "  pie_benchmark_labels:",
        *[f"    {q(k)}: {q(v)}" for k, v in c["PIE_BENCHMARK_LABELS"].items()],
        "  country_names:   # workbook (Dutch) -> English",
        *[f"    {q(k)}: {q(v)}" for k, v in c["COUNTRY_EN"].items()],
        f"  coverage_dates: [{', '.join(c['key_dates'])}]",
        "  full_period_label: \"2019-now\"",
    ]
    return "\n".join(lines) + "\n"


def main() -> None:
    holdings = load_holdings(WORKBOOK)
    targets = load_targets(WORKBOOK)
    symbols = pd.read_csv(SYMBOLS, keep_default_na=False, na_values=[""])

    params_table = read_table(WORKBOOK, "Portfolio", "Parameter").set_index("Parameter")["Waarde"]
    parameters = {key: float(params_table.loc[label]) for label, key in PORTFOLIO_PARAMETERS.items()}

    c = {}
    c.update({f"{k}_01" if k == "ECON_LABELS" else k: v for k, v in notebook_constants("01_load_holdings.ipynb", {"ECON_LABELS", "DRIVER_MAP"}).items()})
    c.update(notebook_constants("02_market_data.ipynb", {"START", "MAX_FILL_DAYS", "JUMP_THRESHOLD", "SPIKE_THRESHOLD", "key_dates"}))
    c.update({f"{k}_04" if k == "SUBPERIODS" else k: v for k, v in notebook_constants("04_performance.ipynb", {"MAIN_BENCHMARK", "PIE_BENCHMARKS", "SUBPERIODS"}).items()})
    nb05 = notebook_constants("05_risk.ipynb", {"MONTH_DAYS", "CONFIDENCE", "N_SIMULATIONS", "SEED", "SUBPERIODS", "STRESS_WINDOWS", "WORLDS", "TAIWAN", "TAIWAN_DEFAULT", "USD_MOVE", "econ_columns"})
    c.update({("SUBPERIODS_05" if k == "SUBPERIODS" else "econ_columns_05" if k == "econ_columns" else k): v for k, v in nb05.items()})
    c.update({f"{k}_06" if k == "ECON_LABELS" else k: v for k, v in notebook_constants("06_powerbi_export.ipynb", {"PIE_BENCHMARK_LABELS", "ECON_LABELS", "COUNTRY_EN"}).items()})
    from portfolio_analysis.config import BLOCKS, TOLERANCE, TRADING_DAYS
    c.update({"TOLERANCE": TOLERANCE, "TRADING_DAYS": TRADING_DAYS})

    CONFIG_DIR.mkdir(exist_ok=True)
    instruments = build_instruments(holdings, symbols, c["TAIWAN"], c["TAIWAN_DEFAULT"])
    write_instruments(instruments, CONFIG_DIR / "instruments.csv")
    (CONFIG_DIR / "portfolio.yaml").write_text(
        portfolio_yaml(holdings, targets, parameters, c["MAIN_BENCHMARK"], c["PIE_BENCHMARKS"], BLOCKS), encoding="utf-8", newline="\n")
    (CONFIG_DIR / "analysis.yaml").write_text(analysis_yaml(c), encoding="utf-8", newline="\n")
    print(f"Wrote {CONFIG_DIR / 'instruments.csv'} ({len(instruments)} rows), portfolio.yaml and analysis.yaml")


if __name__ == "__main__":
    main()
