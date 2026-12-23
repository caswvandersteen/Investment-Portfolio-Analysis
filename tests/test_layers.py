"""The separate layer (physical gold, D35): its analyses, recomputed independently.

The frozen baseline has no gold price, so the tests run the layer stage on the
baseline with a stand-in series: the returns of GDX (gold miners, a component of
a pie benchmark) under the id GOLD. Every number is then recomputed here from
the pie returns, the target weights and the raw factor inputs, without the
functions of the package, so a mistake in the stage cannot hide in the test.
Without a layer in the configuration the stage gives empty tables, and the
18 tables of version 1.0 stay exactly those of the baseline (test_export.py).
"""

import dataclasses

import numpy as np
import pandas as pd
import pytest

from portfolio_analysis import pipeline
from portfolio_analysis.config import load_config
from portfolio_analysis.export.powerbi import ADDED_TABLES, build_added
from portfolio_analysis.model.layer_stage import COLUMNS, LAYER_TABLES, run_layers
from test_market import BASELINE, BASELINE_AS_OF, ROOT, baseline_reference, cfg  # noqa: F401  (fixtures)

STAND_IN = "GDX"


@pytest.fixture(scope="module")
def md(cfg, baseline_reference):
    return pipeline.process_market_data(cfg, BASELINE / "raw", baseline_reference, as_of=BASELINE_AS_OF)


@pytest.fixture(scope="module")
def analysis(cfg, md):
    return pipeline.analyse(cfg, md)


@pytest.fixture(scope="module")
def cfg_gold(cfg):
    """The baseline configuration with the gold row of config/instruments.csv added back."""
    full = load_config(ROOT / "config").instruments
    gold = full[full["instrument_role"] == "separate_layer"]
    assert gold["instrument_id"].tolist() == ["GOLD"]
    return dataclasses.replace(cfg, instruments=pd.concat([cfg.instruments, gold], ignore_index=True))


@pytest.fixture(scope="module")
def returns_gold(md):
    return md.returns_total.assign(GOLD=md.returns_total[STAND_IN])


@pytest.fixture(scope="module")
def layers(cfg_gold, analysis, md, returns_gold):
    return run_layers(cfg_gold, analysis.model, returns_gold, md.fx, md.real_yield)


def weekly(daily: pd.Series | pd.DataFrame):
    return (1 + daily).resample("W-FRI").prod(min_count=1) - 1


@pytest.fixture(scope="module")
def independent(cfg, analysis, md):
    """Blocks, portfolio and factors rebuilt from the model's pie returns and the raw inputs."""
    pies = analysis.model.pie_returns.dropna()
    weights = analysis.model.holdings.groupby("pie")["weight_in_portfolio"].sum()
    blocks = pd.DataFrame({b: (pies[p] * weights[p]).sum(axis=1) / weights[p].sum() for b, p in cfg.portfolio.latest.blocks.items()})
    first = analysis.model.series["Portfolio (monthly rebalanced)"].dropna().index.min()
    gold_daily = md.returns_total[STAND_IN].dropna().loc[first:]
    dates = md.returns_total.index
    estr = md.estr.reindex(dates.union(md.estr.index)).ffill().bfill().reindex(dates)
    rf = estr / 100 * dates.to_series().diff().dt.days.fillna(1) / 360
    usd = weekly(md.fx["USD"].shift(1) / md.fx["USD"] - 1).dropna()
    d_real = md.real_yield.resample("W-FRI").last().diff()
    return {
        "first": first,
        "rf": rf,
        "gold_daily": gold_daily,
        "gold": weekly(gold_daily).dropna(),
        "Block A": weekly(blocks["A"]).dropna(),
        "Block B": weekly(blocks["B"]).dropna(),
        "Portfolio": weekly(analysis.model.series["Portfolio (monthly rebalanced)"].dropna()).dropna(),
        "Main benchmark": weekly(analysis.model.series["Main benchmark (monthly)"].dropna()).dropna(),
        "d_real": d_real,
        "market": weekly(md.returns_total["IWDA"]),
        "factors": pd.DataFrame({
            "world equity (USD)": (1 + weekly(md.returns_total["IWDA"])) / (1 + usd) - 1,
            "real yield (pp)": d_real,
            "USD": usd,
            "commodities (USD)": (1 + weekly(md.returns_total["CMOD"])) / (1 + usd) - 1,
        }),
    }


def lstsq(y: pd.Series, X: pd.DataFrame) -> tuple[pd.Series, float, int]:
    data = pd.concat([y.rename("y"), X], axis=1, join="outer", sort=True).dropna()
    A = np.column_stack([np.ones(len(data)), data[X.columns].to_numpy()])
    coef = np.linalg.lstsq(A, data["y"].to_numpy(), rcond=None)[0]
    resid = data["y"].to_numpy() - A @ coef
    return pd.Series(coef[1:], index=X.columns), 1 - resid.var() / data["y"].var(ddof=0), len(data)


# ---------------------------------------------------------------------------- without a layer

def test_without_a_layer_the_tables_are_empty(analysis):
    assert set(analysis.layers) == set(LAYER_TABLES)
    for name, table in analysis.layers.items():
        assert table.empty and list(table.columns) == COLUMNS[name]
        pd.testing.assert_frame_equal(analysis.powerbi[f"fact_{name}"], table)


def test_a_layer_without_returns_stops_the_stage(cfg_gold, analysis, md):
    with pytest.raises(AssertionError, match=r"no returns for the separate layer \['GOLD'\]"):
        run_layers(cfg_gold, analysis.model, md.returns_total, md.fx, md.real_yield)


# ---------------------------------------------------------------------------- the analyses, recomputed

def test_correlations(cfg, layers, independent):
    table = layers["layer_correlation"].set_index(["series", "period"])
    assert set(table.index.get_level_values("series")) == {"Block A", "Block B", "Portfolio", "Main benchmark"}
    periods = {"full period": (None, None), **{k: v for k, v in cfg.analysis["subperiods"].items()}}
    for series in ["Block A", "Block B", "Portfolio", "Main benchmark"]:
        both = pd.concat([independent["gold"], independent[series]], axis=1, join="inner").dropna()
        for period, (start, end) in periods.items():
            window = both.loc[pd.Timestamp(start) if start else None:pd.Timestamp(end) if end else None]
            expected = np.corrcoef(window.iloc[:, 0], window.iloc[:, 1])[0, 1]
            assert table.loc[(series, period), "correlation"] == pytest.approx(expected, abs=1e-12)
            assert table.loc[(series, period), "n_weeks"] == len(window)


def test_rolling_correlation_with_the_blocks(layers, independent):
    rolling = layers["layer_rolling"]
    assert set(rolling["series"]) == {"corr with Block A (52w)", "corr with Block B (52w)"}
    for block in ["A", "B"]:
        ours = rolling[rolling["series"] == f"corr with Block {block} (52w)"].set_index("date")["value"]
        both = pd.concat([independent["gold"], independent[f"Block {block}"]], axis=1, join="inner").dropna()
        expected = pd.Series([np.corrcoef(both.iloc[i - 51:i + 1, 0], both.iloc[i - 51:i + 1, 1])[0, 1] for i in range(51, len(both))],
                             index=both.index[51:])
        assert (ours.index == expected.index).all()
        assert (ours - expected).abs().max() < 1e-12


def tstat(y: pd.Series, X: pd.DataFrame, column: str) -> float:
    data = pd.concat([y.rename("y"), X], axis=1, join="outer", sort=True).dropna()
    A = np.column_stack([np.ones(len(data)), data[X.columns].to_numpy()])
    coef = np.linalg.lstsq(A, data["y"].to_numpy(), rcond=None)[0]
    resid = data["y"].to_numpy() - A @ coef
    cov = resid @ resid / (len(data) - A.shape[1]) * np.linalg.inv(A.T @ A)
    i = 1 + list(X.columns).index(column)
    return coef[i] / np.sqrt(cov[i, i])


def test_real_rate_sensitivity(layers, independent):
    row = layers["layer_real_rate"].set_index("layer").loc["GOLD"]
    both = pd.DataFrame({"d_real": independent["d_real"], "market": independent["market"]})
    assert row["t (simple)"] == pytest.approx(tstat(independent["gold"], both[["d_real"]], "d_real"), abs=1e-9)
    assert row["t (controlled)"] == pytest.approx(tstat(independent["gold"], both, "d_real"), abs=1e-9)
    simple, _, n = lstsq(independent["gold"], independent["d_real"].to_frame("d_real"))
    controlled, _, _ = lstsq(independent["gold"], pd.DataFrame({"d_real": independent["d_real"], "market": independent["market"]}))
    assert row["per +10bp (simple)"] == pytest.approx(simple["d_real"] * 0.1, abs=1e-12)
    assert row["per +10bp (market-controlled)"] == pytest.approx(controlled["d_real"] * 0.1, abs=1e-12)
    assert row["market beta"] == pytest.approx(controlled["market"], abs=1e-12)
    assert row["n_weeks"] == n


def test_factor_betas_and_scenarios(cfg, layers, independent):
    betas, r2, n = lstsq(independent["gold"], independent["factors"])
    row = layers["layer_factor_betas"].set_index("layer").loc["GOLD"]
    for factor in betas.index:
        assert row[factor] == pytest.approx(betas[factor], abs=1e-10)
    assert row["R2"] == pytest.approx(r2, abs=1e-12) and row["n_weeks"] == n
    scenarios = layers["layer_scenarios"].set_index("scenario")["return"]
    assert list(scenarios.index) == list(cfg.analysis["scenarios"])
    for world, shocks in cfg.analysis["scenarios"].items():
        assert scenarios[world] == pytest.approx(sum(betas[f] * m for f, m in shocks.items()), abs=1e-10)


def test_stress_windows(cfg, layers, independent):
    stress = layers["layer_stress"].set_index("window")
    for name, (start, end) in cfg.analysis["stress_windows"].items():
        days = independent["gold_daily"]
        window = days[(days.index > pd.Timestamp(start)) & (days.index <= pd.Timestamp(end))]
        assert stress.loc[name, "return"] == pytest.approx(np.prod(1 + window.to_numpy()) - 1, abs=1e-12)


def test_performance(cfg, analysis, layers, independent):
    perf = layers["layer_performance"].set_index("period")
    assert list(perf.index) == ["full period", *cfg.analysis["subperiods"]]
    daily = independent["gold_daily"]
    wealth = np.cumprod(1 + daily.to_numpy())
    assert perf.loc["full period", "ann_return"] == pytest.approx(wealth[-1] ** (252 / len(daily)) - 1, abs=1e-12)
    assert perf.loc["full period", "ann_vol"] == pytest.approx(daily.std() * np.sqrt(252), abs=1e-12)
    assert perf.loc["full period", "max_drawdown"] == pytest.approx((wealth / np.maximum(np.maximum.accumulate(wealth), 1) - 1).min(), abs=1e-12)  # D50
    assert perf.loc["full period", "start"] == independent["first"].date(), "the layer starts on the portfolio's first day"
    excess = daily - independent["rf"].reindex(daily.index)
    assert perf.loc["full period", "sharpe"] == pytest.approx(excess.mean() * 252 / (daily.std() * np.sqrt(252)), abs=1e-12)
    downside = np.sqrt((excess.clip(upper=0) ** 2).mean()) * np.sqrt(252)
    assert perf.loc["full period", "sortino"] == pytest.approx(excess.mean() * 252 / downside, abs=1e-12)
    for label, (start, end) in cfg.analysis["subperiods"].items():
        window = daily.loc[pd.Timestamp(start):pd.Timestamp(end)]
        assert perf.loc[label, "start"] == window.index.min().date()
        assert perf.loc[label, "ann_return"] == pytest.approx(np.prod(1 + window.to_numpy()) ** (252 / len(window)) - 1, abs=1e-12)


# ---------------------------------------------------------------------------- the model calendar

def test_a_day_with_only_a_layer_price_is_found(cfg_gold):
    series = pipeline.build_series(cfg_gold.instruments)
    days = pd.bdate_range("2026-12-01", "2026-12-04")
    close = pd.DataFrame(1.0, index=days, columns=sorted(series["yahoo_symbol"].unique()))
    assert pipeline.layer_only_days(close, series, cfg_gold.instruments).empty
    close.loc["2026-12-03", [c for c in close.columns if c != "4GLD.DE"]] = np.nan
    assert list(pipeline.layer_only_days(close, series, cfg_gold.instruments)) == [pd.Timestamp("2026-12-03")]
    close.loc["2026-12-03", "4GLD.DE"] = np.nan  # a day without any price is not the layer's doing
    assert pipeline.layer_only_days(close, series, cfg_gold.instruments).empty


# ---------------------------------------------------------------------------- export

def test_the_export_passes_the_layer_tables_on_unchanged(analysis, layers):
    added = build_added(analysis.extras, layers)
    assert list(added) == ADDED_TABLES
    for name, table in layers.items():
        pd.testing.assert_frame_equal(added[f"fact_{name}"], table, check_exact=True)


def test_the_export_holds_no_amounts(layers):
    # Returns, correlations, coefficients and counts of weeks: every number is small, so none can be a holding's value
    for name, table in layers.items():
        numbers = table.select_dtypes("number").drop(columns=[c for c in ["n_weeks"] if c in table])
        assert (numbers.abs() < 100).all().all(), name
        assert not {"value_eur", "quantity", "grams", "amount"} & set(table.columns)


@pytest.mark.parametrize("change, message", [
    (lambda t: {**t, "layer_stress": t["layer_stress"].rename(columns={"return": "result"})}, "layer_stress has other columns"),
    (lambda t: {k: v for k, v in t.items() if k != "layer_rolling"}, "the layer stage made"),
    (lambda t: {**t, "layer_correlation": t["layer_correlation"].assign(correlation=1.5)}, "outside"),
])
def test_a_layer_table_that_is_not_as_expected_stops_the_export(analysis, layers, change, message):
    with pytest.raises(AssertionError, match=message):
        build_added(analysis.extras, change(layers))
