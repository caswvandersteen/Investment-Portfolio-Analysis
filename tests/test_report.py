"""The Power BI report shows no result typed in by hand (D33).

The report definition in powerbi/ is text (PBIR). These tests read it and stop
when a date range is stored in a slicer (it would stay at that date after the
next run), when a reference line has a fixed value instead of a measure, or
when a text in the report holds a typed-in decimal number such as "0.62".
Layout values (axis ranges, line widths) are numbers without quotes and are
allowed.
"""

import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
REPORT = ROOT / "powerbi" / "portfolio_dashboard.Report" / "definition"
DECIMAL = re.compile(r"\d[.,]\d")


def report_files() -> list[Path]:
    return sorted(REPORT.rglob("*.json"))


def literals(node, path=()):
    """Every Literal value in a report file, with the keys leading to it."""
    if isinstance(node, dict):
        literal = node.get("Literal")
        if isinstance(literal, dict) and "Value" in literal:
            yield path, literal["Value"]
        for key, value in node.items():
            yield from literals(value, (*path, key))
    elif isinstance(node, list):
        for i, value in enumerate(node):
            yield from literals(value, (*path, i))


def all_literals() -> list[tuple[str, tuple, str]]:
    return [(f.relative_to(REPORT).as_posix(), path, value)
            for f in report_files() for path, value in literals(json.loads(f.read_text(encoding="utf-8")))]


def test_the_report_definition_is_found():
    visuals = list(REPORT.glob("pages/*/visuals/*/visual.json"))
    assert len(visuals) > 10, f"no report definition found under {REPORT}"
    assert any("ReferenceLine" in key for v in visuals for key in json.loads(v.read_text(encoding="utf-8"))["visual"].get("objects", {}))


def test_no_date_is_stored_in_the_report():
    stored = [(f, v) for f, _, v in all_literals() if str(v).startswith("datetime'")]
    assert not stored, f"a date is stored in the report (clear the slicer, D33): {stored}"


def test_no_text_holds_a_typed_in_decimal_number():
    typed = [(f, v) for f, _, v in all_literals() if str(v).startswith("'") and DECIMAL.search(v)]
    assert not typed, f"a text in the report holds a number typed in by hand; read it from a measure (D33): {typed}"


@pytest.mark.parametrize("visual", sorted(REPORT.glob("pages/*/visuals/*/visual.json")), ids=lambda p: p.parent.name)
def test_every_reference_line_reads_a_measure(visual):
    objects = json.loads(visual.read_text(encoding="utf-8"))["visual"].get("objects", {})
    for key, lines in objects.items():
        if "ReferenceLine" not in key:
            continue
        for line in lines:
            value = line["properties"].get("value", {}).get("expr", {})
            assert "Measure" in value, f"{visual.parent.name} {key}: the line has a fixed value {value}; bind it to a measure (D33)"
