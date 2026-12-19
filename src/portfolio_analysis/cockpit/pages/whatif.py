"""Page "What-if lab": the current version and a what-if side by side, as a backtest (D47, build step L2).

The page calls the tested functions of whatif/ on the stored data of the latest
`portfolio run` (D45 revises D42 (4) for this page only) and keeps everything
in the browser session. Nothing leaves the page (D47, point 5): no file, no
download, no fragment of portfolio.yaml. The weights are typed in number
fields, because an editable table in Streamlit has a download button.

Decided by Cas with the plan of L2: a result belongs to the weights it was
calculated with, and is no longer shown once a weight changes, until it is
calculated again (choice 1a); in the stress windows the coverage at the start
is shown as a weight of its own and the main benchmark once, as a reference
(choice 2a). Differences are shown neutrally: static tables without colours,
sorting or search, a difference of a percentage in percentage points.
"""

import datetime as dt

import pandas as pd
import streamlit as st

from ...whatif.basis import Basis, BasisError, load_basis
from ...whatif.calculate import FACTORS, calculate
from ...whatif.compare import (CURRENT, DIFFERENCE, WHAT_IF, comparison, growth, own_scenario_side_by_side,
                               stress_parts)
from ...whatif.proposal import Proposal, current_proposal, from_percent, percent, to_version
from .. import charts, ui
from ..data import Project

NOTE = ("A backtest of a selection made knowing the period: how the current version and the what-if would have behaved, "
        "with hindsight. It is no forecast and no advice, and the live record is never shown or compared here. Nothing "
        "leaves this page; a real change is typed by hand as a new version in portfolio.yaml with its reason.")
LIMITS = ("Limitations: the separate layer (gold) is not in the lab. The model rebalances every pie also on the days a "
          "position anywhere in the portfolio gets its first return, so taking out a position can move the results of "
          "other pies slightly. A position keeps its pie; a new or moved position is a new version in portfolio.yaml.")
STALE = "The weights changed since the last calculation; its results belong to other weights. Calculate again to see these."
OWN_NOTE = ("One set of factor moves at a time, applied to the factor betas of the pies the way the five scenarios are "
            "calculated. It exists on this page only.")
COVERAGE_NOTE = ("The share of the target weight whose positions had a return at the start of the window: a lower "
                 "coverage means the stress result rests on a smaller part of the portfolio.")
CALCULATING = "Calculating the backtest and the risk of the what-if on the stored market data; this takes one to a few minutes."

BASIS, RESULT, ROUND = "whatif_basis", "whatif_result", "whatif_round"  # session keys
WEIGHTS_RUN = "whatif_weights_run"  # the run the typed weights belong to
OWN = "whatif_own"  # the prefix of the own scenario's fields
NO_START = "all moves 0"
# measures that are not a fraction: shown as a number, their difference as a number (the rest in percent and pp)
NUMBERS = {"sharpe", "correlation"}
LABELS = {"ann_return": "return (annualised)", "ann_vol": "volatility (annualised)", "max_drawdown": "maximum drawdown",
          "sharpe": "Sharpe ratio", "tracking_error": "tracking error against the main benchmark",
          "nominal": "nominal return (annualised)", "inflation": "inflation (annualised)", "real": "real return (annualised)"}


# ---------------------------------------------------------------------------- neutral text

def text(value: float, number: bool = False, difference: bool = False) -> str:
    """A value as neutral text: a fraction in percent, its difference in percentage points; '—' where there is none."""
    if pd.isna(value):
        return "—"
    if number:
        shown = round(float(value), 2)
        return ("0.00" if shown == 0 else f"{shown:+.2f}") if difference else f"{shown:.2f}"
    if difference:
        shown = round(float(value) * 100, 2)
        return "0.00 pp" if shown == 0 else f"{shown:+.2f} pp"
    return f"{float(value):.2%}"


def neutral(frame: pd.DataFrame, keys: list[str]) -> pd.DataFrame:
    """A side-by-side table of whatif.compare as text; the measure column is left out when there is one measure."""
    out = frame[keys].astype(str).copy()
    if frame["measure"].nunique() > 1:
        out["measure"] = frame["measure"].map(lambda m: LABELS.get(m, m))
    number = frame["measure"].isin(NUMBERS)
    for column in (CURRENT, WHAT_IF, DIFFERENCE):
        out[column] = [text(v, n, column == DIFFERENCE) for v, n in zip(frame[column], number)]
    return out


def show(title: str, frame: pd.DataFrame, keys: list[str], note: str = "") -> None:
    st.markdown(f"**{title}**")
    if note:
        st.caption(note)
    st.table(neutral(frame, keys), hide_index=True)


# ---------------------------------------------------------------------------- the basis

def basis_of(project: Project) -> Basis | None:
    """The basis of this session; loaded once (about 2 seconds) and checked again when the what-if is calculated.

    The typed weights belong to the run they were typed against: when the basis is loaded again on another run (after
    a refusal, or a newer run found when calculating), the weights go back to that run's current version.
    """
    if BASIS not in st.session_state:
        try:
            basis = load_basis(project)
        except BasisError as exc:
            st.error(f"The lab cannot calculate: {exc}")
            return None
        use(basis)
    return st.session_state[BASIS]


def use(basis: Basis) -> None:
    before = st.session_state.get(WEIGHTS_RUN)
    if before is not None and before != basis.run:
        reset()
        st.warning(f"Run {basis.run} replaced run {before} since the weights were typed; they are back at the current "
                   "version of that run. Check them and calculate again.")
    st.session_state[BASIS] = basis
    st.session_state[WEIGHTS_RUN] = basis.run
    st.session_state[BASIS + "_checked"] = dt.datetime.now()


# ---------------------------------------------------------------------------- the weights

def weight_field(container, label: str, units: int, key: str, help_text: str, problems: list[str]) -> int | None:
    value = container.number_input(label, min_value=0.0, max_value=100.0, value=units / 100, step=0.01, format="%.2f",
                                   key=key, help=help_text)
    try:
        return from_percent(value, label)
    except ValueError as exc:
        problems.append(str(exc))
        return None


def typed_sum(keys: dict[str, str], current: dict[str, int]) -> str:
    """The sum of fields as typed so far (read before the fields are drawn, for the label above them)."""
    try:
        total = sum(from_percent(st.session_state.get(key, current[name] / 100), name) for name, key in keys.items())
    except ValueError:
        return "not a whole hundredth of a percent"
    return percent(total)


def weights(basis: Basis, round_: int) -> tuple[Proposal | None, list[str]]:
    """The number fields of the pies and positions; the proposal, or None when a field is not a weight."""
    version = basis.cfg.portfolio.latest
    current = current_proposal(version)
    names = basis.cfg.instruments.set_index("instrument_id")["name"]
    block_of = {pie: block for block, pies in version.blocks.items() for pie in pies}
    problems: list[str] = []

    st.markdown("**Target weights of the pies** (percent of the portfolio)")
    keys = {pie: f"{round_}|pie|{pie}" for pie in current.pies}
    st.caption(f"Sum as typed: {typed_sum(keys, current.pies)}")
    columns = st.columns(len(current.pies))
    pies = {pie: weight_field(col, pie, units, keys[pie], f"Block {block_of[pie]}; current version {percent(units)}",
                              problems)
            for (pie, units), col in zip(current.pies.items(), columns)}

    st.markdown("**Weights of the positions within each pie** (percent of the pie; 0 takes a position out)")
    holdings = {}
    for pie, mine in current.holdings.items():
        keys = {h: f"{round_}|holding|{pie}|{h}" for h in mine}
        with st.expander(f"{pie}: positions sum to {typed_sum(keys, mine)}"):
            columns = st.columns(4)
            holdings[pie] = {h: weight_field(columns[i % 4], h, units, keys[h],
                                             f"{names.get(h, h)}; current version {percent(units)}", problems)
                             for i, (h, units) in enumerate(mine.items())}
    if problems:
        return None, problems
    return Proposal(pies, holdings), []


def reset() -> None:
    st.session_state[ROUND] = st.session_state.get(ROUND, 0) + 1
    st.session_state.pop(RESULT, None)


# ---------------------------------------------------------------------------- the own scenario

def own_key(factor: str) -> str:
    return f"{OWN}|{factor}"


def in_percent(factor: str) -> bool:
    return factor != "real yield (pp)"  # the real yield moves in percentage points, the others are returns


def start_own(scenarios: dict) -> None:
    """Fills the own scenario's fields with the moves of the chosen scenario of analysis.yaml, or with 0."""
    chosen = st.session_state[OWN + "|start"]
    for factor in FACTORS:
        move = 0.0 if chosen == NO_START else float(scenarios[chosen][factor])
        st.session_state[own_key(factor)] = round(move * 100, 10) if in_percent(factor) else move


def own_scenario(basis: Basis, result) -> None:
    st.markdown("**Own scenario**")
    st.caption(OWN_NOTE)
    scenarios = basis.cfg.analysis["scenarios"]
    for factor in FACTORS:
        st.session_state.setdefault(own_key(factor), 0.0)
    st.selectbox("Start from", [NO_START, *scenarios], key=OWN + "|start", on_change=start_own, args=(scenarios,))
    shocks = {}
    for factor, col in zip(FACTORS, st.columns(len(FACTORS))):
        unit = "%" if in_percent(factor) else "pp"
        value = col.number_input(f"{factor}, in {unit}", step=0.5, format="%.2f", key=own_key(factor))
        shocks[factor] = value / 100 if in_percent(factor) else value
    st.caption("Moves used: " + ", ".join(f"{f} {v * 100 if in_percent(f) else v:+g}{'%' if in_percent(f) else ' pp'}"
                                          for f, v in shocks.items()))  # the fields show two decimals, this the full move
    frame = own_scenario_side_by_side(shocks, basis.current, basis.cfg.portfolio.latest.blocks, result.tables,
                                      result.version.blocks)
    st.table(neutral(frame, ["series"]), hide_index=True)


# ---------------------------------------------------------------------------- the results

def results(basis: Basis, result) -> None:
    st.subheader("Results: current version and what-if")
    st.caption(NOTE)
    sections = comparison(basis.current, result.tables)
    performance, risk, scenarios = st.tabs(["Performance", "Risk", "Scenarios and stress"])

    with performance:
        g = growth(basis.current, result.tables)
        ui.figure(charts.what_if_growth(g), download=False)
        ui.figure(charts.what_if_drawdown(g), download=False)
        show("Performance of the portfolio (monthly rebalanced), full period and sub-periods", sections["performance"],
             ["period"])
        show("Real return", sections["real_return"], ["series"])

    with risk:
        show("Correlation of block A and block B", sections["block_correlation"], ["period"])
        show("Risk contribution per pie", sections["risk_contribution"], ["pie"],
             "A pie taken out has no value in the what-if and no difference.")
        show("Value at risk and expected shortfall (losses as a fraction)", sections["var"], ["window", "confidence", "method"],
             "The Monte Carlo method with the t distribution is compared under one name: its degrees of freedom follow "
             "from the returns of each version. A Monte Carlo difference also holds simulation noise, because the "
             "simulation draws other numbers when the set of pies changes.")
        show("Currency exposure", sections["currency_exposure"], ["currency"])

    with scenarios:
        show("Scenarios (factor model)", sections["scenarios"], ["scenario", "series"])
        windows, coverage, benchmark = stress_parts(sections["stress"])
        show("Historical stress windows", windows, ["window", "series"])
        show("Coverage at the start of each stress window", coverage, ["window"], COVERAGE_NOTE)
        st.markdown("**Main benchmark in each stress window** (the same for both versions, as a reference)")
        st.table(pd.DataFrame({"window": benchmark["window"], "result": [text(v) for v in benchmark["result"]]}),
                 hide_index=True)
        own_scenario(basis, result)


# ---------------------------------------------------------------------------- the page

def findings_of(findings) -> None:
    for f in findings:
        message = f"{f.location}: {f.message}"
        if f.level == "ERROR":
            st.error(message)
        elif f.level == "WARN":
            st.warning(message + " (the calculation still runs, so the cost of the rule can be seen)")
        else:
            st.caption(message)


def render(project: Project) -> None:
    st.title("What-if lab (backtest)")
    st.caption(NOTE)
    st.caption(LIMITS)
    basis = basis_of(project)
    if basis is None:
        return
    version = basis.cfg.portfolio.latest
    st.caption(f"Source: run {basis.run}, `portfolio run`, market download {basis.download or 'not named in its manifest'}; "
               f"the current version ({version.version}, valid from {version.valid_from}) is read from that run's stored "
               "tables and the what-if is calculated on its stored market data. Checked at "
               f"{st.session_state[BASIS + '_checked']:%H:%M}, and again when you calculate.")
    for notice in basis.notices:
        st.warning(notice)

    round_ = st.session_state.setdefault(ROUND, 0)
    proposal, problems = weights(basis, round_)
    for problem in problems:
        st.error(problem)
    what_if, findings = (None, []) if proposal is None else to_version(proposal, version, basis.cfg)
    findings_of(findings)

    left, right = st.columns([1, 4])
    calculate_now = left.button("Calculate", type="primary", disabled=what_if is None)
    right.button("Reset to the current version", on_click=reset)

    if calculate_now and what_if is not None:  # Streamlit drops the click of a disabled button; checked here as well
        try:
            fresh = load_basis(project)
        except BasisError as exc:
            st.session_state.pop(BASIS, None)
            st.session_state.pop(RESULT, None)
            st.error(f"The lab cannot calculate: {exc}")
            return
        if fresh.run != basis.run:
            st.session_state.pop(BASIS)
            st.rerun()  # basis_of loads the newer run and puts the weights back at its current version, without calculating
        with st.spinner(CALCULATING):
            st.session_state[RESULT] = {"run": fresh.run, "proposal": proposal, "result": calculate(fresh.cfg, fresh.market, what_if)}

    stored = st.session_state.get(RESULT)
    if stored is None:
        return
    if stored["run"] != basis.run or stored["proposal"] != proposal:
        st.info(STALE)  # choice 1a: a result is shown only with the weights it was calculated with
        return
    results(basis, stored["result"])
