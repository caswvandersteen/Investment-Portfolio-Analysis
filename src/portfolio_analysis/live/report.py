"""The public monthly report of the live record, docs/live/<YYYY-MM>.md (docs/tool_design.md, D5).

Privacy by construction: the report is built from a ReportData that holds
returns, weights and differences as fractions, dates and text, never values.
Every number is checked to be a plausible fraction before anything is written.
Reporting rules (section 5): no annualised figures before 12 months, no risk
measures before 6 months.
"""

import datetime as dt
from dataclasses import dataclass, field, fields

from ..config import looks_like_amount
from . import rules

MAX_FRACTION = 10.0  # a return or weight above 1000% cannot be a fraction; it would be an amount


@dataclass
class Returns:
    month: float
    ytd: float
    since_inception: float


@dataclass
class PieLine:
    pie: str
    block: str
    target: float
    weight: float
    low: float
    high: float
    benchmark: str
    benchmark_month: float
    pie_month: float | None  # rules v1.2, from 31 December 2026; None before that
    reconciliation: float


@dataclass
class ReportData:
    measurement_date: dt.date
    rules_version: str
    months_live: int
    portfolio_twr: Returns
    portfolio_mwr: Returns
    main_benchmark: Returns
    model: Returns
    main_benchmark_label: str
    pies: list[PieLine]
    block_a: float
    block_a_range: tuple[float, float]
    reconciliation_total: float
    reconciliation_cash: float
    first_measurement: bool
    recorded_at: str  # HH:MM, Amsterdam time
    reconciliation_notes: list[str] = field(default_factory=list)
    corrections: list[str] = field(default_factory=list)  # live_corrections.csv rows for this measurement date
    limitations: list[str] = field(default_factory=list)
    data_sources: list[str] = field(default_factory=list)


def _leaves(obj, path="report"):
    """Every float and string in the report data, with where it is."""
    if isinstance(obj, (float, str)):
        yield path, obj
    elif isinstance(obj, (list, tuple)):
        for i, x in enumerate(obj):
            yield from _leaves(x, f"{path}[{i}]")
    elif hasattr(obj, "__dataclass_fields__"):
        for f in fields(obj):
            yield from _leaves(getattr(obj, f.name), f"{path}.{f.name}")


def check_private(data: ReportData) -> None:
    """Stop when the report data could publish an amount: a number that cannot be a fraction, or text that looks like one."""
    for path, x in _leaves(data):
        if isinstance(x, str):
            if looks_like_amount(x):
                raise ValueError(f"{path} looks like it contains an amount or quantity: {x!r}; the public report never contains them")
        elif not abs(x) <= MAX_FRACTION:
            raise ValueError(f"{path} = {x!r} is not a fraction; the public report receives returns and weights only")


def pct(x: float, signed: bool = True, digits: int = 2) -> str:
    return f"{x:+.{digits}%}" if signed else f"{x:.{digits}%}"


def pp(x: float, digits: int = 2) -> str:
    """A difference between two percentages, in percentage points."""
    return f"{x * 100:+.{digits}f} pp"


def build(data: ReportData) -> str:
    check_private(data)
    d = data.measurement_date
    lines = [
        f"# Live record: {d:%B %Y}",
        "",
        f"Measurement date {d.isoformat()} · measurement rules v{data.rules_version} · "
        f"live record since {rules.INCEPTION.isoformat()} ({data.months_live} month{'s' if data.months_live != 1 else ''}).",
        "All figures in EUR, after costs and taxes for the portfolio. Percentages only; this report never contains amounts.",
        "",
        "## Returns",
        "",
        "| | Month | Year to date | Since inception |",
        "|---|---:|---:|---:|",
    ]
    for label, r in [("Portfolio, time-weighted (TWR)", data.portfolio_twr), (f"Main benchmark ({data.main_benchmark_label})", data.main_benchmark),
                     ("Model portfolio (target weights)", data.model)]:
        lines.append(f"| {label} | {pct(r.month)} | {pct(r.ytd)} | {pct(r.since_inception)} |")
    t, b, m = data.portfolio_twr, data.main_benchmark, data.model
    lines += [
        f"| Portfolio minus main benchmark | {pp(t.month - b.month)} | {pp(t.ytd - b.ytd)} | {pp(t.since_inception - b.since_inception)} |",
        f"| Portfolio minus model portfolio | {pp(t.month - m.month)} | {pp(t.ytd - m.ytd)} | {pp(t.since_inception - m.since_inception)} |",
        "",
        f"Money-weighted return (MWR, the personal result including the timing of deposits; never compared with a benchmark): "
        f"month {pct(data.portfolio_mwr.month)}, year to date {pct(data.portfolio_mwr.ytd)}, since inception {pct(data.portfolio_mwr.since_inception)}.",
        "",
        "Differences are simple differences in percentage points (pp). Benchmark and model returns are total returns before "
        "withholding tax and without costs; the portfolio is measured after both (rules section 4, a known asymmetry "
        "that works slightly against the portfolio).",
    ]
    if data.months_live < rules.MONTHS_BEFORE_ANNUALISED:
        lines.append(f"No annualised returns until the live record covers {rules.MONTHS_BEFORE_ANNUALISED} months (rules section 5).")
    if data.months_live < rules.MONTHS_BEFORE_RISK:
        lines.append(f"Risk measures (volatility, drawdown) follow once {rules.MONTHS_BEFORE_RISK} months of live data are available.")

    lines += ["", "## Pies", "",
              "| Pie | Block | Target weight | Weight | Deviation | Band | In band | Benchmark | Benchmark, month | Pie, month |",
              "|---|---|---:|---:|---:|---|---|---|---:|---:|"]
    for p in data.pies:
        pie_month = pct(p.pie_month) if p.pie_month is not None else "–"
        lines.append(f"| {p.pie} | {p.block} | {pct(p.target, False, 1)} | {pct(p.weight, False, 1)} | {pp(p.weight - p.target, 1)} | "
                     f"{pct(p.low, False, 1)} to {pct(p.high, False, 1)} | {'yes' if p.low <= p.weight <= p.high else '**no**'} | "
                     f"{p.benchmark} | {pct(p.benchmark_month)} | {pie_month} |")
    lo, hi = data.block_a_range
    lines += ["", f"Block A: {pct(data.block_a, False, 1)} of the portfolio (range {pct(lo, False, 0)} to {pct(hi, False, 0)}: "
                  f"{'inside' if lo <= data.block_a <= hi else '**outside**'})."]
    if any(p.pie_month is None for p in data.pies):
        lines.append(f"The return of each pie (its positions, compared with its benchmark) is defined in rules v1.2 and reported "
                     f"from the measurement date of {rules.PIE_RETURN_FROM.isoformat()}; rules v{data.rules_version} did not define it.")

    lines += ["", "## Reconciliation with the Trading 212 app", "",
              f"App values recorded at {data.recorded_at} Amsterdam time. Difference = reconstructed / recorded - 1.", "",
              "| Item | Difference | Threshold |", "|---|---:|---:|",
              f"| Total | {pct(data.reconciliation_total)} | {pct(rules.RECONCILE_TOTAL, False, 1)} |"]
    for p in data.pies:
        lines.append(f"| {p.pie} | {pct(p.reconciliation)} | {pct(rules.RECONCILE_PIE, False, 1)} |")
    cash_note = (" On the first measurement date the cash agrees by construction: opening cash is derived from it (rules section 2)."
                 if data.first_measurement else "")
    lines += [f"| Cash (difference as a share of the total) | {pct(data.reconciliation_cash)} | – |", "",
              f"A pie is reconstructed from its positions plus the cash recorded inside it, so the check per pie tests the positions; "
              f"cash is tested in the total.{cash_note}"]
    if data.reconciliation_notes:
        lines += ["", "Notes:", *[f"- {n}" for n in data.reconciliation_notes]]

    lines += ["", "## Corrections", ""]
    lines += ([f"- {x}" for x in data.corrections] if data.corrections
              else ["None for this measurement date (data/reference/live_corrections.csv, rules section 8)."])
    if data.limitations:
        lines += ["", "## Limitations", "", *[f"- {x}" for x in data.limitations]]
    if data.data_sources:
        lines += ["", "## Data", "", *[f"- {x}" for x in data.data_sources]]
    lines += ["", "The backtest (from 2019) and this live record are never chained into one series (rules section 7).", ""]
    return "\n".join(lines)
