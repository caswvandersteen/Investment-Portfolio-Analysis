"""The performance and risk formulas checked against the Finance Toolkit (D49).

The Finance Toolkit (JerBouma/FinanceToolkit, MIT, pinned at 2.4.5) is an
independent implementation of the same measures. Its model functions take a
series of returns and need no download, key or network; a guard in this module
refuses any connection.

Every measure has one of two labels:

- same definition: the package and the Toolkit must agree up to rounding noise
  (relative 1e-10);
- known difference: the definitions differ on purpose or by history; the test
  pins the exact relation between the two, so the difference is stated and
  cannot grow unnoticed (assumptions A45 to A47).

An unexpected difference fails the test. It is reported to Cas and never tuned
away: changing a formula changes reported numbers and is a decision of its own.

Three groups of tests: hand-calculated cases (independent of both
implementations, also of the annualisation), made-up series with fat tails, a
moving risk-free rate and a fall on the first day, and the frozen baseline (the
reported numbers; the tests fail, never skip, when the private baseline is
missing, as the golden tests do).

"Same definition" holds for the input the model analysis gives: returns without
gaps and with a deviation above zero. On degenerate input the two differ (the
package can give an infinite ratio where the Toolkit gives NaN), and where an
asset and its benchmark trade on different dates the Toolkit compounds the
returns into the next shared date while the package leaves those dates out.
Neither occurs in the series compared here.
"""

import re
import socket
from pathlib import Path
from statistics import NormalDist

import numpy as np
import pandas as pd
import pytest
from financetoolkit.performance import performance_model as tk_performance
from financetoolkit.risk import risk_model as tk_risk
from financetoolkit.risk.value_at_risk import backtesting_model as tk_backtest
from financetoolkit.risk.value_at_risk import cvar_model as tk_cvar
from financetoolkit.risk.value_at_risk import var_model as tk_var

from portfolio_analysis import pipeline
from portfolio_analysis.config import TRADING_DAYS
from portfolio_analysis.model.analysis import SERIES, run_model
from portfolio_analysis.model.backtest import backtest, month_ends
from portfolio_analysis.model.performance import metrics
from portfolio_analysis.model.risk import ewma_volatility, historical_var_es, kupiec, normal_var_es
from test_market import BASELINE, BASELINE_AS_OF, baseline_reference, cfg  # noqa: F401  (fixtures)

ROOT = Path(__file__).resolve().parents[1]
SAME = 1e-10  # relative tolerance for measures with the same definition


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """The Toolkit's model functions are pure; a connection or a name lookup would mean a download nobody asked for."""
    def refuse(*args, **kwargs):
        raise AssertionError("the formula check must not use the network")
    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket.socket, "connect_ex", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)


def test_the_network_guard_refuses_a_connection_and_a_name_lookup():
    """A numeric address of the documentation range (RFC 5737), so this test itself sends nothing."""
    with socket.socket() as s, pytest.raises(AssertionError, match="network"):
        s.connect(("192.0.2.1", 80))
    with pytest.raises(AssertionError, match="network"):
        socket.getaddrinfo("example.com", 80)


def toolkit_metrics(r: pd.Series, rf: pd.Series, bench: pd.Series | None = None, periods: int = TRADING_DAYS) -> dict:
    """The measures of `performance.metrics` computed with the Toolkit, on the same returns and risk-free rate.

    The Toolkit's ratios are per observation; they are annualised here as the package does (x periods for a mean,
    x sqrt(periods) for a deviation, so x sqrt(periods) for a ratio)."""
    r = r.dropna()
    rf = rf.reindex(r.index).fillna(0.0)
    excess = r - rf
    root = np.sqrt(periods)
    out = {
        "ann_return": tk_performance.get_annualized_return(r, periods),
        "ann_vol": tk_performance.get_standard_deviation(r) * root,
        "sharpe": tk_performance.get_sharpe_ratio(excess) * root,
        "sortino": tk_performance.get_sortino_ratio(excess) * root,
        "max_drawdown": tk_risk.get_max_drawdown(r),
    }
    if bench is not None:
        both = pd.concat([r, bench.reindex(r.index)], axis=1, sort=True).dropna()
        asset, benchmark = both.iloc[:, 0], both.iloc[:, 1]
        out["beta"] = float(np.asarray(tk_performance.get_beta(asset, benchmark)).ravel()[0])
        out["tracking_error"] = tk_performance.get_tracking_error(asset, benchmark) * root
        out["information_ratio"] = tk_performance.get_information_ratio(asset, benchmark) * root
    return {k: float(v) for k, v in out.items()}


SAME_METRICS = ["ann_return", "ann_vol", "sortino", "beta", "tracking_error", "information_ratio"]


def assert_same(ours: dict, theirs: dict, label: str) -> None:
    for key in SAME_METRICS:
        if key in theirs:
            assert ours[key] == pytest.approx(theirs[key], rel=SAME), f"{label}: {key} differs from the Toolkit"


def sharpe_with_total_deviation(r: pd.Series, rf: pd.Series, toolkit_sharpe: float) -> float:
    """The Toolkit's Sharpe ratio rescaled to the package's denominator (ASSUMPTION A45): the deviation of the total
    return instead of that of the excess return.

    Algebraically this is the package's formula itself, so the relation checks only that both take the same mean
    excess return; the Sharpe ratio as such is checked by the hand-calculated case."""
    r = r.dropna()
    excess = r - rf.reindex(r.index).fillna(0.0)
    return toolkit_sharpe * excess.std() / r.std()


def drawdown_from_start(r: pd.Series) -> float:
    """The maximum drawdown with the starting value counted as a peak, as the Toolkit measures it (ASSUMPTION A46)."""
    wealth = (1 + r.dropna()).cumprod()
    return float((wealth / wealth.cummax().clip(lower=1) - 1).min())


# ---------------------------------------------------------------------------- hand-calculated cases

HAND = pd.Series([0.10, -0.05, 0.02, -0.03], index=pd.bdate_range("2024-01-01", periods=4))
ZERO_RF = pd.Series(0.0, index=HAND.index)


def test_hand_calculated_measures_of_both_implementations():
    """Four returns, a year of four periods, no risk-free rate. Worked out by hand:
    growth 1.10 x 0.95 x 1.02 x 0.97 = 1.033923, so the annual return is 3.3923%;
    mean 0.01, squared deviations 0.0081 + 0.0036 + 0.0001 + 0.0016 = 0.0134, sample variance 0.0134 / 3,
    volatility 2 x sqrt(0.0134 / 3) = 0.133666; Sharpe 0.04 / 0.133666 = 0.299253;
    downside deviation 2 x sqrt((0.05^2 + 0.03^2) / 4) = 2 x sqrt(0.00085), Sortino 0.04 / that = 0.685994;
    peak 1.10 after the first return, lowest 1.033923, drawdown 0.95 x 1.02 x 0.97 - 1 = -6.007%."""
    expected = {"ann_return": 0.033923, "ann_vol": 2 * np.sqrt(0.0134 / 3), "sharpe": 0.02 / np.sqrt(0.0134 / 3),
                "sortino": 0.04 / (2 * np.sqrt(0.00085)), "max_drawdown": 0.95 * 1.02 * 0.97 - 1}
    ours = metrics(HAND, ZERO_RF, periods=4)
    theirs = toolkit_metrics(HAND, ZERO_RF, periods=4)
    for key, value in expected.items():
        assert ours[key] == pytest.approx(value, rel=1e-12), f"package: {key}"
        assert theirs[key] == pytest.approx(value, rel=1e-12), f"Toolkit: {key}"


BENCH_HAND = pd.Series([0.01, -0.02, 0.02, 0.01], index=HAND.index)
ASSET_HAND = pd.Series([0.02, -0.01, 0.03, 0.00], index=HAND.index)
Z95 = 1.6448536269514722  # the 95% quantile of the standard normal distribution (table value)


def test_hand_calculated_benchmark_measures_of_both_implementations():
    """Asset 2%, -1%, 3%, 0% against a benchmark 1%, -2%, 2%, 1%, four periods a year. Worked out by hand:
    active returns 1%, 1%, 1%, -1%: mean 0.5%, squared deviations 3 x 0.005^2 + 0.015^2 = 0.0003, sample variance
    0.0001, deviation 1%, tracking error 2 x 1% = 2%, information ratio 4 x 0.5% / 2% = 1;
    means 1% and 0.5%, cross products of the deviations 0.00005 + 0.0005 + 0.0003 - 0.00005 = 0.0008, squared
    deviations of the benchmark 0.0009, beta 0.0008 / 0.0009 = 8/9."""
    expected = {"beta": 8 / 9, "tracking_error": 0.02, "information_ratio": 1.0}
    ours = metrics(ASSET_HAND, ZERO_RF, bench=BENCH_HAND, periods=4)
    theirs = toolkit_metrics(ASSET_HAND, ZERO_RF, BENCH_HAND, periods=4)
    for key, value in expected.items():
        assert ours[key] == pytest.approx(value, rel=1e-12), f"package: {key}"
        assert theirs[key] == pytest.approx(value, rel=1e-12), f"Toolkit: {key}"


def test_hand_calculated_normal_var_and_es():
    """Asset 2%, -1%, 3%, 0%: mean 1%, squared deviations 0.0001 + 0.0004 + 0.0004 + 0.0001 = 0.001, deviation
    sqrt(0.001 / 3). At 95%: VaR = -(1% - 1.644854 x deviation) and ES = -(1% - deviation x phi(1.644854) / 5%),
    with phi the standard normal density exp(-z^2 / 2) / sqrt(2 pi)."""
    sigma = np.sqrt(0.001 / 3)
    phi = np.exp(-Z95 ** 2 / 2) / np.sqrt(2 * np.pi)
    var, es = -(0.01 - Z95 * sigma), -(0.01 - sigma * phi / 0.05)
    assert normal_var_es(ASSET_HAND.mean(), ASSET_HAND.std(), 0.95) == pytest.approx((var, es), rel=1e-12)
    assert -tk_var.get_var_gaussian(ASSET_HAND, 0.05) == pytest.approx(var, rel=1e-12)
    assert -tk_cvar.get_cvar_gaussian(ASSET_HAND, 0.05) == pytest.approx(es, rel=1e-12)


def test_hand_calculated_historical_var_and_es():
    """Returns -9% to +10% in steps of 1%. The 5% quantile with linear interpolation lies at position
    19 x 0.05 = 0.95 between -9% and -8%: -9% + 0.95 x 1% = -8.05%. Only -9% is at or below it, so ES is 9%."""
    r = pd.Series([(k - 10) / 100 for k in range(1, 21)])
    var, es = historical_var_es(r, 0.95)
    assert (var, es) == pytest.approx((0.0805, 0.09), rel=1e-12)
    assert -tk_var.get_var_historic(r, 0.05) == pytest.approx(0.0805, rel=1e-12)
    assert -tk_cvar.get_cvar_historic(r, 0.05) == pytest.approx(0.09, rel=1e-12)


def test_hand_calculated_kupiec():
    """5 exceedances in 250 days at p = 1%: observed rate 2%, so
    LR = -2 x (245 x ln(0.99 / 0.98) + 5 x ln(0.01 / 0.02)) = 1.956810."""
    expected = -2 * (245 * np.log(0.99 / 0.98) + 5 * np.log(0.5))
    assert kupiec(5, 250, 0.01) == pytest.approx(expected, rel=1e-12)
    returns = pd.Series([-0.05] * 5 + [0.0] * 245)
    var = pd.Series(-0.04, index=returns.index)  # the Toolkit takes the VaR as a return: below it is an exceedance
    assert tk_backtest.get_kupiec_test(returns, var, 0.01)["Kupiec Statistic"] == pytest.approx(expected, rel=1e-12)


# ---------------------------------------------------------------------------- made-up series

@pytest.fixture(scope="module")
def made_up():
    """Fat-tailed daily returns (Student-t, 4 degrees of freedom) for an asset and a benchmark, and a risk-free
    rate that moves, as the EUR STR does."""
    rng = np.random.default_rng(49)
    dates = pd.bdate_range("2019-01-01", periods=1500)
    bench = pd.Series(rng.standard_t(4, len(dates)) * 0.008 + 0.0003, index=dates)
    asset = 1.2 * bench + pd.Series(rng.standard_t(4, len(dates)) * 0.006, index=dates)
    rf = pd.Series(np.linspace(-0.00002, 0.00015, len(dates)), index=dates)
    return asset, bench, rf


def test_same_definitions_agree_on_made_up_series(made_up):
    asset, bench, rf = made_up
    assert_same(metrics(asset, rf, bench=bench), toolkit_metrics(asset, rf, bench), "made-up series")


def test_var_and_es_agree_on_made_up_series(made_up):
    asset, _, _ = made_up
    for level in (0.95, 0.99):
        assert historical_var_es(asset, level)[0] == pytest.approx(-tk_var.get_var_historic(asset, 1 - level), rel=SAME)
        assert historical_var_es(asset, level)[1] == pytest.approx(-tk_cvar.get_cvar_historic(asset, 1 - level), rel=SAME)
        var, es = normal_var_es(asset.mean(), asset.std(), level)
        assert var == pytest.approx(-tk_var.get_var_gaussian(asset, 1 - level), rel=SAME)
        assert es == pytest.approx(-tk_cvar.get_cvar_gaussian(asset, 1 - level), rel=SAME)


def test_sharpe_differs_only_in_its_denominator(made_up):
    """ASSUMPTION A45: the package divides by the deviation of the total return, the Toolkit by that of the
    excess return. With a moving risk-free rate they differ; rescaled, they are equal."""
    asset, _, rf = made_up
    ours, theirs = metrics(asset, rf)["sharpe"], toolkit_metrics(asset, rf)["sharpe"]
    assert ours != pytest.approx(theirs, rel=SAME)
    assert ours == pytest.approx(sharpe_with_total_deviation(asset, rf, theirs), rel=SAME)


def test_drawdown_differs_only_when_the_first_return_is_the_start_of_the_deepest_fall():
    """ASSUMPTION A46: the Toolkit counts the starting value as a peak, the package starts after the first return.
    After a fall on the first day the package misses that day; otherwise they agree."""
    dates = pd.bdate_range("2024-01-01", periods=3)
    falls_first = pd.Series([-0.10, 0.05, -0.02], index=dates)
    rises_first = pd.Series([0.10, -0.05, -0.02], index=dates)
    zero = pd.Series(0.0, index=dates)
    assert toolkit_metrics(falls_first, zero)["max_drawdown"] == pytest.approx(-0.10, rel=1e-12)  # 1 -> 0.90 is the deepest fall
    assert metrics(falls_first, zero)["max_drawdown"] == pytest.approx(-0.02, rel=1e-12)
    assert metrics(rises_first, zero)["max_drawdown"] == pytest.approx(toolkit_metrics(rises_first, zero)["max_drawdown"], rel=1e-12)
    # Measured from the start, as the Toolkit does, the package's formula gives the Toolkit's value:
    with_start = pd.concat([pd.Series([0.0], index=[dates[0] - pd.Timedelta(days=3)]), falls_first])
    assert metrics(with_start, pd.Series(0.0, index=with_start.index))["max_drawdown"] == pytest.approx(
        toolkit_metrics(falls_first, zero)["max_drawdown"], rel=1e-12)


def test_ewma_differs_only_in_its_start(made_up):
    """ASSUMPTION A47: both follow var(t) = lambda x var(t-1) + (1 - lambda) x r(t-1)^2. The package starts from the
    variance of the first 30 days, the Toolkit from the first squared return, so their difference shrinks by lambda
    every day: diff(t) = lambda^(t-1) x diff(1)."""
    asset, _, _ = made_up
    lam = 0.94
    ours = ewma_volatility(asset, lam, 30) ** 2
    theirs = tk_risk.get_ewma_volatility(asset, lam) ** 2
    diff = (ours - theirs).iloc[1:]
    expected = diff.iloc[0] * lam ** np.arange(len(diff))
    noise = 1e-12 * float(theirs.mean())  # a difference of two variances carries rounding noise of their size
    assert np.allclose(diff.to_numpy(), expected, rtol=1e-9, atol=noise)


# ---------------------------------------------------------------------------- the frozen baseline

@pytest.fixture(scope="module")
def md(cfg, baseline_reference):
    return pipeline.process_market_data(cfg, BASELINE / "raw", baseline_reference, as_of=BASELINE_AS_OF)


@pytest.fixture(scope="module")
def model(cfg, md):
    return run_model(cfg, md.returns_total, md.estr, md.hicp)


def baseline_series(cfg, md, model):
    """Every call of `metrics` in `analysis.run_model` whose result is reported, with the same arguments: the full
    period, the sub-periods, and each pie against its look-through benchmark on the dates both have."""
    bench = model.series[SERIES["benchmark"]]
    for name in model.series.columns:
        yield name, model.series[name], bench if name.startswith("Portfolio") else None
    for label, (start, end) in cfg.analysis["subperiods"].items():
        window = slice(pd.Timestamp(start), pd.Timestamp(end))
        yield f"Portfolio, {label}", model.series[SERIES["monthly"]][window], bench[window]
        yield f"Benchmark, {label}", bench[window], None
    dates = md.returns_total.index
    for pie in cfg.portfolio.latest.pies.values():
        target = pd.Series(pie.benchmark)
        blend = backtest(md.returns_total, target, pd.Series("blend", index=target.index), month_ends(dates))
        pie_ret = model.pie_returns[pie.name]
        common = pd.concat([pie_ret, blend], axis=1).dropna().index
        yield f"Pie {pie.name}", pie_ret[common], blend[common]


def test_the_compared_measures_are_the_reported_ones(cfg, md, model):
    """The comparison below is of the numbers that are reported: the calls of `baseline_series` give the full table
    and the measures of the sub-period and pie tables."""
    calls = {label: metrics(r, model.rf, bench=bench) for label, r, bench in baseline_series(cfg, md, model)}
    full = pd.DataFrame({name: calls[name] for name in model.series.columns}).T
    pd.testing.assert_frame_equal(full, model.performance_full, check_dtype=False)
    for (side, label), row in model.performance_subperiods.iterrows():
        for key, value in calls[f"{side}, {label}"].items():
            assert row[key] == value or (pd.isna(row[key]) and pd.isna(value)), (side, label, key)
    for pie, row in model.performance_pies.iterrows():
        for key, value in calls[f"Pie {pie}"].items():
            assert row[key] == value, (pie, key)


def test_measures_agree_with_the_toolkit_on_the_baseline(cfg, md, model):
    for label, r, bench in baseline_series(cfg, md, model):
        ours, theirs = metrics(r, model.rf, bench=bench), toolkit_metrics(r, model.rf, bench)
        assert_same(ours, theirs, label)
        assert ours["sharpe"] == pytest.approx(sharpe_with_total_deviation(r, model.rf, theirs["sharpe"]), rel=SAME), label
        assert theirs["max_drawdown"] == pytest.approx(drawdown_from_start(r), rel=SAME), label
        # On the baseline the difference of A46 changes no drawdown: each deepest fall began after the first day.
        assert ours["max_drawdown"] == pytest.approx(theirs["max_drawdown"], rel=SAME), label


def test_var_es_kupiec_and_ewma_agree_with_the_toolkit_on_the_baseline(cfg, model):
    r = model.series[SERIES["monthly"]].dropna()
    var_cfg = cfg.analysis["var"]
    for level in var_cfg["confidence"]:
        assert historical_var_es(r, level)[0] == pytest.approx(-tk_var.get_var_historic(r, 1 - level), rel=SAME)
        assert historical_var_es(r, level)[1] == pytest.approx(-tk_cvar.get_cvar_historic(r, 1 - level), rel=SAME)
        var, es = normal_var_es(r.mean(), r.std(), level)
        assert var == pytest.approx(-tk_var.get_var_gaussian(r, 1 - level), rel=SAME)
        assert es == pytest.approx(-tk_cvar.get_cvar_gaussian(r, 1 - level), rel=SAME)
    level, window = var_cfg["backtest_confidence"], var_cfg["rolling_window_days"]
    path = (-r.rolling(window).quantile(1 - level).shift(1)).dropna()
    hits = int((r[path.index] < -path).sum())
    toolkit_lr = tk_backtest.get_kupiec_test(r[path.index], -path, 1 - level)["Kupiec Statistic"]
    assert kupiec(hits, len(path), 1 - level) == pytest.approx(toolkit_lr, rel=SAME)
    lam = var_cfg["ewma_lambda"]
    theirs = tk_risk.get_ewma_volatility(r, lam) ** 2
    diff = (ewma_volatility(r, lam, var_cfg["ewma_seed_days"]) ** 2 - theirs).iloc[1:]
    noise = 1e-12 * float(theirs.mean())
    assert np.allclose(diff.to_numpy(), diff.iloc[0] * lam ** np.arange(len(diff)), rtol=1e-9, atol=noise)


def backtest_hits(r: pd.Series, sigma: pd.Series, level: float, window: int) -> pd.DataFrame:
    """The exceedance of each day for the four VaR models of the backtest in `risk_stage.run_risk`, for a given
    EWMA path; the columns carry the model names of the reported table."""
    z = NormalDist().inv_cdf(1 - level)
    standardised = r / sigma
    paths = pd.DataFrame({
        f"Historical ({window}d)": -r.rolling(window).quantile(1 - level).shift(1),
        f"Normal ({window}d)": -(r.rolling(window).mean().shift(1) + z * r.rolling(window).std().shift(1)),
        "EWMA (normal)": -z * sigma,
        f"Filtered historical ({window}d)": -standardised.rolling(window).quantile(1 - level).shift(1) * sigma,
    }).dropna()
    return paths.apply(lambda path: r[paths.index] < -path)


def test_the_ewma_start_changes_no_exceedance_of_the_baseline_backtest(cfg, model):
    """ASSUMPTION A47 on the reported backtest: with the Toolkit's start (the first squared return) on the same first
    day, every model has its exceedances on the same days. The filtered historical path does differ early in the
    backtest, because its first windows hold the days on which the two starts differ most. The copy of the backtest
    used here is tied to the reported table: with the package's start it gives the reported days and exceedances."""
    r = model.series[SERIES["monthly"]].dropna()
    var_cfg = cfg.analysis["var"]
    lam, level, window = var_cfg["ewma_lambda"], var_cfg["backtest_confidence"], var_cfg["rolling_window_days"]
    ours = backtest_hits(r, ewma_volatility(r, lam, var_cfg["ewma_seed_days"]), level, window)
    toolkit_start = tk_risk.get_ewma_volatility(r, lam).fillna(abs(r.iloc[0]))  # the Toolkit's seed, on day one
    pd.testing.assert_frame_equal(ours, backtest_hits(r, toolkit_start, level, window))
    reported = pd.read_parquet(BASELINE / "powerbi" / "fact_var_backtest.parquet").set_index("model")
    assert set(reported.index) == set(ours.columns)
    for name in ours.columns:
        assert reported.loc[name, "days"] == len(ours), name
        assert reported.loc[name, "exceedances"] == int(ours[name].sum()), name


def test_every_assumption_in_the_formulas_has_a_row_in_docs_assumptions():
    rows = set(re.findall(r"^\| (A\d+) \|", (ROOT / "docs/assumptions.md").read_text(encoding="utf-8"), re.MULTILINE))
    found = set()
    for module in ("performance.py", "risk.py"):
        found |= set(re.findall(r"# ASSUMPTION (A\d+):", (ROOT / "src/portfolio_analysis/model" / module).read_text(encoding="utf-8")))
    assert {"A45", "A46", "A47"} <= found
    assert found <= rows
