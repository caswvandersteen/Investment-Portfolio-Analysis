"""When each thesis version and review was first committed (D46, point 3).

A thesis is only worth testing when it was written down before the data arrive.
Git dates that: a version counts from the later of its `valid_from` and the date
of the first commit of config/theses.yaml that contains it (the committer date,
in the committer's time zone), moved to the first month-end on or after it. A
version that is not committed is not evaluated.

A version is recorded only in a commit where it passes the checks of
`portfolio check` (structure and content); a version committed with an error is
not recorded and can be corrected, and counts from the commit that corrects it.
Once recorded, a version, a review and what the thesis is about (scope and
subject) may not change or disappear, also not by deleting the file: a change
is a new version, or a new review. `recorded` compares the file as it is now
with what was first recorded and reports every difference.

Limitations: only the history of the current branch counts (`git log` from
HEAD), and a commit date can be set by hand. No commit before the date the
monitor was decided (D46) is accepted; once pushed, GitHub keeps its own record.
"""

import datetime as dt
import json
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from ..config import Config, ConfigError
from .theses import Thesis, review_problems, theses_from_text, version_problems

MONITOR_DECIDED = dt.date(2026, 12, 15)  # D46: no thesis can have been recorded before this date


class HistoryError(Exception):
    """The Git history of config/theses.yaml cannot be read."""


@dataclass
class Recorded:
    versions: dict[tuple[str, dt.date], dt.date] = field(default_factory=dict)  # (thesis, valid_from) -> commit date
    reviews: dict[tuple[str, dt.date], dt.date] = field(default_factory=dict)  # (thesis, review date) -> commit date
    problems: list[tuple[str, str]] = field(default_factory=list)  # (location, message): changed or removed after commit
    notes: list[tuple[str, str]] = field(default_factory=list)  # commits whose file could not be read

    def review_date(self, thesis: str, date: dt.date) -> dt.date | None:
        """The date up to which a recorded review counts: its own date, but never after its commit."""
        on = self.reviews.get((thesis, date))
        return None if on is None else min(date, on)


def _git(directory: Path, *args: str) -> str:
    try:
        done = subprocess.run(["git", "-C", str(directory), *args], capture_output=True, text=True, encoding="utf-8")
    except OSError as exc:
        raise HistoryError(f"git cannot be started: {exc}") from None
    if done.returncode != 0:
        raise HistoryError(f"git {' '.join(args[:2])} failed: {done.stderr.strip()}")
    return done.stdout


def history(path: Path) -> list[tuple[str, dt.date, str | None]]:
    """Every commit of `path` from the oldest: (commit, committer date, the file in that commit or None if deleted)."""
    directory = path.parent
    _git(directory, "rev-parse", "--is-inside-work-tree")
    try:
        _git(directory, "rev-parse", "--verify", "-q", "HEAD")
    except HistoryError:
        return []  # a repository without commits: nothing is recorded yet
    commits = []
    for line in _git(directory, "log", "--reverse", "--format=%H %cI", "--", path.name).splitlines():
        sha, when = line.split()
        try:
            text = _git(directory, "show", f"{sha}:./{path.name}")
        except HistoryError:
            text = None  # the commit deleted the file
        commits.append((sha, dt.datetime.fromisoformat(when).date(), text))
    return commits


def _canonical(raw) -> str:
    return json.dumps(raw, sort_keys=True, default=str)


def recorded(path: Path, theses: list[Thesis], cfg: Config) -> Recorded:
    """The commit date of every version and review of `theses`, and what changed after it was committed.

    With `theses=[]` and no file, it reports what was recorded before the file was deleted."""
    out = Recorded()
    first_versions: dict[tuple, tuple[dt.date, str, str]] = {}
    first_reviews: dict[tuple, tuple[dt.date, str, str]] = {}
    first_heads: dict[str, tuple[dt.date, str, str]] = {}
    for sha, date, text in history(path):
        if text is None:
            continue
        try:
            committed = theses_from_text(text, f"theses.yaml in commit {sha[:7]}")
        except ConfigError as exc:
            out.notes.append((f"commit {sha[:7]}", f"theses.yaml has errors there ({exc.problems[0][1]}); nothing in "
                                                    "it is recorded, a later commit can record it"))
            continue
        for t in committed:
            recorded_any = False
            for v in t.versions:
                if not any(level == "ERROR" for level, _, _ in version_problems(t, v, cfg)):
                    first_versions.setdefault((t.id, v.valid_from), (date, _canonical(v.raw), sha))
                    recorded_any = True
            if not any(level == "ERROR" for level, _, _ in review_problems(t)):
                for r in t.reviews:
                    first_reviews.setdefault((t.id, r.date), (date, _canonical(r.raw), sha))
            if recorded_any:
                first_heads.setdefault(t.id, (date, _canonical(t.head), sha))

    current_versions = {(t.id, v.valid_from): v.raw for t in theses for v in t.versions}
    current_reviews = {(t.id, r.date): r.raw for t in theses for r in t.reviews}
    current_heads = {t.id: t.head for t in theses}
    for kind, first, current, target in [("version from", first_versions, current_versions, out.versions),
                                         ("review of", first_reviews, current_reviews, out.reviews),
                                         ("scope and subject", first_heads, current_heads, None)]:
        for key, (date, canonical, sha) in first.items():
            loc = f"theses.yaml {key}" if target is None else f"theses.yaml {key[0]} {kind} {key[1]}"
            what = "the scope and subject of the thesis" if target is None else f"this {kind.split()[0]}"
            if date < MONITOR_DECIDED:
                out.problems.append((loc, f"was committed on {date} ({sha[:7]}), before the thesis monitor was "
                                          f"decided on {MONITOR_DECIDED}; a commit date cannot be set back"))
            elif key not in current:
                out.problems.append((loc, f"was committed on {date} ({sha[:7]}) and has been removed; {what} stays "
                                          "in the file"))
            elif _canonical(current[key]) != canonical:
                out.problems.append((loc, f"was committed on {date} ({sha[:7]}) and has been changed since; restore "
                                          f"{what} and add a new version or review instead"))
            elif target is not None:
                target[key] = date
    return out
