"""The live measurement up to one measurement date: `portfolio live --date YYYY-MM-DD`.

Inputs: config/, data/raw/live/ (exports, snapshot, recorded app values),
data/processed/market/ (written by `portfolio data`) and
data/reference/reconciliation_notes.csv. Private results (with amounts) go to
output/live/<date>/; the public report is built from percentages only.
"""

import datetime as dt
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

from ..check import Collector, Finding
from ..config import Config
from ..data import raw
from ..pipeline import ROOT, build_series
from . import compare, measure, report, rules
from .broker import check_listing_currency, read_exports
from .inputs import LiveInputError, read_pie_values, read_reconciliation_notes, read_snapshot


@dataclass
class LiveResult:
    date: dt.date
    findings: list[Finding]
    valuation: measure.Valuation | None = None
    daily_returns: pd.Series | None = None
    monthly: pd.DataFrame | None = None
    pie_monthly: pd.DataFrame | None = None  # from rules v1.2: per pie and month, the return of its positions and of its benchmark
    reconciliation: list = field(default_factory=list)
    report_data: report.ReportData | None = None
    ledger: measure.Ledger | None = None
    position_weights: pd.DataFrame | None = None  # private, for the cockpit only (D42)

    @property
    def errors(self) -> list[Finding]:
        return [f for f in self.findings if f.level == "ERROR"]


def load_market(cfg: Config, market_dir: Path) -> measure.Market:
    """data/processed/market/ as written by `portfolio data`; it must match the current configuration."""
    market_dir = Path(market_dir)
    run_path = market_dir / "run.json"
    if not run_path.exists():
        raise measure.MeasureError(f"no market data in {market_dir}; run `portfolio data` first")
    info = json.loads(run_path.read_text(encoding="utf-8"))
    series = pd.read_parquet(market_dir / "series.parquet")
    expected = build_series(cfg.instruments)
    key = ["ticker", "yahoo_symbol", "currency", "series"]
    if not series[key].sort_values(key, ignore_index=True).equals(expected[key].sort_values(key, ignore_index=True)):
        raise measure.MeasureError("the market data was made with another instruments.csv (symbols or currencies differ); "
                                   "run `portfolio data` again")
    download = Path(info["raw_folder"])
    download = download if download.is_absolute() else ROOT / download
    if not (download / "download.json").exists():
        raise measure.MeasureError(f"the raw download {download} of the market data has no download.json, "
                                   "so it cannot be shown that it was made after the close; run `portfolio data` again")
    download_info = json.loads((download / "download.json").read_text(encoding="utf-8"))
    return measure.Market(
        close=pd.read_parquet(market_dir / "prices_close_local.parquet"),
        fx=pd.read_parquet(market_dir / "fx_ecb.parquet"),
        returns_total=pd.read_parquet(market_dir / "returns_total_eur.parquet"),
        downloaded_at=pd.Timestamp(download_info["downloaded_at"]),
        raw_folder=download.name,
    )


EXPORT_PERIOD = re.compile(r"from_(\d{4}-\d{2}-\d{2})_to_(\d{4}-\d{2}-\d{2})")


def export_coverage(names: list[str], start: dt.date, end: dt.date) -> str | None:
    """A problem when the periods in the export file names (from_..._to_...) do not cover start to end without a gap."""
    periods = sorted((dt.date.fromisoformat(m.group(1)), dt.date.fromisoformat(m.group(2))) for n in names if (m := EXPORT_PERIOD.search(n)))
    if len(periods) != len(names):
        return "an export file name does not say which period it covers (from_YYYY-MM-DD_to_YYYY-MM-DD_...); keep the name Trading 212 gave it"
    covered = start - dt.timedelta(days=1)
    for first, last in periods:
        if first > covered + dt.timedelta(days=1) and covered < end:
            return f"no export covers {covered + dt.timedelta(days=1)} to {min(first - dt.timedelta(days=1), end)}"
        covered = max(covered, last)
    if covered < end:
        return f"the exports run up to {covered}, before the measurement date {end}; export again"
    return None


def run_live(cfg: Config, date: dt.date, live_dir: Path, market: measure.Market, reference_dir: Path) -> LiveResult:
    out = Collector()
    result = LiveResult(date=date, findings=out.findings)
    max_stale = cfg.analysis["data_checks"]["max_stale_days"]
    if not rules.is_month_end(date) or date < rules.FIRST_MEASUREMENT:
        out.error("Date", f"{date} is not a measurement date (a calendar month-end from {rules.FIRST_MEASUREMENT})")
        return result
    not_before = pd.Timestamp(dt.datetime.combine(date, rules.DOWNLOAD_NOT_BEFORE)).tz_localize(rules.TIMEZONE)
    if market.downloaded_at < not_before:
        out.error("Market data", f"downloaded at {market.downloaded_at}, before {not_before:%Y-%m-%d %H:%M} Amsterdam time: "
                                 "the closing prices of the measurement date may not be final. Run `portfolio data` again")
        return result

    try:
        transactions = read_exports(Path(live_dir) / "t212")
        snapshot = read_snapshot(Path(live_dir) / rules.SNAPSHOT_FILE, cfg)
        recorded, warnings = read_pie_values(Path(live_dir) / "pie_values.xlsx", cfg)
    except (LiveInputError, ValueError) as exc:
        out.error("Live input", str(exc))
        return result
    for w in warnings:
        out.warn("pie_values.xlsx", w)

    problem = export_coverage([f.name for f in (Path(live_dir) / "t212").glob("*.csv")], rules.INCEPTION + dt.timedelta(days=1), date)
    if problem:
        out.error("Exports", problem)
        return result
    # the live record: from inception up to the measurement date (older and newer rows are not used)
    transactions = transactions[(transactions["time"] >= rules.inception_start()) & (transactions["date"] <= pd.Timestamp(date))]

    for needed in sorted({rules.FIRST_MEASUREMENT, date}):
        if needed not in recorded:
            out.error("pie_values.xlsx", f"no app values recorded for {needed}")
    for missing in [e for _, e in compare.months(rules.INCEPTION, date) if e not in recorded]:
        out.warn("pie_values.xlsx", f"no app values recorded for {missing}; that month cannot be reconciled")
    if out.findings and any(f.level == "ERROR" for f in out.findings):
        return result

    holdings = cfg.instruments.rename(columns={"instrument_id": "ticker"})
    mismatch = check_listing_currency(transactions, holdings)
    for row in mismatch.itertuples():
        if pd.isna(row.listing_currency):
            out.error("Exports", f"buys or sells of ISINs that are not in instruments.csv: ['{row.isin}']; "
                                 "add them (and a portfolio version) first")
        else:
            out.error("Exports", f"{row.isin} ({row.ticker}) was traded in {row.trade_currency}, but its listing currency is "
                                 f"{row.listing_currency}; the valuation would use the wrong listing")
    if not mismatch.empty:
        return result

    try:
        ledger = measure.build_ledger(snapshot, transactions, cfg.instruments, recorded[rules.FIRST_MEASUREMENT], date)
        dates = measure.calendar(rules.INCEPTION, date)
        valuation = measure.value(ledger, cfg.instruments, market, dates, max_stale)
        daily = measure.daily_returns(valuation.total, valuation.flows)
        result.ledger, result.valuation, result.daily_returns = ledger, valuation, daily
        _warn_old_prices(cfg, market, valuation, date, out)
        _measure(cfg, date, ledger, valuation, daily, market, recorded, Path(reference_dir), max_stale, out, result)
    except measure.MeasureError as exc:
        out.error("Live measurement", str(exc))
    return result


def _held_version(cfg: Config, date: dt.date):
    """The portfolio version the pies were held under from rules.PIE_INCEPTION up to `date`.

    A version applies after the close of its valid_from, so the days up to
    `date` fall under the versions valid from PIE_INCEPTION up to the day
    before `date`; a version that starts on `date` itself is not among them.
    A pie's return since inception chains the months of one set of positions
    against one benchmark; across a change of either it is not defined yet, so
    the report stops until Cas decides how to report it (D34). Target weights
    may change: they do not enter the return of a pie's positions.
    """
    def pies(v):
        return {name: (sorted(p.holdings), sorted(p.benchmark.items())) for name, p in v.pies.items()}
    held = cfg.portfolio.version_on(date - dt.timedelta(days=1))
    in_record = [cfg.portfolio.version_on(rules.PIE_INCEPTION)]
    in_record += [v for v in cfg.portfolio.versions if rules.PIE_INCEPTION < v.valid_from < date]
    for v in in_record:
        if pies(v) != pies(held):
            raise measure.MeasureError(
                f"portfolio versions {v.version} and {held.version} differ in the holdings or benchmark of a pie within the "
                f"pie returns since {rules.PIE_INCEPTION}; a pie return across that change is not defined yet (D34), so "
                "decide how to report it before this measurement")
    return held


def _measure(cfg, date, ledger, valuation, daily, market, recorded, reference_dir, max_stale, out, result) -> None:
    periods = compare.months(rules.INCEPTION, date)
    twr = {p: measure.chain(daily, *p) for p in periods}
    mwr = {p: measure.mwr(valuation.total, valuation.flows, *p) for p in periods}
    main = {p: compare.basket_return(market.returns_total, cfg.portfolio.main_benchmark, *p, "main benchmark") for p in periods}
    model = {p: compare.model_return(cfg, market.returns_total, *p) for p in periods}
    result.monthly = pd.DataFrame({"start": [p[0] for p in periods], "end": [p[1] for p in periods],
                                   "twr": twr.values(), "mwr": mwr.values(), "main_benchmark": main.values(), "model": model.values()})

    month = periods[-1]
    year_start = max(rules.INCEPTION, dt.date(date.year - 1, 12, 31))

    def three(monthly: dict) -> report.Returns:
        return report.Returns(monthly[month], compare.chain_months(monthly, date.year), compare.chain_months(monthly))

    mwr_returns = report.Returns(mwr[month], measure.mwr(valuation.total, valuation.flows, year_start, date),
                                 measure.mwr(valuation.total, valuation.flows, rules.INCEPTION, date))

    rec = recorded[date]
    values = compare.recorded_values(cfg, ledger, market, rec, max_stale)
    recon = compare.reconstruct(cfg, ledger, market, rec, max_stale, values)
    weights, block_a, block_range = compare.pie_weights(cfg, recon, rec)
    result.position_weights = compare.position_weights(cfg, values, recon, rec)
    rows = compare.reconcile(recon, rec)
    notes_path = reference_dir / "reconciliation_notes.csv"
    if not notes_path.exists():
        out.error("reconciliation_notes.csv", f"not found in {reference_dir}; it is required, even with only the header line")
        return
    for problem in compare.apply_notes(rows, read_reconciliation_notes(notes_path)):
        out.error("Reconciliation", problem)
    result.reconciliation = rows
    cash_row = next(r for r in rows if r.item == "Cash")
    if date == rules.FIRST_MEASUREMENT and abs(cash_row.difference) > 1e-9:
        out.error("Reconciliation", "on the first measurement date the cash must agree by construction; it does not (a bug)")

    version = cfg.portfolio.version_on(date)  # the same version as the recorded values, weights and reconciliation
    pie_periods = [p for p in periods if p[1] >= rules.PIE_RETURN_FROM]  # rules v1.2, section 4.1
    pie_three = {}
    if pie_periods:
        assert pie_periods[0][0] == rules.PIE_INCEPTION, f"the pie returns must start on {rules.PIE_INCEPTION}"
        held = _held_version(cfg, date)  # the returns are those of the pies as held, not of a version starting on `date`
        if set(held.pies) != set(version.pies):
            raise measure.MeasureError(f"portfolio version {version.version}, valid from {date}, has other pies than version "
                                       f"{held.version} the returns were earned under; decide how to report them (D34)")
        pie_of = {h: p.name for p in held.pies.values() for h in p.holdings}
        pie_daily = measure.pie_position_returns(valuation, ledger, pie_of)
        pie_rows = []
        for pie in pie_daily.columns:
            series = pie_daily[pie]
            undefined = series[(series.index > pd.Timestamp(rules.PIE_INCEPTION)) & series.isna()]
            if not undefined.empty:
                raise measure.MeasureError(f"{pie}: the return of its positions is undefined on {undefined.index[0].date()} "
                                           "(no positions the day before); rules section 4.1 does not cover a pie without "
                                           "positions, so decide how to report it (D34)")
            own = {p: measure.chain(series, *p) for p in pie_periods}
            theirs = {p: compare.basket_return(market.returns_total, held.pies[pie].benchmark, *p, f"benchmark of {pie}")
                      for p in pie_periods}
            pie_three[pie] = (three(own), three(theirs))
            pie_rows += [{"start": p[0], "end": p[1], "pie": pie, "pie_return": own[p], "benchmark_return": theirs[p]} for p in pie_periods]
        result.pie_monthly = pd.DataFrame(pie_rows)
    labels = cfg.analysis["display"]["pie_benchmark_labels"]
    lines = []
    for w in weights:
        bench = version.pies[w.pie].benchmark
        lines.append(report.PieLine(
            pie=w.pie, block=w.block, target=w.target, weight=w.weight, low=w.low, high=w.high,
            benchmark=labels.get(w.pie, ", ".join(bench)),
            benchmark_month=compare.basket_return(market.returns_total, bench, *month, f"benchmark of {w.pie}"),
            reconciliation=next(r.difference for r in rows if r.item == w.pie),
            pie_returns=pie_three[w.pie][0] if pie_three else None, benchmark_returns=pie_three[w.pie][1] if pie_three else None))

    result.report_data = report.ReportData(
        measurement_date=date, rules_version=rules.rules_version(date), months_live=len(periods),
        portfolio_twr=three(twr), portfolio_mwr=mwr_returns, main_benchmark=three(main), model=three(model),
        main_benchmark_label=" / ".join(f"{w:.0%} {i}" for i, w in cfg.portfolio.main_benchmark.items()),
        pies=lines, block_a=block_a, block_a_range=block_range,
        reconciliation_total=next(r.difference for r in rows if r.item == rules.TOTAL),
        reconciliation_cash=cash_row.difference, first_measurement=date == rules.FIRST_MEASUREMENT,
        recorded_at=f"{rec.recorded_at:%H:%M}", pie_months=len(pie_periods),
        reconciliation_notes=[f"{r.item}: {r.note}" for r in rows if r.note],
        corrections=_corrections(reference_dir / "live_corrections.csv", date, out),
        limitations=_limitations(cfg, date, month, ledger, valuation, out),
        data_sources=[
            f"Prices: Yahoo Finance closing prices of the listing held, download {market.raw_folder}; "
            "benchmarks and model portfolio: Yahoo adjusted close (total return).",
            "Exchange rates: ECB reference rates of the last ECB business day on or before each date.",
            f"Transactions: Trading 212 exports; opening position from the quantity snapshot of "
            f"{rules.SNAPSHOT_TIME:%d %B %Y %H:%M} Amsterdam time.",
        ],
    )
    report.check_private(result.report_data)


def _warn_old_prices(cfg, market, valuation, date: dt.date, out: Collector) -> None:
    """A price on the measurement date that is not of its last weekday is allowed (holidays) but reported."""
    last_weekday = pd.bdate_range(end=date, periods=1)[0]
    symbols = measure.valuation_symbols(cfg.instruments)
    held = valuation.quantities.columns[valuation.quantities.loc[pd.Timestamp(date)] > 0]
    old = {}
    for i in held:
        s = market.close[symbols.loc[i, "symbol"]].dropna()
        used = s.index[s.index <= pd.Timestamp(date)].max()
        if used < last_weekday:
            old[i] = str(used.date())
    if old:
        out.warn("Prices", f"on {date} these holdings are valued at an earlier close (a holiday, or a price missing on Yahoo): {old}")


def _corrections(path: Path, date: dt.date, out: Collector) -> list[str]:
    """The corrections of live data logged for this measurement date (rules section 8; validated by `portfolio check`)."""
    if not path.exists():
        out.error("live_corrections.csv", f"not found: {path}; it is required, even with only the header line")
        return []
    log = pd.read_csv(path, dtype="str", keep_default_na=False)
    rows = log[log["measurement_date"] == date.isoformat()]
    return [f"{r.date}: {r.what} Reason: {r.why}" for r in rows.itertuples(index=False)]


def _limitations(cfg, date, month, ledger, valuation, out) -> list[str]:
    items = []
    symbols = measure.valuation_symbols(cfg.instruments)
    held = valuation.quantities.columns[(valuation.quantities > 0).any()]
    fallback = [i for i in held if not symbols.loc[i, "held_listing"]]
    inst = cfg.instruments.set_index("instrument_id")
    for i in fallback:
        items.append(f"{i} is held on {inst.loc[i, 'exchange']} ({inst.loc[i, 'listing_currency']}), which Yahoo does not "
                     f"have; it is valued at {symbols.loc[i, 'symbol']} ({symbols.loc[i, 'currency']}) at the ECB rate.")
    tx = ledger.transactions
    in_month = tx[(tx["date"] > pd.Timestamp(month[0])) & (tx["date"] <= pd.Timestamp(month[1]))]
    orphan = in_month[(in_month["category"] == "dividend") & in_month["instrument_id"].isna()]
    if not orphan.empty:
        start_value = float(valuation.total.loc[pd.Timestamp(month[0])])
        share = float(orphan["cash_eur"].sum()) / start_value
        out.info("Dividends", f"{len(orphan)} dividends this month from positions not in instruments.csv (sold before "
                              f"inception or since), {share:+.4%} of the value at the start of the month")
        items.append(f"{len(orphan)} dividends received this month come from positions no longer held; following the rules "
                     f"(sections 2 and 3: dividends from 1 November 2026 stay inside the portfolio) they count as income, "
                     f"about {share * 100:+.4f} percentage points of the month's return.")
    items.append("The ECB rate is fixed at about 16:00 Amsterdam time, before the US close; this timing difference is a "
                 "known source of noise (rules section 2).")
    for f in out.findings:
        if f.level == "WARN" and f.location == "pie_values.xlsx":
            items.append(f.message.split(": ", 1)[-1])
    return items


# ---------------------------------------------------------------------------- writing

def write_private(result: LiveResult, out_dir: Path) -> dict[str, str]:
    """output/live/<date>/: daily values, positions, monthly returns and reconciliation (private: amounts).

    For the cockpit (D42) also the position weights and report.json, the
    report data the public report is built from.
    """
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    v = result.valuation
    frames = {
        "daily.parquet": pd.DataFrame({"positions": v.values.sum(axis=1), "cash": v.cash, "total": v.total, "external_flow": v.flows,
                                       "daily_return": result.daily_returns.reindex(v.values.index)}).rename_axis("date"),
        "positions.parquet": v.quantities.rename_axis("date"),
        "values.parquet": v.values.rename_axis("date"),
        "monthly.parquet": result.monthly,
        **({"pie_monthly.parquet": result.pie_monthly} if result.pie_monthly is not None else {}),
        "reconciliation.parquet": pd.DataFrame([{"date": r.date, "item": r.item, "difference": r.difference,
                                                 "threshold": r.threshold, "note": r.note} for r in result.reconciliation]),
        **({"position_weights.parquet": result.position_weights} if result.position_weights is not None else {}),
    }
    hashes = {}
    for name, frame in frames.items():
        frame.to_parquet(out_dir / name)
        hashes[name] = raw.sha256(out_dir / name)
    if result.report_data is not None:
        (out_dir / "report.json").write_text(report.to_json(result.report_data), encoding="utf-8")
        hashes["report.json"] = raw.sha256(out_dir / "report.json")
    return hashes
