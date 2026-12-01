"""Portfolio configuration: loading config/ (instruments, portfolio versions, analysis settings).

The files in config/ are the single source of the portfolio (docs/tool_design.md,
D1). This module reads them and turns them into tables; it reports structural
problems (a file that cannot be read, unknown or missing columns and keys,
values of the wrong type) as a ConfigError. The checks on content (weights
sum to 1, valid ISINs, ...) are in check.py.

The constants at the end of this file describe the workbook layout. They are
used by the notebooks and by the one-off migration and are removed in build
step 5.
"""

import csv
import datetime as dt
import io
import re
from dataclasses import dataclass
from pathlib import Path

import pandas as pd
import yaml

TRADING_DAYS = 252
WEEKS = 52
TOLERANCE = 1e-9

LIVE_INCEPTION = dt.date(2026, 10, 31)  # docs/measurement_rules.md, section 1

ECON_COLUMNS = ["econ_usd", "econ_eur", "econ_gbp", "econ_chf", "econ_cad", "econ_other_dm", "econ_em"]

# Column headers of the currency split in the workbook; the main currency of a holding uses these labels
ECON_WORKBOOK_LABELS = {
    "econ_usd": "USD", "econ_eur": "EUR", "econ_gbp": "GBP", "econ_chf": "CHF",
    "econ_cad": "CAD", "econ_other_dm": "Overig ontw.", "econ_em": "Opkomend",
}

INSTRUMENT_COLUMNS = [
    # identity
    "instrument_id", "isin", "name", "instrument_role",
    # classification
    "asset_class", "instrument_type", "category", "model", "country", "exchange", "listing_currency",
    "ter", "replication", "distribution",
    # pricing
    "price_source", "price_symbol", "price_currency", "series_type", "proxy_symbol", "proxy_currency",
    # live valuation: the listing actually held, when the price series above is another listing (build step 3)
    "live_symbol", "live_currency",
    # economic currency split
    *ECON_COLUMNS,
    # scenarios
    "taiwan_blockade", "taiwan_invasion", "taiwan_source",
    # other attributes
    "dividend_yield", "score", "rating", "rationale", "note",
    # prepared for other asset classes (empty for now)
    "unit", "custody", "in_financial_system", "jurisdiction",
]
INSTRUMENT_NUMERIC = ["ter", *ECON_COLUMNS, "taiwan_blockade", "taiwan_invasion", "dividend_yield", "score"]

RULE_KEYS = ["pie_band_relative", "block_a_range", "max_position_multiple", "min_position_weight"]

NUMBER = re.compile(r"^-?\d+(\.\d+)?([eE][-+]?\d+)?$")  # a plain decimal number: no spaces, nan, inf or underscores

# Column names that suggest quantities or amounts; config/ is public and may never contain them
PRIVATE_WORDS = ["quantit", "qty", "amount", "value", "bedrag", "aantal", "deposit", "storting", "balance", "shares", "cash"]


class ConfigError(Exception):
    """A config file that cannot be loaded; carries every problem found as (location, message)."""

    def __init__(self, problems: list[tuple[str, str]]):
        self.problems = problems
        super().__init__("; ".join(f"{loc}: {msg}" for loc, msg in problems))


def looks_private(name: str) -> bool:
    return any(word in name.lower() for word in PRIVATE_WORDS)


# Free text in public files and reports: a number next to a currency, a number of shares, a number with
# thousands separators, or a number with two decimals that is not a percentage looks like an amount
AMOUNT_PATTERNS = [
    re.compile(r"[€$£]\s*\d"),
    re.compile(r"\d[\d.,]*\s*(?:EUR|USD|GBP|GBX|CHF|CAD|SEK|euro)\b", re.IGNORECASE),
    re.compile(r"\b(?:EUR|USD|GBP|GBX|CHF|CAD|SEK|euro)\s*\d", re.IGNORECASE),
    re.compile(r"\b\d+(?:[.,]\d+)?\s*(?:shares|aandelen|stuks|units)\b", re.IGNORECASE),
    re.compile(r"\b\d{1,3}(?:[.,]\d{3})+(?:[.,]\d+)?\b(?!\s*%)"),
    re.compile(r"\b\d+[.,]\d{2}\b(?!\s*%)"),
]


def looks_like_amount(text: str) -> bool:
    return any(p.search(str(text)) for p in AMOUNT_PATTERNS)


def _unknown_name(location: str, kind: str, name: str) -> tuple[str, str]:
    if looks_private(str(name)):
        return location, f"{kind} {name!r} looks like a quantity or amount; config/ is public and may never contain them"
    return location, f"unknown {kind} {name!r}"


# ---------------------------------------------------------------------------- instruments.csv

def read_instruments(path: Path) -> pd.DataFrame:
    """config/instruments.csv as a table: text columns as str, numeric columns as float64.

    Numbers are parsed with float(), which reads back exactly what repr() wrote.
    Each row keeps its line number in the file in the column `line`.
    """
    loc = path.name
    raw = path.read_bytes()
    if raw.startswith(b"\xef\xbb\xbf"):
        raise ConfigError([(loc, "file starts with a byte-order mark: it was probably saved in Excel; edit it in VS Code only")])
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ConfigError([(loc, f"not UTF-8 ({exc}); edit the file in VS Code only")]) from None
    rows = list(csv.reader(io.StringIO(text, newline="")))
    if not rows:
        raise ConfigError([(loc, "file is empty")])
    header = rows[0]
    if len(header) == 1 and ";" in header[0]:
        raise ConfigError([(loc, "file is semicolon-separated: it was probably saved in Dutch Excel, which also damages numbers. Restore it from Git; never repair it")])

    problems = []
    for name in header:
        if name not in INSTRUMENT_COLUMNS:
            problems.append(_unknown_name(loc, "column", name))
    for name in INSTRUMENT_COLUMNS:
        if name not in header:
            problems.append((loc, f"missing column {name!r}"))
    duplicated = sorted({n for n in header if header.count(n) > 1})
    if duplicated:
        problems.append((loc, f"duplicate columns {duplicated}"))
    for i, row in enumerate(rows[1:], start=2):
        if not row:
            problems.append((f"{loc} line {i}", "is empty; remove the blank line"))
        elif len(row) != len(header):
            problems.append((f"{loc} line {i}", f"has {len(row)} fields, the header has {len(header)}"))
    if problems:
        raise ConfigError(problems)

    table = pd.DataFrame(rows[1:], columns=header, dtype="str")
    table = table.replace("", pd.NA)
    for col in INSTRUMENT_NUMERIC:
        values = []
        for line, cell in zip(range(2, len(table) + 2), table[col]):
            if pd.isna(cell):
                values.append(float("nan"))
                continue
            if NUMBER.match(cell):
                values.append(float(cell))
            else:
                problems.append((f"{loc} line {line}", f"{col} {cell!r} is not a number (use a decimal point, no spaces)"))
                values.append(float("nan"))
        table[col] = pd.Series(values, index=table.index, dtype="float64")
    if problems:
        raise ConfigError(problems)

    table = table[INSTRUMENT_COLUMNS].astype({c: "str" for c in INSTRUMENT_COLUMNS if c not in INSTRUMENT_NUMERIC})
    table.insert(0, "line", range(2, len(table) + 2))
    return table


# ---------------------------------------------------------------------------- portfolio.yaml

@dataclass(frozen=True)
class Pie:
    name: str
    target_weight: float
    benchmark: dict[str, float]
    holdings: dict[str, float]  # instrument_id -> weight in the pie


@dataclass(frozen=True)
class PortfolioVersion:
    version: int
    valid_from: dt.date
    reason: str
    blocks: dict[str, list[str]]
    rules: dict
    pies: dict[str, Pie]

    def block_of(self) -> dict[str, str]:
        return {pie: block for block, pies in self.blocks.items() for pie in pies}


@dataclass(frozen=True)
class Portfolio:
    main_benchmark: dict[str, float]
    versions: list[PortfolioVersion]

    @property
    def latest(self) -> PortfolioVersion:
        return self.versions[-1]

    def version_on(self, date: dt.date) -> PortfolioVersion:
        """The version whose weights apply after the close of `date`."""
        valid = [v for v in self.versions if v.valid_from <= date]
        if not valid:
            raise ValueError(f"No portfolio version is valid on {date}")
        return valid[-1]


class _StrictLoader(yaml.SafeLoader):
    """SafeLoader that refuses a key that appears twice in one mapping (PyYAML would keep the last one)."""


def _construct_mapping(loader, node, deep=False):
    seen = set()
    for key_node, _ in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in seen:
            raise yaml.constructor.ConstructorError(None, None, f"duplicate key {key!r}", key_node.start_mark)
        seen.add(key)
    return loader.construct_mapping(node, deep=deep)


_StrictLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _construct_mapping)


def _load_yaml(path: Path):
    try:
        text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise ConfigError([(path.name, f"not UTF-8 ({exc})")]) from None
    try:
        return yaml.load(text, Loader=_StrictLoader)
    except yaml.YAMLError as exc:
        raise ConfigError([(path.name, f"invalid YAML: {exc}")]) from None


def _not_a_number(value) -> str:
    """Message for a value that should be a number; explains the YAML 1.1 pitfall of 1e-09."""
    if isinstance(value, str) and NUMBER.match(value.strip()):
        return f"{value!r} is read as text, not a number; write it with a decimal point, for example 1.0e-09"
    return f"{value!r} is not a number"


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _keys(d: dict, required: list[str], loc: str, problems: list, optional: tuple = ()) -> None:
    for key in d:
        if key not in required and key not in optional:
            problems.append(_unknown_name(loc, "key", key))
    for key in required:
        if key not in d:
            problems.append((loc, f"missing key {key!r}"))


def _weights(value, loc: str, problems: list) -> dict[str, float]:
    """A mapping of instrument id or name to a number; ids must be text (quote tickers such as ON or NO)."""
    if not isinstance(value, dict) or not value:
        problems.append((loc, "must be a non-empty mapping of name: weight"))
        return {}
    out = {}
    for key, weight in value.items():
        if not isinstance(key, str):
            problems.append((loc, f"key {key!r} is read as {type(key).__name__}, not text; put it in quotes"))
            continue
        if not _is_number(weight):
            problems.append((f"{loc}.{key}", f"weight {_not_a_number(weight)}"))
            continue
        out[key] = float(weight)
    return out


def _date(value, loc: str, problems: list):
    if isinstance(value, dt.date) and not isinstance(value, dt.datetime):
        return value
    problems.append((loc, f"{value!r} is not a date (write it as YYYY-MM-DD)"))
    return None


def read_portfolio(path: Path) -> Portfolio:
    loc = path.name
    data = _load_yaml(path)
    problems: list[tuple[str, str]] = []
    if not isinstance(data, dict):
        raise ConfigError([(loc, "must be a mapping with main_benchmark and versions")])
    _keys(data, ["main_benchmark", "versions"], loc, problems)
    main_benchmark = _weights(data.get("main_benchmark"), f"{loc} main_benchmark", problems)

    versions = []
    raw_versions = data.get("versions")
    if not isinstance(raw_versions, list) or not raw_versions:
        problems.append((loc, "versions must be a non-empty list"))
        raw_versions = []
    for i, v in enumerate(raw_versions, start=1):
        vloc = f"{loc} versions[{i}]"
        if not isinstance(v, dict):
            problems.append((vloc, "must be a mapping"))
            continue
        _keys(v, ["version", "valid_from", "reason", "blocks", "rules", "pies"], vloc, problems)
        number = v.get("version")
        if not isinstance(number, int) or isinstance(number, bool):
            problems.append((vloc, f"version {number!r} is not a whole number"))
        vloc = f"{loc} version {number}"
        valid_from = _date(v.get("valid_from"), f"{vloc} valid_from", problems)
        reason = v.get("reason")
        if reason is not None and not isinstance(reason, str):
            problems.append((f"{vloc} reason", "must be text"))

        blocks = {}
        if not isinstance(v.get("blocks"), dict):
            problems.append((f"{vloc} blocks", "must be a mapping of block: [pies]"))
        else:
            for block, pies in v["blocks"].items():
                if not isinstance(pies, list) or not all(isinstance(p, str) for p in pies):
                    problems.append((f"{vloc} blocks.{block}", "must be a list of pie names"))
                else:
                    blocks[str(block)] = pies

        rules = {}
        if not isinstance(v.get("rules"), dict):
            problems.append((f"{vloc} rules", "must be a mapping"))
        else:
            _keys(v["rules"], RULE_KEYS, f"{vloc} rules", problems)
            for key, value in v["rules"].items():
                if key == "block_a_range":
                    if not (isinstance(value, list) and len(value) == 2 and all(_is_number(x) for x in value)):
                        problems.append((f"{vloc} rules.{key}", "must be [minimum, maximum]"))
                        continue
                    rules[key] = (float(value[0]), float(value[1]))
                elif key in RULE_KEYS:
                    if not _is_number(value):
                        problems.append((f"{vloc} rules.{key}", _not_a_number(value)))
                        continue
                    rules[key] = float(value)

        pies = {}
        if not isinstance(v.get("pies"), dict) or not v.get("pies"):
            problems.append((f"{vloc} pies", "must be a non-empty mapping"))
        else:
            for name, p in v["pies"].items():
                ploc = f"{vloc} pie {name}"
                if not isinstance(p, dict):
                    problems.append((ploc, "must be a mapping"))
                    continue
                _keys(p, ["target_weight", "benchmark", "holdings"], ploc, problems)
                target = p.get("target_weight")
                if not _is_number(target):
                    problems.append((f"{ploc} target_weight", _not_a_number(target)))
                    target = float("nan")
                pies[str(name)] = Pie(
                    name=str(name),
                    target_weight=float(target),
                    benchmark=_weights(p.get("benchmark"), f"{ploc} benchmark", problems),
                    holdings=_weights(p.get("holdings"), f"{ploc} holdings", problems),
                )
        versions.append(PortfolioVersion(number, valid_from, reason, blocks, rules, pies))
    if problems:
        raise ConfigError(problems)
    return Portfolio(main_benchmark, versions)


# ---------------------------------------------------------------------------- analysis.yaml

# Expected form of analysis.yaml: section -> key -> type
ANALYSIS_SCHEMA = {
    "backtest": {"start": "date"},
    "subperiods": "windows",
    "stress_windows": "windows",
    "data_checks": {"max_fill_days": "int", "jump_threshold": "number", "spike_threshold": "number", "spike_reversal_share": "number",
                    "max_stale_days": "int", "hicp_max_stale_months": "int", "review_return_tolerance": "number"},
    "checks": {"tolerance": "number"},
    "var": {
        "month_days": "int", "confidence": "numbers", "recent_days": "int", "n_simulations": "int", "seed": "int",
        "rolling_window_days": "int", "ewma_lambda": "number", "ewma_seed_days": "int", "backtest_confidence": "number",
    },
    "rolling": {"correlation_weeks": "int", "volatility_days": "int"},
    "scenarios": "worlds",
    "taiwan": {"usd_move": "number"},
    "drivers": {"pies": "texts", "map": "text_map"},
    "display": {
        "econ_labels": "text_map", "pie_benchmark_labels": "text_map", "country_names": "text_map",
        "coverage_dates": "dates", "full_period_label": "text",
    },
}


def _typed(value, kind: str, loc: str, problems: list):
    if kind == "date":
        return _date(value, loc, problems)
    if kind == "int":
        if isinstance(value, int) and not isinstance(value, bool):
            return value
        problems.append((loc, f"{value!r} is not a whole number"))
    elif kind == "number":
        if _is_number(value):
            return float(value)
        problems.append((loc, _not_a_number(value)))
    elif kind == "text":
        if isinstance(value, str):
            return value
        problems.append((loc, f"{value!r} is not text"))
    elif kind in ("numbers", "texts", "dates"):
        item = {"numbers": "number", "texts": "text", "dates": "date"}[kind]
        if isinstance(value, list) and value:
            return [_typed(x, item, loc, problems) for x in value]
        problems.append((loc, "must be a non-empty list"))
    elif kind == "text_map":
        if isinstance(value, dict) and value:
            return {_typed(k, "text", f"{loc} key", problems): _typed(v, "text", f"{loc}.{k}", problems) for k, v in value.items()}
        problems.append((loc, "must be a non-empty mapping"))
    elif kind == "windows":
        if isinstance(value, dict) and value:
            out = {}
            for k, w in value.items():
                if not isinstance(k, str):
                    problems.append((loc, f"label {k!r} is not text; put it in quotes"))
                elif not (isinstance(w, list) and len(w) == 2):
                    problems.append((f"{loc}.{k}", "must be [start, end]"))
                else:
                    out[k] = (_date(w[0], f"{loc}.{k}", problems), _date(w[1], f"{loc}.{k}", problems))
            return out
        problems.append((loc, "must be a non-empty mapping of label: [start, end]"))
    elif kind == "worlds":
        if isinstance(value, dict) and value:
            return {str(k): _weights(v, f"{loc}.{k}", problems) for k, v in value.items()}
        problems.append((loc, "must be a non-empty mapping of world: {factor: move}"))
    return None


def read_analysis(path: Path) -> dict:
    """config/analysis.yaml as a dict, with dates as datetime.date and windows as (start, end)."""
    loc = path.name
    data = _load_yaml(path)
    if not isinstance(data, dict):
        raise ConfigError([(loc, "must be a mapping")])
    problems: list[tuple[str, str]] = []
    _keys(data, list(ANALYSIS_SCHEMA), loc, problems)
    out = {}
    for section, schema in ANALYSIS_SCHEMA.items():
        if section not in data:
            continue
        sloc = f"{loc} {section}"
        if isinstance(schema, str):
            out[section] = _typed(data[section], schema, sloc, problems)
            continue
        if not isinstance(data[section], dict):
            problems.append((sloc, "must be a mapping"))
            continue
        _keys(data[section], list(schema), sloc, problems)
        out[section] = {key: _typed(data[section][key], kind, f"{sloc}.{key}", problems)
                        for key, kind in schema.items() if key in data[section]}
    if problems:
        raise ConfigError(problems)
    return out


# ---------------------------------------------------------------------------- derived tables

@dataclass(frozen=True)
class Config:
    instruments: pd.DataFrame
    portfolio: Portfolio
    analysis: dict


def load_config(config_dir: Path) -> Config:
    """All three config files; raises ConfigError with the problems of every file that fails."""
    problems, parts = [], {}
    for key, name, reader in [
        ("instruments", "instruments.csv", read_instruments),
        ("portfolio", "portfolio.yaml", read_portfolio),
        ("analysis", "analysis.yaml", read_analysis),
    ]:
        path = Path(config_dir) / name
        if not path.exists():
            problems.append((name, f"file not found: {path}"))
            continue
        try:
            parts[key] = reader(path)
        except ConfigError as exc:
            problems += exc.problems
    if problems:
        raise ConfigError(problems)
    return Config(**parts)


def build_holdings(instruments: pd.DataFrame, version: PortfolioVersion) -> pd.DataFrame:
    """The holdings of one portfolio version, in the layout of notebook 01 (data/processed/holdings.parquet).

    Weight in the portfolio = target weight of the pie x weight in the pie, as in
    the workbook. The main currency is the largest share of the currency split
    (the first one on a tie, like MATCH in the workbook). The workbook sheet name
    (`pie_sheet`) is not part of the configuration.
    """
    attrs = instruments.set_index("instrument_id")
    block_of = version.block_of()
    rows = []
    for pie in version.pies.values():
        for instrument_id, weight in pie.holdings.items():
            rows.append({"ticker": instrument_id, "weight_in_pie": weight, "pie": pie.name,
                         "target_weight": pie.target_weight, "block": block_of.get(pie.name)})
    frame = pd.DataFrame(rows)
    a = attrs.loc[frame["ticker"]].reset_index(drop=True)

    econ = a[ECON_COLUMNS]
    out = pd.DataFrame({
        "ticker": frame["ticker"].astype("str"),
        "name": a["name"],
        "isin": a["isin"],
        "asset_type": a["instrument_type"],
        "category": a["category"],
        "model": a["model"],
        "weight_in_pie": frame["weight_in_pie"].astype("float64"),
        "weight_in_portfolio": (frame["weight_in_pie"] * frame["target_weight"]).astype("float64"),
        "country": a["country"],
        "exchange": a["exchange"],
        "listing_currency": a["listing_currency"],
        "ter": a["ter"],
        "replication": a["replication"],
        "distribution": a["distribution"],
        **{col: a[col] for col in ECON_COLUMNS},
        "econ_check": pd.Series(["OK" if abs(s - 1) < 0.001 else "≠ 100%" for s in econ.sum(axis=1)], dtype="str"),
        "main_currency": econ.idxmax(axis=1).map(ECON_WORKBOOK_LABELS).astype("str"),
        "dividend_yield": a["dividend_yield"],
        "score": a["score"],
        "rating": a["rating"],
        "role": a["rationale"],
        "pie": frame["pie"].astype("str"),
        "block": frame["block"].astype("str"),
    })
    return out


def ecb_currencies(instruments: pd.DataFrame) -> list[str]:
    """ECB currencies needed to convert every price, proxy and live series to EUR (GBp is quoted in GBP)."""
    currencies = set()
    for column in ["price_currency", "proxy_currency", "live_currency"]:
        currencies |= set(instruments[column].dropna())
    currencies = {"GBP" if c == "GBp" else c for c in currencies} - {"EUR"}
    return sorted(currencies)


# ---------------------------------------------------------------------------- workbook layout (legacy)
# Used by the notebooks and scripts/migrate_workbook.py; removed in build step 5.

PIE_SHEETS = [
    "1) Kwaliteit",
    "2) Thematisch",
    "3) AI Boom",
    "4) Energie",
    "5) Mijnbouw",
    "6) Multipolaire Wereldorde",
]

BLOCKS = {
    "A": ["Kwaliteit", "Thematisch", "AI Boom"],
    "B": ["Energie", "Mijnbouw", "Multipolaire Wereldorde"],
}

CATEGORY_COLUMNS = {"Thema": "category", "Ketenlaag": "category", "Regio": "category"}

COLUMN_NAMES = {
    "Ticker": "ticker",
    "Naam": "name",
    "ISIN": "isin",
    "Type": "asset_type",
    "Model": "model",
    "Weging pie": "weight_in_pie",
    "Weging portf.": "weight_in_portfolio",
    "Land": "country",
    "Beurs": "exchange",
    "Not. valuta": "listing_currency",
    "TER": "ter",
    "Replicatie": "replication",
    "Uitkering": "distribution",
    "USD": "econ_usd",
    "EUR": "econ_eur",
    "GBP": "econ_gbp",
    "CHF": "econ_chf",
    "CAD": "econ_cad",
    "Overig ontw.": "econ_other_dm",
    "Opkomend": "econ_em",
    "Controle valuta": "econ_check",
    "Hoofdvaluta": "main_currency",
    "Div. rendement": "dividend_yield",
    "Cijfer": "score",
    "Rating": "rating",
    "Rol: waarom deze positie": "role",
}

NUMERIC_COLUMNS = ["weight_in_pie", "weight_in_portfolio", "ter", *ECON_COLUMNS, "dividend_yield", "score"]
