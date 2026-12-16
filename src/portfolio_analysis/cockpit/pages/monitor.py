"""Page "Thesis monitor": the status of every thesis, its criteria, and which scenario the market resembles (D46).

Everything is read from data/processed/monitor/, written by `portfolio run`. The
monitor never calls a thesis wrong and never gives a buy or sell signal: a met
criterion only asks for a review, which Cas records in config/theses.yaml.
"""

import pandas as pd
import streamlit as st

from ...monitor.evaluate import NOT_RECORDED, PIE_GONE, RETIRED, REVIEW_DUE, WAITING
from ...monitor.scenarios import FACTOR_SIGNALS, HORIZONS
from ...monitor.signals import SIGNALS
from .. import charts, ui
from ..data import OutputError, Project, read_monitor, read_runs

NOTE = ("Private. A met criterion means a review is due, never that a thesis is wrong and never a buy or sell signal. "
        "The theses are evaluated on the model portfolio at target weights from the first month-end after they were "
        "committed; earlier history is shown as context only, because the theses were written knowing it.")
SCENARIO_NOTE = ("Each factor's move is divided by its standard deviation over the same horizon up to that month-end, and "
                 "compared with each scenario, scaled the same way, by cosine similarity: +1 the same direction, 0 "
                 "unrelated, -1 the opposite. Limitations: the cosine looks at direction only, not at size, and the "
                 "scenarios have no horizon. Month-ends before the limit was fixed are context only.")
REVIEW_EXAMPLE = """    reviews:
      - date: 2027-02-03          # the day you decide
        decision: kept            # kept, revised (add a new version) or retired
        reason: Why, in a sentence or two (no amounts)."""
HORIZON_NAMES = {"3m": "3 months", "12m": "12 months"}


def formatted(value: float, signal: str, window: str) -> str:
    """A signal value in its own unit: a return in percent, a level in percent or percentage points, a correlation."""
    if pd.isna(value):
        return ""
    kind = SIGNALS[signal].kind
    if kind == "return":
        return f"{value:+.1%}"
    if kind == "level":
        return f"{value:.2f}%" if window == "level" else f"{value:+.2f} pp"
    return f"{value:.2f}"


def axis(signal: str, window: str) -> tuple[str, str]:
    """The tick format and suffix of a signal's axis."""
    kind = SIGNALS[signal].kind
    if kind == "return":
        return ".0%", ""
    if kind == "level":
        return ".1f", "%" if window == "level" else " pp"
    return ".2f", ""


def status_table(status: pd.DataFrame) -> pd.DataFrame:
    out = status[["thesis", "scope", "subject", "status", "review_due_since", "met_now", "evaluable", "criteria",
                  "last_month_end", "version_from", "start", "last_review", "unrecorded_versions"]].copy()
    for column in ["review_due_since", "last_month_end", "version_from", "start", "last_review"]:
        out[column] = pd.to_datetime(out[column]).dt.date
    return out


def criterion_rows(m, thesis: str, version_from) -> pd.DataFrame:
    """The criteria of one version with their latest evaluation."""
    t = m.tables
    crit = t["criteria"][(t["criteria"]["thesis"] == thesis) & (t["criteria"]["version_from"] == version_from)]
    ev = t["evaluations"][(t["evaluations"]["thesis"] == thesis) & (t["evaluations"]["version_from"] == version_from)]
    rows = []
    for c in crit.itertuples():
        mine = ev[ev["criterion"] == c.criterion].sort_values("month_end")
        last = mine.iloc[-1] if not mine.empty else None
        rows.append({"criterion": c.description,
                     "limit": f"{c.direction} {formatted(c.limit, c.signal, c.window)}",
                     "latest month-end": last["month_end"].date() if last is not None else None,
                     "value": formatted(last["value"], c.signal, c.window) if last is not None else "not evaluated yet",
                     "met": bool(last["met"]) if last is not None else None,
                     "met in a row": int(last["streak"]) if last is not None else 0,
                     "triggers at": c.for_months})
    return pd.DataFrame(rows)


def criterion_figure(m, c, start: pd.Timestamp | None):
    """The signal of one criterion: the history before the thesis as context, and its evaluations."""
    t = m.tables
    ev = t["evaluations"]
    evaluated = ev[(ev["thesis"] == c.thesis) & (ev["version_from"] == c.version_from) & (ev["criterion"] == c.criterion)]
    evaluated = evaluated.set_index("month_end")["value"].sort_index()
    context = pd.Series(dtype="float64")
    if c.window != "since":  # a window `since` has no history before the thesis
        s = t["signals"]
        basis = "backtest" if SIGNALS[c.signal].portfolio else "market"
        rows = s[(s["signal"] == c.signal) & (s["window"] == c.window) & (s["pie"] == c.pie) & (s["basis"] == basis)]
        context = rows.set_index("month_end")["value"].sort_index()
        if start is not None:
            context = context[context.index <= start]
    y_format, suffix = axis(c.signal, c.window)
    return charts.criterion_history(context, evaluated, c.limit, start, c.description, y_format, suffix)


def render_theses(m) -> None:
    t = m.tables
    status = t["status"]
    if status.empty:
        st.info("No theses in config/theses.yaml yet: only the signals and the scenario comparison are computed.")
        return
    due = status[status["status"].isin([REVIEW_DUE, PIE_GONE])]
    for row in due.itertuples():
        since = f" since {pd.Timestamp(row.review_due_since).date()}" if not pd.isna(row.review_due_since) else ""
        st.warning(f"{row.thesis}: {row.status}{since}. Record the review in config/theses.yaml, under the thesis:")
    if not due.empty:
        st.code(REVIEW_EXAMPLE, language="yaml")
    ui.table(status_table(status))

    versions = t["theses"]
    for row in status.itertuples():
        mine = versions[versions["thesis"] == row.thesis]
        label = f"{row.thesis} ({row.scope}{' ' + row.subject if row.subject else ''}): {row.status}"
        with st.expander(label, expanded=row.status in (REVIEW_DUE, PIE_GONE)):
            if row.status == NOT_RECORDED:
                st.info("Not committed yet: no version of this thesis is evaluated until config/theses.yaml is committed.")
                continue
            current = mine[mine["version_from"] == row.version_from].iloc[0]
            start = pd.Timestamp(row.start) if not pd.isna(row.start) else None
            st.markdown(f"**Statement** (version from {current['version_from'].date()}, counts from "
                        f"{start.date() if start is not None else 'its commit'}):")
            st.markdown(f"> {current['statement']}")
            if row.status == RETIRED:
                st.info("Retired by a review: no longer evaluated.")
            elif row.status == WAITING:
                st.info("Waiting for data: no criterion has a whole window after the start yet.")
            ui.table(criterion_rows(m, row.thesis, row.version_from))
            crit = t["criteria"][(t["criteria"]["thesis"] == row.thesis) & (t["criteria"]["version_from"] == row.version_from)]
            for c in crit.itertuples():
                ui.figure(criterion_figure(m, c, start))
            others = mine[mine["version_from"] != row.version_from]
            if not others.empty:
                st.caption("Other versions: " + "; ".join(f"from {v.version_from.date()}: {v.reason}" for v in others.itertuples()))


def render_scenarios(m) -> None:
    fit, moves = m.tables["scenario_fit"], m.tables["scenario_moves"]
    st.caption(SCENARIO_NOTE)
    if fit.empty:
        st.warning("No scenario comparison: a factor move is missing or has too little history to be scaled.")
        return
    latest_signal = m.tables["signals"]["month_end"].max()
    scenarios = sorted(set(fit["scenario"]))  # a fixed order, so each scenario keeps its colour
    decided = pd.Timestamp(fit["fixed_on"].max())
    for tab, horizon in zip(st.tabs([HORIZON_NAMES[h] for h in HORIZONS]), HORIZONS):
        with tab:
            mine = fit[fit["horizon"] == horizon]
            if mine.empty:
                st.warning(f"No scenario comparison over {HORIZON_NAMES[horizon]} yet.")
                continue
            latest = mine["month_end"].max()
            if latest < latest_signal:
                st.warning(f"No comparison at the latest month-end {latest_signal.date()} (a factor move is missing); "
                           f"shown is the latest one, {latest.date()}.")
            now = mine[mine["month_end"] == latest].sort_values("rank")
            best, limit = now.iloc[0], float(now["limit"].iloc[0])
            context = " (context only: before the limit was fixed)" if best["context"] else ""
            if best["fits"]:
                st.success(f"At {latest.date()}, over {HORIZON_NAMES[horizon]}: the market resembles "
                           f"**{best['scenario']}** (cosine {best['cosine']:.2f}, limit {limit:.2f}){context}.")
            else:
                st.info(f"At {latest.date()}, over {HORIZON_NAMES[horizon]}: no scenario fits; the closest is "
                        f"{best['scenario']} (cosine {best['cosine']:.2f}, below the limit {limit:.2f}){context}.")
            left, right = st.columns(2)
            with left:
                ui.figure(charts.scenario_cosines(now, limit, f"Scenarios at {latest.date()} ({HORIZON_NAMES[horizon]})"))
            with right:
                now_moves = moves[(moves["horizon"] == horizon) & (moves["month_end"] == latest)]
                shown = pd.DataFrame({
                    "factor": now_moves["factor"],
                    "move": [formatted(v, FACTOR_SIGNALS[f], horizon) for f, v in zip(now_moves["factor"], now_moves["move"])],
                    "standard deviation": [formatted(v, FACTOR_SIGNALS[f], horizon).lstrip("+")
                                           for f, v in zip(now_moves["factor"], now_moves["std"])],
                    "scaled move": now_moves["scaled"].round(2),
                    "moves in the scale": now_moves["observations"]})
                st.markdown("**The factor moves**")
                ui.table(shown)
            ui.figure(charts.scenario_history(mine, scenarios, limit, decided,
                                              f"Cosine per scenario over {HORIZON_NAMES[horizon]}"))


def render_signals(m) -> None:
    s = m.tables["signals"]
    if s.empty:
        st.info("No signals.")
        return
    latest = s["month_end"].max()
    now = s[(s["month_end"] == latest) & (s["basis"].isin(["market", "versions"]))]
    if now.empty:
        st.info(f"No signal at {latest.date()}.")
        return
    shown = pd.DataFrame({"signal": now["signal"], "pie": now["pie"], "window": now["window"], "basis": now["basis"],
                          "value": [formatted(v, sig, w) for v, sig, w in zip(now["value"], now["signal"], now["window"])],
                          "description": [SIGNALS[sig].description for sig in now["signal"]]})
    st.caption(f"The signals at {latest.date()}; the basis `versions` is the model portfolio as configured, `market` the "
               "market series.")
    ui.table(shown)


def render(project: Project) -> None:
    st.title("Thesis monitor")
    st.caption(NOTE)
    runs, _ = read_runs(project)
    try:
        m = read_monitor(project, runs)
    except OutputError as exc:
        st.error(str(exc))
        return
    ui.source(m.run, f"monitor made on download {m.download}" if m.download else "")
    ui.notices(m.notices)
    theses, scenarios, signals = st.tabs(["Theses", "Scenarios", "Signals"])
    with theses:
        render_theses(m)
    with scenarios:
        render_scenarios(m)
    with signals:
        render_signals(m)
