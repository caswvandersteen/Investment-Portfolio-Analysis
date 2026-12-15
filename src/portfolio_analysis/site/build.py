"""The pages of the public site (D44), built in memory from PublicData and scanned before anything is written."""

import html

import pandas as pd
from plotly.offline import get_plotlyjs

from ..cockpit import charts
from ..live import report, rules
from . import public
from .public import FRACTION, PublicData

REPO = "https://github.com/caswvandersteen/Investment-Portfolio-Analysis"
NOTICE = ("This site is not investment advice. It shows returns, weights and percentages only, never amounts. "
          "The backtest describes how today's selection would have behaved, with hindsight; only the live record, "
          "measured from 31 October 2026 under rules fixed in advance, says something about how the portfolio is managed.")
SITE = "Thesis-driven portfolio"
NAV = [("index.html", "Home"), ("live.html", "Live record"), ("method.html", "Method")]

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
rules fixed before the first measurement. This site shows the live record, and later the backtest of today's selection
and the market series of gold, in percent.</p>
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
<p>Everything before 31 October 2026 is a backtest of today's selection and contains hindsight. The backtest and the
live record are never chained into one series.</p>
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
    pages = {"index.html": home(data), "live.html": live(data), "method.html": method(data)}
    public.scan_pages(pages)
    files = {name: text.encode("utf-8") for name, text in pages.items()}
    files["assets/style.css"] = CSS.lstrip().encode("utf-8")
    files["assets/plotly.min.js"] = get_plotlyjs().encode("utf-8")
    files[".nojekyll"] = b""  # GitHub Pages serves the files as they are
    return files
