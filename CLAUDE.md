# CLAUDE.md

Instructions for Claude Code in this repository.

## Goal

This repository analyses my own thesis-driven investment portfolio (55
positions in six pies, two blocks of 50%) with Python, SQL and Power BI. It is
being rebuilt into a **tool in which the portfolio runs automatically**: the
portfolio is defined in `config/`, and adding, removing or replacing a position
is a change there, after which `portfolio check` and `portfolio run` rebuild
the full analysis without manual work in Excel, notebooks or Power BI. The live
measurement follows `docs/measurement_rules.md`. The tool must be extensible to
other asset classes (physical precious metals, bonds, crypto, cash).

The design, the decisions I made and the build order are in
`docs/tool_design.md`. Follow it; if something in it seems wrong, say so
instead of deviating silently. Work on one build step at a time, and only on
the step I asked for.

## How to work with me

- Communicate with me in **Dutch**. Code, comments, docstrings, README,
  documentation in `docs/` and dashboard text are in **English**.
- I make the methodological and financial choices. When a choice comes up,
  give me the options with pros and cons and your advice, and wait for my
  decision.
- I want to understand the code. Explain what you build and why, briefly and
  in plain language. No quiz questions.
- When I have to do something myself, give the complete steps in the message:
  commands one per code block, each with the expected result.
- Ask before you commit or push. Never use `git add .`; add files by name.
- Before each build step or bigger change, give me a short plan first and wait
  for my approval. After it, have the change reviewed independently (for
  example by a separate agent that has not seen the work) when the result
  affects reported numbers.
- Pipeline logic goes in `src/portfolio_analysis/` with tests, never in
  notebooks.

## Environment

- Windows, VS Code, PowerShell. Python 3.12 in `.venv`, pandas 3.
- Activate: `.\.venv\Scripts\Activate.ps1`
- Tests: `python -m pytest` (all must pass before a change is done).
- The package `src/portfolio_analysis` is installed in editable mode
  (`pip install -e .`), with the `portfolio` command: `check`, `data`, `run`,
  `live`, `pricelist`, `balance`, `cockpit` and `site` (`docs/tool_design.md`, section 5).
- The cockpit (D42) is a Streamlit app in `src/portfolio_analysis/cockpit/`:
  it only reads outputs and computes nothing; new numbers belong in the
  commands that write outputs, with tests.
- The public site (D44) is built by `portfolio site` from an allowlist in
  `src/portfolio_analysis/site/public.py`; a table or column reaches the
  site only by adding it there, with its kind of number and a test.
- Power BI Desktop is in Dutch: use Dutch menu names when you give me steps.

## Repository layout

- `config/` – portfolio definition: `instruments.csv`, `portfolio.yaml`,
  `analysis.yaml` and `theses.yaml` (tracked and **public**). A committed
  thesis version or review is never edited; a change is a new version (D46).
- `src/portfolio_analysis/` – the package: configuration and checks, market
  data, model analysis, live measurement, exports, pipeline and command line
  (structure in `docs/tool_design.md`, section 4). Tests in `tests/`.
- `notebooks/` – `01` to `04` only read and explain the outputs of
  `portfolio run`; `notebooks/learning/` holds learning notebooks (SQL with
  DuckDB). The notebooks of version 1.0 are in the Git history and, as run,
  in the frozen baseline.
- `data/reference/` – price overrides, live corrections, reconciliation notes
  (tracked; never amounts or quantities).
- `data/raw/` – the workbook, the physical gold holding `balance.xlsx` (D40)
  and, in `data/raw/live/`, the broker exports (`t212/`), the quantity snapshot
  `quantities_20261127.xlsx` and the recorded app values `pie_values.xlsx`
  (**never tracked**).
- `data/processed/`, `output/` – derived data, raw downloads, baselines, run
  manifests, live results, price lists, balance sheets (**never tracked**). The workbook is not
  an input; its price sheet and return archive stopped on 31 October 2026 (D30).
- `powerbi/` – Power BI project (`.pbip`, model as TMDL, no data cache).
- `docs/` – `measurement_rules.md`, `tool_design.md`, monthly live reports in
  `docs/live/` (public, no amounts), dashboard screenshots and PDF.
- `site/` – the public site built by `portfolio site` (tracked and **public**,
  percentages only); `.github/workflows/pages.yml` publishes it unchanged.

## Rules that must not be broken

**Privacy.** Nothing showing amounts (values, deposits, cash, quantities,
portfolio size) or the source workbook may be committed, for any asset class.
`config/` and `docs/` are public: they contain weights, attributes, returns and
percentages only. Code that produces public output receives returns, weights
and percentages, never values. Before every commit, check with
`git add -n <paths>` and `git status`; after committing, check
`git show --stat HEAD` before pushing.

**Integrity.** No methodological choice may be made or changed afterwards to
make results look better. Limitations are always stated. The rebuild must
reproduce the baseline results exactly when run on the same frozen data; every
difference is explained to me and approved, never tuned away. A change to
holdings or target weights is a new version in `config/portfolio.yaml` with
`valid_from` and `reason`, committed before the analysis is run on it.

**Live measurement.** `docs/measurement_rules.md` is fixed (v1.1, before the
first measurement date of 30 November 2026). Changes only follow its section 8:
data corrections are logged with a reason, method changes apply only to later
measurement dates and raise the version number. The backtest and the live
record are never chained into one series.

**Data quality.** Never repair data silently. Suspicious prices are flagged,
and a correction is only made after checking a third source and is recorded in
`data/reference/price_overrides.csv` with the reason. Prefer an `assert` that
stops the run over a value that quietly becomes empty. No silent defaults: a
missing value in the configuration fails `portfolio check`.

## Known pitfalls

- pandas 3: `.stack()` keeps NaN, so add `.dropna()`; columns become `object`
  after `.T`, so use `infer_objects()`; `pd.concat(axis=1)` with unequal
  indexes needs `sort=True`.
- Yahoo: London listings mix GBP and GBp; bad prints exist, which is why there
  are jump and spike checks. Spikes in a crisis are often real.
- Yahoo's Adj Close is rescaled backwards after every dividend: never append
  new Adj Close values to an older download. Download the full history and
  store each run's raw download. Live valuation uses Close; benchmarks and the
  model portfolio use Adj Close.
- Trading 212 exports: comma-separated with a decimal point. A file saved in
  Dutch Excel becomes semicolon-separated and the numbers are damaged; such a
  file must be rejected, not repaired. Use the `Total` column (net, in EUR);
  the `Exchange rate` column uses opposite conventions for orders and
  dividends.
- The CSV files in `config/` are edited in VS Code only, for the same reason.
- One ISIN can trade on several exchanges: match on ISIN and check the trading
  currency against the listing currency.
- The quantity snapshot identifies positions by ticker and pie, not by ISIN:
  map it through `config/instruments.csv` and assert that every row matches.
- In the Trading 212 app, the value of a pie includes the cash inside it.
- Git dates the theses and the scenario settings (D46): merge branches with a
  merge commit, never rebase or squash commits that touch `config/theses.yaml`
  or `config/analysis.yaml`, which would give them a new date.
- Measurement dates are calendar month-ends. On a weekend, prices and ECB rates
  are those of the last business day before it; the app values are still
  recorded on the month-end itself.
