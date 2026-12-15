"""config/theses.yaml: Cas's theses and what would prove them wrong (docs/tool_design.md, section 3.7, D46).

The file is public: statements, criteria and reasons, never an amount. It is read
as strictly as portfolio.yaml: an unknown or missing key, a value of the wrong
type or a date out of order is a ConfigError. The content checks (signals,
windows, pies, limits, amounts in the text) are in `check_theses`, which
`portfolio check` runs; the Git dates are in recorded.py.

    theses:
      - id: complementary_blocks
        scope: portfolio          # portfolio, block (with subject A or B) or pie (with subject: the pie)
        versions:
          - valid_from: 2027-01-01
            reason: First version
            statement: Block B protects the portfolio when inflation and real rates hurt block A.
            wrong_if:             # at least one criterion
              - signal: block_correlation
                window: 52w
                above: 0.85       # or below:
                for_months: 6     # met at this many evaluated month-ends in a row
                note: optional explanation
        reviews:                  # optional, added by Cas when a criterion was met
          - date: 2028-03-05
            decision: kept        # kept, revised (a new version from that date) or retired (no longer evaluated)
            reason: ...
"""

import datetime as dt
import math
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from ..config import Config, ConfigError, _date, _keys, _load_yaml, _StrictLoader, looks_like_amount
from .signals import SIGNALS

FILE = "theses.yaml"
ID = re.compile(r"^[a-z][a-z0-9_]*$")
SCOPES = ("portfolio", "block", "pie")
DECISIONS = ("kept", "revised", "retired")


@dataclass(frozen=True)
class Criterion:
    signal: str
    window: str
    direction: str  # above or below
    limit: float
    for_months: int
    pie: str | None = None
    note: str = ""

    def met(self, value: float) -> bool:
        return value > self.limit if self.direction == "above" else value < self.limit

    def describe(self) -> str:
        subject = f" ({self.pie})" if self.pie else ""
        return f"{self.signal}{subject} over {self.window} {self.direction} {self.limit:g}, {self.for_months} month-end(s) in a row"


@dataclass(frozen=True)
class Version:
    valid_from: dt.date
    reason: str
    statement: str
    wrong_if: tuple[Criterion, ...]
    raw: dict = field(compare=False, repr=False)  # as written, to compare with the version that was committed


@dataclass(frozen=True)
class Review:
    date: dt.date
    decision: str
    reason: str
    raw: dict = field(compare=False, repr=False)


@dataclass(frozen=True)
class Thesis:
    id: str
    scope: str
    subject: str | None
    versions: tuple[Version, ...]
    reviews: tuple[Review, ...]

    @property
    def head(self) -> dict:
        """What a thesis is about; frozen once a version of it is committed, like the versions."""
        return {"scope": self.scope, "subject": self.subject}

    @property
    def retired(self) -> dt.date | None:
        return next((r.date for r in self.reviews if r.decision == "retired"), None)

    @property
    def label(self) -> str:
        return self.scope if self.subject is None else f"{self.scope} {self.subject}"


def _text(value, loc: str, problems: list, required: bool = True) -> str:
    if value is None and not required:
        return ""
    if not isinstance(value, str) or not value.strip():
        problems.append((loc, "must be a non-empty text"))
        return ""
    return value.strip()


def _criterion(c, loc: str, problems: list) -> Criterion | None:
    if not isinstance(c, dict):
        problems.append((loc, "must be a mapping with signal, window, above or below, and for_months"))
        return None
    _keys(c, ["signal", "window", "for_months"], loc, problems, optional=("above", "below", "pie", "note"))
    directions = [d for d in ("above", "below") if d in c]
    if len(directions) != 1:
        problems.append((loc, "needs exactly one of above and below"))
        return None
    limit = c[directions[0]]
    if not isinstance(limit, (int, float)) or isinstance(limit, bool) or not math.isfinite(limit):
        problems.append((f"{loc}.{directions[0]}", f"{limit!r} is not a finite number"))
        return None
    months = c.get("for_months")
    if not isinstance(months, int) or isinstance(months, bool) or months < 1:
        problems.append((f"{loc}.for_months", f"{months!r} is not a whole number of at least 1"))
        return None
    pie = c.get("pie")
    if pie is not None and not isinstance(pie, str):
        problems.append((f"{loc}.pie", f"{pie!r} is not text; put it in quotes"))
        return None
    signal, window = c.get("signal"), c.get("window")
    if not isinstance(signal, str) or not isinstance(window, str):
        problems.append((loc, "signal and window must be text"))
        return None
    return Criterion(signal, window, directions[0], float(limit), months, pie, _text(c.get("note"), f"{loc}.note", problems, False))


def read_theses(path: Path) -> list[Thesis]:
    """The theses in `path`; a ConfigError lists every structural problem."""
    return parse_theses(_load_yaml(path), path.name)


def theses_from_text(text: str, loc: str = FILE) -> list[Thesis]:
    """The theses in the text of a theses.yaml (a committed one), read as strictly as the file itself."""
    try:
        data = yaml.load(text, Loader=_StrictLoader)
    except yaml.YAMLError as exc:
        raise ConfigError([(loc, f"invalid YAML: {exc}")]) from None
    return parse_theses(data, loc)


def parse_theses(data, loc: str) -> list[Thesis]:
    problems: list[tuple[str, str]] = []
    if not isinstance(data, dict):
        raise ConfigError([(loc, "must be a mapping with the key theses")])
    _keys(data, ["theses"], loc, problems)
    raw_theses = data.get("theses")
    if not isinstance(raw_theses, list) or not raw_theses:
        raise ConfigError(problems + [(loc, "theses must be a non-empty list")])
    theses = []
    for i, t in enumerate(raw_theses, start=1):
        tloc = f"{loc} theses[{i}]"
        if not isinstance(t, dict):
            problems.append((tloc, "must be a mapping"))
            continue
        _keys(t, ["id", "scope", "versions"], tloc, problems, optional=("subject", "reviews"))
        thesis_id = t.get("id")
        if not isinstance(thesis_id, str) or not ID.match(thesis_id):
            problems.append((f"{tloc}.id", f"{thesis_id!r} must be lower-case letters, digits and _, starting with a letter"))
            continue
        tloc = f"{loc} {thesis_id}"
        scope, subject = t.get("scope"), t.get("subject")
        if scope not in SCOPES:
            problems.append((f"{tloc}.scope", f"{scope!r} is not one of {', '.join(SCOPES)}"))
        elif scope == "portfolio" and subject is not None:
            problems.append((f"{tloc}.subject", "a thesis on the portfolio has no subject"))
        elif scope != "portfolio" and not isinstance(subject, str):
            problems.append((f"{tloc}.subject", f"a thesis on a {scope} needs its {scope} as text"))

        versions = []
        raw_versions = t.get("versions")
        if not isinstance(raw_versions, list) or not raw_versions:
            problems.append((f"{tloc}.versions", "must be a non-empty list"))
            raw_versions = []
        for j, v in enumerate(raw_versions, start=1):
            vloc = f"{tloc} versions[{j}]"
            if not isinstance(v, dict):
                problems.append((vloc, "must be a mapping"))
                continue
            _keys(v, ["valid_from", "reason", "statement", "wrong_if"], vloc, problems)
            valid_from = _date(v.get("valid_from"), f"{vloc}.valid_from", problems)
            raw_criteria = v.get("wrong_if")
            if not isinstance(raw_criteria, list) or not raw_criteria:
                problems.append((f"{vloc}.wrong_if", "needs at least one criterion (D46)"))
                raw_criteria = []
            criteria = [_criterion(c, f"{vloc} wrong_if[{k}]", problems) for k, c in enumerate(raw_criteria, start=1)]
            reason = _text(v.get("reason"), f"{vloc}.reason", problems)
            statement = _text(v.get("statement"), f"{vloc}.statement", problems)
            if valid_from is not None and all(criteria):
                versions.append(Version(valid_from, reason, statement, tuple(criteria), v))
        dates = [v.valid_from for v in versions]
        if dates != sorted(set(dates)):
            problems.append((f"{tloc}.versions", "valid_from must increase from version to version"))

        reviews = []
        raw_reviews = t.get("reviews", [])
        if not isinstance(raw_reviews, list):
            problems.append((f"{tloc}.reviews", "must be a list"))
            raw_reviews = []
        for j, r in enumerate(raw_reviews, start=1):
            rloc = f"{tloc} reviews[{j}]"
            if not isinstance(r, dict):
                problems.append((rloc, "must be a mapping"))
                continue
            _keys(r, ["date", "decision", "reason"], rloc, problems)
            date = _date(r.get("date"), f"{rloc}.date", problems)
            decision = r.get("decision")
            if decision not in DECISIONS:
                problems.append((f"{rloc}.decision", f"{decision!r} is not one of {', '.join(DECISIONS)}"))
            reason = _text(r.get("reason"), f"{rloc}.reason", problems)
            if date is not None and decision in DECISIONS:
                reviews.append(Review(date, decision, reason, r))
        review_dates = [r.date for r in reviews]
        if review_dates != sorted(review_dates):
            problems.append((f"{tloc}.reviews", "reviews must be in the order of their dates"))
        theses.append(Thesis(thesis_id, scope, subject, tuple(versions), tuple(reviews)))

    ids = [t.id for t in theses]
    for duplicate in sorted({i for i in ids if ids.count(i) > 1}):
        problems.append((loc, f"thesis id {duplicate!r} appears more than once"))
    if problems:
        raise ConfigError(problems)
    return theses


AMOUNT_HINT = "config/ is public (write a share as a percentage, such as 85%)"


def _amount(text: str) -> bool:
    return bool(text) and looks_like_amount(text)


def version_problems(t: Thesis, v: Version, cfg: Config) -> list[tuple[str, str, str]]:
    """(level, location, message) for one version: its pies, signals, windows and limits, and its texts."""
    found = []
    loc = f"{FILE} {t.id} version from {v.valid_from}"
    gold = any(cfg.instruments.loc[cfg.instruments["instrument_role"] == "separate_layer", "econ_xau"] == 1)
    blocks = {b for pv in cfg.portfolio.versions for b in pv.blocks}
    try:
        pies = set(cfg.portfolio.version_on(v.valid_from).pies)
    except ValueError:
        pies = set(cfg.portfolio.versions[0].pies)
    if t.scope == "block" and t.subject not in blocks:
        found.append(("ERROR", loc, f"block {t.subject!r} is not a block of portfolio.yaml ({', '.join(sorted(blocks))})"))
    if t.scope == "pie" and t.subject not in pies:
        found.append(("ERROR", loc, f"pie {t.subject!r} is not a pie of the portfolio version in force on {v.valid_from}"))
    for c in v.wrong_if:
        cloc = f"{loc} criterion {c.signal}"
        spec = SIGNALS.get(c.signal)
        if spec is None:
            found.append(("ERROR", cloc, f"unknown signal; the signals are {', '.join(SIGNALS)}"))
            continue
        if c.window not in spec.windows:
            found.append(("ERROR", cloc, f"window {c.window!r} is not one of {', '.join(spec.windows)}"))
        if spec.needs_pie and c.pie not in pies:
            found.append(("ERROR", cloc, f"needs `pie:` with a pie of the version in force on {v.valid_from}, not {c.pie!r}"))
        if not spec.needs_pie and c.pie is not None:
            found.append(("ERROR", cloc, "this signal has no pie"))
        if c.signal == "gold_vs_world" and not gold:
            found.append(("ERROR", cloc, "there is no gold in the separate layer of instruments.csv"))
        if spec.kind == "correlation" and not -1 <= c.limit <= 1:
            found.append(("ERROR", cloc, f"a correlation lies between -1 and 1, not {c.limit:g}"))
        if spec.kind == "return" and c.limit <= -1:
            found.append(("ERROR", cloc, f"a return cannot be {c.limit:g} or lower (a fraction: -0.2 is -20%)"))
        if spec.kind == "return" and abs(c.limit) >= 1:
            found.append(("WARN", cloc, f"a return is a fraction: {c.limit:g} means {c.limit:.0%}"))
    for text in [v.reason, v.statement, *[c.note for c in v.wrong_if]]:
        if _amount(text):
            found.append(("ERROR", loc, f"the text looks like it contains an amount; {AMOUNT_HINT}: {text[:60]!r}"))
    return found


def review_problems(t: Thesis) -> list[tuple[str, str, str]]:
    found = []
    loc = f"{FILE} {t.id}"
    if t.reviews and t.versions and t.reviews[0].date < t.versions[0].valid_from:
        found.append(("ERROR", loc, "a review is dated before the first version"))
    for r in t.reviews:
        rloc = f"{loc} review of {r.date}"
        if r.decision == "revised" and not any(v.valid_from >= r.date for v in t.versions):
            found.append(("ERROR", rloc, "decision `revised` needs a new version from that date"))
        if _amount(r.reason):
            found.append(("ERROR", rloc, f"the text looks like it contains an amount; {AMOUNT_HINT}: {r.reason[:60]!r}"))
    retired = t.retired
    if retired is not None:
        if any(v.valid_from > retired for v in t.versions):
            found.append(("ERROR", loc, f"the thesis was retired on {retired}; a new version needs a new thesis id"))
        if any(r.date > retired for r in t.reviews):
            found.append(("ERROR", loc, f"the thesis was retired on {retired}; no review can follow"))
    return found


def check_theses(theses: list[Thesis], cfg: Config, out) -> None:
    """Content checks: signals, windows and pies exist, limits are plausible, no amounts, reviews follow the versions."""
    for t in theses:
        for v in t.versions:
            for level, loc, message in version_problems(t, v, cfg):
                (out.error if level == "ERROR" else out.warn)(loc, message)
        for _, loc, message in review_problems(t):
            out.error(loc, message)


def comment_amounts(text: str) -> list[int]:
    """Line numbers of comments that look like they contain an amount (the parsed texts are checked apart)."""
    lines = []
    for n, line in enumerate(text.splitlines(), start=1):
        starts = [i for i, ch in enumerate(line) if ch == "#" and (i == 0 or line[i - 1] in " \t")]
        if starts and _amount(line[starts[0] + 1:]):
            lines.append(n)
    return lines
