"""The model analysis (build step 4a): notebooks 04 and 05 as stages of the package.

Golden tests: on the frozen baseline (the market stage on its raw downloads,
with the price corrections and HICP the baseline used) every table of
notebooks 04 and 05 is equal to the baseline, exactly. They fail, never skip,
when the private baseline is missing.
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


def test_usd_exposure_for_the_taiwan_shock(risk):
    _, extra = risk
    assert extra["usd_move"] == 0.05 and 0 < extra["usd_exposure"] < 1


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
