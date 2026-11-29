"""The `portfolio` command.

    portfolio check                         validate config/ without network
    portfolio check --online                also look up every price and proxy symbol on Yahoo
    portfolio data                          download market data, check it and write data/processed/market/
    portfolio data --offline YYYYMMDD-HHMM  the same from a stored raw download, without network

Run it from the repository root. More commands follow in later build steps
(docs/tool_design.md, section 5).
"""

import argparse
import datetime as dt
import sys
from pathlib import Path

import pandas as pd

from . import pipeline
from .check import CheckResult, Finding, run_checks
from .config import build_holdings
from .data import raw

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
        print(f"{len(cfg.instruments)} instruments, {len(cfg.portfolio.versions)} portfolio version(s), "
              f"latest: version {latest.version} valid from {latest.valid_from}, {len(latest.pies)} pies, {n_holdings} holdings.")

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
    inputs = [config_dir / n for n in ["instruments.csv", "portfolio.yaml", "analysis.yaml"]]
    inputs += [reference_dir / n for n in ["price_overrides.csv", "price_flags_reviewed.csv"]]
    run_dir = pipeline.new_run_dir(Path(args.runs_dir), started)
    try:
        if args.offline:
            folder = raw_root / args.offline
        else:
            folder = pipeline.download_market_data(cfg, raw_root, started)
            print(f"Raw download stored in {folder}")
        md = pipeline.process_market_data(cfg, folder, reference_dir)
    except raw.RawDataError as exc:
        findings = [Finding("ERROR", "Raw data", str(exc))]
        manifest = pipeline.write_manifest(run_dir, command, cfg, inputs, None, {}, started, findings)
        print(f"ERROR  {exc}")
        print(f"Run manifest: {manifest}")
        print(f"Result: 1 error. Nothing was written to {market_dir}.")
        return 1

    findings = [f for f in result.findings if f.level != "INFO"] + md.findings
    outputs = {} if md.errors else pipeline.write_market_data(md, market_dir, {"run": pipeline._rel(run_dir), "command": command})
    manifest = pipeline.write_manifest(run_dir, command, cfg, inputs, md, outputs, started, findings)

    _print_findings(findings)
    if md.last_dates:
        print("Latest data: " + ", ".join(f"{k} {v}" for k, v in md.last_dates.items()))
    if md.coverage is not None:
        dates = pd.to_datetime(cfg.analysis["display"]["coverage_dates"])
        cov = md.coverage.asof(dates)
        print("Coverage of portfolio weight: " + ", ".join(f"{d.date()} {v:.1%}" for d, v in cov.items())
              + f", latest {md.coverage.iloc[-1]:.1%}")
    if md.returns_total is not None:
        print(f"EUR returns: {md.returns_total.shape[1]} instruments, {md.returns_total.index.min().date()} to {md.returns_total.index.max().date()}")
    print(f"Run manifest: {manifest}")
    n_err, n_warn = len([f for f in findings if f.level == "ERROR"]), len([f for f in findings if f.level == "WARN"])
    warn_text = f"{n_warn} warning{'s' if n_warn != 1 else ''}"
    if n_err:
        print(f"Result: {n_err} error{'s' if n_err != 1 else ''}, {warn_text}. Nothing was written to {market_dir}; "
              "fix the errors and run again" + ("." if args.offline else f" with --offline {folder.name}."))
        return 1
    print(f"Result: OK, {warn_text}. Market data written to {market_dir} ({len(outputs)} files, with run.json).")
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
    return parser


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
