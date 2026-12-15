"""The pages of the public site (D44), built in memory from PublicData and scanned before anything is written."""

import html
import re

import pandas as pd
from plotly.offline import get_plotlyjs

from ..cockpit import charts
from ..live import report, rules
from . import public
from .public import ALLOWED, ANY, DATE, FRACTION, INDEX, LABEL, STATISTIC, PublicData

REPO = "https://github.com/caswvandersteen/Investment-Portfolio-Analysis"
NOTICE = ("This site is not investment advice. It shows returns, weights and percentages only, never amounts. "
          "The backtest describes how today's selection would have behaved, with hindsight; only the live record, "
          "measured from 31 October 2026 under rules fixed in advance, says something about how the portfolio is managed.")
SITE = "Thesis-driven portfolio"
NAV = [("index.html", "Home"), ("live.html", "Live record"), ("backtest.html", "Backtest"), ("gold.html", "Gold"),
       ("method.html", "Method")]
DEFAULT_SERIES = ["Portfolio (monthly rebalanced)", "Main benchmark (monthly)", "MSCI World (IWDA)"]
PORTFOLIO_ROW = "Portfolio"  # the row of the portfolio in risk_scenarios (model/risk_stage.py)
COVERAGE_ROW = "coverage at start"  # the row of risk_stress that is a share of the target weights, not a return
# fractions that are levels rather than returns: shown without a sign
UNSIGNED = {"ann_vol", "tracking_error", "confidence", "capital weight", "listing", "economic", "VaR 1d", "ES 1d", "VaR 1m", "ES 1m"}
BACKTEST_NOTE = ("Backtest: how today's selection would have behaved from 2019, with hindsight. It says nothing about how "
                 "the portfolio is managed; that is the live record, which is never chained to it. The dashed line marks "
                 "31 October 2026, the start of the live record; the lines after it stay the backtest (measurement rules, "
                 "section 7).")
GOLD_NOTE = ("The market series of gold (Xetra-Gold, in euro) from 2019, analysed next to the backtest of the portfolio. "
             "It is history, not a prediction, and not part of the live record. The dashed line marks 31 October 2026, "
             "the start of the live record.")

CSS = """
:root { color-scheme: light dark; --text: #191919; --muted: #666; --line: #ddd; --surface: #fff; --accent: #257de0; }
@media (prefers-color-scheme: dark) { :root { --text: #efefef; --muted: #9c9c9c; --line: #333; --surface: #191919; } }
body { font-family: system-ui, -apple-system, "Segoe UI", sans-serif; color: var(--text); background: var(--surface);
       max-width: 1100px; margin: 0 auto; padding: 0 1rem 3rem; line-height: 1.5; }
header { display: flex; gap: 1.5rem; align-items: baseline; border-bottom: 1px solid var(--line); padding: 1rem 0; flex-wrap: wrap; }
header strong { font-size: 1.1rem; }
nav a { margin-right: 1rem; color: var(--accent); text-decoration: none; }
nav a.here { font-weight: 600; text-decoration: underline; }
h1 { font-size: 1.6rem; } h2 { font-size: 1.2rem; margin-top: 2rem; }
table { border-collapse: collapse; margin: 0.5rem 0 1rem; font-size: 0.92rem; }
th, td { border-bottom: 1px solid var(--line); padding: 0.3rem 0.7rem; text-align: left; }
td.pct, td.stat { text-align: right; font-variant-numeric: tabular-nums; }
.notice { color: var(--muted); font-size: 0.88rem; border-left: 3px solid var(--line); padding-left: 0.8rem; }
footer { margin-top: 3rem; color: var(--muted); font-size: 0.85rem; border-top: 1px solid var(--line); padding-top: 1rem; }
.kpis { display: flex; gap: 2rem; flex-wrap: wrap; } .kpi b { display: block; font-size: 1.5rem; }
"""


def esc(x) -> str:
    return html.escape(str(x))


def pct(x: float, signed: bool = True, digits: int = 2) -> str:
    """As in the monthly report: returns signed with 2 decimals, weights unsigned with 1 (report.pct)."""
    return report.pct(x, signed=signed, digits=digits)


def table(header: list[str], rows: list[list[tuple[str, str]]]) -> str:
    """rows of (css class, already formatted text); classes: pct, stat or "" for text."""
    head = "".join(f"<th>{esc(h)}</th>" for h in header)
    body = "".join("<tr>" + "".join(f'<td class="{c}">{esc(t)}</td>' if c else f"<td>{esc(t)}</td>" for c, t in row) + "</tr>"
                   for row in rows)
    return f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"


def figure(fig, div_id: str, kind: str) -> str:
    """A cockpit figure on the site: its numbers and texts checked for its kind (layer 3), a fixed id so a rebuild of
    the same data is identical."""
    public.check_figure(div_id, public.figure_json(fig), kind)
    return fig.to_html(full_html=False, include_plotlyjs=False, div_id=div_id,
                       config={"displaylogo": False, "responsive": True})


def page(name: str, title: str, body: str, data: PublicData) -> str:
    nav = "".join(f'<a href="{href}"{" class=\"here\"" if href == name else ""}>{esc(label)}</a>' for href, label in NAV)
    p = data.provenance
    source = (f"Live record measured on {p.measurement_date}" + (f" (run {p.live_run})" if p.live_run else "")
              + (f", market download {p.download}" if p.download else "") + ".")
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(title if title == SITE else f"{title} | {SITE}")}</title>
<link rel="stylesheet" href="assets/style.css">
<script src="assets/plotly.min.js"></script>
</head>
<body>
<header><strong>{esc(SITE)}</strong><nav>{nav}</nav></header>
<main>
<h1>{esc(title)}</h1>
{body}
</main>
<footer>
<p class="notice">{esc(NOTICE)}</p>
<p>{esc(source)} Source code and rules: <a href="{REPO}">{esc(REPO)}</a>.</p>
</footer>
</body>
</html>
"""


def frame_table(name: str, frame: pd.DataFrame) -> str:
    """A table of the allowlist, each cell formatted by the kind of its column (the kind the privacy check used)."""
    allowed = ALLOWED[name]
    header, rows = [str(c) for c in frame.columns], []
    for record in frame.itertuples(index=False):
        row = []
        for column, x in zip(frame.columns, record):
            kind = allowed.get(column, allowed.get(ANY))
            if isinstance(x, float) and pd.isna(x):
                row.append(("", "–"))
            elif kind == FRACTION:
                row.append(("pct", pct(x, signed=column not in UNSIGNED)))
            elif kind in (STATISTIC, INDEX):
                row.append(("stat", f"{x:.2f}"))
            elif kind == DATE:
                row.append(("", f"{pd.Timestamp(x):%Y-%m-%d}"))
            else:
                row.append(("", str(x)))
        rows.append(row)
    return table(header, rows)


def model_source(data: PublicData) -> str:
    if not data.model_run or not data.model_download:
        raise public.PrivacyError("the model analysis has no run or download to name; it is not published")
    through = f"{pd.Timestamp(data.tables['returns']['date'].max()):%Y-%m-%d}"
    return (f"<p class=\"notice\">Analysis made by run {esc(data.model_run)} on market download {esc(data.model_download)}, "
            f"with prices up to {esc(through)}. The full period and the last sub-period include the days after the start of "
            "the live record: they remain the backtest of the model portfolio, not the live record.</p>")


def div_id(*parts: str) -> str:
    return re.sub(r"[^a-z0-9-]+", "-", "-".join(parts).lower())


def report_link(month: str) -> str:
    return f'<a href="{REPO}/blob/main/docs/live/{esc(month)}.md">{esc(month)}</a>'


# ---------------------------------------------------------------------------- pages

def home(data: PublicData) -> str:
    last = data.monthly.iloc[-1]
    r = data.reports.get(data.latest)
    kpis = [("Portfolio, month (TWR)", pct(last["twr"])), ("Main benchmark, month", pct(last["main_benchmark"])),
            ("Model portfolio, month", pct(last["model"]))]
    if r is not None:
        kpis.append(("Portfolio since inception (TWR)", pct(r.portfolio_twr.since_inception)))
    cards = "".join(f'<div class="kpi">{esc(label)}<b>{esc(value)}</b></div>' for label, value in kpis)
    body = f"""
<p>A thesis-driven equity portfolio, held in pies grouped in two blocks, measured every calendar month-end against
rules fixed before the first measurement. This site shows the live record, the backtest of today's selection and the
market series of gold, in percent.</p>
<h2>Latest measurement: {esc(data.latest)}</h2>
<div class="kpis">{cards}</div>
<p>{len(data.monthly)} month(s) live. No annualised figures before 12 months and no risk measures before 6 months
(measurement rules, section 5). More on the <a href="live.html">live record</a> page.</p>
"""
    return page("index.html", SITE, body, data)


def live(data: PublicData) -> str:
    m = data.monthly
    parts = ["<h2>Monthly returns</h2>", figure(charts.monthly_returns(m), "live-monthly", FRACTION),
             table(["Month", "Portfolio (TWR)", "Main benchmark", "Model portfolio"],
                   [[("", f"{pd.Timestamp(row.end):%Y-%m-%d}"), ("pct", pct(row.twr)), ("pct", pct(row.main_benchmark)),
                     ("pct", pct(row.model))] for row in m.itertuples()]),
             "<p>Money-weighted return (MWR), the personal result including the timing of deposits; it is never compared "
             "with a benchmark (measurement rules, section 3):</p>",
             table(["Month", "Portfolio (MWR)"],
                   [[("", f"{pd.Timestamp(row.end):%Y-%m-%d}"), ("pct", pct(row.mwr))] for row in m.itertuples()])]
    r = data.reports.get(data.latest)
    if r is None:
        parts.append(f"<p>The pie weights and the reconciliation of {esc(data.latest)} are in the monthly report "
                     f"{report_link(f'{data.latest:%Y-%m}')}; this measurement was made before the site stored them.</p>")
    else:
        parts += [
            f"<h2>Returns on {esc(r.measurement_date)}</h2>",
            table(["", "Month", "Year to date", "Since inception"],
                  [[("", name), ("pct", pct(x.month)), ("pct", pct(x.ytd)), ("pct", pct(x.since_inception))]
                   for name, x in [("Portfolio (TWR)", r.portfolio_twr),
                                   (f"Main benchmark ({r.main_benchmark_label})", r.main_benchmark), ("Model portfolio", r.model)]]),
            f"<p>Money-weighted return (MWR, the personal result including the timing of deposits; never compared with a "
            f"benchmark): month {esc(pct(r.portfolio_mwr.month))}, year to date {esc(pct(r.portfolio_mwr.ytd))}, since "
            f"inception {esc(pct(r.portfolio_mwr.since_inception))}.</p>",
            "<h2>Pie weights</h2>", figure(charts.pie_weights(r), "live-pie-weights", FRACTION),
            table(["Pie", "Block", "Target", "Weight", "Band", "Benchmark", "Benchmark, month"],
                  [[("", p.pie), ("", p.block), ("pct", pct(p.target, False, 1)), ("pct", pct(p.weight, False, 1)),
                    ("", f"{pct(p.low, False, 1)} to {pct(p.high, False, 1)}"), ("", p.benchmark), ("pct", pct(p.benchmark_month))]
                   for p in r.pies]),
            f"<p>Block A: {esc(pct(r.block_a, False, 1))} of the portfolio (range {esc(pct(r.block_a_range[0], False, 0))} to "
            f"{esc(pct(r.block_a_range[1], False, 0))}).</p>",
            "<h2>Reconciliation with the Trading 212 app</h2>",
            "<p>Reconstructed value divided by the value recorded in the app, minus one; for cash, the difference as a share "
            "of the total (measurement rules, section 2).</p>",
            table(["", "Difference", "Threshold"],
                  [[("", "Total"), ("pct", pct(r.reconciliation_total)), ("pct", pct(rules.RECONCILE_TOTAL, False, 1))]]
                  + [[("", p.pie), ("pct", pct(p.reconciliation)), ("pct", pct(rules.RECONCILE_PIE, False, 1))] for p in r.pies]
                  + [[("", "Cash (share of the total)"), ("pct", pct(r.reconciliation_cash)), ("", "none")]]),
        ]
        if any(p.pie_returns for p in r.pies):
            parts += ["<h2>Pie returns (rules v1.2)</h2>",
                      table(["Pie", "Month", "Benchmark, month", "Since inception", "Benchmark, since inception"],
                            [[("", p.pie), ("pct", pct(p.pie_returns.month)), ("pct", pct(p.benchmark_returns.month)),
                              ("pct", pct(p.pie_returns.since_inception)), ("pct", pct(p.benchmark_returns.since_inception))]
                             for p in r.pies])]
    links = ", ".join(report_link(month) for month in data.monthly_reports) or "none yet"
    parts.append(f"<h2>Monthly reports</h2><p>{links}</p>")
    return page("live.html", "Live record", "\n".join(parts), data)


def backtest(data: PublicData) -> str:
    t = data.tables
    returns = t["returns"]
    series = list(dict.fromkeys(returns["series"]))
    shown = [x for x in DEFAULT_SERIES if x in series]
    parts = [f'<p class="notice">{esc(BACKTEST_NOTE)}</p>', model_source(data),
             "<h2>Growth and drawdown</h2><p>Click a name in the legend to show or hide a series.</p>",
             figure(charts.growth(returns, series, shown), "backtest-growth", INDEX),
             figure(charts.drawdown(returns, series, shown), "backtest-drawdown", FRACTION),
             "<h2>Performance</h2>"]
    for name, title in [("performance_full", "Full period"), ("performance_subperiods", "Sub-periods"),
                        ("performance_pies", "Pies against their benchmarks"), ("real_returns", "Real returns (annualised)"),
                        ("real_returns_subperiods", "Real returns per sub-period (annualised)")]:
        parts += [f"<h3>{esc(title)}</h3>", frame_table(name, t[name])]
    parts.append("<h2>Risk</h2>")
    for name, title in [("risk_var", "Value at risk and expected shortfall (losses)"),
                        ("risk_contribution", "Risk contribution per pie"), ("risk_contribution_blocks", "Risk contribution per block"),
                        ("block_correlation", "Correlation of block A and block B"),
                        ("risk_correlation", "Correlation between the pies"),
                        ("risk_real_rate", "Sensitivity to the real interest rate"), ("risk_factor_betas", "Factor betas"),
                        ("currency_exposure", "Currency exposure")]:
        parts += [f"<h3>{esc(title)}</h3>", frame_table(name, t[name])]
    rolling = t["risk_rolling"]
    labels = list(dict.fromkeys(rolling["series"]))
    correlations, volatilities = [x for x in labels if x.startswith("corr")], [x for x in labels if x.startswith("vol")]
    if sorted(correlations + volatilities) != sorted(labels):
        raise public.PrivacyError(f"risk_rolling has measures of an unknown kind: {sorted(set(labels) - set(correlations + volatilities))}")
    if correlations:
        parts.append(figure(charts.rolling(rolling, correlations, "Backtest: rolling correlation", ".2f"), "backtest-corr", FRACTION))
    if volatilities:
        parts.append(figure(charts.rolling(rolling, volatilities, "Backtest: rolling volatility (annualised)", ".0%"),
                            "backtest-vol", FRACTION))
    scenarios = t["risk_scenarios"]
    columns = [c for c in scenarios.columns if c != "series"]
    row = scenarios[scenarios["series"] == PORTFOLIO_ROW]
    if row.empty:
        raise public.PrivacyError(f"risk_scenarios has no row {PORTFOLIO_ROW!r}")
    parts += ["<h2>Scenarios and stress</h2>", "<h3>Scenarios (factor model)</h3>",
              figure(charts.scenario_bars(columns, [float(row.iloc[0][c]) for c in columns], "Scenarios: the portfolio"),
                     "backtest-scenarios", FRACTION),
              frame_table("risk_scenarios", scenarios),
              "<h3>Historical stress windows</h3>",
              frame_table("risk_stress", t["risk_stress"][t["risk_stress"]["series"] != COVERAGE_ROW]),
              *([f"<p>Share of the target weights with price data at the start of each window: "
                 + ", ".join(f"{esc(c)} {esc(pct(float(v), False))}" for c, v in coverage.iloc[0].drop("series").items())
                 + ".</p>"] if not (coverage := t["risk_stress"][t["risk_stress"]["series"] == COVERAGE_ROW]).empty else []),
              "<h3>Taiwan shock</h3>", frame_table("taiwan_totals", t["taiwan_totals"])]
    return page("backtest.html", "Backtest", "\n".join(parts), data)


def gold(data: PublicData) -> str:
    t = data.tables
    intro = ("<p>Physical gold is a separate layer next to the equity portfolio (decisions D35 to D39): its market series, "
             "priced by Xetra-Gold, is analysed next to the portfolio, but it is not part of the model portfolio, the "
             "backtest or the live record. Nothing about the holding itself is published.</p>")
    if "layer_performance" not in t:
        return page("gold.html", "Gold", intro + "<p>This analysis has no separate layer yet.</p>", data)
    parts = [intro, f'<p class="notice">{esc(GOLD_NOTE)}</p>', model_source(data)]
    for layer in dict.fromkeys(t["layer_performance"]["layer"]):
        own = {n: f[f["layer"] == layer].drop(columns="layer") for n, f in t.items() if n.startswith("layer_")}
        rolling = own["layer_rolling"]
        scenarios = own["layer_scenarios"]
        parts += [f"<h2>{esc(layer)}: performance</h2>", frame_table("layer_performance", own["layer_performance"]),
                  f"<h2>{esc(layer)}: correlation with the portfolio</h2>", frame_table("layer_correlation", own["layer_correlation"]),
                  figure(charts.rolling(rolling, list(dict.fromkeys(rolling["series"])), f"{layer}: rolling correlation", ".2f"),
                         div_id("gold", layer, "rolling"), FRACTION),
                  f"<h2>{esc(layer)}: real interest rate and factors</h2>",
                  frame_table("layer_real_rate", own["layer_real_rate"]), frame_table("layer_factor_betas", own["layer_factor_betas"]),
                  f"<h2>{esc(layer)}: scenarios and stress windows</h2>",
                  figure(charts.scenario_bars(list(scenarios["scenario"]), [float(x) for x in scenarios["return"]],
                                              f"{layer}: scenarios (factor model)"), div_id("gold", layer, "scenarios"), FRACTION),
                  frame_table("layer_scenarios", scenarios), frame_table("layer_stress", own["layer_stress"])]
    return page("gold.html", "Gold", "\n".join(parts), data)


def method(data: PublicData) -> str:
    body = f"""
<h2>The live record</h2>
<p>The portfolio is measured on every calendar month-end from its inception on 31 October 2026, following the
<a href="{REPO}/blob/main/docs/measurement_rules.md">measurement rules</a>, which were committed before the first result
was known and change only under their section 8. The primary measure is the time-weighted return (TWR); the
money-weighted return (MWR) is shown next to it. The portfolio is compared with its main benchmark, with a look-through
benchmark per pie and with the model portfolio at its target weights, and reconciled with the values shown in the
Trading 212 app.</p>
<h2>The backtest</h2>
<p>Everything before 31 October 2026 is a backtest of today's selection and contains hindsight: the positions were
chosen knowing how they did. The backtest and the live record are never chained into one series. The model analysis
(performance, risk, scenarios) and the market series of gold are made by <code>portfolio run</code>.</p>
<h2>Privacy</h2>
<p>The site is built by <code>portfolio site</code> from the outputs of the measurement on the owner's computer. It
receives an allowlist of tables with returns, weights and percentages; every number and text is checked, and the
written pages are scanned once more before they are published. Amounts never leave that computer.</p>
<h2>Sources</h2>
<p>Prices: Yahoo Finance. Exchange rates: the ECB. Transactions: Trading 212 exports. Code, configuration and design:
<a href="{REPO}">the repository</a> (see <code>docs/tool_design.md</code>).</p>
"""
    return page("method.html", "Method", body, data)


def build_site(data: PublicData) -> dict[str, bytes]:
    """The files of site/, built in memory; layer 3 runs on every page before anything is returned."""
    pages = {"index.html": home(data), "live.html": live(data), "backtest.html": backtest(data), "gold.html": gold(data),
             "method.html": method(data)}
    public.scan_pages(pages)
    files = {name: text.encode("utf-8") for name, text in pages.items()}
    files["assets/style.css"] = CSS.lstrip().encode("utf-8")
    files["assets/plotly.min.js"] = get_plotlyjs().encode("utf-8")
    files[".nojekyll"] = b""  # GitHub Pages serves the files as they are
    return files
