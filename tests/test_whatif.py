"""The calculation of the what-if lab (D47, build step L1).

The key test: on the frozen baseline, the lab with the weights of the current
version reproduces the stored tables exactly, and every difference is 0. The
proposal, the comparison and the own scenario are checked by hand; the basis
refuses stored outputs that do not belong together. The baseline tests fail,
never skip, when the private baseline is missing.
"""

import hashlib
import json
import math
import shutil
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from portfolio_analysis.cockpit.data import Project
from portfolio_analysis.config import load_config
from portfolio_analysis.model.performance import drawdown
from portfolio_analysis.model.risk_stage import EXTRA_TABLES
from portfolio_analysis.pipeline import _package_version
from portfolio_analysis.whatif.basis import CODE_PACKAGES, CURRENT_TABLES, MARKET_FILES, BasisError, load_basis
from portfolio_analysis.whatif.calculate import FACTORS, calculate, own_scenario
from portfolio_analysis.whatif.compare import (CURRENT, DIFFERENCE, WHAT_IF, comparison, growth, own_scenario_side_by_side,
                                               side_by_side, stress_parts)
from portfolio_analysis.whatif.proposal import GRID, Proposal, current_proposal, from_percent, percent, to_version
from test_market import BASELINE, baseline_reference, cfg  # noqa: F401  (fixtures)
from test_model import md, model, risk  # noqa: F401  (fixtures: the model and risk stages on the frozen baseline)

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def config():
    """The configuration of this working copy, for the proposal tests (no market data needed)."""
    return load_config(ROOT / "config")


def changed(proposal: Proposal, pies: dict | None = None, holdings: dict | None = None) -> Proposal:
    """A copy of a proposal with some pie weights and some position weights (pie -> {instrument: units}) replaced."""
    new_holdings = {pie: dict(h) for pie, h in proposal.holdings.items()}
    for pie, mine in (holdings or {}).items():
        new_holdings[pie].update(mine)
    return Proposal({**proposal.pies, **(pies or {})}, new_holdings)


def errors(findings) -> list[str]:
    return [f.message for f in findings if f.level == "ERROR"]


def warnings(findings) -> list[str]:
    return [f.message for f in findings if f.level == "WARN"]


# ---------------------------------------------------------------------------- the proposal

def test_percent_is_exact_text():
    assert [percent(u) for u in [2700, 5, 10_000, 0, -50]] == ["27.00%", "0.05%", "100.00%", "0.00%", "-0.50%"]


def test_the_current_weights_give_the_current_version_back(config):
    v = config.portfolio.latest
    proposal = current_proposal(v)
    assert sum(proposal.pies.values()) == GRID and all(sum(h.values()) == GRID for h in proposal.holdings.values())
    what_if, findings = to_version(proposal, v, config)
    assert errors(findings) == []
    assert what_if.pies == v.pies and what_if.blocks == v.blocks  # equal weights, in the same order
    assert list(what_if.pies) == list(v.pies)
    assert [list(p.holdings) for p in what_if.pies.values()] == [list(p.holdings) for p in v.pies.values()]


def test_a_position_at_zero_is_taken_out(config):
    v = config.portfolio.latest
    base = current_proposal(v)
    first, second = list(base.holdings["Kwaliteit"])[:2]
    units = base.holdings["Kwaliteit"]
    what_if, findings = to_version(changed(base, holdings={"Kwaliteit": {first: 0, second: units[first] + units[second]}}),
                                   v, config)
    assert errors(findings) == [], findings
    assert first not in what_if.pies["Kwaliteit"].holdings
    assert what_if.pies["Kwaliteit"].holdings[second] == (units[first] + units[second]) / GRID
    assert math.isclose(sum(what_if.pies["Kwaliteit"].holdings.values()), 1.0, abs_tol=1e-12)


def test_a_new_or_moved_instrument_is_refused(config):
    v = config.portfolio.latest
    base = current_proposal(v)
    other = next(iter(base.holdings["Energie"]))  # a position of another pie
    for name in ["NEWCO", other]:
        what_if, findings = to_version(changed(base, holdings={"Kwaliteit": {name: 0}}), v, config)
        assert what_if is None
        assert any(f"{name} is not a position of pie Kwaliteit" in m for m in errors(findings)), findings


def test_a_sum_that_is_not_100_percent_is_an_error_that_says_by_how_much(config):
    v = config.portfolio.latest
    base = current_proposal(v)
    what_if, findings = to_version(changed(base, pies={"Kwaliteit": base.pies["Kwaliteit"] - 50}), v, config)
    assert what_if is None
    assert errors(findings) == ["the target weights of the pies sum to 99.50%: 0.50% short"]

    first = next(iter(base.holdings["Mijnbouw"]))
    what_if, findings = to_version(changed(base, holdings={"Mijnbouw": {first: base.holdings["Mijnbouw"][first] + 1}}),
                                   v, config)
    assert what_if is None
    assert errors(findings) == ["the positions of pie Mijnbouw sum to 100.01%: 0.01% too much"]


@pytest.mark.parametrize("units", [27.5, -100, 10_001, True, "2700"])
def test_a_weight_must_be_whole_hundredths_of_a_percent_from_0_to_100(config, units):
    v = config.portfolio.latest
    what_if, findings = to_version(changed(current_proposal(v), pies={"Kwaliteit": units}), v, config)
    assert what_if is None and len(errors(findings)) == 1 and "whole number of hundredths" in errors(findings)[0]


@pytest.mark.parametrize("typed, units", [(27.5, 2750), (0, 0), (100.0, 10_000), (6.33, 633), (0.01, 1), (np.float64(7.0), 700),
                                          (np.int64(7), 700), (-1.0, -100), (100.5, 10_050)])
def test_a_typed_percentage_becomes_hundredths_of_a_percent(typed, units):
    result = from_percent(typed, "Kwaliteit")
    assert result == units and type(result) is int  # the range is checked by to_version, as for every weight


@pytest.mark.parametrize("typed", [27.005, 6.333, 0.001, 27.0000001])
def test_a_typed_percentage_with_more_than_two_decimals_is_refused_never_rounded(typed):
    with pytest.raises(ValueError, match="Kwaliteit: .* has more than two decimals"):
        from_percent(typed, "Kwaliteit")


@pytest.mark.parametrize("typed", [None, float("nan"), float("inf"), True, "27.5"])
def test_a_typed_value_that_is_not_a_number_is_refused(typed):
    with pytest.raises(ValueError, match="is not a weight in percent"):
        from_percent(typed, "Kwaliteit")


def test_a_rule_gives_a_warning_and_the_calculation_still_runs(config):
    # block A at 60%: outside 45-55% (portfolio.yaml rules), a warning, not an error (D47, point 2)
    v = config.portfolio.latest
    base = current_proposal(v)
    what_if, findings = to_version(changed(base, pies={"Kwaliteit": base.pies["Kwaliteit"] + 1000,
                                                       "Energie": base.pies["Energie"] - 1000}), v, config)
    assert what_if is not None and errors(findings) == []
    assert "block A target weight 60.00% is outside 45% to 55%" in warnings(findings)
    assert all(f.location.startswith("what-if") for f in findings)


def test_a_pie_at_zero_leaves_its_block(config):
    v = config.portfolio.latest
    base = current_proposal(v)
    what_if, findings = to_version(changed(base, pies={"Thematisch": 0, "Kwaliteit": base.pies["Kwaliteit"] + base.pies["Thematisch"]}),
                                   v, config)
    assert errors(findings) == [], findings
    assert "Thematisch" not in what_if.pies
    assert what_if.blocks["A"] == [p for p in v.blocks["A"] if p != "Thematisch"]
    assert what_if.blocks["B"] == v.blocks["B"]


def test_a_block_without_pies_is_an_error(config):
    v = config.portfolio.latest
    base = current_proposal(v)
    pies = {p: 0 for p in v.blocks["B"]}
    pies[v.blocks["A"][0]] = base.pies[v.blocks["A"][0]] + sum(base.pies[p] for p in v.blocks["B"])
    what_if, findings = to_version(changed(base, pies=pies), v, config)
    assert what_if is None
    assert errors(findings) == ["block B has no pie left; every block keeps at least one pie"]


def test_the_positions_of_a_pie_at_zero_are_checked_too(config):
    v = config.portfolio.latest
    base = current_proposal(v)
    pies = {"Thematisch": 0, "Kwaliteit": base.pies["Kwaliteit"] + base.pies["Thematisch"]}
    first = next(iter(base.holdings["Thematisch"]))
    for holdings, expected in [({"NEWCO": 0}, "NEWCO is not a position of pie Thematisch"),
                               ({first: -5}, "the weight of " + first + " is -5")]:
        what_if, findings = to_version(changed(base, pies=pies, holdings={"Thematisch": holdings}), v, config)
        assert what_if is None and any(expected in m for m in errors(findings)), findings
    # a pie at 0 needs no positions at all, and they need not sum to 100%
    holdings = {**base.holdings, "Thematisch": {}}
    what_if, findings = to_version(Proposal({**base.pies, **pies}, holdings), v, config)
    assert what_if is not None and errors(findings) == []


@pytest.mark.parametrize("bad", ["holdings", "pie"])
def test_a_proposal_that_is_not_a_mapping_is_refused(config, bad):
    v = config.portfolio.latest
    base = current_proposal(v)
    proposal = (Proposal(base.pies, {**base.holdings, "Kwaliteit": list(base.holdings["Kwaliteit"])}) if bad == "holdings"
                else Proposal(list(base.pies), base.holdings))
    what_if, findings = to_version(proposal, v, config)
    assert what_if is None and errors(findings) == [
        "a proposal gives the pies, and the positions of each pie, as a mapping of name to weight"]


# ---------------------------------------------------------------------------- the comparison and the own scenario, by hand

def test_side_by_side_subtracts_and_keeps_a_row_of_one_side():
    current = pd.DataFrame({"pie": ["X", "Y"], "a": [0.10, 0.20], "b": [1.0, 2.0]})
    what_if = pd.DataFrame({"pie": ["Y", "Z"], "a": [0.25, 0.30], "b": [2.0, 3.0]})
    out = side_by_side(current, what_if, ["pie"], ["a", "b"])
    assert list(out.columns) == ["pie", "measure", CURRENT, WHAT_IF, DIFFERENCE]
    assert list(zip(out["pie"], out["measure"])) == [("X", "a"), ("X", "b"), ("Y", "a"), ("Y", "b"), ("Z", "a"), ("Z", "b")]
    y = out[out["pie"] == "Y"].set_index("measure")
    assert y.loc["a", DIFFERENCE] == 0.25 - 0.20 and y.loc["b", DIFFERENCE] == 0.0
    assert out[out["pie"] != "Y"][DIFFERENCE].isna().all()  # a pie on one side only has no difference


def test_the_stress_windows_keep_the_coverage_and_the_benchmark_apart():
    def table(portfolio, coverage):
        return pd.DataFrame({"series": ["Portfolio", "Main benchmark", "P1", "coverage at start"],
                             "Covid": [portfolio, -0.29, -0.30, coverage], "2022": [-0.07, 0.02, 0.05, 0.93]})
    stress = side_by_side(*[comparison_part(t) for t in (table(-0.35, 0.91), table(-0.30, 0.80))], ["window", "series"],
                          ["result"])
    windows, coverage, benchmark = stress_parts(stress)
    assert set(windows["series"]) == {"Portfolio", "P1"} and len(windows) == 4
    assert coverage.set_index("window").loc["Covid", DIFFERENCE] == pytest.approx(-0.11)
    assert list(benchmark.columns) == ["window", "result"] and list(benchmark["result"]) == [-0.29, 0.02]

    other = table(-0.30, 0.80)
    other.loc[1, "Covid"] = -0.28
    with pytest.raises(AssertionError, match="main benchmark differs"):
        stress_parts(side_by_side(comparison_part(table(-0.35, 0.91)), comparison_part(other), ["window", "series"], ["result"]))
    with pytest.raises(AssertionError, match="no row"):
        stress_parts(stress[stress["series"] != "coverage at start"])


def comparison_part(table: pd.DataFrame) -> pd.DataFrame:
    """A table of risk_stress as rows of (window, series), as `comparison` gives them to side_by_side."""
    return table.melt(id_vars=["series"], var_name="window", value_name="result")


def hand_tables():
    betas = pd.DataFrame({"pie": ["P1", "P2", "P3"], "world equity (USD)": [1.0, 0.5, 0.0], "real yield (pp)": [-0.02, 0.0, 0.01],
                          "USD": [0.5, 0.0, -1.0], "commodities (USD)": [0.0, 0.4, 0.2], "R2": [0.5, 0.5, 0.5]})
    contribution = pd.DataFrame({"pie": ["P1", "P2", "P3"], "capital weight": [0.5, 0.3, 0.2], "full period": [0.6, 0.3, 0.1]})
    return {"risk_factor_betas": betas, "risk_contribution": contribution}


def test_own_scenario_by_hand():
    shocks = {"world equity (USD)": -0.2, "real yield (pp)": 1.0, "USD": 0.1, "commodities (USD)": 0.3}
    result = own_scenario(shocks, hand_tables(), {"A": ["P1"], "B": ["P2", "P3"]})
    p1 = 1.0 * -0.2 - 0.02 * 1.0 + 0.5 * 0.1
    p2 = 0.5 * -0.2 + 0.4 * 0.3
    p3 = 0.01 * 1.0 - 1.0 * 0.1 + 0.2 * 0.3
    expected = {"P1": p1, "P2": p2, "P3": p3, "Block A": p1, "Block B": (p2 * 0.3 + p3 * 0.2) / 0.5,
                "Portfolio": 0.5 * p1 + 0.3 * p2 + 0.2 * p3}
    assert list(result.index) == list(expected)
    for name, value in expected.items():
        assert result[name] == pytest.approx(value, abs=1e-15)


@pytest.mark.parametrize("shocks", [
    {"world equity (USD)": 0.1, "real yield (pp)": 0.0, "USD": 0.0},  # a factor missing
    {"world equity (USD)": 0.1, "real yield (pp)": 0.0, "USD": 0.0, "commodities (USD)": float("nan")},
    {"world equity (USD)": 0.1, "real yield (pp)": 0.0, "USD": 0.0, "commodities (USD)": "0.1"},
])
def test_own_scenario_refuses_an_incomplete_or_non_numeric_move(shocks):
    with pytest.raises(ValueError):
        own_scenario(shocks, hand_tables(), {"A": ["P1"], "B": ["P2", "P3"]})


def test_own_scenario_does_not_depend_on_where_the_betas_come_from(tmp_path):
    # the current version's betas are read from parquet, the what-if's are built in memory as the risk stage builds them
    # (a frame of pies by factors, transposed); without one layout their results differ in the last bit
    rng = np.random.default_rng(0)
    pies = [f"P{i}" for i in range(6)]
    betas = pd.DataFrame({p: pd.Series(rng.normal(0, 1, 4), index=FACTORS) for p in pies}).T
    betas["R2"] = 0.5
    weights = pd.DataFrame({"pie": pies, "capital weight": [1 / 6] * 6})
    in_memory = {"risk_factor_betas": betas.reset_index(names="pie"), "risk_contribution": weights}
    in_memory["risk_factor_betas"].to_parquet(tmp_path / "betas.parquet")
    from_parquet = {**in_memory, "risk_factor_betas": pd.read_parquet(tmp_path / "betas.parquet")}
    blocks = {"A": pies[:3], "B": pies[3:]}
    for _ in range(500):
        shocks = dict(zip(FACTORS, rng.normal(0, 0.2, 4).tolist()))
        assert own_scenario(shocks, in_memory, blocks).equals(own_scenario(shocks, from_parquet, blocks)), shocks


def test_own_scenario_side_by_side_with_a_pie_taken_out():
    current = hand_tables()
    what_if = {"risk_factor_betas": current["risk_factor_betas"].iloc[[0, 1]],
               "risk_contribution": current["risk_contribution"].iloc[[0, 1]].assign(**{"capital weight": [0.6, 0.4]})}
    shocks = dict.fromkeys(FACTORS, 0.1)
    out = own_scenario_side_by_side(shocks, current, {"A": ["P1"], "B": ["P2", "P3"]}, what_if, {"A": ["P1"], "B": ["P2"]})
    rows = out.set_index("series")
    assert pd.isna(rows.loc["P3", WHAT_IF]) and pd.isna(rows.loc["P3", DIFFERENCE])
    assert rows.loc["P1", DIFFERENCE] == 0.0
    assert rows.loc["Portfolio", WHAT_IF] == pytest.approx(0.6 * rows.loc["P1", CURRENT] + 0.4 * rows.loc["P2", CURRENT], abs=1e-15)


# ---------------------------------------------------------------------------- on the frozen baseline

@pytest.fixture(scope="module")
def unchanged(cfg, md):  # noqa: F811
    """The lab with the weights of the current version, on the frozen baseline."""
    v = cfg.portfolio.latest
    what_if, findings = to_version(current_proposal(v), v, cfg)
    assert errors(findings) == []
    return calculate(cfg, md, what_if)


@pytest.fixture(scope="module")
def current(model, risk):  # noqa: F811
    tables, extras = risk
    everything = {**model.tables(), **tables, **extras}
    return {name: everything[name] for name in CURRENT_TABLES}


@pytest.mark.parametrize("name", CURRENT_TABLES)
def test_unchanged_weights_reproduce_the_stored_tables_exactly(unchanged, current, name):
    # the key test of D47: the 16 tables of the baseline where it has them, the values only displayed (D26) otherwise
    stored = BASELINE / "processed" / f"{name}.parquet"
    expected = pd.read_parquet(stored) if stored.exists() else current[name]
    assert stored.exists() or name in EXTRA_TABLES, name
    pd.testing.assert_frame_equal(unchanged.tables[name], expected, check_exact=True)
    pd.testing.assert_frame_equal(unchanged.tables[name], current[name], check_exact=True)


def test_unchanged_weights_differ_by_nothing(unchanged, current, cfg):  # noqa: F811
    sections = comparison(current, unchanged.tables)
    assert set(sections) == {"performance", "real_return", "block_correlation", "risk_contribution", "var", "scenarios",
                             "stress", "currency_exposure"}
    for name, table in sections.items():
        assert not table.empty, name
        assert (table[DIFFERENCE] == 0).all(), (name, table[table[DIFFERENCE] != 0])
    g = growth(current, unchanged.tables)
    mine = g[g["version"] == WHAT_IF].reset_index(drop=True)
    theirs = g[g["version"] == CURRENT].reset_index(drop=True)
    assert mine[["date", "growth", "drawdown"]].equals(theirs[["date", "growth", "drawdown"]])
    blocks = cfg.portfolio.latest.blocks
    shocks = next(iter(cfg.analysis["scenarios"].values()))
    own = own_scenario_side_by_side(shocks, current, blocks, unchanged.tables, blocks)
    assert (own[DIFFERENCE] == 0).all()


def test_the_own_scenario_gives_the_five_scenarios_of_the_risk_stage(current, cfg):  # noqa: F811
    # the same function and weights; the matrix product of the betas may add up in another order (the last bit)
    stored = current["risk_scenarios"].set_index("series")
    for name, shocks in cfg.analysis["scenarios"].items():
        result = own_scenario(shocks, current, cfg.portfolio.latest.blocks)
        assert list(result.index) == list(stored.index)
        np.testing.assert_allclose(result.to_numpy(), stored[name].to_numpy(), rtol=0, atol=1e-15)


def test_stored_tables_read_from_parquet_differ_by_nothing(unchanged, current, cfg, tmp_path):  # noqa: F811
    # the page reads the current version from parquet, while the what-if is calculated in memory: a table read back has
    # another memory layout (the betas are then column-major), which must not change a single bit of a result
    stored = {}
    for name, table in current.items():
        table.to_parquet(tmp_path / f"{name}.parquet", index=name == "backtest_returns")
        stored[name] = pd.read_parquet(tmp_path / f"{name}.parquet")
    assert stored["risk_factor_betas"].set_index("pie")[FACTORS].to_numpy().flags["F_CONTIGUOUS"]
    for name, table in comparison(stored, unchanged.tables).items():
        assert (table[DIFFERENCE] == 0).all(), name
    blocks = cfg.portfolio.latest.blocks
    rng = np.random.default_rng(1)
    for _ in range(200):
        shocks = dict(zip(FACTORS, rng.normal(0, 0.2, 4).tolist()))
        own = own_scenario_side_by_side(shocks, stored, blocks, unchanged.tables, blocks)
        assert (own[DIFFERENCE] == 0).all(), shocks


def test_growth_is_that_of_the_export(current):
    g = growth(current, current)
    r = current["backtest_returns"]["Portfolio (monthly rebalanced)"].dropna()
    mine = g[g["version"] == CURRENT]
    assert mine["growth"].iloc[-1] == (1 + r).cumprod().iloc[-1]
    assert mine["drawdown"].max() == 0.0 and mine["drawdown"].min() < 0
    assert mine["drawdown"].to_numpy().tolist() == drawdown(r).to_numpy().tolist(), "the drawdown of the export (D50)"


@pytest.fixture(scope="module")
def without_a_pie(cfg, md):  # noqa: F811
    """Thematisch taken out (its weight to Kwaliteit) and one position of Mijnbouw at 0 (its weight to the next one)."""
    v = cfg.portfolio.latest
    base = current_proposal(v)
    first, second = list(base.holdings["Mijnbouw"])[:2]
    units = base.holdings["Mijnbouw"]
    proposal = changed(base, pies={"Thematisch": 0, "Kwaliteit": base.pies["Kwaliteit"] + base.pies["Thematisch"]},
                       holdings={"Mijnbouw": {first: 0, second: units[first] + units[second]}})
    what_if, findings = to_version(proposal, v, cfg)
    assert errors(findings) == [], findings
    return calculate(cfg, md, what_if), first


def test_a_pie_taken_out_is_calculated_and_compared(without_a_pie, current, cfg):  # noqa: F811
    result, dropped = without_a_pie
    t = result.tables
    assert "Thematisch" not in set(t["risk_contribution"]["pie"]) and "Thematisch" not in set(t["risk_factor_betas"]["pie"])
    assert t["risk_contribution"]["capital weight"].sum() == pytest.approx(1.0, abs=1e-12)
    # The model rebalances every pie also on the days a position anywhere in the portfolio gets its first return
    # (model/analysis.py, notebook 04). Without Thematisch and the Mijnbouw position two such days go (the starts of
    # DAGB and WQTM), so the pies whose positions did not change move a little too: their betas differ, but only slightly.
    same = ["Kwaliteit", "AI Boom", "Energie", "Multipolaire Wereldorde"]
    betas_now = current["risk_factor_betas"].set_index("pie").loc[same, FACTORS]
    betas_then = t["risk_factor_betas"].set_index("pie").loc[same, FACTORS]
    assert ((betas_then - betas_now).abs() < 1e-3).all().all() and not betas_then.equals(betas_now)
    mijnbouw_now = current["risk_factor_betas"].set_index("pie").loc["Mijnbouw", FACTORS]
    assert ((t["risk_factor_betas"].set_index("pie").loc["Mijnbouw", FACTORS] - mijnbouw_now).abs() > 1e-3).any()
    sections = comparison(current, t)
    contribution = sections["risk_contribution"]
    gone = contribution[contribution["pie"] == "Thematisch"]
    assert gone[WHAT_IF].isna().all() and gone[DIFFERENCE].isna().all() and gone[CURRENT].notna().all()
    portfolio = sections["performance"]
    assert portfolio[DIFFERENCE].notna().all() and (portfolio[DIFFERENCE] != 0).any()
    blocks = result.version.blocks
    assert blocks["A"] == ["Kwaliteit", "AI Boom"]
    own = own_scenario_side_by_side(dict.fromkeys(FACTORS, 0.1), current, cfg.portfolio.latest.blocks, t, blocks)
    assert own.set_index("series").loc["Portfolio", DIFFERENCE] != 0


# ---------------------------------------------------------------------------- the basis: stored outputs that belong together

def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def code_repo(folder: Path) -> tuple[Path, str]:
    """A code folder in Git with the files the lab calculates with (basis.CODE_PATHS) and a document."""
    from test_monitor import git
    for name in ["src/portfolio_analysis/model/backtest.py", "src/portfolio_analysis/config.py",
                 "src/portfolio_analysis/check.py", "docs/notes.md"]:
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text("# version 1\n", encoding="utf-8")
    git(folder, "init", "-q")
    git(folder, "add", "src", "docs")
    git(folder, "commit", "-q", "-m", "code", date="2026-12-16")
    return folder, git(folder, "rev-parse", "HEAD").strip()


def write_project(root: Path, run="20261216-001637") -> Project:
    """config/, the market files and model tables of one `portfolio run`, and its manifest (small frames)."""
    from test_cockpit import write_manifest
    shutil.copytree(ROOT / "config", root / "config")
    market, model = root / "data" / "processed" / "market", root / "data" / "processed" / "model"
    market.mkdir(parents=True)
    model.mkdir(parents=True)
    days = pd.date_range("2026-12-01", "2026-12-04", freq="B")
    frames = {"returns_total": pd.DataFrame({"IWDA": 0.001}, index=days), "estr": pd.DataFrame({"estr": 1.9}, index=days),
              "hicp": pd.DataFrame({"hicp": [130.0]}, index=pd.PeriodIndex(["2026-10"], freq="M")),
              "fx": pd.DataFrame({"USD": 1.1}, index=days), "real_yield": pd.DataFrame({"dfii10": 1.8}, index=days)}
    outputs = {}
    for key, name in MARKET_FILES.items():
        frames[key].to_parquet(market / name)
        outputs[f"data/processed/market/{name}"] = sha(market / name)
    for name in CURRENT_TABLES:
        pd.DataFrame({"series": ["Portfolio"], "value": [0.1]}).to_parquet(model / f"{name}.parquet")
        outputs[f"data/processed/model/{name}.parquet"] = sha(model / f"{name}.parquet")
    inputs = {f"config/{n}": sha(root / "config" / n) for n in ["instruments.csv", "portfolio.yaml", "analysis.yaml"]}
    write_manifest(root, run, "portfolio run --offline 20261214-1937", outputs, inputs=inputs, download="20261214-1937")
    return Project(root)


@pytest.fixture
def made(tmp_path):
    """A project with one `portfolio run`, made with the commit of a code folder and the packages installed now."""
    code, commit = code_repo(tmp_path / "code")
    project = write_project(tmp_path / "p")
    set_manifest(project, git_commit=commit, git_clean=True, git_status=[],
                 packages={p: _package_version(p) for p in CODE_PACKAGES})
    return project, code


def set_manifest(project: Project, **fields) -> None:
    path = next(project.runs_dir.glob("*/manifest.json"))
    m = json.loads(path.read_text(encoding="utf-8"))
    m.update(fields)
    path.write_text(json.dumps(m), encoding="utf-8")


def test_the_basis_names_its_run_and_reads_the_stored_files(made):
    project, code = made
    basis = load_basis(project, code_root=code)
    assert basis.run == "20261216-001637" and basis.download == "20261214-1937"
    assert set(basis.current) == set(CURRENT_TABLES)
    assert basis.market.estr.name == "estr" and basis.market.real_yield.name == "dfii10"
    assert isinstance(basis.market.hicp.index, pd.PeriodIndex)
    assert basis.cfg.portfolio.latest.pies


def test_the_basis_refuses_market_data_of_a_later_download(made):
    project, code = made
    # `portfolio data` writes market/ again; the model tables still rest on the older download
    pd.DataFrame({"IWDA": 0.002}, index=pd.date_range("2026-12-01", "2026-12-04", freq="B")).to_parquet(
        project.market_dir / "returns_total_eur.parquet")
    with pytest.raises(BasisError, match="returns_total_eur.parquet .* is not the file run 20261216-001637 wrote"):
        load_basis(project, code_root=code)


def test_the_basis_refuses_a_changed_model_table(made):
    project, code = made
    pd.DataFrame({"series": ["Portfolio"], "value": [0.2]}).to_parquet(project.model_dir / "risk_var.parquet")
    with pytest.raises(BasisError, match="risk_var.parquet"):
        load_basis(project, code_root=code)


def test_the_basis_refuses_a_configuration_changed_since_the_run(made):
    project, code = made
    path = project.config_dir / "portfolio.yaml"
    path.write_text(path.read_text(encoding="utf-8") + "\n# a change\n", encoding="utf-8")
    with pytest.raises(BasisError, match="portfolio.yaml.*changed since run 20261216-001637"):
        load_basis(project, code_root=code)


def test_the_basis_needs_a_portfolio_run(made):
    project, code = made
    shutil.rmtree(project.runs_dir)
    with pytest.raises(BasisError, match="no successful `portfolio run`"):
        load_basis(project, code_root=code)


def test_the_basis_reads_a_manifest_with_absolute_paths(made):
    # `portfolio run` writes a path outside the code folder as an absolute path (pipeline._rel)
    project, code = made
    path = next(project.runs_dir.glob("*/manifest.json"))
    m = json.loads(path.read_text(encoding="utf-8"))
    set_manifest(project, **{key: {(project.root / name).as_posix(): digest for name, digest in m[key].items()}
                             for key in ["outputs_sha256", "inputs_sha256"]})
    assert load_basis(project, code_root=code).run == "20261216-001637"


def test_the_basis_says_when_the_newest_run_failed(made):
    from test_cockpit import write_manifest
    project, code = made
    assert load_basis(project, code_root=code).notices == []
    write_manifest(project.root, "20261217-090000", "portfolio run", {}, result="failed")
    basis = load_basis(project, code_root=code)
    assert basis.run == "20261216-001637"
    assert basis.notices == ["the newest `portfolio run` (20261217-090000) failed; the lab uses run 20261216-001637, the "
                             "latest that succeeded."]


# the code (decided by Cas after the independent review of L1)

def test_the_basis_refuses_a_change_to_the_code_that_calculates(made):
    project, code = made
    (code / "src/portfolio_analysis/model/backtest.py").write_text("# version 2\n", encoding="utf-8")
    with pytest.raises(BasisError, match=r"the code that calculates changed since run 20261216-001637 .*backtest.py"):
        load_basis(project, code_root=code)


def test_the_basis_refuses_a_new_file_in_the_model_code(made):
    project, code = made
    (code / "src/portfolio_analysis/model/new.py").write_text("x = 1\n", encoding="utf-8")
    with pytest.raises(BasisError, match="new.py"):
        load_basis(project, code_root=code)


def test_the_basis_accepts_a_change_to_other_files(made):
    project, code = made
    from test_monitor import git
    (code / "docs/notes.md").write_text("# version 2\n", encoding="utf-8")
    git(code, "commit", "-q", "-am", "docs", date="2026-12-17")
    assert load_basis(project, code_root=code).run == "20261216-001637"


@pytest.mark.parametrize("status", [[" M src/portfolio_analysis/config.py"], ["?? src/portfolio_analysis/model/x.py"],
                                    ["R  src/portfolio_analysis/old.py -> src/portfolio_analysis/check.py"], ["?? src/"]])
def test_the_basis_refuses_a_run_made_with_uncommitted_code(made, status):
    project, code = made
    set_manifest(project, git_clean=False, git_status=status)
    with pytest.raises(BasisError, match="uncommitted changes to the code that calculates"):
        load_basis(project, code_root=code)


def test_the_basis_accepts_a_run_with_other_uncommitted_files(made):
    project, code = made
    set_manifest(project, git_clean=False, git_status=["?? src/portfolio_analysis/whatif/", " M docs/tool_design.md"])
    assert load_basis(project, code_root=code).run == "20261216-001637"


@pytest.mark.parametrize("fields", [{"git_commit": "unknown"}, {"packages": {"pandas": "2.0.0", "numpy": "x", "pyarrow": "y"}}])
def test_the_basis_refuses_a_run_whose_code_cannot_be_compared(made, fields):
    project, code = made
    set_manifest(project, **fields)
    with pytest.raises(BasisError, match="run `portfolio run`"):
        load_basis(project, code_root=code)


def test_the_basis_refuses_when_the_code_folder_is_not_in_git(made, tmp_path):
    project, _ = made
    plain = tmp_path / "plain"
    plain.mkdir()
    with pytest.raises(BasisError, match="cannot be compared"):
        load_basis(project, code_root=plain)
