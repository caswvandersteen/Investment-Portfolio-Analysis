"""The data of the public site and its privacy layers (D44).

Layer 1, the allowlist: the site receives only the tables and columns
listed in ALLOWED, each with the kind of number it holds. A table or
column that is not listed never reaches the site; a listed column that is
missing is an error.

Layer 2, every value: a fraction (a return, weight or share, at most 1000%
in size), an index (growth of 1 euro, between 0 and 100), a statistic (a
ratio such as Sharpe or a correlation, at most 100 in size), a date, or a
label that does not look like an amount. Counts (days, weeks) are not
allowed: a large count could not be told from an amount.

Layer 3, the pages (scan_pages): the visible text of the written HTML has
no amount, the figures hold no number outside the allowed ranges, and no
private name (value_eur, cash flows, quantities) appears anywhere.

Gathering reads only output/live/<date>/monthly.parquet and report.json,
never the files with values, so code that makes public output never
receives amounts (CLAUDE.md).
"""

import base64
import dataclasses
import datetime as dt
import html
import json
import math
import re
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

from ..config import looks_like_amount
from ..live import report, rules

FRACTION, INDEX, STATISTIC, DATE, LABEL = "fraction", "index", "statistic", "date", "label"
LIMITS = {FRACTION: report.MAX_FRACTION, INDEX: 100.0, STATISTIC: 100.0}

PERFORMANCE = {"ann_return": FRACTION, "ann_vol": FRACTION, "sharpe": STATISTIC, "sortino": STATISTIC, "max_drawdown": FRACTION}
RELATIVE = {"beta": STATISTIC, "tracking_error": FRACTION, "information_ratio": STATISTIC}
REAL_RATE = {"per +10bp (simple)": FRACTION, "t (simple)": STATISTIC, "per +10bp (market-controlled)": FRACTION,
             "t (controlled)": STATISTIC, "market beta": STATISTIC}
ANY = "*"  # every other column, whose names come from config/analysis.yaml (sub-periods, scenarios, windows, factors)

# Counts (n_weeks, days, exceedances) and the mixed risk_summary are left out on purpose.
ALLOWED: dict[str, dict[str, str]] = {
    # output/live/<latest>/monthly.parquet: the returns of every month of the live record
    "live_monthly": {"start": DATE, "end": DATE, "twr": FRACTION, "mwr": FRACTION, "main_benchmark": FRACTION, "model": FRACTION},
    # output/powerbi/: the backtest series as `portfolio run` exported them (growth of 1 euro, drawdown)
    "returns": {"date": DATE, "series": LABEL, "growth": INDEX, "drawdown": FRACTION},
    "series_groups": {"series": LABEL, "group": LABEL},
    # data/processed/model/: the backtest
    "performance_full": {"series": LABEL, "start": DATE, **PERFORMANCE, **RELATIVE},
    "performance_subperiods": {"series": LABEL, "period": LABEL, "start": DATE, **PERFORMANCE, **RELATIVE},
    "performance_pies": {"pie": LABEL, "start": DATE, **PERFORMANCE, **RELATIVE, "bench_ann_return": FRACTION},
    "real_returns": {"series": LABEL, "nominal": FRACTION, "inflation": FRACTION, "real": FRACTION},
    "real_returns_subperiods": {"series": LABEL, "period": LABEL, "nominal": FRACTION, "inflation": FRACTION, "real": FRACTION},
    "risk_var": {"window": LABEL, "confidence": FRACTION, "method": LABEL, "VaR 1d": FRACTION, "ES 1d": FRACTION,
                 "VaR 1m": FRACTION, "ES 1m": FRACTION},
    "risk_contribution": {"pie": LABEL, ANY: FRACTION},
    "risk_contribution_blocks": {"block": LABEL, ANY: FRACTION},
    "block_correlation": {"period": LABEL, "correlation": STATISTIC},
    "risk_correlation": {"pie_1": LABEL, "pie_2": LABEL, "correlation": STATISTIC},
    "risk_real_rate": {"series": LABEL, **REAL_RATE},
    "risk_factor_betas": {"pie": LABEL, ANY: STATISTIC},
    "currency_exposure": {"currency": LABEL, "listing": FRACTION, "economic": FRACTION},
    "risk_rolling": {"date": DATE, "series": LABEL, "value": STATISTIC},
    "risk_scenarios": {"series": LABEL, ANY: FRACTION},
    "risk_stress": {"series": LABEL, ANY: FRACTION},
    "taiwan_totals": {"series": LABEL, ANY: FRACTION},
    # the separate layer (gold): its market series only, never the holding (D36)
    "layer_performance": {"layer": LABEL, "period": LABEL, "start": DATE, **PERFORMANCE},
    "layer_correlation": {"layer": LABEL, "series": LABEL, "period": LABEL, "correlation": STATISTIC},
    "layer_rolling": {"date": DATE, "layer": LABEL, "series": LABEL, "value": STATISTIC},
    "layer_real_rate": {"layer": LABEL, **REAL_RATE},
    "layer_factor_betas": {"layer": LABEL, "world equity (USD)": STATISTIC, "real yield (pp)": STATISTIC, "USD": STATISTIC,
                           "commodities (USD)": STATISTIC, "R2": STATISTIC},
    "layer_scenarios": {"layer": LABEL, "scenario": LABEL, "return": FRACTION},
    "layer_stress": {"layer": LABEL, "window": LABEL, "start": DATE, "end": DATE, "return": FRACTION},
}
# Columns that may be empty: beta, tracking error and information ratio of a series against itself; the start of a
# rolling window
NULLABLE = {"performance_full": set(RELATIVE), "performance_subperiods": set(RELATIVE), "performance_pies": set(RELATIVE),
            "risk_rolling": {"value"}, "layer_rolling": {"value"}}
BACKTEST_TABLES = [t for t in ALLOWED if t not in ("live_monthly", "returns", "series_groups") and not t.startswith("layer_")]
LAYER_TABLES = [t for t in ALLOWED if t.startswith("layer_")]


class PrivacyError(Exception):
    """A value that may not be public; the site is not written."""


# Stricter than config.looks_like_amount (which the config checks and the monthly report keep): also a plain
# number of four or more digits that is not a year, a date or a run label, and a number with a word for a unit
SITE_AMOUNT_PATTERNS = [
    re.compile(r"(?<![\w.,\-/:])\d{4,}(?:[.,]\d+)?(?![\w.,\-/:]|\s*%)"),
    re.compile(r"\d[\d.,]*\s*(?:euros?|k|m|mln|million|thousand|duizend)\b", re.IGNORECASE),
    re.compile(r"\d\s\d{3}\b(?!\s*%)"),
]
YEAR = re.compile(r"(?:19|20)\d{2}")
HORIZON = re.compile(r"(?<![\d.,])\d{1,3}[dwmy]\b")  # a horizon or window (VaR 1m, vol (3m), 52w), not an amount


def looks_like_an_amount(text: str) -> bool:
    """config.looks_like_amount, plus the stricter patterns of the site."""
    if looks_like_amount(text):
        return True
    text = HORIZON.sub(" ", str(text))
    for pattern in SITE_AMOUNT_PATTERNS:
        for m in pattern.finditer(text):
            if not YEAR.fullmatch(m.group(0)):
                return True
    return False


def _check_value(where: str, kind: str, x) -> None:
    if kind in LIMITS:
        if isinstance(x, bool) or not isinstance(x, (int, float, np.integer, np.floating)):
            raise PrivacyError(f"{where}: {x!r} is not a number")
        x = float(x)
        if not math.isfinite(x):
            raise PrivacyError(f"{where}: {x!r} is not a finite number")
        if kind == INDEX and not 0 < x <= LIMITS[INDEX]:
            raise PrivacyError(f"{where} = {x!r} is not an index between 0 and {LIMITS[INDEX]:g}")
        if abs(x) > LIMITS[kind]:
            raise PrivacyError(f"{where} = {x!r} is too large for a {kind}; it could be an amount")
    elif kind == DATE:
        if not isinstance(x, (dt.date, pd.Timestamp)) and not (isinstance(x, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", x)):
            raise PrivacyError(f"{where}: {x!r} is not a date")
    elif kind == LABEL:
        if not isinstance(x, str):
            raise PrivacyError(f"{where}: {x!r} is not text")
        if looks_like_an_amount(x):
            raise PrivacyError(f"{where}: {x!r} looks like an amount")
    else:
        raise PrivacyError(f"{where}: unknown kind {kind!r}")


def select(name: str, frame: pd.DataFrame) -> pd.DataFrame:
    """Layers 1 and 2 for one table: only its allowed columns, each value checked."""
    if name not in ALLOWED:
        raise PrivacyError(f"table {name!r} is not on the allowlist of the public site")
    allowed = ALLOWED[name]
    frame = frame.reset_index() if frame.index.name in allowed else frame.reset_index(drop=True)
    named = {c: k for c, k in allowed.items() if c != ANY}
    missing = [c for c in named if c not in frame.columns]
    if missing:
        raise PrivacyError(f"table {name!r} misses the allowed columns {missing}")
    columns = {**named, **({str(c): allowed[ANY] for c in frame.columns if c not in named} if ANY in allowed else {})}
    if ANY in allowed and len(columns) == len(named):
        raise PrivacyError(f"table {name!r} has no columns besides {list(named)}")
    out = frame[list(columns)].copy()
    nullable = NULLABLE.get(name, set())
    for column, kind in columns.items():
        _check_value(f"{name} column name", LABEL, column)
        if kind in LIMITS and not pd.api.types.is_float_dtype(out[column]):
            raise PrivacyError(f"{name}.{column} holds {out[column].dtype} values, not floats; a whole number could be a count "
                               "or an amount")
        for i, x in enumerate(out[column].tolist()):
            if column in nullable and isinstance(x, float) and math.isnan(x):
                continue
            _check_value(f"{name}.{column}[{i}]", kind, x)
    return out


def _float_fields(obj, where: str) -> None:
    """Every field declared float holds a float: report.check_private skips whole numbers, so an amount stored as an
    int would otherwise pass (and be shown as a percentage)."""
    for f in dataclasses.fields(obj):
        v, at = getattr(obj, f.name), f"{where}.{f.name}"
        if f.type is float:
            if type(v) is not float:
                raise PrivacyError(f"{at} = {v!r} is not a float")
            _check_value(at, FRACTION, v)
        elif f.type == tuple[float, float]:
            for i, x in enumerate(v):
                if type(x) is not float:
                    raise PrivacyError(f"{at}[{i}] = {x!r} is not a float")
                _check_value(f"{at}[{i}]", FRACTION, x)
        elif dataclasses.is_dataclass(v):
            _float_fields(v, at)
        elif isinstance(v, list):
            for i, x in enumerate(v):
                if dataclasses.is_dataclass(x):
                    _float_fields(x, f"{at}[{i}]")


def check_report(data: report.ReportData, where: str) -> None:
    """Layer 2 for the report data: the check of the public report, every number a float fraction, every text clean."""
    try:
        report.check_private(data)
    except ValueError as exc:
        raise PrivacyError(f"{where}: {exc}") from exc
    _float_fields(data, where)
    for p in data.pies:
        for text in (p.pie, p.block, p.benchmark):
            _check_value(f"{where} pie {p.pie}", LABEL, text)
    _check_value(f"{where} main_benchmark_label", LABEL, data.main_benchmark_label)
    with_returns = [p.pie_returns is not None for p in data.pies]
    if any(with_returns) and not all(with_returns):
        raise PrivacyError(f"{where}: pie returns for some pies only; the report refuses that, so the site does too")


# ---------------------------------------------------------------------------- gathering

@dataclass
class Provenance:
    """What the numbers come from; only what changes with the data, so a rebuild of the same data is identical."""

    measurement_date: dt.date
    live_run: str | None
    download: str | None


@dataclass
class PublicData:
    """Everything the site shows, checked. No amounts by construction."""

    latest: dt.date
    monthly: pd.DataFrame  # live_monthly
    reports: dict[dt.date, report.ReportData]  # the measurements that stored their report data (report.json)
    monthly_reports: list[str]  # docs/live/<YYYY-MM>.md, oldest first
    provenance: Provenance
    tables: dict[str, pd.DataFrame] = field(default_factory=dict)  # the backtest and the layer (gather_model)
    model_run: str | None = None  # the `portfolio run` that made them
    model_download: str | None = None


def gather(live_dir: Path, docs_dir: Path, measurement_dates: list[dt.date], live_run: str | None,
           download: str | None) -> PublicData:
    """The public data from the final measurements; reads monthly.parquet and report.json only."""
    if not measurement_dates:
        raise PrivacyError("no final live measurement in output/live/; the site needs one")
    latest = measurement_dates[-1]
    monthly = select("live_monthly", pd.read_parquet(Path(live_dir) / latest.isoformat() / "monthly.parquet"))
    reports = {}
    for d in measurement_dates:
        path = Path(live_dir) / d.isoformat() / "report.json"
        if path.exists():
            data = report.from_json(path.read_text(encoding="utf-8"))
            if data.measurement_date != d:
                raise PrivacyError(f"{path} is the report data of {data.measurement_date}, not of {d}")
            check_report(data, str(path))
            reports[d] = data
    monthly_reports = sorted(p.stem for p in Path(docs_dir).glob("*.md") if re.fullmatch(r"\d{4}-\d{2}", p.stem))
    for label in [live_run or "", download or ""]:
        if not re.fullmatch(r"[\w\-]*", label):
            raise PrivacyError(f"provenance {label!r} is not a run or download name")
    return PublicData(latest, monthly, reports, monthly_reports, Provenance(latest, live_run, download))


def gather_model(tables: dict[str, pd.DataFrame], returns: pd.DataFrame, groups: dict[str, str]) -> dict[str, pd.DataFrame]:
    """The backtest and the separate layer for the site: each allowed table of `portfolio run`, checked.

    Every backtest table is required. The layer tables are taken when the analysis has a layer (all of them, or none).
    """
    out = {"returns": select("returns", returns),
           "series_groups": select("series_groups", pd.DataFrame({"series": list(groups), "group": list(groups.values())}))}
    missing = [t for t in BACKTEST_TABLES if t not in tables]
    if missing:
        raise PrivacyError(f"the model analysis misses {missing}; run `portfolio run`")
    for t in BACKTEST_TABLES:
        out[t] = select(t, tables[t])
    present = [t for t in LAYER_TABLES if t in tables and not tables[t].empty]
    if present and len(present) != len(LAYER_TABLES):
        raise PrivacyError(f"the separate layer misses {sorted(set(LAYER_TABLES) - set(present))}; run `portfolio run`")
    for t in present:
        out[t] = select(t, tables[t])
    return out


# ---------------------------------------------------------------------------- layer 3: the written pages

PRIVATE_NAMES = ["value_eur", "external_flow", "quantity", "quantities", "positions_eur", "cash_eur", "price_eur",
                 "position_weights", "weight_in_pie", "balance.xlsx", "data/raw"]
SAFE_CELL = re.compile(r'<td class="stat">[+\-]?\d{1,2}\.\d{2}</td>')  # a statistic column of the allowlist, at most 99.99
PERCENT = re.compile(r"([+\-]?\d[\d,]*(?:\.\d+)?)\s*%")
DATA_KEYS = {"x", "y", "z", "base", "customdata", "text"}  # the numbers a trace shows (not sizes or widths)
LAYOUT_KEYS = {"x", "y", "x0", "x1", "y0", "y1", "range"}  # positions of annotations and shapes, axis ranges


def _numbers(obj):
    """Every number in a part of a Plotly figure, also in its binary arrays ({"dtype": ..., "bdata": ...})."""
    if isinstance(obj, dict):
        if "bdata" in obj and "dtype" in obj:
            yield from np.frombuffer(base64.b64decode(obj["bdata"]), dtype=np.dtype(obj["dtype"])).tolist()
            return
        for v in obj.values():
            yield from _numbers(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _numbers(v)
    elif isinstance(obj, (int, float)) and not isinstance(obj, bool):
        yield obj


def _walk(obj, path=()):
    """(path, value) of every leaf of a figure, binary arrays as one leaf."""
    if isinstance(obj, dict):
        if "bdata" in obj and "dtype" in obj:
            yield path, obj
            return
        for k, v in obj.items():
            yield from _walk(v, (*path, k))
    elif isinstance(obj, list):
        for v in obj:
            yield from _walk(v, path)
    else:
        yield path, obj


def check_figure(name: str, figure_json: dict, kind: str) -> None:
    """Layer 3 for one figure: the numbers it shows within the range of its kind, and no text that looks like an amount."""
    limit = LIMITS[kind]
    layout = {k: v for k, v in figure_json.get("layout", {}).items() if k != "template"}
    for part, keys in (({"data": figure_json.get("data", [])}, DATA_KEYS), ({"layout": layout}, LAYOUT_KEYS)):
        for path, leaf in _walk(part):
            if isinstance(leaf, str):
                if path and path[-1] not in ("dtype",) and not re.fullmatch(r"\d{4}-\d{2}-\d{2}(?:T[\d:.]+)?", leaf) \
                        and looks_like_an_amount(leaf):
                    raise PrivacyError(f"figure {name}: the text {leaf!r} looks like an amount")
                continue
            if not path or path[-1] not in keys:
                continue
            for x in _numbers(leaf):
                if isinstance(x, float) and math.isnan(x):
                    continue
                if abs(x) > limit:
                    raise PrivacyError(f"figure {name}: the number {x!r} is outside the range of a {kind}; it could be an amount")


def visible_text(page: str) -> str:
    page = re.sub(r"<script\b.*?</script>", " ", page, flags=re.S | re.I)
    page = re.sub(r"<style\b.*?</style>", " ", page, flags=re.S | re.I)
    page = SAFE_CELL.sub(" ", page)
    return html.unescape(re.sub(r"<[^>]+>", "\n", page))


def scan_pages(pages: dict[str, str]) -> None:
    """Layer 3: no amount in the visible text, no percentage beyond a fraction's range, no private name anywhere."""
    for name, page in pages.items():
        for line in visible_text(page).splitlines():
            if line.strip() and looks_like_an_amount(line):
                raise PrivacyError(f"{name}: the text {line.strip()!r} looks like an amount")
            for m in PERCENT.finditer(line):
                if abs(float(m.group(1).replace(",", ""))) > LIMITS[FRACTION] * 100:
                    raise PrivacyError(f"{name}: {m.group(0)!r} is beyond the range of a fraction; it could be an amount")
        lowered = page.lower()
        for private in PRIVATE_NAMES:
            if private.lower() in lowered:
                raise PrivacyError(f"{name}: contains {private!r}, a name of private data")


def figure_json(fig) -> dict:
    return json.loads(fig.to_json())
