"""The public monthly report of the live record, docs/live/<YYYY-MM>.md (docs/tool_design.md, D5).

Privacy by construction: the report is built from a ReportData that holds
returns, weights and differences as fractions, dates and text, never values.
Every number is checked to be a plausible fraction before anything is written.
Reporting rules (section 5): no annualised figures before 12 months, no risk
measures before 6 months.
"""

import datetime as dt
import json
from dataclasses import asdict, dataclass, field, fields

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
    reconciliation: float
    # Rules v1.2, from 31 December 2026 (None before that): the return of the pie's positions and of its
    # benchmark for the month, year to date and since rules.PIE_INCEPTION (section 5, D34)
    pie_returns: Returns | None = None
    benchmark_returns: Returns | None = None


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
    pie_months: int = 0  # months of pie returns since rules.PIE_INCEPTION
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


def to_json(data: ReportData) -> str:
    """The report data as JSON, for output/live/<date>/report.json: what the cockpit reads (D42)."""
    plain = asdict(data)
    plain["measurement_date"] = data.measurement_date.isoformat()
    return json.dumps(plain, indent=2, allow_nan=False)


def from_json(text: str) -> ReportData:
    """The inverse of to_json; a missing or unknown field is an error."""
    plain = json.loads(text)

    def exact(obj: dict, cls) -> dict:
        names = {f.name for f in fields(cls)}
        if set(obj) != names:
            raise ValueError(f"report.json: {cls.__name__} has fields {sorted(set(obj))}, expected {sorted(names)}")
        return obj

    def returns(x):
        return None if x is None else Returns(**exact(x, Returns))

    exact(plain, ReportData)
    for p in plain["pies"]:
        exact(p, PieLine)

    plain["measurement_date"] = dt.date.fromisoformat(plain["measurement_date"])
    for key in ("portfolio_twr", "portfolio_mwr", "main_benchmark", "model"):
        plain[key] = returns(plain[key])
    plain["pies"] = [PieLine(**{**p, "pie_returns": returns(p["pie_returns"]), "benchmark_returns": returns(p["benchmark_returns"])})
                     for p in plain["pies"]]
    plain["block_a_range"] = tuple(plain["block_a_range"])
    return ReportData(**plain)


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

    with_returns = [p.pie_returns is not None and p.benchmark_returns is not None for p in data.pies]
    if any(with_returns) and not all(with_returns):
        raise ValueError("pie returns are given for some pies only")
    lines += _pies(data) if all(with_returns) else _pies_before_rules_1_2(data)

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


def _block_a(data: ReportData) -> list[str]:
    lo, hi = data.block_a_range
    return ["", f"Block A: {pct(data.block_a, False, 1)} of the portfolio (range {pct(lo, False, 0)} to {pct(hi, False, 0)}: "
                f"{'inside' if lo <= data.block_a <= hi else '**outside**'})."]


def _weight_cells(p: PieLine) -> str:
    return (f"| {p.pie} | {p.block} | {pct(p.target, False, 1)} | {pct(p.weight, False, 1)} | {pp(p.weight - p.target, 1)} | "
            f"{pct(p.low, False, 1)} to {pct(p.high, False, 1)} | {'yes' if p.low <= p.weight <= p.high else '**no**'} |")


def _pies_before_rules_1_2(data: ReportData) -> list[str]:
    """Measurement dates before 31 December 2026: the layout of the report of November 2026, unchanged."""
    lines = ["", "## Pies", "",
             "| Pie | Block | Target weight | Weight | Deviation | Band | In band | Benchmark | Benchmark, month | Pie, month |",
             "|---|---|---:|---:|---:|---|---|---|---:|---:|"]
    lines += [f"{_weight_cells(p)} {p.benchmark} | {pct(p.benchmark_month)} | – |" for p in data.pies]
    lines += _block_a(data)
    lines.append(f"The return of each pie (its positions, compared with its benchmark) is defined in rules v1.2 and reported "
                 f"from the measurement date of {rules.PIE_RETURN_FROM.isoformat()}; rules v{data.rules_version} did not define it.")
    return lines


def _pies(data: ReportData) -> list[str]:
    """From 31 December 2026 (rules v1.2): weights and bands, then the returns of each pie and its benchmark (D34)."""
    since = rules.PIE_INCEPTION.isoformat()
    lines = ["", "## Pies", "",
             "| Pie | Block | Target weight | Weight | Deviation | Band | In band |",
             "|---|---|---:|---:|---:|---|---|"]
    lines += [_weight_cells(p) for p in data.pies]
    lines += _block_a(data)
    lines += ["", "### Pie returns", "",
              f"| Pie | Benchmark | Pie, month | Benchmark, month | Pie, year to date | Benchmark, year to date | "
              f"Pie, since {since} | Benchmark, since {since} | Pie minus benchmark, since {since} |",
              "|---|---|---:|---:|---:|---:|---:|---:|---:|"]
    for p in data.pies:
        r, b = p.pie_returns, p.benchmark_returns
        lines.append(f"| {p.pie} | {p.benchmark} | {pct(r.month)} | {pct(b.month)} | {pct(r.ytd)} | {pct(b.ytd)} | "
                     f"{pct(r.since_inception)} | {pct(b.since_inception)} | {pp(r.since_inception - b.since_inception)} |")
    lines += ["", f"The return of a pie is that of its positions, without the cash inside the pie, compared with its look-through "
                  f"benchmark rebalanced monthly (rules section 4.1, version 1.2). Version 1.2 applies from December 2026, so the "
                  f"pie returns start on {since}, a month after the portfolio; year to date also starts there in 2026. "
                  f"Differences are in percentage points."]
    if data.pie_months < rules.MONTHS_BEFORE_ANNUALISED:
        lines.append(f"No annualised pie returns until they cover {rules.MONTHS_BEFORE_ANNUALISED} months (rules section 5).")
    return lines
