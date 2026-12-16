"""The checks behind `portfolio check`: is the configuration in config/ complete and consistent?

Every problem is reported, not only the first one. A finding has a level:
ERROR (the configuration cannot be used), WARN (it can be used, but breaks a
portfolio rule or looks unintended) or INFO (for information).

Without network the checks cover the three config files and
data/reference/price_overrides.csv. With online=True every price and proxy
symbol is also looked up on Yahoo: does it exist, does its currency match, and
from which date does it have data.
"""

import datetime as dt
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import pandas as pd

from .config import (
    ECON_COLUMNS,
    LIVE_INCEPTION,
    METAL_ECON_COLUMNS,
    NUMBER,
    Config,
    ConfigError,
    PortfolioVersion,
    build_holdings,
    load_config,
    looks_like_amount,
)

ROLES = {"holding", "benchmark", "separate_layer"}  # a proxy is not a row of its own: proxy_symbol and proxy_currency on the row it stands in for
ASSET_CLASSES = {"equity", "fund", "precious_metal"}  # silver, bitcoin, bonds and cash are prepared in the schema, not built yet
TYPE_CLASS = {"Aandeel": "equity", "ETF": "fund", "Edelmetaal": "precious_metal"}  # instrument_type (workbook Type) -> asset_class
LAYER_CLASSES = {"precious_metal"}  # the asset classes of the separate layer (D35); only they have that role
UNITS = {"precious_metal": {"gram"}}  # the unit a price is quoted per; empty for the other classes
PRICE_SOURCES = {"yahoo"}
SERIES_TYPES = {"listing", "alt_listing"}
TAIWAN_SOURCES = {"explicit", "default_v1"}
TAIWAN_DEFAULT_V1 = (-0.06, -0.12)  # the notebook default of version 1, written out per position
PREPARED_COLUMNS = ["custody", "in_financial_system", "jurisdiction"]  # per product, kept locally (D36, D38)
LAYER_EMPTY_COLUMNS = ["isin", "proxy_symbol", "taiwan_blockade", "taiwan_invasion", "taiwan_source", "dividend_yield", "score", "rating"]
HOLDING_TEXT_COLUMNS = ["name", "instrument_type", "category", "model", "country", "exchange", "listing_currency", "rating", "rationale"]
SCENARIO_FACTORS = {"world equity (USD)", "real yield (pp)", "USD", "commodities (USD)"}
CURRENCY = re.compile(r"^(?:[A-Z]{3}|GBp)$")
ISIN = re.compile(r"^[A-Z]{2}[A-Z0-9]{9}[0-9]$")
POLICY_SLACK = 1e-6  # the workbook compares rule limits with this margin
START_GRACE = dt.timedelta(days=7)  # data that starts in the first week of the backtest (holidays) is not reported as late

# Fixed by docs/measurement_rules.md (unchanged since v1.1). Changing them is a method change: it needs a new version of
# the rules (section 8) and a change here, never only a change in config/.
MEASUREMENT_RULES_VERSION = "1.2"
RULES_MAIN_BENCHMARK = {"IWDA": 0.50, "CMOD": 0.35, "EIMI": 0.15}  # section 4.1
RULES_PIE_BENCHMARKS = {  # section 4.1
    "Kwaliteit": {"IWQU": 1.0},
    "Thematisch": {"IWDA": 1.0},
    "AI Boom": {"AIQU": 1.0},
    "Energie": {"WNRG": 0.70, "NUCL": 0.30},
    "Mijnbouw": {"GDX": 0.65, "COPX": 0.35},
    "Multipolaire Wereldorde": {"EIMI": 1.0},
}
RULES_DATA_CHECKS = {"jump_threshold": 0.40, "spike_threshold": 0.15, "spike_reversal_share": 0.5}  # section 2
RULES_BANDS = {"pie_band_relative": 0.2, "block_a_range": [0.45, 0.55]}  # section 4.3: DCA bands, copied unchanged from the workbook


@dataclass(frozen=True)
class Finding:
    level: str  # ERROR, WARN or INFO
    location: str
    message: str


@dataclass
class CheckResult:
    findings: list[Finding]
    config: Config | None
    symbols: pd.DataFrame | None = None  # online only: one row per Yahoo symbol

    @property
    def errors(self) -> list[Finding]:
        return [f for f in self.findings if f.level == "ERROR"]

    @property
    def warnings(self) -> list[Finding]:
        return [f for f in self.findings if f.level == "WARN"]


def isin_check_digit(isin: str) -> int:
    """The check digit of an ISIN (Luhn algorithm on the digits, letters A=10 ... Z=35)."""
    digits = "".join(str(int(ch, 36)) for ch in isin[:11])
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch)
        if i % 2 == 0:
            d *= 2
            d = d - 9 if d > 9 else d
        total += d
    return (10 - total % 10) % 10


def isin_problem(isin: str) -> str | None:
    if not ISIN.match(isin):
        return f"ISIN {isin!r} does not have the form of an ISIN (2 letters, 9 letters or digits, 1 digit)"
    expected = isin_check_digit(isin)
    if expected != int(isin[-1]):
        return f"ISIN {isin} has an invalid check digit (expected {expected}, found {isin[-1]})"
    return None


class Collector:
    """Collects findings; shared by `portfolio check` and the pipeline stages."""

    def __init__(self):
        self.findings: list[Finding] = []

    def error(self, location: str, message: str) -> None:
        self.findings.append(Finding("ERROR", location, message))

    def warn(self, location: str, message: str) -> None:
        self.findings.append(Finding("WARN", location, message))

    def info(self, location: str, message: str) -> None:
        self.findings.append(Finding("INFO", location, message))


def _row_loc(row) -> str:
    return f"instruments.csv line {row['line']} ({row['instrument_id']})"


def _check_instruments(inst: pd.DataFrame, tol: float, out: Collector) -> None:
    ids = inst["instrument_id"]
    for _, row in inst[ids.isna()].iterrows():
        out.error(f"instruments.csv line {row['line']}", "instrument_id is empty")
    for value in ids.dropna():
        if value != value.strip():
            out.error("instruments.csv", f"instrument_id {value!r} has spaces at the start or end")
    for value in sorted(set(ids[ids.duplicated()].dropna())):
        out.error("instruments.csv", f"instrument_id {value!r} appears more than once")

    isins = inst["isin"].dropna()
    for value in sorted(set(isins[isins.duplicated()])):
        out.error("instruments.csv", f"ISIN {value} appears more than once")
    symbols = inst["price_symbol"].dropna()
    for value in sorted(set(symbols[symbols.duplicated()])):
        out.warn("instruments.csv", f"price_symbol {value} is used by more than one instrument")

    text_columns = [c for c in inst.columns if inst[c].dtype == "str"]
    for _, row in inst.iterrows():
        loc = _row_loc(row)
        for col in text_columns:
            if pd.notna(row[col]) and row[col] != row[col].strip():
                out.error(loc, f"{col} {row[col]!r} has spaces at the start or end")
        kind = row["instrument_type"]
        if pd.notna(kind) and kind in TYPE_CLASS and TYPE_CLASS[kind] != row["asset_class"]:
            out.error(loc, f"instrument_type {kind} belongs to asset_class {TYPE_CLASS[kind]}, not {row['asset_class']}")
        checks = [
            ("instrument_role", ROLES), ("asset_class", ASSET_CLASSES), ("price_source", PRICE_SOURCES),
            ("series_type", SERIES_TYPES),
        ]
        for col, allowed in checks:
            if pd.isna(row[col]) or row[col] not in allowed:
                out.error(loc, f"{col} {row[col]!r} is not one of {sorted(allowed)}")
        if pd.isna(row["isin"]):
            if row["instrument_role"] in ("holding", "benchmark"):
                out.error(loc, "isin is empty")
        elif (problem := isin_problem(row["isin"])):
            out.error(loc, problem)
        if pd.isna(row["price_symbol"]):
            out.error(loc, "price_symbol is empty")
        for col in ["price_currency", "proxy_currency", "listing_currency", "live_currency"]:
            if pd.notna(row[col]) and not CURRENCY.match(row[col]):
                out.error(loc, f"{col} {row[col]!r} is not a currency code (three capitals, or GBp for pence)")
        if pd.isna(row["price_currency"]):
            out.error(loc, "price_currency is empty")
        if pd.isna(row["proxy_symbol"]) != pd.isna(row["proxy_currency"]):
            out.error(loc, "proxy_symbol and proxy_currency must both be filled or both be empty")
        _check_live_symbol(row, loc, out)
        for col in PREPARED_COLUMNS:
            if pd.notna(row[col]):
                out.error(loc, f"{col} must be empty: custody is per product and kept locally in data/raw/ (D36, D38)")
        units = UNITS.get(row["asset_class"])
        if units is None and pd.notna(row["unit"]):
            out.error(loc, f"unit must be empty for asset_class {row['asset_class']}")
        elif units is not None and (pd.isna(row["unit"]) or row["unit"] not in units):
            found = "is empty" if pd.isna(row["unit"]) else f"{row['unit']!r} is not one of {sorted(units)}"
            out.error(loc, f"unit {found}; asset_class {row['asset_class']} needs one of {sorted(units)} (the unit its price is quoted per)")
        if pd.notna(row["ter"]) and not 0 <= row["ter"] <= 0.05:
            out.error(loc, f"ter {row['ter']} is outside 0 to 0.05")
        if (row["instrument_role"] == "separate_layer") != (row["asset_class"] in LAYER_CLASSES):
            out.error(loc, f"role separate_layer goes with asset_class {sorted(LAYER_CLASSES)} and only with it (D35); "
                           f"found {row['instrument_role']} and {row['asset_class']}")
        if row["instrument_role"] == "holding":
            _check_holding_row(row, loc, tol, out)
        elif row["instrument_role"] == "separate_layer":
            _check_layer_row(row, loc, tol, out)
        elif row["instrument_role"] == "benchmark" and row[METAL_ECON_COLUMNS].notna().any():
            out.error(loc, f"{METAL_ECON_COLUMNS} must be empty for a benchmark")


def same_currency(a: str, b: str) -> bool:
    """Equal currencies, with pence (GBp) counted as pounds (GBP): a listing in GBP is quoted in pence."""
    return {"GBp": "GBP"}.get(a, a) == {"GBp": "GBP"}.get(b, b)


def _check_live_symbol(row, loc: str, out: Collector) -> None:
    """live_symbol: the listing actually held, used by the live valuation (rules section 2: price in the listing currency)."""
    has_symbol, has_currency = pd.notna(row["live_symbol"]), pd.notna(row["live_currency"])
    if has_symbol != has_currency:
        out.error(loc, "live_symbol and live_currency must both be filled or both be empty")
        return
    if not has_symbol:
        if row["instrument_role"] == "holding" and row["series_type"] == "alt_listing":
            out.info(loc, f"no live_symbol: the live valuation uses {row['price_symbol']} ({row['price_currency']}), "
                          f"not the listing held ({row['exchange']}, {row['listing_currency']}); reported as a limitation")
        return
    if row["instrument_role"] != "holding":
        out.error(loc, "live_symbol is only used for holdings")
    elif row["series_type"] != "alt_listing":
        out.error(loc, "live_symbol is only for series_type alt_listing; for a listing, price_symbol is the listing held")
    if row["live_symbol"] == row["price_symbol"]:
        out.error(loc, "live_symbol equals price_symbol; leave live_symbol empty")
    if pd.notna(row["listing_currency"]) and not same_currency(row["live_currency"], row["listing_currency"]):
        out.error(loc, f"live_currency {row['live_currency']} differs from listing_currency {row['listing_currency']}; "
                       "the live symbol must be the listing held")


def known_symbols(inst: pd.DataFrame) -> set[str]:
    """Every Yahoo symbol in the instruments: price, proxy and live symbols."""
    return set(inst["price_symbol"].dropna()) | set(inst["proxy_symbol"].dropna()) | set(inst["live_symbol"].dropna())


def _check_currency_split(row, loc: str, tol: float, out: Collector) -> pd.Series | None:
    """The currency split including the metal columns: complete, every share in 0 to 1, summing to 1."""
    econ = row[ECON_COLUMNS + METAL_ECON_COLUMNS].astype("float64")
    if econ.isna().any():
        out.error(loc, f"currency split is incomplete: {list(econ.index[econ.isna()])} empty")
        return None
    if ((econ < 0) | (econ > 1)).any():
        out.error(loc, "currency split has a share outside 0 to 1")
    if abs(econ.sum() - 1) >= tol:
        out.error(loc, f"currency split sums to {econ.sum():.6f} (expected 1)")
    return econ


def _check_layer_row(row, loc: str, tol: float, out: Collector) -> None:
    """An instrument of the separate layer (D35): a market series with its own currency, never a position or benchmark."""
    for col in ["name", "instrument_type", "category"]:
        if pd.isna(row[col]):
            out.error(loc, f"{col} is empty")
    for col in LAYER_EMPTY_COLUMNS:
        if pd.notna(row[col]):
            reason = (" (physical metal has no ISIN; one would match trades in the broker export)" if col == "isin" else "")
            out.error(loc, f"{col} must be empty for the separate layer{reason}")
    if row["series_type"] != "listing":
        out.error(loc, "series_type must be listing for the separate layer")
    econ = _check_currency_split(row, loc, tol, out)
    if econ is not None and abs(econ[METAL_ECON_COLUMNS].sum() - 1) >= tol:
        out.error(loc, f"a precious metal counts as its own currency (D38): its split must be entirely in {METAL_ECON_COLUMNS}")


def _check_holding_row(row, loc: str, tol: float, out: Collector) -> None:
    for col in HOLDING_TEXT_COLUMNS:
        if pd.isna(row[col]):
            out.error(loc, f"{col} is empty")
    econ = _check_currency_split(row, loc, tol, out)
    if econ is not None and econ[METAL_ECON_COLUMNS].sum() != 0:
        out.error(loc, f"{METAL_ECON_COLUMNS} must be 0 for a holding")
    blockade, invasion = row["taiwan_blockade"], row["taiwan_invasion"]
    if pd.isna(blockade) or pd.isna(invasion):
        out.error(loc, "Taiwan values are empty (taiwan_blockade and taiwan_invasion are required for every holding)")
    elif not (-1 <= blockade <= 1 and -1 <= invasion <= 1):
        out.error(loc, "Taiwan values must be between -1 and 1")
    if row["taiwan_source"] not in TAIWAN_SOURCES:
        out.error(loc, f"taiwan_source {row['taiwan_source']!r} is not one of {sorted(TAIWAN_SOURCES)}")
    elif row["taiwan_source"] == "default_v1" and (blockade, invasion) != TAIWAN_DEFAULT_V1:
        out.error(loc, f"taiwan_source is default_v1, so the values must be {TAIWAN_DEFAULT_V1}")
    if pd.isna(row["score"]) or not 1 <= row["score"] <= 10:
        out.error(loc, f"score {row['score']} is empty or outside 1 to 10")
    if pd.isna(row["dividend_yield"]) or not 0 <= row["dividend_yield"] <= 0.2:
        out.error(loc, f"dividend_yield {row['dividend_yield']} is empty or outside 0 to 0.2")


def _check_weights(weights: dict, loc: str, what: str, tol: float, out: Collector) -> None:
    for key, w in weights.items():
        if not 0 < w <= 1:
            out.error(loc, f"{what} weight of {key} is {w} (must be above 0 and at most 1)")
    total = sum(weights.values())
    if abs(total - 1) >= tol:
        out.error(loc, f"{what} weights sum to {total:.6f} (expected 1)")


def _check_components(weights: dict, loc: str, inst: pd.DataFrame, out: Collector) -> None:
    roles = inst.drop_duplicates("instrument_id").set_index("instrument_id")["instrument_role"]
    for component in weights:
        if component not in roles.index:
            out.error(loc, f"benchmark component {component} is not in instruments.csv")
        elif roles[component] not in ("benchmark", "holding"):
            out.error(loc, f"benchmark component {component} has role {roles[component]}")


def _check_version(v: PortfolioVersion, inst: pd.DataFrame, tol: float, out: Collector) -> None:
    loc = f"portfolio.yaml version {v.version}"
    if not v.reason or not v.reason.strip():
        out.error(loc, "reason is empty")

    in_blocks = [p for pies in v.blocks.values() for p in pies]
    for pie in sorted({p for p in in_blocks if in_blocks.count(p) > 1}):
        out.error(f"{loc} blocks", f"pie {pie} is in more than one block")
    for pie in sorted(set(in_blocks) - set(v.pies)):
        out.error(f"{loc} blocks", f"pie {pie} is in a block but not under pies")
    for pie in sorted(set(v.pies) - set(in_blocks)):
        out.error(f"{loc} pies", f"pie {pie} is not in any block")

    targets = {name: p.target_weight for name, p in v.pies.items()}
    _check_weights(targets, f"{loc} pies", "target", tol, out)

    roles = inst.drop_duplicates("instrument_id").set_index("instrument_id")["instrument_role"]
    seen: dict[str, str] = {}
    for pie in v.pies.values():
        ploc = f"{loc} pie {pie.name}"
        fixed = RULES_PIE_BENCHMARKS.get(pie.name)
        if pie.benchmark != fixed:
            out.error(f"{ploc} benchmark", f"differs from measurement_rules.md v{MEASUREMENT_RULES_VERSION} section 4.1 "
                      f"({fixed if fixed else 'no benchmark is defined for this pie'}); a benchmark change needs a new version of the rules (section 8)")
        _check_weights(pie.holdings, ploc, "holding", tol, out)
        _check_weights(pie.benchmark, f"{ploc} benchmark", "benchmark", tol, out)
        _check_components(pie.benchmark, f"{ploc} benchmark", inst, out)
        for holding in pie.holdings:
            if holding not in roles.index:
                out.error(ploc, f"holding {holding} is not in instruments.csv")
            elif roles[holding] != "holding":
                out.error(ploc, f"{holding} has role {roles[holding]} in instruments.csv, not holding")
            if holding in seen:
                out.error(ploc, f"holding {holding} is also in pie {seen[holding]}")
            seen[holding] = pie.name

    rules = v.rules
    if not 0 < rules["pie_band_relative"] < 1:
        out.error(f"{loc} rules", "pie_band_relative must be between 0 and 1")
    low, high = rules["block_a_range"]
    if not 0 <= low < high <= 1:
        out.error(f"{loc} rules", "block_a_range must be [minimum, maximum] with 0 <= minimum < maximum <= 1")
    if not rules["max_position_multiple"] > 1:
        out.error(f"{loc} rules", "max_position_multiple must be above 1")
    if not 0 < rules["min_position_weight"] < 1:
        out.error(f"{loc} rules", "min_position_weight must be between 0 and 1")
    for key, fixed in RULES_BANDS.items():
        if (list(rules[key]) if isinstance(fixed, list) else rules[key]) != fixed:
            out.error(f"{loc} rules.{key}", f"must be {fixed}, as fixed in measurement_rules.md v{MEASUREMENT_RULES_VERSION} "
                      "section 4.3; a band change needs a new version of the rules (section 8)")

    # Portfolio rules from the workbook: reported as warnings, they do not make the configuration invalid
    if "A" not in v.blocks:
        out.error(f"{loc} blocks", "there is no block A, so rules.block_a_range cannot be checked")
    elif all(p in v.pies for p in v.blocks["A"]):
        block_a = sum(v.pies[p].target_weight for p in v.blocks["A"])
        if not low - POLICY_SLACK <= block_a <= high + POLICY_SLACK:
            out.warn(f"{loc} blocks", f"block A target weight {block_a:.2%} is outside {low:.0%} to {high:.0%}")
    for pie in v.pies.values():
        for holding, w in pie.holdings.items():
            weight = w * pie.target_weight
            if weight < rules["min_position_weight"] - POLICY_SLACK:
                out.warn(f"{loc} pie {pie.name}", f"{holding} weight in portfolio {weight:.2%} is below the minimum of {rules['min_position_weight']:.2%}")


def _check_portfolio(cfg: Config, tol: float, out: Collector) -> None:
    p, inst = cfg.portfolio, cfg.instruments
    _check_weights(p.main_benchmark, "portfolio.yaml main_benchmark", "benchmark", tol, out)
    _check_components(p.main_benchmark, "portfolio.yaml main_benchmark", inst, out)
    if p.main_benchmark != RULES_MAIN_BENCHMARK:
        out.error("portfolio.yaml main_benchmark", f"differs from measurement_rules.md v{MEASUREMENT_RULES_VERSION} section 4.1 "
                  f"{RULES_MAIN_BENCHMARK}; a benchmark change needs a new version of the rules (section 8)")

    numbers = [v.version for v in p.versions]
    if numbers != list(range(1, len(numbers) + 1)):
        out.error("portfolio.yaml versions", f"version numbers are {numbers}; they must be 1, 2, 3, ... in order")
    dates = [v.valid_from for v in p.versions]
    if any(b <= a for a, b in zip(dates, dates[1:])):
        out.error("portfolio.yaml versions", "valid_from dates must be strictly increasing")
    if p.versions and p.versions[0].valid_from != LIVE_INCEPTION:
        out.error("portfolio.yaml version 1", f"valid_from must be the inception of the live record, {LIVE_INCEPTION}")
    for v in p.versions:
        _check_version(v, inst, tol, out)

    used = {h for v in p.versions for pie in v.pies.values() for h in pie.holdings}
    for _, row in inst[inst["instrument_role"] == "holding"].iterrows():
        if row["instrument_id"] not in used:
            out.warn(_row_loc(row), "holding is not in any portfolio version")


def _check_analysis(cfg: Config, out: Collector) -> None:
    a = cfg.analysis
    loc = "analysis.yaml"
    for section in ["subperiods", "stress_windows"]:
        for label, (start, end) in a[section].items():
            if start and end and not start < end:
                out.error(f"{loc} {section}.{label}", "start must be before end")
    for world, shocks in a["scenarios"].items():
        if set(shocks) != SCENARIO_FACTORS:
            out.error(f"{loc} scenarios.{world}", f"factors must be exactly {sorted(SCENARIO_FACTORS)}")
        elif all(v == 0 for v in shocks.values()):
            out.error(f"{loc} scenarios.{world}", "all moves are 0: the scenario has no direction to compare with")
    if not 0 < a["monitor"]["scenario_fit_limit"] < 1:
        out.error(f"{loc} monitor.scenario_fit_limit", "must be above 0 and below 1 (a cosine)")
    if a["monitor"]["scenario_min_months"] < 2:
        out.error(f"{loc} monitor.scenario_min_months", "must be at least 2 (a standard deviation needs two moves)")
    for level in a["var"]["confidence"] + [a["var"]["backtest_confidence"]]:
        if not 0 < level < 1:
            out.error(f"{loc} var", f"confidence level {level} is not between 0 and 1")
    if not 0 < a["var"]["ewma_lambda"] < 1:
        out.error(f"{loc} var.ewma_lambda", "must be between 0 and 1")
    if not 0 < a["data_checks"]["review_return_tolerance"] < 0.05:
        out.error(f"{loc} data_checks.review_return_tolerance", "must be above 0 and below 0.05")
    positive = [("data_checks", "max_fill_days"), ("data_checks", "max_stale_days"), ("data_checks", "hicp_max_stale_months"),
                ("var", "month_days"), ("var", "recent_days"), ("var", "n_simulations"),
                ("var", "rolling_window_days"), ("var", "ewma_seed_days"), ("rolling", "correlation_weeks"), ("rolling", "volatility_days")]
    for section, key in positive:
        if a[section][key] <= 0:
            out.error(f"{loc} {section}.{key}", "must be above 0")
    for key, fixed in RULES_DATA_CHECKS.items():
        if a["data_checks"][key] != fixed:
            out.error(f"{loc} data_checks.{key}", f"must be {fixed}, as fixed in measurement_rules.md v{MEASUREMENT_RULES_VERSION} "
                      "section 2; a change needs a new version of the rules (section 8)")
    if not 0 < a["checks"]["tolerance"] < 1e-3:
        out.error(f"{loc} checks.tolerance", "must be above 0 and below 0.001")
    if set(a["display"]["econ_labels"]) != set(ECON_COLUMNS):
        out.error(f"{loc} display.econ_labels", f"keys must be exactly {ECON_COLUMNS}")

    # Every version, because the live measurement uses older versions too
    for v in cfg.portfolio.versions:
        vtext = f"(portfolio version {v.version})"
        for pie in sorted(set(v.pies) - set(a["display"]["pie_benchmark_labels"])):
            out.error(f"{loc} display.pie_benchmark_labels", f"no label for pie {pie} {vtext}")
        holdings = build_holdings(cfg.instruments, v)
        for country in sorted(set(holdings["country"].dropna()) - set(a["display"]["country_names"])):
            out.error(f"{loc} display.country_names", f"no English name for country {country!r} {vtext}")
        for pie in a["drivers"]["pies"]:
            if pie not in v.pies:
                out.error(f"{loc} drivers.pies", f"pie {pie} is not in portfolio version {v.version}")
        categories = holdings.loc[holdings["pie"].isin(a["drivers"]["pies"]), "category"]
        for category in sorted(set(categories) - set(a["drivers"]["map"])):
            out.error(f"{loc} drivers.map", f"no driver for category {category!r} {vtext}")


def _check_overrides(path: Path, inst: pd.DataFrame, out: Collector) -> None:
    loc = f"{path.parent.name}/{path.name}"
    if not path.exists():
        out.error(loc, "file not found")
        return
    try:
        overrides = pd.read_csv(path, keep_default_na=False, na_values=[""], dtype="str")
    except (pd.errors.ParserError, UnicodeDecodeError) as exc:
        out.error(loc, f"cannot be read: {exc}")
        return
    expected = ["yahoo_symbol", "start_date", "end_date", "action", "reason"]
    if list(overrides.columns) != expected:
        out.error(loc, f"columns must be {expected}")
        return
    known = known_symbols(inst)
    for i, row in enumerate(overrides.itertuples(index=False), start=2):
        rloc = f"{loc} line {i}"
        if row.yahoo_symbol not in known:
            out.error(rloc, f"{row.yahoo_symbol} is not a price, proxy or live symbol in instruments.csv")
        if row.action != "drop":
            out.error(rloc, f"action {row.action!r} is not supported (only 'drop')")
        if pd.isna(row.reason) or not str(row.reason).strip():
            out.error(rloc, "reason is empty")
        try:
            start, end = dt.date.fromisoformat(str(row.start_date)), dt.date.fromisoformat(str(row.end_date))
        except ValueError:
            out.error(rloc, f"start_date {row.start_date!r} and end_date {row.end_date!r} must both be dates (YYYY-MM-DD); "
                      "an empty date would make the correction silently do nothing")
            continue
        if start > end:
            out.error(rloc, "start_date is after end_date")


REVIEW_VERDICTS = {"real"}


def _check_symbol_currencies(inst: pd.DataFrame, out: Collector) -> None:
    """A Yahoo symbol used more than once (as a price, proxy or live symbol) must have one currency everywhere."""
    uses = pd.concat([
        inst[["price_symbol", "price_currency"]].set_axis(["symbol", "currency"], axis=1),
        inst[["proxy_symbol", "proxy_currency"]].dropna(subset=["proxy_symbol"]).set_axis(["symbol", "currency"], axis=1),
        inst[["live_symbol", "live_currency"]].dropna(subset=["live_symbol"]).set_axis(["symbol", "currency"], axis=1),
    ])
    for symbol, currencies in uses.groupby("symbol")["currency"]:
        if currencies.nunique(dropna=False) > 1:
            out.error("instruments.csv", f"symbol {symbol} has more than one currency: {sorted(currencies.astype(str).unique())}")


def _check_reviewed_flags(path: Path, overrides_path: Path, inst: pd.DataFrame, out: Collector) -> None:
    """price_flags_reviewed.csv: moves flagged by the jump or spike check that were checked and are real."""
    loc = f"{path.parent.name}/{path.name}"
    if not path.exists():
        out.error(loc, "file not found; it is required, even when it has only the header line")
        return
    try:
        reviewed = pd.read_csv(path, keep_default_na=False, na_values=[""], dtype="str")
    except (pd.errors.ParserError, UnicodeDecodeError) as exc:
        out.error(loc, f"cannot be read: {exc}")
        return
    expected = ["yahoo_symbol", "date", "return", "verdict", "reason"]
    if list(reviewed.columns) != expected:
        out.error(loc, f"columns must be {expected}")
        return
    known = known_symbols(inst)
    dropped = set()
    if overrides_path.exists():
        try:
            o = pd.read_csv(overrides_path, dtype="str")
            for symbol, start, end in zip(o["yahoo_symbol"], o["start_date"], o["end_date"]):
                d, e = dt.date.fromisoformat(start), dt.date.fromisoformat(end)
                while d <= e:
                    dropped.add((symbol, d))
                    d += dt.timedelta(days=1)
        except (ValueError, KeyError, TypeError, pd.errors.ParserError):
            pass  # reported by _check_overrides
    seen = set()
    for i, row in enumerate(reviewed.itertuples(index=False), start=2):
        rloc = f"{loc} line {i}"
        if row.yahoo_symbol not in known:
            out.error(rloc, f"{row.yahoo_symbol} is not a price, proxy or live symbol in instruments.csv")
        try:
            date = dt.date.fromisoformat(str(row.date))
        except ValueError:
            out.error(rloc, f"date {row.date!r} is not a date (YYYY-MM-DD)")
            continue
        if (row.yahoo_symbol, date) in seen:
            out.error(rloc, f"{row.yahoo_symbol} {date} is reviewed twice")
        seen.add((row.yahoo_symbol, date))
        if (row.yahoo_symbol, date) in dropped:
            out.error(rloc, f"{row.yahoo_symbol} {date} is also dropped in price_overrides.csv; a price is either corrected or real")
        if pd.isna(row[2]) or not NUMBER.match(str(row[2])):
            out.error(rloc, f"return {row[2]!r} is not a number (the flagged daily return in EUR, for example -0.1587)")
        if row.verdict not in REVIEW_VERDICTS:
            out.error(rloc, f"verdict {row.verdict!r} must be one of {sorted(REVIEW_VERDICTS)}")
        if pd.isna(row.reason) or not str(row.reason).strip():
            out.error(rloc, "reason is empty")


def _check_reconciliation_notes(path: Path, cfg: Config, out: Collector) -> None:
    """reconciliation_notes.csv: the cause of a reconciliation difference above the threshold (rules section 2)."""
    loc = f"{path.parent.name}/{path.name}"
    if not path.exists():
        out.error(loc, "file not found; it is required, even when it has only the header line")
        return
    try:
        notes = pd.read_csv(path, keep_default_na=False, na_values=[""], dtype="str")
    except (pd.errors.ParserError, UnicodeDecodeError) as exc:
        out.error(loc, f"cannot be read: {exc}")
        return
    expected = ["measurement_date", "item", "difference", "cause"]
    if list(notes.columns) != expected:
        out.error(loc, f"columns must be {expected}")
        return
    items = {"Total", "Cash"} | {pie for v in cfg.portfolio.versions for pie in v.pies}
    seen = set()
    for i, row in enumerate(notes.itertuples(index=False), start=2):
        rloc = f"{loc} line {i}"
        try:
            date = dt.date.fromisoformat(str(row.measurement_date))
        except ValueError:
            out.error(rloc, f"measurement_date {row.measurement_date!r} is not a date (YYYY-MM-DD)")
            continue
        if (date + dt.timedelta(days=1)).day != 1 or date < LIVE_INCEPTION:
            out.error(rloc, f"{date} is not a measurement date (a calendar month-end after {LIVE_INCEPTION})")
        if row.item not in items:
            out.error(rloc, f"item {row.item!r} must be Total, Cash or a pie")
        if (date, row.item) in seen:
            out.error(rloc, f"{date} {row.item} has more than one note")
        seen.add((date, row.item))
        if pd.isna(row.difference) or not NUMBER.match(str(row.difference)):
            out.error(rloc, f"difference {row.difference!r} is not a number (the difference it explains, for example 0.0062 for +0.62%)")
        if pd.isna(row.cause) or not str(row.cause).strip():
            out.error(rloc, "cause is empty")
        elif looks_like_amount(row.cause):
            out.error(rloc, "cause seems to contain an amount or quantity; it is published in the report and never contains them")


def _check_live_corrections(path: Path, out: Collector) -> None:
    """live_corrections.csv: every correction of live data (rules section 8), never with amounts or quantities."""
    loc = f"{path.parent.name}/{path.name}"
    if not path.exists():
        out.error(loc, "file not found; it is required, even when it has only the header line")
        return
    try:
        log = pd.read_csv(path, keep_default_na=False, na_values=[""], dtype="str")
    except (pd.errors.ParserError, UnicodeDecodeError) as exc:
        out.error(loc, f"cannot be read: {exc}")
        return
    expected = ["date", "measurement_date", "what", "why"]
    if list(log.columns) != expected:
        out.error(loc, f"columns must be {expected}")
        return
    for i, row in enumerate(log.itertuples(index=False), start=2):
        rloc = f"{loc} line {i}"
        for name in ["date", "measurement_date"]:
            try:
                dt.date.fromisoformat(str(getattr(row, name)))
            except ValueError:
                out.error(rloc, f"{name} {getattr(row, name)!r} is not a date (YYYY-MM-DD)")
        for name in ["what", "why"]:
            text = getattr(row, name)
            if pd.isna(text) or not str(text).strip():
                out.error(rloc, f"{name} is empty")
            elif looks_like_amount(text):
                out.error(rloc, f"{name} seems to contain an amount or quantity; this file is public and never contains them")


def _check_online(cfg: Config, check_symbol: Callable, pause: float, out: Collector) -> pd.DataFrame:
    """Look up every price and proxy symbol on Yahoo; returns one row per symbol."""
    inst = cfg.instruments
    start = cfg.analysis["backtest"]["start"]
    uses = []
    for _, row in inst.iterrows():
        uses.append((row["price_symbol"], row["price_currency"], row["instrument_id"], "price"))
        if pd.notna(row["proxy_symbol"]):
            uses.append((row["proxy_symbol"], row["proxy_currency"], row["instrument_id"], "proxy"))
        if pd.notna(row["live_symbol"]):
            uses.append((row["live_symbol"], row["live_currency"], row["instrument_id"], "live"))

    results = {}
    for symbol in dict.fromkeys(u[0] for u in uses):
        results[symbol] = check_symbol(symbol, str(start))
        time.sleep(pause)

    rows = []
    for symbol, currency, instrument_id, kind in uses:
        r = results[symbol]
        loc = f"Yahoo {symbol} ({kind} of {instrument_id})"
        if not r.get("available"):
            if r.get("error") == "no data":
                out.error(loc, f"no data on Yahoo from {start}: the symbol does not exist or has no history")
            else:
                out.error(loc, f"could not be checked: {r.get('error')}")
        elif r.get("yahoo_currency") != currency:
            out.error(loc, f"Yahoo quotes it in {r.get('yahoo_currency')}, instruments.csv says {currency}")
        rows.append({"symbol": symbol, "kind": kind, "instrument_id": instrument_id, "currency": currency,
                     "yahoo_currency": r.get("yahoo_currency"), "first_date": r.get("first_date"), "available": bool(r.get("available"))})
    table = pd.DataFrame(rows)

    # First dates: does the backtest need a proxy, and does the proxy start earlier?
    first = {(s, k, i): d for s, k, i, d in zip(table["symbol"], table["kind"], table["instrument_id"], table["first_date"])}
    for _, row in inst.iterrows():
        own = first.get((row["price_symbol"], "price", row["instrument_id"]))
        if own is None or own <= start + START_GRACE:
            continue
        loc = f"Yahoo {row['price_symbol']} (price of {row['instrument_id']})"
        if pd.isna(row["proxy_symbol"]):
            out.info(loc, f"data starts {own}, after the backtest start {start}; without a proxy it enters the backtest on that date")
            continue
        proxy = first.get((row["proxy_symbol"], "proxy", row["instrument_id"]))
        if proxy is not None and proxy >= own:
            out.warn(loc, f"proxy {row['proxy_symbol']} starts {proxy}, not earlier than the instrument itself ({own}); it adds nothing")
        elif proxy is not None:
            out.info(loc, f"data starts {own}; proxy {row['proxy_symbol']} covers from {max(proxy, start)}")
    return table


def run_checks(config_dir: Path, reference_dir: Path, online: bool = False,
               check_symbol: Callable | None = None, pause: float = 0.5) -> CheckResult:
    """All checks on config/ (and price_overrides.csv); with online=True also on Yahoo."""
    out = Collector()
    try:
        cfg = load_config(Path(config_dir))
    except ConfigError as exc:
        for location, message in exc.problems:
            out.error(location, message)
        return CheckResult(out.findings, None)

    tol = cfg.analysis["checks"]["tolerance"]
    _check_instruments(cfg.instruments, tol, out)
    _check_portfolio(cfg, tol, out)
    _check_overrides(Path(reference_dir) / "price_overrides.csv", cfg.instruments, out)
    _check_symbol_currencies(cfg.instruments, out)
    _check_reviewed_flags(Path(reference_dir) / "price_flags_reviewed.csv", Path(reference_dir) / "price_overrides.csv", cfg.instruments, out)
    _check_reconciliation_notes(Path(reference_dir) / "reconciliation_notes.csv", cfg, out)
    _check_live_corrections(Path(reference_dir) / "live_corrections.csv", out)
    # The analysis checks build the holdings table, which needs a consistent instruments and portfolio
    if not out.findings or all(f.level != "ERROR" for f in out.findings):
        _check_analysis(cfg, out)
    else:
        out.info("analysis.yaml", "content checks skipped until the errors above are fixed")
    from .monitor.stage import check as check_theses  # imported here: the monitor uses this module's Collector
    check_theses(Path(config_dir), cfg, out)
    from .monitor.settings import check_settings
    check_settings(Path(config_dir), out)

    symbols = None
    if online:
        if check_symbol is None:
            from .data.yahoo import check_symbol
        symbols = _check_online(cfg, check_symbol, pause, out)
    return CheckResult(out.findings, cfg, symbols)
