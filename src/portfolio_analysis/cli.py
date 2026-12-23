"""The `portfolio` command.

    portfolio check                         validate config/ without network
    portfolio check --online                also look up every price and proxy symbol on Yahoo
    portfolio data                          download market data, check it and write data/processed/market/
    portfolio data --offline YYYYMMDD-HHMM  the same from a stored raw download, without network
    portfolio run                           market data, model, risk and Power BI export (data/processed/model/, output/powerbi/)
    portfolio run --offline YYYYMMDD-HHMM   the same from a stored raw download, without network
    portfolio live --date YYYY-MM-DD        live measurement up to a measurement date; report in docs/live/
    portfolio live --date ... --draft       the same on uncommitted changes; report only in output/live/
    portfolio pricelist --date YYYY-MM-DD   closing prices and ECB rates on a date (output/pricelist/<date>.xlsx)
    portfolio balance --date YYYY-MM-DD     local balance sheet with physical gold (output/balance/<date>/, private)
    portfolio refcheck                      symbols, ISINs, currencies and countries against the Finance Database (D51)
    portfolio cockpit                       the private cockpit in the browser, on localhost only (reads outputs)
    portfolio site                          build the public site into site/ (percentages only; committed code only)
    portfolio site --draft                  the same on uncommitted changes, into output/site_draft/ (private)
    portfolio mcp-demo                      start the Claude Code session of the MCP demonstration (D48), from any folder
    portfolio mcp-check [RUN]               trace every number of the MCP demonstration's draft to the recorded tool output (D48)

Run it from the repository root.
"""

import argparse
import datetime as dt
import json
import re
import sys
from pathlib import Path

import pandas as pd

from . import pipeline
from .check import CheckResult, Finding, run_checks
from .config import build_holdings, separate_layers
from .data import raw
from .model.analysis import SERIES
from .monitor.stage import run_monitor
from .monitor.theses import FILE as THESES_FILE

LEVEL_ORDER = {"ERROR": 0, "WARN": 1, "INFO": 2}


def _print_result(result: CheckResult, online: bool) -> None:
    findings = sorted(result.findings, key=lambda f: LEVEL_ORDER[f.level])
    for f in findings:
        print(f"{f.level:<6} {f.location}: {f.message}")
    if findings:
        print()

    if result.symbols is not None:
        table = result.symbols.drop_duplicates("symbol")
        ok = table["available"] & (table["yahoo_currency"] == table["currency"])
        print(f"Yahoo: {len(table)} symbols checked, {int(ok.sum())} found with the expected currency.")
    if result.config is not None:
        cfg = result.config
        latest = cfg.portfolio.latest
        n_holdings = len(build_holdings(cfg.instruments, latest)) if not result.errors else sum(len(p.holdings) for p in latest.pies.values())
        layers = separate_layers(cfg.instruments)
        print(f"{len(cfg.instruments)} instruments, {len(cfg.portfolio.versions)} portfolio version(s), "
              f"latest: version {latest.version} valid from {latest.valid_from}, {len(latest.pies)} pies, {n_holdings} holdings"
              + (f"; separate layer: {', '.join(layers)}." if layers else "."))

    n_err, n_warn = len(result.errors), len(result.warnings)
    warn_text = f"{n_warn} warning{'s' if n_warn != 1 else ''}"
    if n_err:
        print(f"Result: {n_err} error{'s' if n_err != 1 else ''}, {warn_text}. Fix the errors and run again.")
    else:
        scope = "configuration and Yahoo symbols" if online else "configuration (offline; add --online to check the Yahoo symbols)"
        print(f"Result: OK, {scope}; no errors, {warn_text}.")


def cmd_check(args: argparse.Namespace) -> int:
    config_dir = Path(args.config_dir)
    if not config_dir.is_dir():
        print(f"ERROR  config folder not found: {config_dir.resolve()} (run from the repository root, or use --config-dir)")
        return 1
    print(f"portfolio check: {config_dir}/instruments.csv, portfolio.yaml, analysis.yaml, theses.yaml (when present) and {args.reference_dir}/price_overrides.csv, price_flags_reviewed.csv")
    if args.online:
        print("Looking up every price and proxy symbol on Yahoo (this takes about a minute) ...")
    print()
    result = run_checks(config_dir, Path(args.reference_dir), online=args.online)
    _print_result(result, args.online)
    return 1 if result.errors else 0


def _print_findings(findings: list[Finding]) -> None:
    for f in sorted(findings, key=lambda f: LEVEL_ORDER[f.level]):
        print(f"{f.level:<6} {f.location}: {f.message}")
    if findings:
        print()


INPUT_FILES = ["instruments.csv", "portfolio.yaml", "analysis.yaml"]
REFERENCE_FILES = ["price_overrides.csv", "price_flags_reviewed.csv"]


def _counts(findings: list[Finding]) -> tuple[int, str]:
    n_err, n_warn = len([f for f in findings if f.level == "ERROR"]), len([f for f in findings if f.level == "WARN"])
    return n_err, f"{n_warn} warning{'s' if n_warn != 1 else ''}"


def _market_data(args: argparse.Namespace, cfg, raw_root: Path, started: dt.datetime) -> pipeline.MarketData:
    """Download (or take the stored raw folder of --offline) and process; raises raw.RawDataError."""
    if args.offline:
        folder = raw_root / args.offline
    else:
        folder = pipeline.download_market_data(cfg, raw_root, started)
        print(f"Raw download stored in {folder}")
    return pipeline.process_market_data(cfg, folder, Path(args.reference_dir))


def _raw_data_failed(exc: Exception, run_dir: Path, command: str, cfg, inputs: list[Path], started: dt.datetime, where: str) -> int:
    findings = [Finding("ERROR", "Raw data", str(exc))]
    manifest = pipeline.write_manifest(run_dir, command, cfg, inputs, None, {}, started, findings)
    print(f"ERROR  {exc}")
    print(f"Run manifest: {manifest}")
    print(f"Result: 1 error. Nothing was written to {where}.")
    return 1


def _print_market(cfg, md: pipeline.MarketData) -> None:
    if md.last_dates:
        print("Latest data: " + ", ".join(f"{k} {v}" for k, v in md.last_dates.items()))
    if md.coverage is not None:
        dates = pd.to_datetime(cfg.analysis["display"]["coverage_dates"])
        cov = md.coverage.asof(dates)
        print("Coverage of portfolio weight: " + ", ".join(f"{d.date()} {v:.1%}" for d, v in cov.items())
              + f", latest {md.coverage.iloc[-1]:.1%}")
    if md.returns_total is not None:
        print(f"EUR returns: {md.returns_total.shape[1]} instruments, {md.returns_total.index.min().date()} to {md.returns_total.index.max().date()}")


def cmd_data(args: argparse.Namespace) -> int:
    started = dt.datetime.now().astimezone()
    config_dir, reference_dir = Path(args.config_dir), Path(args.reference_dir)
    raw_root, market_dir = Path(args.processed_dir) / "raw", Path(args.processed_dir) / "market"
    mode = f"offline from {raw_root / args.offline}" if args.offline else "download"
    print(f"portfolio data ({mode})")
    print()

    result = run_checks(config_dir, reference_dir)
    if result.errors:
        _print_findings(result.findings)
        print("Result: the configuration has errors (see `portfolio check`); no data was downloaded or processed.")
        return 1
    cfg = result.config

    command = "portfolio data" + (f" --offline {args.offline}" if args.offline else "")
    inputs = [config_dir / n for n in INPUT_FILES] + [reference_dir / n for n in REFERENCE_FILES]
    run_dir = pipeline.new_run_dir(Path(args.runs_dir), started)
    try:
        md = _market_data(args, cfg, raw_root, started)
    except raw.RawDataError as exc:
        return _raw_data_failed(exc, run_dir, command, cfg, inputs, started, str(market_dir))

    findings = [f for f in result.findings if f.level != "INFO"] + md.findings
    outputs = {} if md.errors else pipeline.write_market_data(md, market_dir, {"run": pipeline._rel(run_dir), "command": command})
    manifest = pipeline.write_manifest(run_dir, command, cfg, inputs, md, outputs, started, findings)

    _print_findings(findings)
    _print_market(cfg, md)
    print(f"Run manifest: {manifest}")
    n_err, warn_text = _counts(findings)
    if n_err:
        print(f"Result: {n_err} error{'s' if n_err != 1 else ''}, {warn_text}. Nothing was written to {market_dir}; "
              "fix the errors and run again" + ("." if args.offline else f" with --offline {md.raw_folder.name}."))
        return 1
    print(f"Result: OK, {warn_text}. Market data written to {market_dir} ({len(outputs)} files, with run.json).")
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    started = dt.datetime.now().astimezone()
    config_dir, reference_dir = Path(args.config_dir), Path(args.reference_dir)
    processed = Path(args.processed_dir)
    raw_root, market_dir, model_dir, powerbi_dir = processed / "raw", processed / "market", processed / "model", Path(args.powerbi_dir)
    monitor_dir = processed / "monitor"
    targets = f"{market_dir}, {model_dir}, {monitor_dir} or {powerbi_dir}"
    mode = f"offline from {raw_root / args.offline}" if args.offline else "download"
    print(f"portfolio run ({mode})")
    print()

    result = run_checks(config_dir, reference_dir)
    if result.errors:
        _print_findings(result.findings)
        print("Result: the configuration has errors (see `portfolio check`); nothing was downloaded, analysed or written.")
        return 1
    cfg = result.config

    command = "portfolio run" + (f" --offline {args.offline}" if args.offline else "")
    inputs = [config_dir / n for n in INPUT_FILES] + [reference_dir / n for n in REFERENCE_FILES]
    if (config_dir / THESES_FILE).exists():
        inputs.append(config_dir / THESES_FILE)
    run_dir = pipeline.new_run_dir(Path(args.runs_dir), started)
    try:
        md = _market_data(args, cfg, raw_root, started)
    except raw.RawDataError as exc:
        return _raw_data_failed(exc, run_dir, command, cfg, inputs, started, targets)

    findings = [f for f in result.findings if f.level != "INFO"] + md.findings
    analysis, outputs = None, {}
    if not md.errors:
        try:
            analysis = pipeline.analyse(cfg, md)
        except Exception as exc:  # any failure of a stage stops the run and is recorded in the manifest; nothing is written
            findings.append(Finding("ERROR", "Analysis", f"{type(exc).__name__}: {exc}"))
    monitor = None
    if analysis is not None:
        try:
            monitor = run_monitor(cfg, md, analysis.model, config_dir)
            findings += monitor.findings
        except Exception as exc:  # the monitor is a stage like the others: nothing is written when it fails
            findings.append(Finding("ERROR", "Thesis monitor", f"{type(exc).__name__}: {exc}"))
            analysis = None
    if analysis is not None:
        try:
            outputs = pipeline.write_run(md, analysis, market_dir, model_dir, powerbi_dir, {"run": pipeline._rel(run_dir), "command": command},
                                         monitor.tables, monitor_dir)
        except OSError as exc:
            outputs = getattr(exc, "outputs", {})
            findings.append(Finding("ERROR", "Writing results", f"{exc}. If Power BI Desktop has a file open, close it and run again; "
                                                                "the manifest lists what was written"))
    extra = {"hicp_last": str(analysis.model.hicp_last)} if analysis is not None else None
    manifest = pipeline.write_manifest(run_dir, command, cfg, inputs, md, outputs, started, findings, extra)

    _print_findings(findings)
    _print_market(cfg, md)
    n_err, warn_text = _counts(findings)
    if analysis is not None and not n_err:
        perf = analysis.model.performance_full
        for name in [SERIES["monthly"], SERIES["benchmark"]]:
            p = perf.loc[name]
            print(f"{name}: {p['ann_return']:.1%} a year, volatility {p['ann_vol']:.1%}, Sharpe {p['sharpe']:.2f}, "
                  f"max drawdown {p['max_drawdown']:.1%}")
        print(f"Real returns up to {analysis.model.hicp_last} (the latest HICP month).")
        print(_monitor_summary(monitor))
    print(f"Run manifest: {manifest}")
    if n_err:
        print(f"Result: {n_err} error{'s' if n_err != 1 else ''}, {warn_text}. "
              + ("Nothing was written to " + targets if not outputs else "Not every folder was written; see the manifest")
              + "; fix the errors and run again" + ("." if args.offline else f" with --offline {md.raw_folder.name}."))
        return 1
    print(f"Result: OK, {warn_text}. Written: market data to {market_dir}, model and risk tables to {model_dir}, "
          f"the thesis monitor to {monitor_dir}, {len(analysis.powerbi)} Power BI tables to {powerbi_dir}. "
          "Refresh the report in Power BI Desktop.")
    return 0


def _monitor_summary(monitor) -> str:
    """One line on the thesis monitor: how many theses have which status, and the latest month-end."""
    signals, status = monitor.tables["signals"], monitor.status
    latest = signals["month_end"].max().date() if not signals.empty else "no complete month"
    if status.empty:
        line = f"Thesis monitor: signals up to {latest}; no theses recorded yet."
    else:
        counts = status["status"].value_counts()
        parts = ", ".join(f"{n} {s}" for s, n in counts.items())
        line = f"Thesis monitor: signals up to {latest}; {len(status)} theses: {parts}."
    fit = monitor.tables["scenario_fit"]
    best = fit[(fit["rank"] == 1) & (fit["month_end"].dt.date == latest)] if not signals.empty else fit.iloc[0:0]
    if best.empty:
        return line + " No scenario comparison at that month-end."
    words = [f"{r.horizon} {r.scenario} ({r.cosine:.2f})" if r.fits else
             f"{r.horizon} no scenario fits (closest {r.scenario}, {r.cosine:.2f})" for r in best.itertuples()]
    context = " (context only: before the limit was fixed)" if best["context"].all() else ""
    return line + f" Scenarios{context}: " + "; ".join(words) + "."


def cmd_live(args: argparse.Namespace) -> int:
    from .live import measure, report, rules
    from .live.run import load_market, run_live, write_private

    started = dt.datetime.now().astimezone()
    date = args.date
    config_dir, reference_dir = Path(args.config_dir), Path(args.reference_dir)
    print(f"portfolio live --date {date}" + (" (draft)" if args.draft else ""))
    print()

    result = run_checks(config_dir, reference_dir)
    if result.errors:
        _print_findings(result.findings)
        print("Result: the configuration has errors (see `portfolio check`); nothing was measured.")
        return 1
    cfg = result.config
    status = pipeline._git("status", "--porcelain")
    if status and not args.draft:
        print("ERROR  the working tree has uncommitted changes; the live report only runs on committed code and configuration.")
        print("       Commit first, or run with --draft to see a draft without writing docs/live/.")
        return 1

    command = f"portfolio live --date {date}" + (" --draft" if args.draft else "")
    live_dir = Path(args.live_dir)
    inputs = [config_dir / n for n in ["instruments.csv", "portfolio.yaml", "analysis.yaml"]]
    inputs += [reference_dir / "reconciliation_notes.csv", reference_dir / "live_corrections.csv", live_dir / "pie_values.xlsx", live_dir / rules.SNAPSHOT_FILE,
               *sorted((live_dir / "t212").glob("*.csv"))]
    run_dir = pipeline.new_run_dir(Path(args.runs_dir), started)
    out_dir = Path(args.output_dir) / date.isoformat() / ("draft" if args.draft else "")  # a draft never overwrites a final run
    try:
        market = load_market(cfg, Path(args.processed_dir) / "market")
    except (measure.MeasureError, OSError, KeyError) as exc:
        findings = [Finding("ERROR", "Market data", str(exc))]
        print(f"ERROR  Market data: {exc}")
        print(f"Run manifest: {pipeline.write_manifest(run_dir, command, cfg, inputs, None, {}, started, findings)}")
        return 1
    live = run_live(cfg, date, live_dir, market, reference_dir)
    findings = [f for f in result.findings if f.level != "INFO"] + live.findings

    outputs = {}
    if not live.errors:
        outputs = {f"{pipeline._rel(out_dir)}/{k}": v for k, v in write_private(live, out_dir).items()}
        text = report.build(live.report_data)
        target = out_dir / "report_draft.md" if args.draft else Path(args.docs_dir) / f"{date:%Y-%m}.md"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        outputs[pipeline._rel(target)] = raw.sha256(target)
    # the state of the working tree when the run started, before its own report was written
    extra = {"measurement_date": date.isoformat(), "market_raw_folder": market.raw_folder, "draft": args.draft,
             "git_clean": status == "", "git_status": status.splitlines()}
    manifest = pipeline.write_manifest(run_dir, command, cfg, inputs, None, outputs, started, findings, extra)

    _print_findings(findings)
    if live.report_data is not None and not live.errors:
        r = live.report_data
        print(f"Month {date:%B %Y}: portfolio (TWR) {r.portfolio_twr.month:+.2%}, main benchmark {r.main_benchmark.month:+.2%}, "
              f"model portfolio {r.model.month:+.2%}; MWR {r.portfolio_mwr.month:+.2%}")
        print(f"Reconciliation: total {r.reconciliation_total:+.2%}, largest pie difference "
              f"{max((p.reconciliation for p in r.pies), key=abs):+.2%}, cash {r.reconciliation_cash:+.2%}")
    print(f"Run manifest: {manifest}")
    n_err, n_warn = len([f for f in findings if f.level == "ERROR"]), len([f for f in findings if f.level == "WARN"])
    warn_text = f"{n_warn} warning{'s' if n_warn != 1 else ''}"
    if n_err:
        print(f"Result: {n_err} error{'s' if n_err != 1 else ''}, {warn_text}. No report was written.")
        return 1
    print(f"Result: OK, {warn_text}. Private results in {out_dir}; report in {target}.")
    return 0


def cmd_pricelist(args: argparse.Namespace) -> int:
    from .export.pricelist import OTHER_LISTING, build_pricelist, write_pricelist
    from .live.measure import MeasureError
    from .live.run import load_market

    started = dt.datetime.now().astimezone()
    date = args.date
    config_dir, reference_dir = Path(args.config_dir), Path(args.reference_dir)
    print(f"portfolio pricelist --date {date}")
    print()

    result = run_checks(config_dir, reference_dir)
    if result.errors:
        _print_findings(result.findings)
        print("Result: the configuration has errors (see `portfolio check`); no price list was made.")
        return 1
    cfg = result.config
    command = f"portfolio pricelist --date {date}"
    inputs = [config_dir / n for n in INPUT_FILES] + [reference_dir / n for n in REFERENCE_FILES]
    run_dir = pipeline.new_run_dir(Path(args.runs_dir), started)
    findings = [f for f in result.findings if f.level != "INFO"]
    pl, outputs, extra = None, {}, {"pricelist_date": date.isoformat()}
    try:
        market_dir = Path(args.processed_dir) / "market"
        market = load_market(cfg, market_dir)
        market_run = json.loads((market_dir / "run.json").read_text(encoding="utf-8")).get("run", "unknown")
        extra.update({"market_raw_folder": market.raw_folder, "market_run": market_run,
                      "market_sha256": {n: raw.sha256(market_dir / n) for n in ["prices_close_local.parquet", "fx_ecb.parquet"]}})
        pl = build_pricelist(cfg, market, date)
    except (MeasureError, OSError, KeyError) as exc:
        findings.append(Finding("ERROR", "Price list", str(exc)))
    if pl is not None:
        try:
            target = write_pricelist(pl, Path(args.output_dir), market_run)
            outputs[pipeline._rel(target)] = raw.sha256(target)
        except OSError as exc:
            findings.append(Finding("ERROR", "Writing the price list", f"{exc}. If Excel has the file open, close it and run again"))
    manifest = pipeline.write_manifest(run_dir, command, cfg, inputs, None, outputs, started, findings, extra)

    _print_findings(findings)
    n_err, warn_text = _counts(findings)
    if not n_err:
        dates = pl.prices["price_date"].value_counts().sort_index(ascending=False)
        print(f"{len(pl.prices)} prices; price dates: " + ", ".join(f"{d} ({n})" for d, n in dates.items()))
        other = pl.prices.loc[pl.prices["note"] == OTHER_LISTING, "instrument_id"].tolist()
        if other:
            print(f"Priced on another listing than the one held (not on Yahoo): {', '.join(other)}")
        print("ECB rates: " + ", ".join(f"{r.currency} {r.rate:g} ({r.rate_date})" for r in pl.fx.itertuples()))
    print(f"Run manifest: {manifest}")
    if n_err:
        print(f"Result: {n_err} error{'s' if n_err != 1 else ''}, {warn_text}. No price list was written.")
        return 1
    print(f"Result: OK, {warn_text}. Price list written to {target}.")
    return 0


def cmd_balance(args: argparse.Namespace) -> int:
    from .balance import FILE, BalanceError, build_balance, read_input, template, write_balance
    from .live.measure import MeasureError
    from .live.run import load_market

    started = dt.datetime.now().astimezone()
    date = args.date
    config_dir, reference_dir = Path(args.config_dir), Path(args.reference_dir)
    print(f"portfolio balance --date {date} (private: output/balance/ only)")
    print()

    result = run_checks(config_dir, reference_dir)
    if result.errors:
        _print_findings(result.findings)
        print("Result: the configuration has errors (see `portfolio check`); no balance sheet was made.")
        return 1
    cfg = result.config
    path = Path(args.raw_dir) / FILE
    if not path.exists():
        template(path)
        print(f"No {path} yet: an empty one is made. Fill in the sheets precious_metals (one row per product held)")
        print("and accounts (one row for Trading 212), save it, and run this command again.")
        print("Result: nothing was made yet.")
        return 1

    command = f"portfolio balance --date {date}"
    inputs = [config_dir / n for n in INPUT_FILES] + [path]
    run_dir = pipeline.new_run_dir(Path(args.runs_dir), started)
    findings = [f for f in result.findings if f.level != "INFO"]
    balance, outputs, extra = None, {}, {"balance_date": date.isoformat()}
    try:
        market = load_market(cfg, Path(args.processed_dir) / "market")
        extra["market_raw_folder"] = market.raw_folder
        metals, accounts = read_input(path, cfg)
        balance = build_balance(cfg, date, Path(args.live_dir), market, metals, accounts)
        target = write_balance(balance, Path(args.output_dir), {"market data downloaded at": market.downloaded_at,
                                                                "raw download": market.raw_folder, "run": pipeline._rel(run_dir)})
        outputs[pipeline._rel(target)] = raw.sha256(target)
    except (BalanceError, MeasureError, OSError, KeyError) as exc:
        findings.append(Finding("ERROR", "Balance sheet", str(exc)))
    manifest = pipeline.write_manifest(run_dir, command, cfg, inputs, None, outputs, started, findings, extra)

    _print_findings(findings)
    n_err, warn_text = _counts(findings)
    # No shares or amounts in the terminal (K5): terminal output is easily copied elsewhere,
    # and the gold share and where it is kept stay in the private file only (D36).
    print(f"Run manifest: {manifest}")
    if n_err:
        print(f"Result: {n_err} error{'s' if n_err != 1 else ''}, {warn_text}. No balance sheet was written.")
        return 1
    print(f"Result: OK, {warn_text}. Balance sheet (private, with amounts) written to {target}.")
    return 0


def _date(value: str) -> dt.date:
    try:
        return dt.date.fromisoformat(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{value!r} is not a date in the form YYYY-MM-DD") from None


def cmd_refcheck(args: argparse.Namespace) -> int:
    from . import refcheck as rc

    started = dt.datetime.now().astimezone()
    config_dir, reference_dir = Path(args.config_dir), Path(args.reference_dir)
    print("portfolio refcheck: the price, live and proxy symbols of instruments.csv against the Finance Database (D51)")
    print()
    result = run_checks(config_dir, reference_dir)
    if result.errors:
        _print_findings(result.findings)
        print("Result: the configuration has errors (see `portfolio check`); nothing was checked.")
        return 1
    cfg = result.config
    command = "portfolio refcheck"
    accepted_path = reference_dir / rc.DIFFERENCES_FILE
    inputs = [config_dir / "instruments.csv", config_dir / "analysis.yaml", accepted_path]
    run_dir = pipeline.new_run_dir(Path(args.runs_dir), started)
    findings, outputs, extra = [], {}, {}
    try:
        checked, skipped = rc.symbols(cfg.instruments, cfg.analysis["display"]["country_names"])
        accepted = rc.read_accepted(accepted_path, set(cfg.instruments["instrument_id"]))
        print("Loading the Finance Database (its whole equity and ETF files; nothing about the portfolio is sent) ...")
        database, info = rc.load_database()
        extra["financedatabase"] = info
        differences, report = rc.compare(checked, database, accepted)
    except rc.RefcheckError as exc:
        findings.append(Finding("ERROR", "Finance Database check", str(exc)))
        manifest = pipeline.write_manifest(run_dir, command, cfg, inputs, None, outputs, started, findings, extra)
        _print_findings(findings)
        print(f"Run manifest: {manifest}")
        print("Result: 1 error. Nothing was checked.")
        return 1
    findings = [Finding("WARN", "Finance Database", message) for message in info["stale"]]
    findings += [Finding(d.level, f"{d.instrument_id} {d.symbol}", d.message) for d in differences]
    target = Path(args.output_dir) / f"{started:%Y%m%d-%H%M%S}.csv"
    written = False
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        report.to_csv(target, index=False, encoding="utf-8")
        outputs[pipeline._rel(target)] = raw.sha256(target)
        written = True
    except OSError as exc:
        findings.append(Finding("ERROR", "Writing the report", str(exc)))
    manifest = pipeline.write_manifest(run_dir, command, cfg, inputs, None, outputs, started, findings, extra)

    _print_findings(findings)
    n_err, warn_text = _counts(findings)
    n_accepted = sum(f.level == "INFO" for f in findings)
    checked_at = ", ".join(f"{f['file']} {f['checked']}" for f in info["files"]) or "unknown"
    print(f"{len(report)} symbols checked against financedatabase {info['version']} (data last checked on GitHub: {checked_at}): {int((report['result'] == 'ok').sum())} without a difference, "
          f"{n_accepted} accepted difference{'s' if n_accepted != 1 else ''}."
          + (f" Left out (no ISIN): {', '.join(skipped)}." if skipped else ""))
    print(f"Report: {target}" if written else "Report: not written (see the error above)")
    print(f"Run manifest: {manifest}")
    if not written:
        print(f"Result: {n_err} error{'s' if n_err != 1 else ''}, {warn_text}. The report could not be written; "
              "if Excel has a report open, close it and run again.")
        return 1
    if n_err:
        print(f"Result: {n_err} error{'s' if n_err != 1 else ''}, {warn_text}. Check the symbol against a third source; "
              f"fix instruments.csv, or record the difference with its reason in {accepted_path}.")
        return 1
    print(f"Result: OK, {warn_text}." + (f" Look at each warning: fix instruments.csv, or record it with its reason in {accepted_path}."
                                          if "0 warnings" != warn_text else ""))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="portfolio", description="Thesis-driven portfolio: configuration, data and analysis.")
    commands = parser.add_subparsers(dest="command", required=True)

    check = commands.add_parser("check", help="validate the configuration in config/")
    check.add_argument("--online", action="store_true", help="also check every price and proxy symbol on Yahoo")
    check.add_argument("--config-dir", default="config", help="folder with the config files (default: config)")
    check.add_argument("--reference-dir", default="data/reference", help="folder with price_overrides.csv and price_flags_reviewed.csv (default: data/reference)")
    check.set_defaults(func=cmd_check)

    data = commands.add_parser("data", help="download and check market data (Yahoo, ECB, FRED)")
    data.add_argument("--offline", metavar="YYYYMMDD-HHMM", type=_label,
                      help="process a stored raw download (a folder name in data/processed/raw/) instead of downloading")
    data.add_argument("--config-dir", default="config", help="folder with the config files (default: config)")
    data.add_argument("--reference-dir", default="data/reference", help="folder with price_overrides.csv and price_flags_reviewed.csv")
    data.add_argument("--processed-dir", default="data/processed", help="folder for raw/ and market/ (default: data/processed)")
    data.add_argument("--runs-dir", default="output/runs", help="folder for run manifests (default: output/runs)")
    data.set_defaults(func=cmd_data)

    run = commands.add_parser("run", help="market data, model, risk and the Power BI export in one run")
    run.add_argument("--offline", metavar="YYYYMMDD-HHMM", type=_label,
                     help="use a stored raw download (a folder name in data/processed/raw/) instead of downloading")
    run.add_argument("--config-dir", default="config", help="folder with the config files (default: config)")
    run.add_argument("--reference-dir", default="data/reference", help="folder with price_overrides.csv and price_flags_reviewed.csv")
    run.add_argument("--processed-dir", default="data/processed", help="folder for raw/, market/ and model/ (default: data/processed)")
    run.add_argument("--powerbi-dir", default="output/powerbi", help="folder the Power BI report reads (default: output/powerbi)")
    run.add_argument("--runs-dir", default="output/runs", help="folder for run manifests (default: output/runs)")
    run.set_defaults(func=cmd_run)

    live = commands.add_parser("live", help="measure the live portfolio up to a measurement date and write the monthly report")
    live.add_argument("--date", required=True, type=_date, help="the measurement date, a calendar month-end (YYYY-MM-DD)")
    live.add_argument("--draft", action="store_true",
                      help="also on uncommitted changes; writes everything to output/live/<date>/draft/, not docs/live/")
    live.add_argument("--config-dir", default="config", help="folder with the config files (default: config)")
    live.add_argument("--reference-dir", default="data/reference", help="folder with reconciliation_notes.csv (default: data/reference)")
    live.add_argument("--live-dir", default="data/raw/live", help="folder with t212/, the snapshot and pie_values.xlsx (default: data/raw/live)")
    live.add_argument("--processed-dir", default="data/processed", help="folder with market/ (default: data/processed)")
    live.add_argument("--output-dir", default="output/live", help="folder for private results (default: output/live)")
    live.add_argument("--docs-dir", default="docs/live", help="folder for the public report (default: docs/live)")
    live.add_argument("--runs-dir", default="output/runs", help="folder for run manifests (default: output/runs)")
    live.set_defaults(func=cmd_live)

    pricelist = commands.add_parser("pricelist", help="closing prices and ECB rates on one date, as a reference (.xlsx)")
    pricelist.add_argument("--date", required=True, type=_date, help="the date of the prices (YYYY-MM-DD)")
    pricelist.add_argument("--config-dir", default="config", help="folder with the config files (default: config)")
    pricelist.add_argument("--reference-dir", default="data/reference", help="folder with price_overrides.csv and price_flags_reviewed.csv")
    pricelist.add_argument("--processed-dir", default="data/processed", help="folder with market/ (default: data/processed)")
    pricelist.add_argument("--output-dir", default="output/pricelist", help="folder for the price list (default: output/pricelist)")
    pricelist.add_argument("--runs-dir", default="output/runs", help="folder for run manifests (default: output/runs)")
    pricelist.set_defaults(func=cmd_pricelist)

    balance = commands.add_parser("balance", help="local balance sheet on a measurement date, with physical gold (private)")
    balance.add_argument("--date", required=True, type=_date, help="the measurement date, a calendar month-end (YYYY-MM-DD)")
    balance.add_argument("--config-dir", default="config", help="folder with the config files (default: config)")
    balance.add_argument("--reference-dir", default="data/reference", help="folder with price_overrides.csv and price_flags_reviewed.csv")
    balance.add_argument("--raw-dir", default="data/raw", help="folder with balance.xlsx (default: data/raw)")
    balance.add_argument("--processed-dir", default="data/processed", help="folder with market/ (default: data/processed)")
    balance.add_argument("--live-dir", default="output/live", help="folder with the live results per date (default: output/live)")
    balance.add_argument("--output-dir", default="output/balance", help="folder for the balance sheet (default: output/balance)")
    balance.add_argument("--runs-dir", default="output/runs", help="folder for run manifests (default: output/runs)")
    balance.set_defaults(func=cmd_balance)

    refcheck = commands.add_parser("refcheck", help="check symbols, ISINs, currencies and countries against the Finance Database (D51)")
    refcheck.add_argument("--config-dir", default="config", help="folder with the config files (default: config)")
    refcheck.add_argument("--reference-dir", default="data/reference",
                          help="folder with reference_differences.csv and the files `portfolio check` reads (default: data/reference)")
    refcheck.add_argument("--output-dir", default="output/refcheck", help="folder for the report (default: output/refcheck)")
    refcheck.add_argument("--runs-dir", default="output/runs", help="folder for run manifests (default: output/runs)")
    refcheck.set_defaults(func=cmd_refcheck)

    cockpit = commands.add_parser("cockpit", help="the private cockpit in the browser, on this computer only (reads, never writes)")
    cockpit.add_argument("--project-dir", default=".", help="the folder whose outputs are shown (default: the current folder)")
    cockpit.add_argument("--port", type=int, default=8501, help="local port (default: 8501)")
    cockpit.set_defaults(func=cmd_cockpit)

    site = commands.add_parser("site", help="build the public site into site/ (percentages only), for GitHub Pages")
    site.add_argument("--draft", action="store_true",
                      help="also on uncommitted changes; writes to output/site_draft/ (private) instead of site/")
    site.add_argument("--config-dir", default="config", help="folder with the config files (default: config)")
    site.add_argument("--reference-dir", default="data/reference", help="folder with the reference files (default: data/reference)")
    site.add_argument("--live-dir", default="output/live", help="folder with the live results per date (default: output/live)")
    site.add_argument("--docs-dir", default="docs/live", help="folder with the monthly reports (default: docs/live)")
    site.add_argument("--output-dir", default="site", help="folder for the site (default: site; with --draft: output/site_draft)")
    site.add_argument("--runs-dir", default="output/runs", help="folder for run manifests (default: output/runs)")
    site.set_defaults(func=cmd_site)

    demo = commands.add_parser("mcp-demo", help="start the Claude Code session of the MCP demonstration (D48), from any folder")
    demo.set_defaults(func=cmd_mcp_demo)

    mcp = commands.add_parser("mcp-check", help="trace every number of the MCP demonstration's draft to the recorded tool output (D48)")
    mcp.add_argument("run", nargs="?", help="the run folder (default: the session that started last in --mcp-dir)")
    mcp.add_argument("--mcp-dir", default=str(pipeline.ROOT / "output" / "mcp"),
                     help="folder with the run folders of the demonstration (default: output/mcp of this repository)")
    mcp.add_argument("--config-dir", default=str(pipeline.ROOT / "config"), help="folder with theses.yaml (default: config of this repository)")
    mcp.set_defaults(func=cmd_mcp_check)
    return parser


def cmd_mcp_demo(args: argparse.Namespace) -> int:
    import os
    import subprocess

    from .ai.demo import DemoError, claude_command, preflight, server_args, warm_command

    root = pipeline.ROOT
    print(f"portfolio mcp-demo: the demonstration session in {root}")
    try:
        claude, uvx = preflight(root, dict(os.environ))
        warm = warm_command(uvx, server_args(root))
    except (DemoError, OSError, ValueError, KeyError) as exc:
        print(f"ERROR  {exc}")
        return 1
    print("Preparing the pinned Finance Toolkit server (the first time this downloads it; later it takes seconds) ...")
    if subprocess.call(warm, cwd=root) != 0:
        print("ERROR  the Finance Toolkit server could not be installed; see the message of uv above.")
        return 1
    print("Starting Claude Code. In the session: type /mcp first (finance-toolkit only), wait for the draft, then /exit "
          "and run `portfolio mcp-check`.")
    return subprocess.call(claude_command(claude), cwd=root)


def cmd_mcp_check(args: argparse.Namespace) -> int:
    from .ai.mcp_check import CHECK, CLEAN, SPOT, check_run, latest_run, write_outputs
    from .config import ConfigError

    run = Path(args.run) if args.run else latest_run(Path(args.mcp_dir))
    if run is None:
        print(f"ERROR  no run folder in {args.mcp_dir}; start the demonstration as docs/mcp_demo.md says.")
        return 1
    print(f"portfolio mcp-check: {run}")
    print()
    try:
        out = check_run(run, Path(args.config_dir))
    except ConfigError as exc:
        print(f"ERROR  config/theses.yaml: {exc}")
        return 1
    # the check, the thesis, the session settings and the prompt as committed: otherwise the result rests on files anyone could have changed
    guarded = ["config/theses.yaml", "src/portfolio_analysis/ai", "src/portfolio_analysis/monitor/theses.py",
               "src/portfolio_analysis/check.py", "src/portfolio_analysis/cli.py", ".claude/mcp-demo", "prompts"]
    status = pipeline._git("status", "--porcelain", "--", *guarded)
    if status:
        changed = "cannot read the git status" if status == "unknown" else "uncommitted changes in " + ", ".join(
            line[3:] for line in status.splitlines())
        out.findings.append(Finding("WARN", "git", f"{changed}; the check ran on files that are not committed"))
    spot = write_outputs(out, dt.datetime.now().astimezone())
    _print_findings(out.findings)
    traced = list(out.traced.values())
    from_calls = sum(1 for s, _ in traced if s.startswith("call "))
    from_theses = sum(1 for s, _ in traced if s.startswith("thesis "))
    years = sum(1 for s, _ in traced if s == "period")
    print(f"Tool output: {out.calls} call(s), {out.cells} values. Draft: {len(out.numbers)} numbers, {len(traced)} traced "
          f"({from_calls} to the tool output, {from_theses} to the thesis, {years} years as periods).")
    n_err, warn_text = _counts(out.findings)
    if n_err:
        print(f"Result: {n_err} error{'s' if n_err != 1 else ''}, {warn_text}. The draft has numbers that cannot be traced; "
              f"it is not a result. Details in {run / CHECK}.")
        return 1
    if spot["checked"] < spot["size"]:
        print(f"Spot check: {spot['checked']} of {spot['size']} numbers checked against a second source. Fill in the last "
              f"three columns of {run / SPOT} in VS Code and run the check again.")
    else:
        print(f"Spot check: all {spot['size']} numbers checked: {spot['equal']} equal, {spot['explained']} different with a note.")
    print(f"Result: OK, {warn_text}. The draft without its tags: {run / CLEAN}.")
    return 0


SITE_FILES = re.compile(r"(?:[\w\-]+\.html|assets/[\w.\-]+|\.nojekyll)")


def write_folder(files: dict[str, bytes], target: Path) -> None:
    """Replace `target` as a whole with `files`: written next to it first, then swapped, so a failure leaves the old one.

    Only a folder that holds nothing but a previous site (pages, assets/, .nojekyll) is replaced: a mistyped
    --output-dir such as `output` must never delete private outputs.
    """
    import shutil

    target = Path(target)
    if target.exists():
        found = [p.relative_to(target).as_posix() for p in target.rglob("*") if p.is_file()]
        foreign = [f for f in found if not SITE_FILES.fullmatch(f)]
        if foreign or (found and ".nojekyll" not in found):
            raise OSError(f"{target} holds other files than a site built by `portfolio site` "
                          f"({(foreign or found)[:3]}); it is not replaced")
    tmp, old = target.with_name(target.name + ".tmp"), target.with_name(target.name + ".old")
    for folder in (tmp, old):
        if folder.exists():
            shutil.rmtree(folder)
    for name, content in files.items():
        path = tmp / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    if target.exists():
        target.rename(old)
    tmp.rename(target)
    if old.exists():
        shutil.rmtree(old)


def cmd_site(args: argparse.Namespace) -> int:
    from .cockpit.data import OutputError, Project, changed_config, final_measurements, read_model, read_runs, writer_of
    from .site.build import build_site
    from .site.public import PrivacyError, gather, gather_model

    started = dt.datetime.now().astimezone()
    print("portfolio site" + (" (draft)" if args.draft else ""))
    print()
    result = run_checks(Path(args.config_dir), Path(args.reference_dir))
    if result.errors:
        _print_findings(result.findings)
        print("Result: the configuration has errors (see `portfolio check`); no site was built.")
        return 1
    status = pipeline._git("status", "--porcelain")
    if status and not args.draft:
        print("ERROR  the working tree has uncommitted changes; the public site is only built from committed code and configuration.")
        print("       Commit first, or run with --draft to see a draft in output/site_draft/ (private).")
        return 1
    out_dir = Path("output/site_draft") if args.draft and args.output_dir == "site" else Path(args.output_dir)
    command = "portfolio site" + (" --draft" if args.draft else "")
    run_dir = pipeline.new_run_dir(Path(args.runs_dir), started)
    findings, outputs, extra = [f for f in result.findings if f.level != "INFO"], {}, {"draft": args.draft}

    project = Project(Path(".").resolve())
    dates = final_measurements(Path(args.live_dir))
    try:
        if not dates:
            raise PrivacyError(f"no final live measurement in {args.live_dir}; run `portfolio live` first")
        runs, _ = read_runs(project, Path(args.runs_dir))
        folder = Path(args.live_dir) / dates[-1].isoformat()
        run, written, notices = writer_of(runs, project, folder, "daily.parquet")
        if run is None or notices:
            raise PrivacyError(f"the measurement of {dates[-1]} is not the one its run wrote, or no run manifest names it: "
                               + "; ".join(n.text for n in notices))
        shown = ["monthly.parquet"] + (["report.json"] if (folder / "report.json").exists() else [])
        if not set(shown) <= written:
            raise PrivacyError(f"{sorted(set(shown) - written)} in {folder} were not written by run {run.name}")
        for name in changed_config(project, run):
            findings.append(Finding("WARN", "Public site", f"{name} changed since run {run.name} measured {dates[-1]}; the "
                                                           "site shows that measurement as it was made"))
        data = gather(Path(args.live_dir), Path(args.docs_dir), dates, run.name, run.download)
        # the backtest and the layer: only an analysis that is the output of its run, with the export of the same run
        model = read_model(project, runs)
        refused = [n.text for n in model.notices if n.level == "error"]
        if model.run is None or model.returns is None or refused:
            raise PrivacyError("the model analysis cannot be published as it is: "
                               + "; ".join(refused or [n.text for n in model.notices] or ["no run manifest names it"]))
        # the backtest page says "today's selection": an analysis made before a change of the configuration is not
        changed = changed_config(project, model.run)
        if changed and not args.draft:
            raise PrivacyError(f"{changed} changed since run {model.run.name} made the model analysis, so it would not show "
                               "today's selection; run `portfolio run` first")
        for n in model.notices:
            findings.append(Finding("WARN", "Public site", f"model analysis: {n.text}"))
        data.tables = gather_model(model.tables, model.returns, model.groups)
        data.model_run, data.model_download = model.run.name, model.download
        files = build_site(data)
        write_folder(files, out_dir)
        outputs = {f"{pipeline._rel(out_dir)}/{name}": raw.sha256(out_dir / name) for name in sorted(files)}
        extra["measurement_date"] = dates[-1].isoformat()
    except (PrivacyError, OutputError, OSError, ValueError, KeyError, TypeError, AssertionError) as exc:
        findings.append(Finding("ERROR", "Public site", f"{type(exc).__name__}: {exc}" if not isinstance(exc, PrivacyError) else str(exc)))
    manifest = pipeline.write_manifest(run_dir, command, result.config, [], None, outputs, started, findings, extra)
    _print_findings(findings)
    print(f"Run manifest: {manifest}")
    n_err, warn_text = _counts(findings)
    if n_err:
        print(f"Result: {n_err} error{'s' if n_err != 1 else ''}, {warn_text}. No site was written.")
        return 1
    pages = sorted(n for n in files if n.endswith(".html"))
    print(f"Result: OK, {warn_text}. {len(pages)} pages written to {out_dir}: {', '.join(pages)}.")
    if not args.draft:
        print("Check the change with `git status` and `git diff --stat site/` before it is committed; it is public once pushed.")
        print("Until site/ is committed (or restored), a new build is refused, because the working tree has changes.")
    return 0


def cockpit_command(port: int) -> list[str]:
    """Streamlit on localhost only and without usage statistics (D42).

    Command-line options override any Streamlit config file. Headless, so
    Streamlit never asks for an email address on its first start; the
    command prints the address to open instead.
    """
    app = Path(__file__).resolve().parent / "cockpit" / "app.py"
    return [sys.executable, "-m", "streamlit", "run", str(app),
            "--server.address", "localhost", "--browser.serverAddress", "localhost",
            "--browser.gatherUsageStats", "false", "--server.headless", "true", "--client.toolbarMode", "viewer",
            "--server.port", str(port)]


def cmd_cockpit(args: argparse.Namespace) -> int:
    import os
    import subprocess

    from .cockpit.ui import PROJECT_ENV

    project = Path(args.project_dir).resolve()
    if not (project / "config").is_dir():
        print(f"ERROR  {project} has no config/ folder; give the repository folder with --project-dir.")
        return 1
    print(f"portfolio cockpit: the outputs in {project} (private: this computer only).")
    print(f"Open http://localhost:{args.port} in your browser (Ctrl+click). Stop the cockpit with Ctrl+C.")
    env = {**os.environ, PROJECT_ENV: str(project)}
    return subprocess.call(cockpit_command(args.port), env=env)


def _label(value: str) -> str:
    try:
        parsed = dt.datetime.strptime(value, raw.LABEL_FORMAT)
    except ValueError:
        parsed = None
    if parsed is None or parsed.strftime(raw.LABEL_FORMAT) != value:
        raise argparse.ArgumentTypeError(f"{value!r} is not a raw folder name in the form YYYYMMDD-HHMM (for example 20261130-2240)")
    return value


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")  # a Windows console without UTF-8 must not crash on a pie name
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
