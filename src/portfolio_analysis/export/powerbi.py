"""The Power BI star schema (notebook 06 of version 1.0, moved unchanged).

The 18 tables of version 1.0 the report in powerbi/ reads from output/powerbi/.
Every line of calculation is that of the notebook; what it held as constants
comes from config/: the blocks from portfolio.yaml, the price symbols from
instruments.csv (the notebook read data/reference/yahoo_symbols.csv) and the
labels from the display section of analysis.yaml.

Tables added after version 1.0 (ADDED_TABLES) are not part of the frozen
baseline. fact_block_correlation (D33) passes on a value the risk stage already
calculates, so that the report shows no number typed in by hand; it is tested
against the risk stage. The fact_layer_* tables pass on the analyses of the
separate layer (D35, model/layer_stage.py): market series only, no holding (D36).

The input is the tables of the model and risk stages in the form notebooks 04
and 05 stored them, so the export can be checked on the frozen baseline.
Everything exported is a return, weight, percentage or attribute; never an amount.
"""

import pandas as pd

from ..config import ECON_COLUMNS, Config, build_holdings
from ..model.analysis import SERIES
from ..model.layer_stage import COLUMNS as LAYER_COLUMNS
from ..model.layer_stage import LAYER_TABLES
from ..model.performance import drawdown

V1_TABLES = ["dim_pie", "dim_holding", "holding_currency", "fact_returns", "dim_series", "dim_date", "fact_performance",
             "fact_pie_performance", "fact_real_returns", "fact_correlation", "fact_rolling", "fact_var", "fact_var_backtest",
             "fact_risk_contribution", "fact_stress", "fact_scenarios", "fact_factor_betas", "fact_taiwan"]
LAYER_EXPORTS = {f"fact_{name}": name for name in LAYER_TABLES}  # the separate layer (D35)
ADDED_TABLES = ["fact_block_correlation", *LAYER_EXPORTS]
TABLES = V1_TABLES + ADDED_TABLES

METRIC_COLUMNS = ["ann_return", "ann_vol", "sharpe", "sortino", "max_drawdown", "beta", "tracking_error", "information_ratio"]


def long_table(df: pd.DataFrame, id_vars: list[str], var_name: str, value_name: str = "value") -> pd.DataFrame:
    """Melt a wide table into long format and drop empty values."""
    return df.melt(id_vars=id_vars, var_name=var_name, value_name=value_name).dropna(subset=[value_name])


def build_powerbi(cfg: Config, model_tables: dict[str, pd.DataFrame], risk_tables: dict[str, pd.DataFrame]) -> dict[str, pd.DataFrame]:
    """The 18 Power BI tables of version 1.0 from the six tables of the model stage and the ten of the risk stage."""
    version = cfg.portfolio.latest
    display = cfg.analysis["display"]
    blocks = version.blocks
    block_of = version.block_of()
    holdings = build_holdings(cfg.instruments, version)
    symbols = cfg.instruments.rename(columns={"instrument_id": "ticker", "price_symbol": "yahoo_symbol"})
    exports = {}

    # Dimensions: pies, holdings and their currency split
    dim_pie = (
        holdings.groupby("pie", as_index=False)
        .agg(target_weight=("weight_in_portfolio", "sum"), n_positions=("ticker", "count"))
        .assign(block=lambda d: d["pie"].map(block_of), benchmark=lambda d: d["pie"].map(display["pie_benchmark_labels"]))
    )
    pie_order = [pie for pies in blocks.values() for pie in pies]
    dim_pie["sort_order"] = dim_pie["pie"].map({pie: i for i, pie in enumerate(pie_order)})
    no_label = set(dim_pie["pie"]) - set(display["pie_benchmark_labels"])
    assert not no_label, f"Add a benchmark label to analysis.yaml display.pie_benchmark_labels for: {sorted(no_label)}"

    dim_holding = holdings[[
        "ticker", "name", "isin", "pie", "asset_type", "category", "country", "exchange",
        "listing_currency", "main_currency", "weight_in_portfolio", "weight_in_pie", "dividend_yield", "ter",
    ]].merge(symbols[["ticker", "yahoo_symbol", "series_type", "proxy_symbol"]], on="ticker", how="left", validate="one_to_one")
    dim_holding["block"] = dim_holding["pie"].map(block_of)
    dim_holding["has_proxy"] = dim_holding["proxy_symbol"].notna()
    country_en = display["country_names"]
    unmapped = set(dim_holding["country"].dropna()) - set(country_en)
    assert not unmapped, f"Add an English name to analysis.yaml display.country_names for: {sorted(unmapped)}"
    dim_holding["country"] = dim_holding["country"].map(country_en)

    holding_currency = holdings.melt(id_vars="ticker", value_vars=ECON_COLUMNS, var_name="currency", value_name="share")
    holding_currency["currency"] = holding_currency["currency"].map(display["econ_labels"])

    assert abs(dim_pie["target_weight"].sum() - 1) < 1e-9
    assert len(dim_holding) == len(holdings)
    exports.update({"dim_pie": dim_pie, "dim_holding": dim_holding, "holding_currency": holding_currency})

    # Daily returns, growth and drawdown per series
    backtest = model_tables["backtest_returns"]
    pie_daily = model_tables["pie_returns"]
    pie_weights = dim_pie.set_index("pie")["target_weight"]
    block_returns = pd.DataFrame({
        f"Block {block}": pie_daily[pies].mul(pie_weights[pies]).sum(axis=1, min_count=len(pies)) / pie_weights[pies].sum()
        for block, pies in blocks.items()
    })
    wide = pd.concat([backtest, block_returns, pie_daily], axis=1, sort=True)
    wide.index.name = "date"

    series_group = {name: "Portfolio" for name in backtest.columns if name.startswith("Portfolio")}
    series_group.update({name: "Benchmark" for name in backtest.columns if not name.startswith("Portfolio")})
    series_group.update({name: "Block" for name in block_returns.columns})
    series_group.update({name: "Pie" for name in pie_daily.columns})

    frames = []
    for name in wide.columns:
        r = wide[name].dropna()
        growth = (1 + r).cumprod()
        frames.append(pd.DataFrame({
            "date": r.index, "series": name, "return": r.to_numpy(),
            "growth": growth.to_numpy(), "drawdown": drawdown(r).to_numpy(),
        }))
    fact_returns = pd.concat(frames, ignore_index=True)
    dim_series = pd.DataFrame({"series": list(series_group), "group": list(series_group.values())})
    exports.update({"fact_returns": fact_returns, "dim_series": dim_series})

    dates = pd.date_range(fact_returns["date"].min(), fact_returns["date"].max(), freq="D")
    dim_date = pd.DataFrame({"date": dates})
    dim_date["year"] = dim_date["date"].dt.year
    dim_date["quarter"] = "Q" + dim_date["date"].dt.quarter.astype(str)
    dim_date["month"] = dim_date["date"].dt.month
    dim_date["year_month"] = dim_date["date"].dt.strftime("%Y-%m")
    dim_date["is_trading_day"] = dim_date["date"].isin(fact_returns["date"])
    exports["dim_date"] = dim_date

    # Performance (notebook 04 uses short labels for the sub-period table; map them to the series keys in dim_series)
    performance_full = model_tables["performance_full"]
    performance_sub = model_tables["performance_subperiods"].copy()
    performance_pies = model_tables["performance_pies"]
    performance_sub["series"] = performance_sub["series"].replace({"Portfolio": SERIES["monthly"], "Benchmark": SERIES["benchmark"]})
    fact_performance = pd.concat([
        long_table(performance_full[["series", *METRIC_COLUMNS]], ["series"], "metric").assign(period=display["full_period_label"]),
        long_table(performance_sub[["series", "period", *[c for c in METRIC_COLUMNS if c in performance_sub]]], ["series", "period"], "metric"),
    ], ignore_index=True)
    assert fact_performance["series"].isin(dim_series["series"]).all(), "fact_performance has series missing from dim_series"
    exports.update({
        "fact_performance": fact_performance,
        "fact_pie_performance": long_table(performance_pies.drop(columns="start"), ["pie"], "metric"),
        "fact_real_returns": long_table(model_tables["real_returns"], ["series"], "measure"),
    })

    # Risk
    risk = risk_tables
    exports["fact_correlation"] = risk["risk_correlation"]
    exports["fact_rolling"] = risk["risk_rolling"]
    exports["fact_var"] = long_table(risk["risk_var"], ["window", "confidence", "method"], "measure")
    exports["fact_var_backtest"] = risk["risk_var_backtest"]
    exports["fact_risk_contribution"] = long_table(risk["risk_contribution"], ["pie"], "period")
    exports["fact_stress"] = long_table(risk["risk_stress"], ["series"], "scenario")
    exports["fact_scenarios"] = long_table(risk["risk_scenarios"], ["series"], "scenario")
    exports["fact_factor_betas"] = long_table(risk["risk_factor_betas"], ["pie"], "factor")
    exports["fact_taiwan"] = long_table(
        risk["risk_taiwan"][["ticker", "pie", "weight_in_portfolio", "Blockade", "Invasion"]],
        ["ticker", "pie", "weight_in_portfolio"], "variant", "shock",
    ).assign(contribution=lambda d: d["weight_in_portfolio"] * d["shock"])

    assert list(exports) == V1_TABLES
    return exports


def build_added(risk_extras: dict[str, pd.DataFrame], layer_tables: dict[str, pd.DataFrame]) -> dict[str, pd.DataFrame]:
    """The tables added after version 1.0.

    fact_block_correlation (D33): the weekly correlation of block A with block B
    over the full period and each sub-period, unchanged; the report draws the
    full-period value as its reference line instead of a number typed in by hand.
    fact_layer_* (D35): the tables of the layer stage, unchanged. Their columns
    hold returns, correlations, coefficients and counts of weeks only (D36).
    """
    block_correlation = risk_extras["block_correlation"]
    assert list(block_correlation.columns) == ["period", "correlation"], "block_correlation has other columns than expected"
    assert (block_correlation["period"] == "full period").sum() == 1, "block_correlation needs exactly one 'full period' row"
    assert block_correlation["correlation"].between(-1, 1).all(), "a block correlation is empty or outside [-1, 1]"
    added = {"fact_block_correlation": block_correlation.reset_index(drop=True)}
    assert set(layer_tables) == set(LAYER_TABLES), f"the layer stage made {sorted(layer_tables)}, expected {LAYER_TABLES}"
    for export, name in LAYER_EXPORTS.items():
        table = layer_tables[name]
        assert list(table.columns) == LAYER_COLUMNS[name], f"{name} has other columns than expected"
        added[export] = table.reset_index(drop=True)
    correlations = added["fact_layer_correlation"]["correlation"]
    assert correlations.between(-1, 1).all(), "a correlation of the separate layer is empty or outside [-1, 1]"
    assert list(added) == ADDED_TABLES
    return added
