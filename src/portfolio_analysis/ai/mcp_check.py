"""`portfolio mcp-check`: every number in the draft note comes from the recorded tool output (docs/tool_design.md, D48).

The run folder `output/mcp/<session>/` holds what the hooks of `capture` recorded
(`session.json`, `tool_log.jsonl`) and the draft Claude wrote (`draft.md`). Each
number in the draft must be followed by its source tag:

    64.9% [[NVDA|get_gross_margin|2025]]     a value of the tool output: ticker, indicator, period
    -20% [[thesis|ai_bottlenecks]]           a limit, window or month count of the latest version of that thesis

Every value of the tool output becomes a cell with a ticker, a period and its
indicator names (the name the call asked for, the row's line such as "Revenue",
"growth" when the call asked for growth). A tag must name exactly one value: its
ticker, its period and indicator names of that cell, with "+growth" for a growth
figure and only then. The number must equal that value rounded half up to the
decimals written (after x100 for a "%"), with at least two significant digits and
no more decimals than the server gives. A year may stand without a tag when it is
a period of the tool output and reads as a year ("in 2025", a table header, a
range). Every other number, every number in words or as a symbol such as "½", a
tag that follows no number and text glued to a number or a tag is an error.

When the draft passes, the command draws a seeded sample of five traced numbers
into `spot_check.csv`, which Cas fills in from a second source (the annual
report); a later run evaluates what he filled in. Outputs: `check.json` always,
`draft_clean.md` (the draft without its tags) and `spot_check.csv` when there is
no error. Nothing goes over the network.
"""

import csv
import datetime as dt
import hashlib
import json
import math
import os
import random
import re
import unicodedata
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from ..check import Finding
from ..monitor.theses import FILE as THESES_FILE
from ..monitor.theses import read_theses
from .capture import DRAFT, KEY_ENV, LOG, SESSION

CHECK = "check.json"
CLEAN = "draft_clean.md"
SPOT = "spot_check.csv"
SPOT_SIZE = 5
SPOT_COLUMNS = ["line", "number_in_draft", "ticker", "indicator", "period", "tool_value",
                "second_source_value", "second_source", "note"]
PERIOD_COLUMNS = {"date", "period", "year", "fiscal year", "fiscal_year"}
TICKER_COLUMNS = {"ticker", "symbol"}
PERIOD_LABEL = re.compile(r"^\d{4}(?:Q[1-4]|-\d{2}(?:-\d{2})?)?$")
LABEL_ARGUMENTS = ("growth", "indicator", "tickers")  # arguments the labels of a call rest on (A43)
IGNORED = re.compile(r"is not a parameter of|(?:is|are) not used by")  # how the server notes an argument it did not apply

# every dash of Unicode (category Pd), the minus signs and the signs that look like one
DASHES = "".join(sorted({chr(c) for c in range(0x10000) if unicodedata.category(chr(c)) == "Pd"}
                        | set("−⁻₋➖﹣－-")))
DASH = "[" + re.escape(DASHES) + "]"
NUMBER = r"(?P<sign>[-+−]?)(?P<int>\d{1,3}(?:,\d{3})+|\d+)(?P<frac>\.\d+)?(?P<pct>\s?%)?"
TOKEN = re.compile(r"(?P<tag>\[\[[^\[\]]*\]\])|" + NUMBER)
EMPHASIS = re.compile(r"[*_]+")
BETWEEN = re.compile(r"^[\s*_]*$")  # what may stand between a number and its tag (markdown emphasis)
TAG_AND_SPACE = re.compile(r"\s*\[\[[^\[\]]*\]\]")
YEAR_CONTEXT = re.compile(r"(?:\b(?:in|fy|fiscal|year|years|since|from|to|and|until|through|between|of|for|by|the|during|over|"
                          r"before|after)\s+|\bfy\s?|\w's\s+|\(\s*|\|\s*|^\s*#+\s*|^\s*)$", re.IGNORECASE)
UNIT_AFTER_TAG = re.compile(r"^[\s*_]*(?:percent|pct|per cent|x|times|bn|billion|mn|million|thousand|trillion|bps?|pp|basis|percentage)\b",
                            re.IGNORECASE)
NUMBER_WORDS = re.compile(
    r"\b(?:(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|"
    r"nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred|thousand|million|billion|trillion|dozen)"
    r"(?:s|fold|th|ths)?|thirds?|quarters?|halves|percent|per cent|percentage points?|basis points?|bps|half|halved|"
    r"double|doubled|triple|tripled|twice)\b",
    re.IGNORECASE)
HIDDEN = {"Cc", "Cf", "Co", "Cs", "Nl", "No"}  # control, format (zero-width, bidi), private, numbers as letters or symbols
HTML = re.compile(r"&(?:#\d+|#x[0-9a-fA-F]+|[A-Za-z]\w*);|<[A-Za-z!/][^>]*>")
CONTINUES = re.compile(r"^\s*(?:[-*+]\s|\d+[.)]\s|\||#|>)")  # a line that starts a list item, table row, heading or quote
RECOMMENDATION = re.compile(r"\b(buy|sell|overweight|underweight|price target|target price)\b", re.IGNORECASE)


@dataclass(frozen=True)
class Number:
    line: int
    text: str
    value: Decimal
    decimals: int
    percent: bool
    tag: str | None = None  # the text between [[ and ]], or None
    problem: str | None = None  # how it is written makes it unclear which number it is
    year_like: bool = False  # four digits without sign, comma or "%", where a year is read


@dataclass(frozen=True)
class Cell:
    ticker: str | None  # casefolded
    period: str | None
    indicators: frozenset[str]  # casefolded: the indicator asked for, the row's line, the metric column
    growth: bool
    value: Decimal
    call: int  # line of tool_log.jsonl, from 1


@dataclass
class Outcome:
    run: Path
    findings: list[Finding] = field(default_factory=list)
    numbers: list[Number] = field(default_factory=list)
    traced: dict[int, tuple[str, Decimal]] = field(default_factory=dict)  # index of a number -> (source, value it matched)
    calls: int = 0
    cells: int = 0
    draft: str | None = None
    draft_sha256: str | None = None

    @property
    def errors(self) -> list[Finding]:
        return [f for f in self.findings if f.level == "ERROR"]


def _fold(text) -> str:
    return str(text).strip().casefold()


# --- reading numbers ---------------------------------------------------------------------------------------------

def parse_number(m: re.Match, line: int, text: str, lead: str = "") -> Number:
    """A number as written: its value, its decimals, whether it is a percentage, and what makes it unclear.

    `lead` is the end of the previous line when markdown joins it to this one, so a sign there counts."""
    sign = m.group("sign")
    start = m.start("sign") if sign else m.start("int")
    raw_before = lead + text[:start]
    before = EMPHASIS.sub("", raw_before)  # emphasis does not separate a sign or a dot from its number: -**14.9%**
    four = sign == "" and not m.group("pct") and re.fullmatch(r"\d{4}", m.group("int") + (m.group("frac") or "")) is not None
    prev = before[-1:] if before else ""
    problem, ranged = None, False
    if sign == "-" and prev and (prev.isalnum() or prev in "." + DASHES):
        sign, start, ranged = "", m.start("int"), prev.isdigit()  # a hyphen between two numbers or words (2023-2025)
        four = re.fullmatch(r"\d{4}", m.group("int")) is not None and not m.group("frac") and not m.group("pct")
        if not ranged:
            problem = "a dash directly before a number reads as a minus; write the number with a space or a sign"
    elif not sign and prev and prev in DASHES:
        ranged = before[-2:-1].isdigit()
        if not ranged:
            problem = "a dash directly before a number reads as a minus; write - or no dash"
    elif re.search(r"\S\s+" + DASH + r"\s+$", before):  # "was - 14.9%"; a list item "- 20.7%" is not one
        ranged = four and re.search(r"\d\s+" + DASH + r"\s+$", before) is not None  # 2023 - 2025
        if not ranged:
            problem = "a dash before a number reads as a minus; write the sign next to the number"
    if prev in (".", ","):
        problem = f"a number directly after {prev!r} reads as another number; write it in full (0.73, not .73)"
    elif before.rstrip()[-1:] == "(" and not four:  # also "( 14.9%" and a parenthesis at the end of the previous line
        problem = "a parenthesis directly before a number can read as negative; leave it out"
    elif prev == "]":
        problem = "a number directly after a tag is glued to it; put a space or a word between them"
    digits = m.group("int").replace(",", "") + (m.group("frac") or "")
    value = Decimal(digits)
    if sign in ("-", "−"):
        value = -value
    decimals = len(m.group("frac")) - 1 if m.group("frac") else 0
    written = text[start:m.end()].strip()
    after = EMPHASIS.sub("", text[m.end():m.end() + 12])
    year_like = four and (ranged or bool(YEAR_CONTEXT.search(before)) or re.match(r"\s*" + DASH + r"\s*\d{4}\b", after) is not None)
    return Number(line, written, value, decimals, bool(m.group("pct")), None, problem, year_like)


def numbers_in(draft: str, findings: list[Finding] | None = None) -> list[Number]:
    """Every number of the draft outside the tags, with the tag that directly follows it.

    A tag that follows no number, and text glued to the end of a tag, go to `findings` as errors."""
    found = []
    lines = draft.splitlines()
    for i, line in enumerate(lines, start=1):
        tokens = list(TOKEN.finditer(line))
        previous = lines[i - 2].rstrip() if i > 1 else ""
        for k, m in enumerate(tokens):
            if m.group("tag"):
                prev = tokens[k - 1] if k else None
                owned = prev is not None and not prev.group("tag") and BETWEEN.match(line[prev.end():m.start()])
                after = EMPHASIS.sub("", line[m.end():m.end() + 20])
                if findings is not None and not owned:
                    findings.append(Finding("ERROR", f"{DRAFT}:{i}", f"{m.group('tag')} follows no number; a tag stands directly after its number"))
                glued = bool(after) and (after[0].isalnum() or after[0] in "%" + DASHES or re.match(r"[.,]\d", after)
                                         or UNIT_AFTER_TAG.match(after))
                if findings is not None and glued:
                    findings.append(Finding("ERROR", f"{DRAFT}:{i}", f"{m.group('tag')} is followed by {after[:12]!r}; text glued to a tag "
                                                                     "or a unit after it changes the number"))
                continue
            # markdown joins a line to the one before it unless it starts a list item, a table row or a heading
            joined = k == 0 and previous and not CONTINUES.match(line) and not EMPHASIS.sub("", line[:m.start()]).strip()
            number = parse_number(m, i, line, lead=previous + " " if joined else "")
            nxt = tokens[k + 1] if k + 1 < len(tokens) else None
            if nxt is not None and nxt.group("tag") and BETWEEN.match(line[m.end():nxt.start()]):
                number = Number(number.line, number.text, number.value, number.decimals, number.percent, nxt.group("tag")[2:-2],
                                number.problem, number.year_like)
            found.append(number)
    return found


def _digits(number: Number) -> int:
    """Significant digits as written: 0.0697 has three, 75.0% has three."""
    return len(re.sub(r"^0+", "", re.sub(r"\D", "", number.text.replace("%", ""))))


def matches(number: Number, value: Decimal) -> bool:
    """Whether a value of the tool output, rounded as the number is written, is that number."""
    # ASSUMPTION A38: a value matches when, rounded half up to the decimals as written (after x100 for a "%"), it equals the number.
    shown = value * 100 if number.percent else value
    return shown.quantize(Decimal(1).scaleb(-number.decimals), rounding=ROUND_HALF_UP) == number.value


def tool_decimals(value: Decimal) -> int:
    """The decimals the server gives a value: four, and at least four significant digits."""
    # ASSUMPTION A44: the server rounds every value to four decimals and at least four significant digits (formatting_model.py, 2.4.5).
    if value == 0:
        return 4
    return max(4, 3 - math.floor(math.log10(abs(float(value)))))


# --- the tool output -------------------------------------------------------------------------------------------

def _is_table(obj) -> bool:
    return isinstance(obj, dict) and isinstance(obj.get("columns"), list) and isinstance(obj.get("rows"), list)


def _is_answer(obj) -> bool:
    return isinstance(obj, dict) and (_is_table(obj) or any(_is_table(v) for v in obj.values()) or "error" in obj)


def _parse(text: str):
    try:
        return json.loads(text, parse_float=Decimal)
    except ValueError:
        return None


def _answers(response):
    """The answers inside a recorded tool_response: the JSON text itself, the text of its content blocks, or the
    parsed object. Text deeper inside an answer is never read as JSON (an echoed input is not output)."""
    if isinstance(response, str):
        response = _parse(response)
    if isinstance(response, dict) and not _is_answer(response):
        response = response.get("content", response.get("structuredContent"))
    blocks = response if isinstance(response, list) else [response]
    for block in blocks:
        if isinstance(block, dict) and block.get("type") == "text" and isinstance(block.get("text"), str):
            block = _parse(block["text"])
        if _is_answer(block):
            yield block


def _numeric(value) -> bool:
    return isinstance(value, (int, Decimal)) and not isinstance(value, bool)


def _requested(tool_input) -> tuple[list[str], str | None, bool]:
    """The tickers (casefolded), the single indicator and whether growth was asked for."""
    if not isinstance(tool_input, dict):
        return [], None, False
    tickers = tool_input.get("tickers")
    if isinstance(tickers, str):
        tickers = [t for t in re.split(r"[,\s]+", tickers) if t]
    tickers = [_fold(t) for t in tickers if isinstance(t, str)] if isinstance(tickers, list) else []
    indicator = tool_input.get("indicator")
    if isinstance(indicator, list) and len(indicator) == 1:
        indicator = indicator[0]
    growth = tool_input.get("growth") in (True, "true", "True")
    return tickers, _fold(indicator) if isinstance(indicator, str) else None, growth


def _table_cells(table: dict, tickers: list[str], indicators: set[str], growth: bool, call: int):
    # ASSUMPTION A43: the indicator, the tickers and growth of a call, as Claude asked for them, label its output unless the server notes it ignored them.
    columns = [str(c) for c in table["columns"]]
    folded = [c.casefold() for c in columns]
    for row in table["rows"]:
        if not isinstance(row, list):
            continue
        pairs = list(zip(folded, row))
        row_period = next((str(v) for c, v in pairs if c in PERIOD_COLUMNS and v is not None), None)
        row_ticker = next((_fold(v) for c, v in pairs if c in TICKER_COLUMNS and isinstance(v, str)), None)
        lines = {_fold(v) for c, v in pairs if isinstance(v, str) and c not in PERIOD_COLUMNS | TICKER_COLUMNS}
        if row_ticker is None:
            row_ticker = next((t for t in lines if t in tickers), None)
            lines.discard(row_ticker)
        for column, value in zip(columns, row):
            c = column.casefold()
            if not _numeric(value) or c in PERIOD_COLUMNS | TICKER_COLUMNS:
                continue
            ticker, period, names = row_ticker, row_period, set(indicators) | lines
            if PERIOD_LABEL.match(column):
                period = column  # wide: a column per period
            elif c in tickers:
                ticker = c  # transposed: a column per ticker
            else:
                names.add(c)  # long: a column per metric
            if ticker is None and len(tickers) == 1:
                ticker = tickers[0]  # one ticker asked for, and the answer does not repeat it
            yield Cell(ticker, period, frozenset(names), growth, Decimal(value), call)


def _notes(answer: dict) -> list[str]:
    notes = [n for n in answer.get("_notes") or [] if isinstance(n, str)]
    for value in answer.values():
        if isinstance(value, dict):
            notes += [n for n in value.get("_notes") or [] if isinstance(n, str)]
    return notes


def read_log(path: Path, findings: list[Finding]) -> tuple[list[Cell], int]:
    """The cells of every recorded call, and the number of calls."""
    cells, calls = [], 0
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        record = _parse(line)
        if not isinstance(record, dict):
            findings.append(Finding("ERROR", f"{LOG}:{n}", "not a JSON line; the log is written by the hook only"))
            continue
        calls += 1
        tickers, indicator, growth = _requested(record.get("tool_input"))
        found = []
        for answer in _answers(record.get("tool_response")):
            named = [re.findall(r"`(\w+)`", note[:m.start()]) for note in _notes(answer) if (m := IGNORED.search(note))]
            ignored = sorted({name for names in named for name in names if name in LABEL_ARGUMENTS})
            if ignored:
                findings.append(Finding("ERROR", f"{LOG}:{n}", f"{record.get('tool_name')}: the server ignored {', '.join(ignored)}, "
                                                               "so its output does not show what was asked; no number of this call is accepted"))
                continue
            if _is_table(answer):
                found += _table_cells(answer, tickers, {indicator} if indicator else set(), growth, n)
            for key, value in answer.items():
                if not key.startswith("_") and _is_table(value):  # several indicators of one call: each under its name
                    found += _table_cells(value, tickers, {_fold(key)}, growth, n)
        if not found:
            findings.append(Finding("WARN", f"{LOG}:{n}", f"{record.get('tool_name')}: no values in this output (an error or an empty answer)"))
        cells += found
    return cells, calls


# --- the thesis ------------------------------------------------------------------------------------------------

def thesis_numbers(config_dir: Path) -> dict[str, tuple[list[Decimal], list[int]]]:
    """Per thesis id, of its latest version: the limits, and the whole numbers (months in a row, window lengths)."""
    path = config_dir / THESES_FILE
    if not path.exists():
        return {}
    numbers = {}
    for t in read_theses(path):
        limits, counts = [], []
        for c in t.versions[-1].wrong_if:
            limits.append(Decimal(str(c.limit)))
            counts.append(c.for_months)
            if m := re.fullmatch(r"(\d+)[mw]", c.window):
                counts.append(int(m.group(1)))
        numbers[t.id] = (limits, counts)
    return numbers


# --- the check -------------------------------------------------------------------------------------------------

def _trace(number: Number, cells: list[Cell], theses: dict, periods: set[str]) -> tuple[str | None, Decimal | None, str | None]:
    """(source, matched value, None) when the number is traced, else (None, None, the reason)."""
    if number.problem:
        return None, None, number.problem
    if number.tag is None:
        # ASSUMPTION A39: a year without a tag is traced when it is a period of the tool output and reads as a year.
        if number.year_like and str(number.value) in periods:
            return "period", number.value, None
        return None, None, "has no source tag [[ticker|indicator|period]] and is not a year of the tool output"
    parts = [p.strip() for p in number.tag.split("|")]
    if len(parts) == 2 and _fold(parts[0]) == "thesis":
        if parts[1] not in theses:
            return None, None, f"thesis {parts[1]!r} is not in config/{THESES_FILE}"
        limits, counts = theses[parts[1]]
        # a thesis number is written exactly: a limit as it stands or x100 with "%", a count as a whole number
        if any(number.value == (v * 100 if number.percent else v) for v in limits):
            return f"thesis {parts[1]}", number.value, None
        if not number.percent and number.decimals == 0 and int(number.value) in counts:
            return f"thesis {parts[1]}", number.value, None
        return None, None, f"is not a limit or count of the latest version of thesis {parts[1]}"
    if len(parts) != 3 or not all(parts):
        return None, None, f"tag [[{number.tag}]] is not [[ticker|indicator|period]] or [[thesis|id]]"
    ticker, indicator, period = parts
    names = [_fold(p) for p in indicator.split("+") if p.strip()]
    growth = "growth" in names
    names = [p for p in names if p != "growth"]
    if not names:
        return None, None, f"tag [[{number.tag}]] names no indicator"
    candidates = [c for c in cells if c.ticker == _fold(ticker) and c.period == period and c.growth == growth
                  and set(names) <= c.indicators]
    values = sorted({c.value for c in candidates})
    if not values:
        return None, None, f"no value in the tool output for {ticker}, {indicator}, {period}"
    if len(values) > 1:
        return None, None, f"the tag fits {len(values)} values ({', '.join(map(str, values[:3]))}); name the indicator more precisely"
    value = values[0]
    if not matches(number, value):
        return None, None, f"the tool output has {value} for {ticker}, {indicator}, {period}"
    if _digits(number) < 2:
        return None, None, "has fewer than two significant digits; write it as the tool gives it (for example 75.0%, not 1)"
    if number.decimals + (2 if number.percent else 0) > tool_decimals(value):
        return None, None, f"has more decimals than the tool output ({value})"
    return f"call {candidates[0].call}", value, None


def _key_leaks(texts: list[str]) -> bool:
    key = os.environ.get(KEY_ENV, "")
    return len(key) >= 8 and any(key in t for t in texts)


def check_run(run: Path, config_dir: Path) -> Outcome:
    out = Outcome(run)
    draft_path, log_path = run / DRAFT, run / LOG
    if not (run / SESSION).exists():
        out.findings.append(Finding("ERROR", str(run), f"no {SESSION}: not a run folder made by the demonstration's session hook"))
    if not log_path.exists():
        out.findings.append(Finding("ERROR", LOG, "no tool output was recorded; without it no number can be traced"))
    if not draft_path.exists():
        out.findings.append(Finding("ERROR", DRAFT, "there is no draft"))
    if out.errors:
        return out

    cells, out.calls = read_log(log_path, out.findings)
    out.cells = len(cells)
    periods = {c.period for c in cells if c.period}
    theses = thesis_numbers(config_dir)
    draft = draft_path.read_text(encoding="utf-8")
    out.draft, out.draft_sha256 = draft, hashlib.sha256(draft.encode("utf-8")).hexdigest()
    if _key_leaks([draft, log_path.read_text(encoding="utf-8")]):
        out.findings.append(Finding("ERROR", str(run), f"the value of {KEY_ENV} is in the draft or the log; delete the run folder"))
    out.numbers = numbers_in(draft, out.findings)
    for i, number in enumerate(out.numbers):
        source, value, reason = _trace(number, cells, theses, periods)
        if reason:
            where = f" [[{number.tag}]]" if number.tag else ""
            out.findings.append(Finding("ERROR", f"{DRAFT}:{number.line}", f"{number.text}{where}: {reason}"))
        else:
            out.traced[i] = (source, value)
    for i, line in enumerate(draft.splitlines(), start=1):
        plain = TAG_AND_SPACE.sub("", line)
        for m in NUMBER_WORDS.finditer(plain):
            out.findings.append(Finding("ERROR", f"{DRAFT}:{i}", f"{m.group(0)!r}: a number in words is not checked; write it as a "
                                                                 "figure with its tag, or leave it out"))
        for ch in sorted({ch for ch in line if unicodedata.category(ch) in HIDDEN and ch != "\t"}):
            out.findings.append(Finding("ERROR", f"{DRAFT}:{i}", f"{ch!r} (U+{ord(ch):04X}): an invisible character or a number written "
                                                                 "as a symbol or letter is not checked; write plain text"))
        for m in HTML.finditer(line):
            out.findings.append(Finding("ERROR", f"{DRAFT}:{i}", f"{m.group(0)!r}: HTML can change what a number shows; write plain markdown"))
        for m in RECOMMENDATION.finditer(plain):
            out.findings.append(Finding("WARN", f"{DRAFT}:{i}", f"{m.group(0)!r}: the note gives no buy or sell signal (D45, point 5); read it again"))
    if not out.errors:
        again = [(n.text, n.value) for n in numbers_in(clean_text(draft))]
        if again != [(n.text, n.value) for n in out.numbers]:
            out.findings.append(Finding("ERROR", DRAFT, "without its tags the draft shows other numbers than were checked"))
    if not out.numbers:
        out.findings.append(Finding("WARN", DRAFT, "the draft has no numbers"))
    return out


def clean_text(draft: str) -> str:
    return "\n".join(TAG_AND_SPACE.sub("", line) for line in draft.splitlines()) + "\n"


# --- the spot check --------------------------------------------------------------------------------------------

def spot_sample(out: Outcome) -> list[Number]:
    """Five traced numbers of the tool output, drawn with a seed from the draft: the same draft gives the same sample."""
    eligible = [n for i, n in enumerate(out.numbers) if i in out.traced and out.traced[i][0].startswith("call ")]
    rng = random.Random(int(out.draft_sha256[:16], 16))
    picked = rng.sample(range(len(eligible)), min(SPOT_SIZE, len(eligible)))
    return [eligible[k] for k in sorted(picked)]


def spot_rows(out: Outcome, sample: list[Number]) -> list[dict]:
    index = {id(n): i for i, n in enumerate(out.numbers)}
    rows = []
    for n in sample:
        ticker, indicator, period = [p.strip() for p in n.tag.split("|")]
        rows.append({"line": str(n.line), "number_in_draft": n.text, "ticker": ticker, "indicator": indicator, "period": period,
                     "tool_value": str(out.traced[index[id(n)]][1]), "second_source_value": "", "second_source": "", "note": ""})
    return rows


KEY = ["line", "number_in_draft", "ticker", "indicator", "period", "tool_value"]


def evaluate_spot(path: Path, expected: list[dict], out: Outcome) -> tuple[int, int, int]:
    """Read the filled-in spot check: (checked, of which equal, of which explained). Problems go to the findings."""
    with open(path, encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    if [{k: r.get(k, "") for k in KEY} for r in rows] != [{k: e[k] for k in KEY} for e in expected]:
        out.findings.append(Finding("ERROR", SPOT, "was drawn for another draft or was changed outside the last three columns; "
                                                   "delete it and run the check again for a new sample"))
        return 0, 0, 0
    checked = equal = explained = 0
    for r in rows:
        given = (r.get("second_source_value") or "").strip()
        if not given:
            continue
        where = f"{SPOT}: line {r['line']} ({r['number_in_draft']})"
        draft_number = numbers_in(r["number_in_draft"])
        m = re.fullmatch(NUMBER, given)
        if m is None or len(draft_number) != 1:
            out.findings.append(Finding("ERROR", where, f"second_source_value {given!r} is not one number"))
            continue
        second, number = parse_number(m, 0, given), draft_number[0]
        if second.percent != number.percent:
            out.findings.append(Finding("ERROR", where, "write the second source's value in the unit of the draft (with or without %)"))
            continue
        if not (r.get("second_source") or "").strip():
            out.findings.append(Finding("ERROR", where, "name the second source (document and page, or a link)"))
            continue
        checked += 1
        # ASSUMPTION A42: the second source agrees when its value, rounded half up to the decimals of the draft, is the number of the draft.
        if second.value.quantize(Decimal(1).scaleb(-number.decimals), rounding=ROUND_HALF_UP) == number.value:
            equal += 1
        elif (r.get("note") or "").strip():
            explained += 1
        else:
            out.findings.append(Finding("ERROR", where, f"the second source gives {given}: a difference needs a note that explains it"))
    return checked, equal, explained


def write_outputs(out: Outcome, now: dt.datetime) -> dict:
    """check.json always; draft_clean.md and the spot check only for a draft without errors. The summary of the spot check."""
    spot = {"size": 0, "checked": 0, "equal": 0, "explained": 0, "seed_from": "sha256 of draft.md"}
    if out.draft is not None and not out.errors:
        (out.run / CLEAN).write_text(clean_text(out.draft), encoding="utf-8")  # the text that was checked, not a new read
        expected = spot_rows(out, spot_sample(out))
        spot["size"] = len(expected)
        path = out.run / SPOT
        if not path.exists():
            with open(path, "w", encoding="utf-8", newline="") as f:
                writer = csv.DictWriter(f, fieldnames=SPOT_COLUMNS)
                writer.writeheader()
                writer.writerows(expected)
        else:
            spot["checked"], spot["equal"], spot["explained"] = evaluate_spot(path, expected, out)
    summary = {
        "checked_at": now.isoformat(timespec="seconds"),
        "draft_sha256": out.draft_sha256,
        "tool_calls": out.calls,
        "tool_values": out.cells,
        "numbers": len(out.numbers),
        "traced": len(out.traced),
        "spot_check": spot,
        "findings": [{"level": f.level, "location": f.location, "message": f.message} for f in out.findings],
        "result": "error" if out.errors else "ok",
    }
    if out.run.is_dir():
        (out.run / CHECK).write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return spot


def latest_run(mcp_dir: Path) -> Path | None:
    """The run folder whose session started last (by the moment, not the text, so a change of time zone does not matter)."""
    runs = []
    for info in mcp_dir.glob(f"*/{SESSION}"):
        try:
            runs.append((dt.datetime.fromisoformat(json.loads(info.read_text(encoding="utf-8"))["started"]), info.parent))
        except (ValueError, KeyError, OSError, TypeError):
            continue
    return max(runs, key=lambda r: r[0])[1] if runs else None
