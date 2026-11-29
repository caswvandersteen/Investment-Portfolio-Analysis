"""The `portfolio` command.

    portfolio check             validate config/ without network
    portfolio check --online    also look up every price and proxy symbol on Yahoo

Run it from the repository root. More commands follow in later build steps
(docs/tool_design.md, section 5).
"""

import argparse
import sys
from pathlib import Path

from .check import CheckResult, run_checks
from .config import build_holdings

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
    print(f"portfolio check: {config_dir}/instruments.csv, portfolio.yaml, analysis.yaml and {args.reference_dir}/price_overrides.csv")
    if args.online:
        print("Looking up every price and proxy symbol on Yahoo (this takes about a minute) ...")
    print()
    result = run_checks(config_dir, Path(args.reference_dir), online=args.online)
    _print_result(result, args.online)
    return 1 if result.errors else 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="portfolio", description="Thesis-driven portfolio: configuration, data and analysis.")
    commands = parser.add_subparsers(dest="command", required=True)

    check = commands.add_parser("check", help="validate the configuration in config/")
    check.add_argument("--online", action="store_true", help="also check every price and proxy symbol on Yahoo")
    check.add_argument("--config-dir", default="config", help="folder with the config files (default: config)")
    check.add_argument("--reference-dir", default="data/reference", help="folder with price_overrides.csv (default: data/reference)")
    check.set_defaults(func=cmd_check)
    return parser


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")  # a Windows console without UTF-8 must not crash on a pie name
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
