# Investment Portfolio Analysis

A Python, SQL and Power BI tool for my own long-term equity portfolio: 55
positions in six sub-portfolios ("pies"), split over two blocks of 50% each.
Block A (Growth & Quality) and block B (Macro thesis: energy, mining,
multipolar world) are designed as complementary answers to uncertainty about
inflation, interest rates and geopolitics.

The portfolio is defined in a few text files in [`config/`](config/). Adding,
removing or replacing a position is a change there; `portfolio check` and
`portfolio run` then rebuild the full analysis (market data, backtest,
performance, risk, scenarios and the Power BI tables) without manual work in
Excel, notebooks or Power BI. A monthly live record measures the actual
portfolio against rules fixed in advance.

## Scope

This repository covers the equity portfolio, which is one part of my total
balance sheet. Physical gold is analysed as a separate layer next to it: its
market series is compared with the two blocks, the real interest rate and the
scenarios, but it is not part of the model portfolio, the backtest or the live
record. Its holding and its share of my wealth stay on my own computer.
Silver and self-custodied bitcoin are out of scope for now; the configuration
is prepared for other asset classes.
Everything before 31 October 2026, the inception of the live record, is a
backtest of today's selection and contains hindsight. The first live
measurement date was 30 November 2026.

Nothing in this repository shows amounts: no values, deposits, cash,
quantities or portfolio size. Only weights, returns and percentages are
published.

## What the tool does

| Command | What it does |
|---|---|
| `portfolio check` | Validates `config/` without network: IDs, ISINs, weights that sum to 1, currency splits, benchmarks, portfolio versions. `--online` also checks every price symbol and its currency on Yahoo. |
| `portfolio data` | Downloads prices (Yahoo Close and Adj Close), ECB exchange rates, €STR, HICP (Eurostat) and the US real yield (FRED), stores the raw download, runs the quality checks and writes the EUR returns. |
| `portfolio run` | Market data, model analysis, risk analysis, the thesis monitor and the Power BI export in one run. Results are written only when no stage fails, and each output folder is replaced as a whole. |
| `portfolio live --date YYYY-MM-DD` | The live measurement up to a month-end, from the broker export and the values recorded in the app; writes the monthly report to [`docs/live/`](docs/live/). Refuses to run on uncommitted changes. |
| `portfolio pricelist --date YYYY-MM-DD` | Closing prices and ECB rates on a date, as a reference spreadsheet. |
| `portfolio balance --date YYYY-MM-DD` | The balance sheet on a measurement date, with the physical gold: by asset class, currency (gold as XAU), inside or outside the financial system and jurisdiction. Written locally only, never published. |
| `portfolio refcheck` | Checks every price, live and proxy symbol against the [Finance Database](https://github.com/JerBouma/FinanceDatabase): that it belongs to the instrument's ISIN (not for a proxy, another fund on purpose), and its currency and, for shares, its country. Sector and industry are not compared. Differences that were checked are recorded with their reason in `data/reference/reference_differences.csv`. Needs `pip install -e ".[reference]"`. |
| `portfolio cockpit` | A private dashboard in the browser on the outputs of the other commands: the latest measurement, the live record with pie and position weights, runs and checks, the model analysis (backtest), the gold layer, the balance sheet, the thesis monitor and a what-if lab that calculates a changed portfolio in memory as a backtest. It runs on this computer only (localhost), reads and never writes, and names the run each number comes from. |
| `portfolio site` | Builds the public site into `site/`, published by GitHub Pages: the live record, the backtest and gold as a market series, in percent, and the method. It receives an allowlist of tables with returns, weights and percentages, checks every number and text, and scans the written pages before anything is written. Runs on committed code only; `--draft` writes a private preview to `output/site_draft/`. |

`--offline YYYYMMDD-HHMM` makes `data` and `run` use a stored raw download
instead of the network, so a run can be repeated on exactly the same data.
`data`, `run`, `live`, `pricelist`, `balance` and `refcheck` write a run manifest to `output/runs/`
with the git commit, a hash of each input file, the last date of each data
source and the result of every check.

## Live record

The live record starts on 31 October 2026 and is measured on every calendar
month-end, following [`docs/measurement_rules.md`](docs/measurement_rules.md):
time-weighted and money-weighted returns, comparison with the main benchmark,
the look-through benchmark per pie and the model portfolio at target weights,
the weight of each pie against its band, and a reconciliation with the values
shown in the Trading 212 app. The rules were committed before the first
result was known and change only under their section 8. No annualised figures
are reported before 12 months, and no risk measures before 6 months. The
backtest and the live record are never chained into one series.

Monthly reports: [`docs/live/`](docs/live/) (the first covers November 2026).

## Thesis monitor

The theses behind the portfolio are written down in `config/theses.yaml`, each
with criteria that would prove it wrong, and committed before they are tested:
Git dates them, and a criterion only counts on data after that date. A committed
thesis is never edited; a change is a new version with its reason. At every
month-end `portfolio run` computes eleven market and portfolio signals and
reports, per thesis, whether a criterion was met and a review is due. It also
compares the market moves of the last 3 and 12 months with the five scenarios
of `config/analysis.yaml`, by direction, and says which one they resemble or
that none fits. The private cockpit shows all of it on the page "Thesis
monitor". The monitor never calls a thesis wrong and never gives a buy or sell
signal.

## MCP demonstration

A demonstration of an AI application on an investment question, outside the
pipeline. In a Claude Code session, Claude retrieves company metrics through
the MCP server of the [Finance Toolkit](https://github.com/JerBouma/FinanceToolkit)
and writes a note next to the thesis of the AI Boom pie. `portfolio mcp-check`
rejects the note when one of its numbers cannot be traced to the tool output
or the thesis, and a sample of five numbers is checked against the annual
reports. How it works, its results and its limitations:
[`docs/mcp_demo.md`](docs/mcp_demo.md).

## Power BI dashboard

`portfolio run` exports the results as a star schema (Parquet, which keeps data
types and avoids decimal-comma issues in a Dutch Power BI installation).

- **Single source of truth.** Risk-adjusted metrics (Sharpe, Sortino, drawdown,
  tracking error) are calculated once in Python and shown as-is. DAX is used for
  measures that must respond to date filters, such as the period return
  (geometric linking of daily returns).
- **Reconciliation.** Annualised return and volatility are independently
  recalculated in DAX and match the Python results for 2019–now and for 2022.
  A hidden `Checks` page in the report holds this reconciliation.
- **Integrity checks.** The export asserts that every series in the
  performance table exists in the series dimension, and that every country has
  an English label.
- **Reading notes.** The country chart shows country of domicile or listing;
  most UCITS ETFs are domiciled in Ireland, so the economic currency exposure
  is the better view of economic risk.
- **Rebasing.** Growth and drawdown are recalculated in DAX from the start of
  any date selection, so a period such as 2022 starts at 1 and is compared fairly.

**View the dashboard:** [all pages as PDF](docs/dashboard.pdf), or the
screenshots below.

The report reads the Parquet export of `portfolio run` in `output/powerbi/`.
Because that export is not tracked, the report can only be refreshed locally;
the model, relationships and measures can be read as text in
`powerbi/portfolio_dashboard.SemanticModel/definition/`.

![Composition](docs/dashboard_composition.png)
![Performance](docs/dashboard_performance.png)
![Risk 1/2](docs/dashboard_risk_1.png)
![Risk 2/2](docs/dashboard_risk_2.png)
![Risk models](docs/dashboard_risk_models.png)

## Key findings (backtest 2019–2026)

These describe how the current selection *would have behaved*; they are not
evidence of skill. Figures from the run on the download of 1 December 2026.

- **Return and risk.** The monthly rebalanced portfolio returned 20.8% a year
  at a volatility of 17.1% (Sharpe 1.12, maximum drawdown −35.3%), against
  12.5% a year for the main benchmark.
- **Diversification depends on the regime.** Weekly correlation between the
  blocks is 0.63 over the full period; its 52-week value fell to 0.17 in the
  2022 rate shock (block B +12.6% while block A fell 24.5%) and rose to 0.89
  in the Covid crash (both blocks fell, block B more).
- **The real interest rate is the shared driver.** Both blocks fall
  significantly when the US 10-year real yield rises, also after controlling
  for the equity market; mining and quality pies are the most sensitive.
- **Risk is split 50/50 between the blocks**, matching the capital split;
  mining carries the largest risk share relative to its capital weight.
- **Only filtered historical simulation passes the VaR backtest.** Fixed-window
  and EWMA-normal models fail the Kupiec test (too slow, or tails too thin).
  The 99% one-day expected shortfall is 4.7% historically, against 2.8% under
  a normal distribution.
- **Effective USD exposure is about two thirds**, well above the 44% listing
  and 49% economic USD share, because several other currencies move with the
  dollar.

Why these figures differ slightly from version 1.0 of the analysis (two price
corrections, a newer download, the HICP from Eurostat) is shown effect by
effect in [`docs/baseline_differences.md`](docs/baseline_differences.md).

## Method and limitations

- **Hindsight and selection bias**: today's positions, chosen in 2026.
- **Coverage**: about 91–93% of today's weight has data in 2020 and 2022;
  missing positions are redistributed within their pie.
- **Proxies**: four funds use a fund on the same or a near-identical index
  before their own data starts (notably EPIN until February 2026).
- **Asynchronous closes**: daily returns across exchanges understate
  co-movement, so correlations and regressions use weekly returns.
- **FX**: ECB reference rates (14:15 CET) versus later closing prices add
  noise to daily EUR returns.
- **Live record versus model**: benchmark and model returns are total returns
  before withholding tax and without costs; the portfolio is measured after
  both (rules section 4).
- **Formula check**: the main performance and risk measures are compared with
  the [Finance Toolkit](https://github.com/JerBouma/FinanceToolkit) on the same
  returns (scope in D49). They agree, except two differences of definition
  that are stated and measured: the Sharpe ratio divides by the deviation of
  the total return, and the EWMA volatility starts from 30 days (A45 and A47
  in [`docs/assumptions.md`](docs/assumptions.md)). A third, the drawdown
  ignoring a fall on the first day, was changed (D50); the Power BI drawdown
  measures on a date selection still ignore it (A48).

## Data

- **Prices:** Yahoo Finance, with automated jump and spike checks. A
  suspicious price is flagged and stops the run; a correction is made only
  after checking a third source and is recorded with its reason in
  [`data/reference/price_overrides.csv`](data/reference/price_overrides.csv).
  The live valuation uses Close; benchmarks and the model portfolio use Adj
  Close.
- **Independent check on prices:** the monthly reconciliation with the values
  shown in the Trading 212 app (rules section 2). In version 1.0 a manually
  kept price sheet in my workbook played that role; since the tool supplies
  the prices, the app is the source that is independent of Yahoo.
- **Rates and macro data:** ECB exchange rates and €STR, euro-area HICP from
  Eurostat, the US 10-year real yield (DFII10) from FRED.
- **The workbook** is no longer an input: it keeps private calculations such
  as the monthly DCA amounts. Its price sheet and return archive stopped on
  31 October 2026; the backtest and the live record now do their work.
- **Private data** stay local and are never tracked: the workbook and broker
  exports in `data/raw/`, derived data in `data/processed/` and all results
  in `output/`.

## Setup (Windows)

```
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m pip install -e .
python -m pytest
```

Then:

```
portfolio check
portfolio run
```

The golden tests compare the package with a private, frozen baseline of
version 1.0 and therefore only pass on my own machine.

## Replacing a position

1. Add or change rows in `config/instruments.csv` (edited in a text editor,
   never in Excel, which damages the file in a Dutch installation).
2. Add a version to `config/portfolio.yaml` with `valid_from` and `reason`.
3. Run `portfolio check --online` and `portfolio refcheck`, and fix what they report.
4. Commit the config files, before the analysis is run on them.
5. Run `portfolio run`, then refresh the report in Power BI.

## Structure

- `config/` – the portfolio: `instruments.csv`, `portfolio.yaml` (dated
  versions with holdings and target weights), `analysis.yaml` (settings) and,
  once written, `theses.yaml` (the theses and what would prove them wrong)
- `src/portfolio_analysis/` – the package: configuration and checks
  (`config.py`, `check.py`), market data (`data/`, `sql/` with the DuckDB
  data-quality checks), model and risk analysis (`model/`), live measurement
  (`live/`), the thesis monitor (`monitor/`), exports (`export/`), the stages
  (`pipeline.py`) and the command (`cli.py`)
- `tests/` – unit tests of the methodology and golden tests against the
  frozen baseline
- `notebooks/` – `01` portfolio, `02` market data, `03` performance, `04`
  risk: they read and explain the outputs of `portfolio run`;
  `learning/03_sql_basics` is SQL with DuckDB on the same outputs
- `scripts/explain_differences.py` – the tables of `docs/baseline_differences.md`
- `data/reference/` – price corrections, reviewed price flags, live
  corrections and reconciliation notes (never amounts)
- `powerbi/` – Power BI project (report and semantic model as text; data
  cache not tracked)
- `docs/` – measurement rules, tool design, monthly live reports, the
  differences with version 1.0, dashboard screenshots and PDF
- `site/` – the public site as built by `portfolio site` (percentages only),
  published by `.github/workflows/pages.yml`

The design, its decisions and the build order are in
[`docs/tool_design.md`](docs/tool_design.md).
