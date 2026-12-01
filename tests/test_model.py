"""The model analysis (build step 4): notebooks 04 and 05 as stages of the package.

Golden tests: on the frozen baseline (the market stage on its raw downloads,
with the price corrections and HICP the baseline used) every table of
notebooks 04 and 05 is equal to the baseline, exactly; the values the notebooks
only displayed (D26) equal what they showed. They fail, never skip, when the
private baseline is missing.
"""

import datetime as dt

import pandas as pd
import pytest

from portfolio_analysis import pipeline
from portfolio_analysis.data import ecb, eurostat, raw
from portfolio_analysis.model.analysis import risk_free, run_model
from portfolio_analysis.model.risk_stage import TABLES, run_risk
from test_market import NOW, BASELINE, BASELINE_AS_OF, baseline_reference, cfg, fake_sources, raw_copy  # noqa: F401  (fixtures)

NB04_TABLES = ["backtest_returns", "pie_returns", "real_returns", "performance_full", "performance_subperiods", "performance_pies"]


@pytest.fixture(scope="module")
def md(cfg, baseline_reference):
    return pipeline.process_market_data(cfg, BASELINE / "raw", baseline_reference, as_of=BASELINE_AS_OF)


@pytest.fixture(scope="module")
def model(cfg, md):
    return run_model(cfg, md.returns_total, md.estr, md.hicp)


@pytest.fixture(scope="module")
def risk(cfg, md, model):
    return run_risk(cfg, model, md.returns_total, md.fx, md.real_yield)


# ---------------------------------------------------------------------------- golden tests

@pytest.mark.parametrize("name", NB04_TABLES)
def test_notebook_04_tables_equal_the_baseline(model, name):
    expected = pd.read_parquet(BASELINE / "processed" / f"{name}.parquet")
    pd.testing.assert_frame_equal(model.tables()[name], expected, check_exact=True)


@pytest.mark.parametrize("name", TABLES)
def test_notebook_05_tables_equal_the_baseline(risk, name):
    tables, _ = risk
    expected = pd.read_parquet(BASELINE / "processed" / f"{name}.parquet")
    pd.testing.assert_frame_equal(tables[name], expected, check_exact=True)


def test_every_table_of_the_baseline_is_made():
    made = set(NB04_TABLES) | set(TABLES)
    baseline = {p.stem for p in (BASELINE / "processed").glob("*.parquet")}
    # the returns come from the market stage; the Archief reconciliation leaves the pipeline (tool_design.md, section 7)
    assert baseline - made == {"holdings", "returns_total_eur", "returns_price_eur", "archief_reconciliation"}


def test_real_returns_end_with_the_hicp(model, md):
    assert model.hicp_last == md.hicp.dropna().index.max() == pd.Period("2025-12", "M")


# ---------------------------------------------------------------------------- values the notebooks only displayed (D26)
# Checked against the outputs of the frozen notebooks 04 and 05 (data/processed/baseline_20261129/notebooks/), at the
# precision they were shown with. There is no stored baseline for them.

def shown(value: float, expected: float, decimals: int, scale: float = 1.0) -> bool:
    """value, times scale, shows as `expected` when rounded to `decimals` (as `.round(decimals)` printed it)."""
    return abs(value * scale - expected) <= 0.5 * 10 ** -decimals + 1e-9


def lookup(table: pd.DataFrame, key: str) -> pd.DataFrame:
    return table.set_index(key)


def test_extra_tables_are_made(model, risk):
    from portfolio_analysis.model.risk_stage import EXTRA_TABLES
    _, extras = risk
    assert list(extras) == EXTRA_TABLES and list(model.extra_tables()) == ["real_returns_subperiods"]
    assert all(len(t) for t in [*extras.values(), *model.extra_tables().values()])


def test_real_returns_per_subperiod_as_notebook_04_showed(model):
    nb04 = {  # real return, shown x 1 rounded to 4 decimals
        "Portfolio (monthly rebalanced)": (0.2677, -0.1305, 0.2228), "Portfolio (buy-and-hold)": (0.2694, -0.1308, 0.2237),
        "Main benchmark (monthly)": (0.1432, -0.1009, 0.0825), "MSCI World (IWDA)": (0.1982, -0.2037, 0.1480),
        "Cash (€STR)": (-0.0250, -0.0843, 0.0065),
    }
    real = model.real_returns_subperiods.pivot_table(index="series", columns="period", values="real")
    for series, values in nb04.items():
        for period, expected in zip(["2019-2021", "2022", "2023-now"], values):
            assert shown(real.loc[series, period], expected, 4), (series, period)


def test_block_correlation_and_block_risk_as_notebook_05_showed(risk):
    _, x = risk
    corr = lookup(x["block_correlation"], "period")["correlation"]
    for period, expected in {"full period": 0.630, "2019-2021": 0.766, "2022": 0.450, "2023-now": 0.575}.items():
        assert shown(corr[period], expected, 3), period
    rc = lookup(x["risk_contribution_blocks"], "block")
    nb05 = {"A": (50.0, 49.6, 46.3, 56.8, 50.1), "B": (50.0, 50.4, 53.7, 43.2, 49.9)}
    for block, values in nb05.items():
        for column, expected in zip(["capital weight", "full period", "2019-2021", "2022", "2023-now"], values):
            assert shown(rc.loc[block, column], expected, 1, 100), (block, column)


def test_next_day_var_as_notebook_05_showed(risk):
    _, x = risk
    var = lookup(x["var_next_day"], "model")["VaR 1d"]
    nb05 = {"Historical (full period)": 2.96, "Historical (last 250d)": 2.00, "EWMA (normal)": 3.69, "Filtered historical": 4.08}
    assert list(var.index) == list(nb05) and set(x["var_next_day"]["confidence"]) == {0.99}
    for name, expected in nb05.items():
        assert shown(var[name], expected, 2, 100), name
    summary = lookup(x["risk_summary"], "measure")["value"]
    assert shown(summary["EWMA volatility for the next trading day (annualised)"], 0.252, 3)


def test_currency_exposure_and_usd_regression_as_notebook_05_showed(risk):
    _, x = risk
    exposure = lookup(x["currency_exposure"], "currency")
    nb05 = {"CAD": (0.0254, 0.1337), "CHF": (0.0459, 0.0459), "EM": (0.0, 0.1426), "EUR": (0.3795, 0.0826),
            "GBP": (0.1089, 0.0166), "Other DM": (0.0, 0.0896), "USD": (0.4403, 0.4890)}
    assert sorted(exposure.index) == sorted(nb05)
    for currency, (listing, economic) in nb05.items():
        assert shown(exposure.loc[currency, "listing"], listing, 4) and shown(exposure.loc[currency, "economic"], economic, 4), currency
    summary = lookup(x["risk_summary"], "measure")["value"]
    assert shown(summary["FX volatility of the modelled basket (listing, annualised)"], 0.0346, 4)
    assert shown(summary["FX volatility of the modelled basket (economic, annualised)"], 0.0406, 4)
    assert shown(summary["Share without a modelled exchange rate (listing)"], 0.0, 4)
    assert shown(summary["Share without a modelled exchange rate (economic)"], 0.2322, 4)
    assert shown(summary["USD regression R2"], 0.816, 3) and summary["USD regression weeks"] == 413
    usd = lookup(x["usd_regression"], "term")
    nb05_usd = {"const": (0.0011, 0.0005, 2.1332), "world equity (USD)": (0.9899, 0.0234, 42.3829), "USD": (0.6795, 0.0559, 12.1625)}
    for term, values in nb05_usd.items():
        for column, expected in zip(["coef", "se", "t"], values):
            assert shown(usd.loc[term, column], expected, 4), (term, column)


def test_factor_check_of_2022_as_notebook_05_showed(risk):
    _, x = risk
    moves = x["factor_moves"][x["factor_moves"]["window"] == "Rate shock 2022"].set_index("factor")["move"]
    for factor, expected in {"world equity (USD)": -0.238, "real yield (pp)": 2.66, "USD": 0.156, "commodities (USD)": 0.182}.items():
        assert shown(moves[factor], expected, 3), factor
    check = x["factor_check"][x["factor_check"]["window"] == "Rate shock 2022"].set_index("series")
    nb05 = {"AI Boom": (-11.3, -32.3), "Energie": (12.7, 45.5), "Kwaliteit": (-22.6, -18.6), "Mijnbouw": (-22.3, -11.8),
            "Multipolaire Wereldorde": (-1.1, 6.4), "Thematisch": (-17.1, -31.9), "Portfolio": (-11.1, -7.4)}
    assert list(check.index) == list(nb05)
    for series, (predicted, actual) in nb05.items():
        assert shown(check.loc[series, "predicted"], predicted, 1, 100) and shown(check.loc[series, "actual"], actual, 1, 100), series
    # notebook 05 checked only the rate shock; the stage checks every stress window
    assert set(x["factor_check"]["window"]) == {"Covid crash", "Rate shock 2022"}


def test_factor_check_also_compares_over_the_same_weeks(risk):
    """H1 (Cas, build step 4b): the prediction uses Friday-to-Friday weeks, the stress window exact days; the result over
    the same weeks is shown next to it. Values found independently in the review of step 4b."""
    _, x = risk
    check = x["factor_check"].set_index(["window", "series"])
    assert list(x["factor_check"].columns) == ["window", "series", "predicted", "actual", "actual (same weeks)"]
    assert shown(check.loc[("Rate shock 2022", "Portfolio"), "actual (same weeks)"], -5.2, 1, 100)
    assert shown(check.loc[("Covid crash", "Portfolio"), "actual (same weeks)"], -32.2, 1, 100)
    assert shown(check.loc[("Covid crash", "Portfolio"), "actual"], -35.3, 1, 100)  # the daily stress result, unchanged


def test_taiwan_totals_as_notebook_05_showed(risk):
    _, x = risk
    totals = lookup(x["taiwan_totals"], "series")
    nb05 = {"Block A": (-5.1, -8.7), "Block B": (-1.1, -2.1), "Portfolio (local currency)": (-6.2, -10.8), "Portfolio incl. USD +5%": (-2.8, -7.4)}
    assert list(totals.index) == list(nb05)
    for series, (blockade, invasion) in nb05.items():
        assert shown(totals.loc[series, "Blockade"], blockade, 1, 100) and shown(totals.loc[series, "Invasion"], invasion, 1, 100), series
    summary = lookup(x["risk_summary"], "measure")["value"]
    assert shown(summary["Effective USD exposure (regression coefficient)"], 0.68, 2)


# ---------------------------------------------------------------------------- units

def test_risk_free_is_act_360_over_calendar_days():
    dates = pd.DatetimeIndex(pd.to_datetime(["2024-01-05", "2024-01-08", "2024-01-09"]))
    estr = pd.Series([3.6, 3.9], index=pd.to_datetime(["2024-01-05", "2024-01-09"]))
    rf = risk_free(estr, dates)
    assert rf.tolist() == pytest.approx([3.6 / 100 / 360, 3.6 / 100 * 3 / 360, 3.9 / 100 / 360])


# ---------------------------------------------------------------------------- HICP from Eurostat (E1)

EUROSTAT_SAMPLE = (b"DATAFLOW,LAST UPDATE,freq,unit,coicop18,geo,TIME_PERIOD,OBS_VALUE,OBS_FLAG,CONF_STATUS\n"
                   b"ESTAT:PRC_HICP_MINR(1.0),01/12/26 11:00:00,M,I15,TOTAL,EA,2025-12,129.56,,\n"
                   b"ESTAT:PRC_HICP_MINR(1.0),01/12/26 11:00:00,M,I15,TOTAL,EA,2026-01,128.84,,\n")


def test_eurostat_hicp_url_and_parser():
    assert eurostat.hicp_url(dt.date(2019, 1, 1)) == (
        "https://ec.europa.eu/eurostat/api/dissemination/sdmx/2.1/data/prc_hicp_minr/M.I15.TOTAL.EA?format=SDMX-CSV&startPeriod=2018-12")
    hicp = eurostat.parse_hicp(EUROSTAT_SAMPLE)
    assert hicp.to_dict() == {pd.Period("2025-12", "M"): 129.56, pd.Period("2026-01", "M"): 128.84}
    assert eurostat.is_eurostat(eurostat.hicp_url(dt.date(2019, 1, 1))) and not eurostat.is_eurostat(ecb.hicp_url(dt.date(2019, 1, 1)))


def test_a_new_download_takes_the_hicp_from_eurostat(cfg, fake_sources, tmp_path):
    folder = pipeline.download_market_data(cfg, tmp_path / "raw", NOW, **fake_sources)
    assert eurostat.is_eurostat(raw.load(folder).urls["hicp"])

@pytest.mark.parametrize("source, note", [("ecb", "the ECB discontinued this HICP series"), ("eurostat", "Eurostat publishes the HICP about a month")])
def test_stale_hicp_warning_names_its_source(cfg, baseline_reference, raw_copy, source, note):
    from test_market import seal
    if source == "eurostat":
        (raw_copy / "hicp.csv.url").write_text(eurostat.hicp_url(dt.date(2019, 1, 1)), encoding="utf-8")
        seal(raw_copy)
    md = pipeline.process_market_data(cfg, raw_copy, baseline_reference, as_of=BASELINE_AS_OF)
    warnings = [f.message for f in md.findings if f.level == "WARN" and f.location == "HICP"]
    assert len(warnings) == 1 and note in warnings[0]

@pytest.mark.parametrize("change, message", [
    (lambda h: h.drop(h.index[5]), "misses the months"),
    (lambda h: h.where(h.index != h.index[5]), "has no value for"),
    (lambda h: pd.concat([h, h.iloc[[5]]]), "more than one value"),
])
def test_real_returns_refuse_an_incomplete_hicp(cfg, md, change, message):
    with pytest.raises(ValueError, match=message):
        run_model(cfg, md.returns_total, md.estr, change(md.hicp.copy()))


def test_volatility_label_follows_the_window(risk):
    tables, _ = risk
    assert {s for s in tables["risk_rolling"]["series"] if s.startswith("vol")} == {"vol Portfolio (3m)", "vol Block A (3m)", "vol Block B (3m)"}
