"""The criteria of every thesis at calendar month-ends, and the status of each thesis (D46, points 3, 4 and 8).

A version starts at the first month-end on or after the later of its `valid_from`
and its commit date, and is evaluated at every month-end after that, up to and
including the start of the next recorded version. A version with a later
`valid_from` that starts at the same month-end or earlier replaces it: it is then
never evaluated (D46, point 9). A criterion is evaluated only when its whole
window lies after the start: a 12-month window for the first time 12 months
after it, the 52 weeks of the correlation after 52 complete weeks; a level from
the first month-end. Blocks and pies are those of the portfolio version in force
(basis `versions`); a pie criterion is not evaluated over months in which its pie
was not in the portfolio.

A criterion is met when its value is above (or below) its limit; it triggers when
it has been met at `for_months` evaluated month-ends in a row. A recorded review
clears the triggers up to its date (never after its commit) and the counting
starts again after it, so a criterion that stays met triggers again after
`for_months` more month-ends. A later version clears the triggers of the version
before it up to the date it was committed. A trigger that is not cleared makes
the status "criterion met: review due"; a thesis on a pie that has left the
portfolio gets "pie no longer in the portfolio: review due" until a review
retires it. The monitor never calls a thesis wrong.
"""

import datetime as dt

import pandas as pd

from .recorded import Recorded
from .signals import MONTHS, MonitorError, MonthlyData, first_month_end_on_or_after, shift_months, value
from .theses import Thesis

NOT_RECORDED = "not recorded"
WAITING = "waiting for data"
NONE_MET = "no criterion met"
REVIEW_DUE = "criterion met: review due"
PIE_GONE = "pie no longer in the portfolio: review due"
RETIRED = "retired"

VERSION_COLUMNS = ["thesis", "scope", "subject", "version_from", "reason", "statement", "criteria", "recorded_on", "start"]
CRITERION_COLUMNS = ["thesis", "version_from", "criterion", "description", "signal", "pie", "window", "direction", "limit",
                     "for_months", "note"]
EVALUATION_COLUMNS = ["thesis", "version_from", "criterion", "description", "signal", "pie", "window", "direction", "limit",
                      "for_months", "month_end", "value", "met", "streak", "triggered"]
STATUS_COLUMNS = ["thesis", "scope", "subject", "version_from", "start", "status", "review_due_since", "met_now",
                  "evaluable", "criteria", "last_review", "last_month_end", "unrecorded_versions"]


def start_of(valid_from: dt.date, recorded_on: dt.date) -> pd.Timestamp:
    return first_month_end_on_or_after(max(valid_from, recorded_on))


def window_start(window: str, end: pd.Timestamp, start: pd.Timestamp) -> pd.Timestamp:
    """The month-end a window ending at `end` starts after (for `level`: `end` itself)."""
    if window in MONTHS:
        return shift_months(end, MONTHS[window])
    if window in ("since", "52w"):
        return start
    return end


def evaluable(window: str, end: pd.Timestamp, start: pd.Timestamp) -> bool:
    """Whether the whole window ending at `end` lies after `start` (D46, point 3)."""
    if window in MONTHS:
        return shift_months(end, MONTHS[window]) >= start
    if window == "52w":
        return len(pd.date_range(start + pd.Timedelta(days=7), end, freq="W-FRI")) >= 52
    return end > start  # level and since


def pie_held(data: MonthlyData, pie: str, after: pd.Timestamp, end: pd.Timestamp) -> bool:
    """Whether the pie was in the portfolio version in force in every month after `after` up to `end`."""
    frame = data.bases["versions"]
    column = f"pie {pie}"
    if column not in frame.columns:
        return False
    months = frame.loc[(frame.index > min(after, end - pd.Timedelta(days=1))) & (frame.index <= end), column]
    return not months.empty and bool(months.notna().all())


def evaluate(theses: list[Thesis], rec: Recorded, data: MonthlyData) -> dict[str, pd.DataFrame]:
    """Four tables: the versions with their start, their criteria, every evaluated criterion at every month-end, and the
    status per thesis."""
    version_rows, criterion_rows, evaluation_rows, status_rows = [], [], [], []
    last = data.month_ends[-1]
    for t in theses:
        recorded = [(v, rec.versions[(t.id, v.valid_from)]) for v in t.versions if (t.id, v.valid_from) in rec.versions]
        starts = [start_of(v.valid_from, on) for v, on in recorded]
        # a version ends where the first later version starts; it is replaced when that is not after its own start
        ends = [min(starts[i + 1:], default=None) for i in range(len(starts))]
        replaced = [end is not None and end <= start for start, end in zip(starts, ends)]
        for v in t.versions:
            on = rec.versions.get((t.id, v.valid_from))
            version_rows.append({"thesis": t.id, "scope": t.scope, "subject": t.subject or "", "version_from": v.valid_from,
                                 "reason": v.reason, "statement": v.statement,
                                 "criteria": "; ".join(c.describe() for c in v.wrong_if),
                                 "recorded_on": on, "start": start_of(v.valid_from, on).date() if on else None})
            criterion_rows += [{"thesis": t.id, "version_from": v.valid_from, "criterion": k, "description": c.describe(),
                                "signal": c.signal, "pie": c.pie or "", "window": c.window, "direction": c.direction,
                                "limit": c.limit, "for_months": c.for_months, "note": c.note or ""}
                               for k, c in enumerate(v.wrong_if, start=1)]
        reviews = sorted(d for d in (rec.review_date(t.id, r.date) for r in t.reviews) if d is not None)
        retired = rec.review_date(t.id, t.retired) if t.retired else None

        rows_by_version: list[list[dict]] = []
        for i, ((v, _), start) in enumerate(zip(recorded, starts)):
            until = ends[i]
            months = [m for m in data.month_ends if m > start and (until is None or m <= until)
                      and (retired is None or m.date() <= retired)]
            rows = []
            for k, c in enumerate(v.wrong_if, start=1):
                streak, previous = 0, start
                for m in months:
                    if any(previous.date() <= r < m.date() for r in reviews):
                        streak = 0  # a review lies between the month-ends: counting starts again (D46, point 8)
                    previous = m
                    if not evaluable(c.window, m, start):
                        continue
                    if c.pie is not None and not pie_held(data, c.pie, window_start(c.window, m, start), m):
                        streak = 0  # the pie was not in the portfolio over the whole window
                        continue
                    x = value(data, c.signal, c.window, m, start, "versions", c.pie)
                    if pd.isna(x):
                        raise MonitorError(f"thesis {t.id}: no value for {c.describe()} at {m.date()}; the market data "
                                           "does not cover it")
                    met = c.met(x)
                    streak = streak + 1 if met else 0
                    rows.append({"thesis": t.id, "version_from": v.valid_from, "criterion": k, "description": c.describe(),
                                 "signal": c.signal, "pie": c.pie or "", "window": c.window, "direction": c.direction,
                                 "limit": c.limit, "for_months": c.for_months, "month_end": m, "value": x, "met": met,
                                 "streak": streak, "triggered": streak == c.for_months})
            rows_by_version.append(rows)
            evaluation_rows += rows

        unrecorded = sum(1 for v in t.versions if (t.id, v.valid_from) not in rec.versions)
        base = {"thesis": t.id, "scope": t.scope, "subject": t.subject or "", "unrecorded_versions": unrecorded,
                "last_review": max(reviews) if reviews else None}
        if not recorded:
            status_rows.append({**base, "status": NOT_RECORDED})
            continue

        def cleared(trigger: pd.Timestamp, version: int) -> bool:
            later = [on for _, on in recorded[version + 1:]]
            # a month-end's data exists only after that day, so an answer must come after it
            return any(r > trigger.date() for r in reviews) or any(on > trigger.date() for on in later)

        due = [r["month_end"] for i, rows in enumerate(rows_by_version) for r in rows
               if r["triggered"] and not cleared(r["month_end"], i)]
        started = [i for i, s in enumerate(starts) if s <= last and not replaced[i]]
        current = started[-1] if started else 0
        current_rows = rows_by_version[current]
        evaluated_last = max((r["month_end"] for r in current_rows), default=None)
        at_last = [r for r in current_rows if r["month_end"] == evaluated_last]
        version = recorded[current][0]
        pies = {p for p in [t.subject if t.scope == "pie" else None, *[c.pie for c in version.wrong_if]] if p}
        gone = last in data.pies_by_end and any(p not in data.pies_by_end[last] for p in pies)
        if retired is not None:
            status = RETIRED
        elif due:
            status = REVIEW_DUE
        elif gone:
            status = PIE_GONE
        elif not started or not current_rows:
            status = WAITING
        else:
            status = NONE_MET
        status_rows.append({**base, "version_from": version.valid_from, "start": starts[current].date(), "status": status,
                            "review_due_since": min(due).date() if due and retired is None else None,
                            "met_now": sum(1 for r in at_last if r["met"]), "evaluable": len(at_last),
                            "criteria": len(version.wrong_if),
                            "last_month_end": evaluated_last.date() if evaluated_last is not None else None})

    versions = pd.DataFrame(version_rows, columns=VERSION_COLUMNS)
    criteria = pd.DataFrame(criterion_rows, columns=CRITERION_COLUMNS)
    evaluations = pd.DataFrame(evaluation_rows, columns=EVALUATION_COLUMNS)
    status = pd.DataFrame(status_rows, columns=STATUS_COLUMNS)
    for frame, columns in [(versions, ["version_from", "recorded_on", "start"]), (criteria, ["version_from"]),
                           (evaluations, ["version_from", "month_end"]),
                           (status, ["version_from", "start", "review_due_since", "last_review", "last_month_end"])]:
        for column in columns:
            frame[column] = pd.to_datetime(frame[column])
    evaluations = evaluations.astype({"criterion": "int64", "limit": "float64", "for_months": "int64", "value": "float64",
                                      "met": "bool", "streak": "int64", "triggered": "bool"})
    status = status.astype({"unrecorded_versions": "int64"})
    for column in ["met_now", "evaluable", "criteria"]:
        status[column] = status[column].astype("Int64")
    criteria = criteria.astype({"criterion": "int64", "limit": "float64", "for_months": "int64"})
    return {"theses": versions, "criteria": criteria, "evaluations": evaluations, "status": status}
