"""The cockpit page "What-if lab" (D47, build step L2).

Most tests run the page on the frozen baseline with the calculation replaced by
a fake that returns the stored tables, so the page logic is tested in seconds:
what is refused, what is shown and when a result disappears (choice 1a). One
test runs the real calculation through the page: with unchanged weights every
difference it shows is 0. The baseline tests fail, never skip, when the private
baseline is missing.
"""

import json
from pathlib import Path

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from portfolio_analysis.cockpit.pages import whatif as page
from portfolio_analysis.whatif.basis import CURRENT_TABLES, Basis, BasisError
from portfolio_analysis.whatif.calculate import FACTORS, WhatIf
from portfolio_analysis.whatif.compare import CURRENT, DIFFERENCE
from portfolio_analysis.whatif.proposal import current_proposal
from test_market import baseline_reference, cfg  # noqa: F401  (fixtures)
from test_model import md, model, risk  # noqa: F401  (fixtures: the model and risk stages on the frozen baseline)

RUN, DOWNLOAD = "20261216-001637", "20261214-1937"


def script(root):
    from pathlib import Path

    from portfolio_analysis.cockpit.data import Project
    from portfolio_analysis.cockpit.pages import whatif
    whatif.render(Project(Path(root)))


def open_page(root: Path, timeout: float = 120) -> AppTest:
    return AppTest.from_function(script, kwargs={"root": str(root)}, default_timeout=timeout).run()


@pytest.fixture(scope="module")
def current(model, risk):  # noqa: F811
    tables, extras = risk
    everything = {**model.tables(), **tables, **extras}
    return {name: everything[name] for name in CURRENT_TABLES}


@pytest.fixture
def lab(cfg, md, current, monkeypatch):  # noqa: F811
    """The page on the baseline: load_basis gives the baseline, and calculate the stored tables (counted)."""
    state = {"basis": Basis(cfg, md, current, RUN, DOWNLOAD, []), "calculated": []}

    def load_basis(project):
        if isinstance(state["basis"], Exception):
            raise state["basis"]
        return state["basis"]

    def calculate(cfg, market, version):  # noqa: F811
        state["calculated"].append(version)
        return WhatIf(version, current)

    monkeypatch.setattr(page, "load_basis", load_basis)
    monkeypatch.setattr(page, "calculate", calculate)
    return state


def button(at: AppTest, label: str):
    return next(b for b in at.button if b.label == label)


def differences(at: AppTest) -> set[str]:
    return {cell for table in at.table if DIFFERENCE in table.value.columns for cell in table.value[DIFFERENCE]}


# ---------------------------------------------------------------------------- neutral text

def test_values_are_neutral_text():
    assert page.text(0.1234) == "12.34%" and page.text(-0.05) == "-5.00%"
    assert page.text(0.0123, difference=True) == "+1.23 pp" and page.text(-0.0123, difference=True) == "-1.23 pp"
    assert page.text(0.0, difference=True) == "0.00 pp" and page.text(-0.00001, difference=True) == "0.00 pp"
    assert page.text(0.853, number=True) == "0.85" and page.text(0.031, number=True, difference=True) == "+0.03"
    assert page.text(-0.0, number=True, difference=True) == "0.00"
    assert page.text(float("nan")) == "—" and page.text(float("nan"), difference=True) == "—"


def test_a_table_shows_percentages_numbers_and_a_pie_taken_out():
    frame = pd.DataFrame({"pie": ["P1", "P1", "P2"], "measure": ["ann_return", "sharpe", "ann_return"],
                          CURRENT: [0.10, 0.80, 0.05], "what-if": [0.12, 0.90, float("nan")],
                          DIFFERENCE: [0.02, 0.10, float("nan")]})
    out = page.neutral(frame, ["pie"])
    assert list(out.columns) == ["pie", "measure", CURRENT, "what-if", DIFFERENCE]
    assert out.values.tolist() == [["P1", "return (annualised)", "10.00%", "12.00%", "+2.00 pp"],
                                   ["P1", "Sharpe ratio", "0.80", "0.90", "+0.10"],
                                   ["P2", "return (annualised)", "5.00%", "—", "—"]]
    one = page.neutral(frame[frame["measure"] == "ann_return"], ["pie"])
    assert "measure" not in one.columns  # one measure: the title of the table names it


# ---------------------------------------------------------------------------- the basis

def test_the_page_on_an_empty_folder_says_why_it_cannot_calculate(tmp_path):
    at = open_page(tmp_path / "empty")
    assert not at.exception, at.exception
    assert any("no successful `portfolio run`" in e.value for e in at.error)
    assert not at.button and not at.number_input


def test_a_refused_basis_is_shown_and_nothing_can_be_entered(lab, tmp_path):
    lab["basis"] = BasisError("instruments.csv changed since run 20261216-001637; run `portfolio run`")
    at = open_page(tmp_path)
    assert [e.value for e in at.error] == [f"The lab cannot calculate: {lab['basis']}"]
    assert not at.button and not at.number_input


def test_the_page_names_its_run_and_the_notices_of_the_basis(lab, tmp_path):
    lab["basis"] = Basis(*[getattr(lab["basis"], f) for f in ("cfg", "market", "current", "run", "download")],
                         notices=["the newest `portfolio run` (20261217-100000) failed; the lab uses run 20261216-001637."])
    at = open_page(tmp_path)
    assert not at.exception, at.exception
    assert any(f"run {RUN}" in c.value and f"market download {DOWNLOAD}" in c.value for c in at.caption)
    assert [w.value for w in at.warning] == lab["basis"].notices
    assert len(at.number_input) == 6 + sum(len(p.holdings) for p in lab["basis"].cfg.portfolio.latest.pies.values())


# ---------------------------------------------------------------------------- the weights

def test_a_sum_that_is_not_100_percent_is_shown_and_nothing_is_calculated(lab, tmp_path):
    at = open_page(tmp_path)
    assert not at.error and not button(at, "Calculate").disabled
    at.number_input(key="0|pie|Kwaliteit").set_value(26.5).run()
    assert [e.value for e in at.error] == ["what-if: the target weights of the pies sum to 99.50%: 0.50% short"]
    assert any(c.value == "Sum as typed: 99.50%" for c in at.caption)
    assert button(at, "Calculate").disabled


def test_a_weight_with_more_than_two_decimals_is_refused(lab, tmp_path):
    at = open_page(tmp_path)
    at.number_input(key="0|pie|Kwaliteit").set_value(27.005).run()
    assert any("Kwaliteit: 27.005% has more than two decimals" in e.value for e in at.error)
    assert button(at, "Calculate").disabled


def test_a_rule_gives_a_warning_and_the_calculation_runs(lab, cfg, tmp_path):  # noqa: F811
    base = current_proposal(cfg.portfolio.latest)
    at = open_page(tmp_path)
    at.number_input(key="0|pie|Kwaliteit").set_value((base.pies["Kwaliteit"] + 1000) / 100)
    at.number_input(key="0|pie|Energie").set_value((base.pies["Energie"] - 1000) / 100).run()
    assert not at.error
    assert any("block A target weight 60.00% is outside 45% to 55%" in w.value for w in at.warning)
    button(at, "Calculate").click().run()
    assert len(lab["calculated"]) == 1 and lab["calculated"][0].pies["Kwaliteit"].target_weight == pytest.approx(0.37)
    assert at.table, "the results are shown"


def test_a_position_taken_out_is_in_the_label_of_its_pie(lab, cfg, tmp_path):  # noqa: F811
    holdings = cfg.portfolio.latest.pies["Mijnbouw"].holdings
    first, second = list(holdings)[:2]
    at = open_page(tmp_path)
    at.number_input(key=f"0|holding|Mijnbouw|{first}").set_value(0.0)
    at.number_input(key=f"0|holding|Mijnbouw|{second}").set_value(round((holdings[first] + holdings[second]) * 100, 2)).run()
    assert not at.error
    assert any(e.label == "Mijnbouw: positions sum to 100.00%" for e in at.expander)
    button(at, "Calculate").click().run()
    assert first not in lab["calculated"][0].pies["Mijnbouw"].holdings


# ---------------------------------------------------------------------------- the results

def test_the_results_are_static_neutral_tables_and_two_charts(lab, tmp_path):
    at = open_page(tmp_path)
    assert not at.table
    button(at, "Calculate").click().run()
    assert not at.exception, at.exception
    assert len(at.table) == 11 and len(at.get("plotly_chart")) == 2
    assert not at.dataframe and not at.metric  # no sorting, search or coloured deltas
    assert differences(at) == {"0.00 pp", "0.00"}
    titles = {m.value for m in at.markdown}
    assert {"**Coverage at the start of each stress window**", "**Own scenario**"} <= titles
    stress = next(t.value for t in at.table if "window" in t.value.columns and "series" in t.value.columns)
    assert not stress["series"].isin(["coverage at start", "Main benchmark"]).any()  # choice 2a: shown apart


def test_a_result_disappears_when_a_weight_changes_and_reset_restores_the_weights(lab, cfg, tmp_path):  # noqa: F811
    at = open_page(tmp_path)
    button(at, "Calculate").click().run()
    assert at.table
    at.number_input(key="0|pie|Kwaliteit").set_value(26.5).run()
    assert not at.table and [i.value for i in at.info] == [page.STALE]  # choice 1a
    button(at, "Reset to the current version").click().run()
    assert at.number_input(key="1|pie|Kwaliteit").value == current_proposal(cfg.portfolio.latest).pies["Kwaliteit"] / 100
    assert not at.error and not at.table and not at.info  # the result was cleared with the reset


def test_a_new_run_since_the_page_was_opened_resets_the_weights(lab, tmp_path):
    at = open_page(tmp_path)
    at.number_input(key="0|pie|Kwaliteit").set_value(26.0)
    at.number_input(key="0|pie|AI Boom").set_value(at.number_input(key="0|pie|AI Boom").value + 1).run()
    lab["basis"] = Basis(*[getattr(lab["basis"], f) for f in ("cfg", "market", "current")], "20261218-090000", DOWNLOAD, [])
    button(at, "Calculate").click().run()
    assert not lab["calculated"]
    assert any("Run 20261218-090000 replaced run 20261216-001637" in w.value for w in at.warning)
    assert at.number_input(key="1|pie|Kwaliteit").value == 27.0 and not at.table


def test_a_basis_refused_when_calculating_stops_the_calculation(lab, tmp_path):
    at = open_page(tmp_path)
    lab["basis"] = BasisError("the configuration changed; run `portfolio run`")
    button(at, "Calculate").click().run()
    assert not lab["calculated"] and not at.table
    assert [e.value for e in at.error] == [f"The lab cannot calculate: {lab['basis']}"]


def test_after_a_refusal_a_newer_run_resets_the_weights_typed_against_the_old_one(lab, tmp_path):
    at = open_page(tmp_path)
    at.number_input(key="0|pie|Kwaliteit").set_value(26.0)
    at.number_input(key="0|pie|AI Boom").set_value(at.number_input(key="0|pie|AI Boom").value + 1).run()
    old = lab["basis"]
    lab["basis"] = BasisError("portfolio.yaml changed since run 20261216-001637; run `portfolio run`")
    button(at, "Calculate").click().run()
    assert any("portfolio.yaml changed" in e.value for e in at.error) and not lab["calculated"]
    at.run()  # the next run of the page: still refused, nothing can be entered
    assert at.error and not at.number_input
    lab["basis"] = Basis(*[getattr(old, f) for f in ("cfg", "market", "current")], "20261218-090000", DOWNLOAD, [])
    at.run()
    assert any("Run 20261218-090000 replaced run 20261216-001637" in w.value for w in at.warning)
    assert at.number_input(key="1|pie|Kwaliteit").value == 27.0
    button(at, "Calculate").click().run()
    assert len(lab["calculated"]) == 1 and lab["calculated"][0].pies["Kwaliteit"].target_weight == 0.27


def test_nothing_leaves_the_page(lab, tmp_path):
    """D47, point 5: no download of a table or a chart, and no editable table (Streamlit gives it a download button)."""
    source = Path(page.__file__).read_text(encoding="utf-8")
    for call in ("download_button", "data_editor", "st.dataframe", "ui.table(", "st.download"):
        assert call not in source, f"the what-if page uses {call}"
    assert source.count("ui.figure(") == source.count("download=False)")
    at = open_page(tmp_path)
    button(at, "Calculate").click().run()
    charts = at.get("plotly_chart")
    assert len(charts) == 2
    for chart in charts:
        assert json.loads(chart.proto.config)["modeBarButtonsToRemove"] == ["toImage"]


def test_the_own_scenario_starts_from_a_scenario_and_gives_its_result(lab, cfg, tmp_path):  # noqa: F811
    at = open_page(tmp_path)
    button(at, "Calculate").click().run()
    name = "Repression and inflation"
    at.selectbox(key=page.OWN + "|start").set_value(name).run()
    moves = cfg.analysis["scenarios"][name]
    assert moves == {"world equity (USD)": 0.05, "real yield (pp)": -1.0, "USD": -0.1, "commodities (USD)": 0.25}
    assert [at.number_input(key=page.own_key(f)).value for f in FACTORS] == [5.0, -1.0, -10.0, 25.0]
    own = at.table[-1].value.set_index("series")
    scenarios = next(t.value for t in at.table if "scenario" in t.value.columns)
    stored = scenarios[scenarios["scenario"] == name].set_index("series")
    assert own[CURRENT].to_dict() == stored[CURRENT].to_dict()  # the same function, the same text
    assert set(own[DIFFERENCE]) == {"0.00 pp"}
    assert any(c.value == "Moves used: world equity (USD) +5%, real yield (pp) -1 pp, USD -10%, commodities (USD) +25%"
               for c in at.caption)


# ---------------------------------------------------------------------------- the real calculation

def test_unchanged_weights_show_no_difference_with_the_real_calculation(cfg, md, current, monkeypatch, tmp_path):  # noqa: F811
    monkeypatch.setattr(page, "load_basis", lambda project: Basis(cfg, md, current, RUN, DOWNLOAD, []))
    at = open_page(tmp_path, timeout=900)
    button(at, "Calculate").click().run()
    assert not at.exception, at.exception
    assert len(at.table) == 11
    assert differences(at) == {"0.00 pp", "0.00"}
