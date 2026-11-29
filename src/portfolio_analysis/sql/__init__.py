"""Data-quality checks in SQL, run with DuckDB on the tables of a pipeline stage.

Every .sql file in a stage folder (for example sql/market/) is one check: a
SELECT that returns the rows that break a rule. No rows means the check passes.
The first line of each file is a comment that says what the check means; it is
used in the message when the check fails.
"""

from dataclasses import dataclass
from pathlib import Path

import duckdb
import pandas as pd

SQL_DIR = Path(__file__).parent


@dataclass(frozen=True)
class SqlCheck:
    name: str
    description: str
    violations: pd.DataFrame


def _description(text: str, name: str) -> str:
    first = text.lstrip().splitlines()[0] if text.strip() else ""
    if not first.startswith("--"):
        raise ValueError(f"{name}: the first line must be a comment that describes the check")
    return first.removeprefix("--").strip()


def run_checks(stage: str, tables: dict[str, pd.DataFrame]) -> list[SqlCheck]:
    """Run every check of one stage on the given tables; returns one result per check, in file order."""
    files = sorted((SQL_DIR / stage).glob("*.sql"))
    if not files:
        raise FileNotFoundError(f"no SQL checks found in {SQL_DIR / stage}")
    con = duckdb.connect()
    try:
        for name, frame in tables.items():
            con.register(name, frame)
        results = []
        for path in files:
            text = path.read_text(encoding="utf-8")
            results.append(SqlCheck(path.stem, _description(text, path.name), con.execute(text).df()))
        return results
    finally:
        con.close()
