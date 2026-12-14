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
    portfolio cockpit                       the private cockpit in the browser, on localhost only (reads outputs)

Run it from the repository root.
"""

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

import pandas as pd

from . import pipeline
from .check import CheckResult, Finding, run_checks
from .config import build_holdings, separate_layers
from .data import raw
from .model.analysis import SERIES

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
    print(f"portfolio check: {config_dir}/instruments.csv, portfolio.yaml, analysis.yaml and {args.reference_dir}/price_overrides.csv, price_flags_reviewed.csv")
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
    targets = f"{market_dir}, {model_dir} or {powerbi_dir}"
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
    if analysis is not None:
        try:
            outputs = pipeline.write_run(md, analysis, market_dir, model_dir, powerbi_dir, {"run": pipeline._rel(run_dir), "command": command})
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
    print(f"Run manifest: {manifest}")
    if n_err:
        print(f"Result: {n_err} error{'s' if n_err != 1 else ''}, {warn_text}. "
              + ("Nothing was written to " + targets if not outputs else "Not every folder was written; see the manifest")
              + "; fix the errors and run again" + ("." if args.offline else f" with --offline {md.raw_folder.name}."))
        return 1
    print(f"Result: OK, {warn_text}. Written: market data to {market_dir}, model and risk tables to {model_dir}, "
          f"{len(analysis.powerbi)} Power BI tables to {powerbi_dir}. Refresh the report in Power BI Desktop.")
    return 0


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

    cockpit = commands.add_parser("cockpit", help="the private cockpit in the browser, on this computer only (reads, never writes)")
    cockpit.add_argument("--project-dir", default=".", help="the folder whose outputs are shown (default: the current folder)")
    cockpit.add_argument("--port", type=int, default=8501, help="local port (default: 8501)")
    cockpit.set_defaults(func=cmd_cockpit)
    return parser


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
