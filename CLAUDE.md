# CLAUDE.md

Instructions for Claude Code in this repository.

## Goal

This repository analyses my own thesis-driven investment portfolio (55
positions in six pies, two blocks of 50%) with Python, SQL and Power BI. The
next step is a **tool in which the portfolio runs automatically**: adding,
removing or replacing a position should be simple, after which the full
analysis runs again without manual work in Excel, notebooks or Power BI. The
tool must be extensible to other asset classes (physical precious metals,
bonds, crypto, cash).

The design of the tool is recorded in `docs/tool_design.md` once it exists.
Follow it; if something in it seems wrong, say so instead of deviating
silently.

## How to work with me

- Communicate with me in **Dutch**. Code, comments, docstrings, README and
  dashboard text are in **English**.
- I make the methodological and financial choices. When a choice comes up,
  give me the options with pros and cons and your advice, and wait for my
  decision.
- I want to understand the code. Explain what you build and why, briefly and
  in plain language. No quiz questions.
- Ask before you commit or push. Never use `git add .`; add files by name.
- Before a bigger change, give me a short plan first. After it, have the
  change reviewed independently (for example by a separate agent that has not
  seen the work) when the result affects reported numbers.

## Environment

- Windows, VS Code, PowerShell. Python 3.12 in `.venv`, pandas 3.
- Activate: `.\.venv\Scripts\Activate.ps1`
- Tests: `python -m pytest` (all must pass before a change is done).
- The package `src/portfolio_analysis` is installed in editable mode
  (`pip install -e .`).
- Power BI Desktop is in Dutch: use Dutch menu names when you give me steps.

## Repository layout

- `notebooks/` – `01` holdings and validation, `02` market data, `03` SQL,
  `04` backtest and performance, `05` risk, `06` export to the Power BI star
  schema. Run in order with Restart and Run All.
- `src/portfolio_analysis/` – reusable functions with tests in `tests/`,
  including `broker.py` (Trading 212 exports).
- `data/reference/` – Yahoo symbol mapping and documented price corrections
  (tracked).
- `data/raw/`, `data/processed/`, `output/` – source workbook, broker exports,
  quantities, derived data (**never tracked**).
- `powerbi/` – Power BI project (`.pbip`, model as TMDL, no data cache).
- `docs/` – `measurement_rules.md`, dashboard screenshots and PDF.

## Rules that must not be broken

**Privacy.** Nothing showing amounts (values, deposits, quantities) or the
source workbook may be committed. Before every commit, check with
`git add -n <paths>` and `git status`; after committing, check
`git show --stat HEAD` before pushing.

**Integrity.** No methodological choice may be made or changed afterwards to
make results look better. Limitations are always stated.

**Live measurement.** `docs/measurement_rules.md` is fixed (v1.0, before the
first measurement date). Changes only follow its section 8: data corrections
are logged with a reason, method changes apply only to later measurement
dates and raise the version number. The backtest and the live record are never
chained into one series.

**Data quality.** Never repair data silently. Suspicious prices are flagged,
and a correction is only made after checking a third source and is recorded in
`data/reference/price_overrides.csv` with the reason. Prefer an `assert` that
stops the run over a value that quietly becomes empty.

## Known pitfalls

- pandas 3: `.stack()` keeps NaN, so add `.dropna()`; columns become `object`
  after `.T`, so use `infer_objects()`; `pd.concat(axis=1)` with unequal
  indexes needs `sort=True`.
- Yahoo: London listings mix GBP and GBp; bad prints exist, which is why there
  are jump and spike checks. Spikes in a crisis are often real.
- Trading 212 exports: comma-separated with a decimal point. A file saved in
  Dutch Excel becomes semicolon-separated and the numbers are damaged; such a
  file must be rejected, not repaired. Use the `Total` column (net, in EUR);
  the `Exchange rate` column uses opposite conventions for orders and
  dividends.
- One ISIN can trade on several exchanges: match on ISIN and check the trading
  currency against the listing currency.
