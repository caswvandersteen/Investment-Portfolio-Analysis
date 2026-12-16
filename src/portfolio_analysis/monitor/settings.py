"""The settings of the scenario comparison may only change with a later date (D46, point 10).

The limit, the minimum history and the scenarios in config/analysis.yaml decide
every result of the scenario comparison, with the backtest start and the order
of the scenarios (a tie keeps it), and every run recomputes all month-ends. So a
change of them is a new decision: it comes with a later
`monitor.scenario_fixed_on`, and every month-end before that date is context
only. `portfolio check` reads the Git history of analysis.yaml, as it does for
the theses (recorded.py). A commit is accepted when:

- it sets the settings for the first time with a date on or after that commit;
- it changes them with a later date, on or after that commit;
- it leaves them and their date as they were.

A refused commit counts for nothing, and a later commit that is accepted
corrects it (like a thesis version committed with an error); the latest commit
being refused, or an uncommitted change that would be refused (its date before
today), is an error, which stops `portfolio run`.

Outside a Git repository (a copy of config/) the history cannot be read; that is
reported, not refused. Like the theses, a commit date can be set by hand, and a
rebase or squash gives commits a new date: merge branches with a merge commit.
"""

import datetime as dt
import json
from pathlib import Path

import yaml

from ..check import Collector
from .recorded import HistoryError, history

FILE = "analysis.yaml"
LOC = f"{FILE} monitor.scenario_fixed_on"
SETTING_KEYS = ("scenario_fit_limit", "scenario_min_months")


def settings_of(data) -> tuple[str, dt.date | None] | None:
    """The settings as comparable text and their date; None for a file without a `monitor` section (before D46 point 10)."""
    if not isinstance(data, dict) or not isinstance(data.get("monitor"), dict):
        return None
    monitor = data["monitor"]
    scenarios = data.get("scenarios")
    key = json.dumps({"monitor": {k: monitor.get(k) for k in SETTING_KEYS},
                      "backtest_start": (data.get("backtest") or {}).get("start") if isinstance(data.get("backtest"), dict) else None,
                      "scenarios": list(scenarios.items()) if isinstance(scenarios, dict) else scenarios},  # the order counts
                     default=str)
    fixed = monitor.get("scenario_fixed_on")
    return key, fixed if isinstance(fixed, dt.date) and not isinstance(fixed, dt.datetime) else None


def refusal(key: str, fixed: dt.date | None, accepted: tuple[str, dt.date] | None, on: dt.date) -> str | None:
    """Why settings dated `fixed` and set on `on` (a commit date, or today) are refused after `accepted`; None if they are not."""
    if fixed is None:
        return "scenario_fixed_on is missing or not a date (YYYY-MM-DD, without quotes)"
    if accepted is not None and key == accepted[0]:
        if fixed != accepted[1]:
            return (f"scenario_fixed_on was changed from {accepted[1]} to {fixed} without a change of the settings; the "
                    "date belongs to the settings it was set with")
        return None
    if accepted is not None and fixed <= accepted[1]:
        return (f"the scenario settings were changed without a later scenario_fixed_on (it was {accepted[1]}, it is "
                f"{fixed}); a change is a new decision with its own date")
    if fixed < on:
        return f"the scenario settings are dated {fixed}, before they were set on {on}; the date may not be earlier"
    return None


def check_settings(config_dir: Path, out: Collector, today: dt.date | None = None) -> None:
    """`portfolio check` on the history of the scenario settings."""
    today = today or dt.date.today()
    path = Path(config_dir) / FILE
    try:
        commits = history(path)
    except HistoryError as exc:
        out.info(LOC, f"the Git history cannot be read ({exc}); the scenario settings are not checked against it")
        return
    accepted, latest, refused = None, None, []  # accepted: (key, date); latest: (where, key, fixed, reason)
    for sha, date, text in commits:
        try:
            state = settings_of(yaml.safe_load(text)) if text is not None else None
        except yaml.YAMLError:
            state = None
        if state is None:
            continue
        key, fixed = state
        reason = refusal(key, fixed, accepted, date)
        where = f"commit {sha[:7]} ({date})"
        if reason is None:
            accepted = (key, fixed)
        else:
            refused.append((where, reason))
        latest = (where, key, fixed, reason)

    current = settings_of(yaml.safe_load(path.read_text(encoding="utf-8")))
    if current is None:
        return  # read_analysis already refuses a file without the section
    key, fixed = current
    unchanged = latest is not None and (key, fixed) == (latest[1], latest[2])
    for where, reason in refused:
        if unchanged and where == latest[0]:
            out.error(LOC, f"{where}: {reason}. Commit the correction; until then `portfolio run` stops")
        else:
            out.info(LOC, f"{where} was refused ({reason}); a later commit corrected it")
    if unchanged:
        return
    reason = refusal(key, fixed, accepted, today)
    if reason is not None:
        out.error(LOC, f"not committed yet: {reason}")
    else:
        out.info(LOC, f"the scenario settings are not committed yet; they count from {fixed} once committed, on or before "
                      "that date")
