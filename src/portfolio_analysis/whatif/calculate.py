"""The what-if calculated with the tested model and risk functions, and the own scenario (D47, points 3 and 4).

`calculate` runs `run_model` and `run_risk`, the stages of `portfolio run`
under the golden tests, on a copy of the configuration whose latest version is
the what-if. The separate layer (gold) and the Power BI export are left out
(D47, point 6). It takes about a minute: the backtest runs for the portfolio,
the benchmark and every pie.

`own_scenario` gives the result of one set of factor moves, from the factor
betas of the pies, the way the risk stage gives the five scenarios of
analysis.yaml: per pie, per block weighted by the pie weights, and for the
portfolio. It equals those five scenarios up to the last bit of a pie's
result (the matrix product of the betas may add up in another order).
"""

import math
from dataclasses import dataclass, replace

import pandas as pd

from ..config import Config, PortfolioVersion
from ..model.analysis import run_model
from ..model.risk import scenario_impact
from ..model.risk_stage import run_risk
from .basis import CURRENT_TABLES, Market

# the four factors, in the order of the risk stage (risk_series) and of the scenarios in analysis.yaml
FACTORS = ["world equity (USD)", "real yield (pp)", "USD", "commodities (USD)"]


@dataclass(frozen=True)
class WhatIf:
    version: PortfolioVersion
    tables: dict[str, pd.DataFrame]  # the same tables as the stored ones of the current version (basis.CURRENT_TABLES)


def with_version(cfg: Config, version: PortfolioVersion) -> Config:
    """The configuration with `version` as its latest version; the model and risk stages read only the latest."""
    return replace(cfg, portfolio=replace(cfg.portfolio, versions=[*cfg.portfolio.versions[:-1], version]))


def calculate(cfg: Config, market: Market, version: PortfolioVersion) -> WhatIf:
    what_if = with_version(cfg, version)
    model = run_model(what_if, market.returns_total, market.estr, market.hicp)
    risk_tables, risk_extras = run_risk(what_if, model, market.returns_total, market.fx, market.real_yield)
    everything = {**model.tables(), **risk_tables, **risk_extras}
    return WhatIf(version, {name: everything[name] for name in CURRENT_TABLES})


def pie_weights(tables: dict[str, pd.DataFrame]) -> pd.Series:
    """The target weight of every pie, as the risk stage used it (the capital weight of risk_contribution)."""
    return tables["risk_contribution"].set_index("pie")["capital weight"]


def own_scenario(shocks: dict[str, float], tables: dict[str, pd.DataFrame], blocks: dict[str, list[str]]) -> pd.Series:
    """The result of one set of factor moves per pie, per block and for the portfolio, as in risk_scenarios."""
    if set(shocks) != set(FACTORS):
        raise ValueError(f"an own scenario gives a move for each of the four factors {FACTORS}; it has {sorted(shocks)}")
    for factor, move in shocks.items():
        if isinstance(move, bool) or not isinstance(move, (int, float)) or not math.isfinite(move):
            raise ValueError(f"the move of {factor} is {move!r}, not a number")
    ordered = {f: float(shocks[f]) for f in FACTORS}  # the order of the risk stage, so the sums are the same
    # one memory layout for both versions: the matrix product sums in an order that depends on it (in the last bit), and
    # the current version's betas are read from parquet while the what-if's are calculated; rebuilt from one array, both
    # have the same layout
    stored = tables["risk_factor_betas"].set_index("pie")[FACTORS]
    betas = pd.DataFrame(stored.to_numpy(dtype="float64", copy=True), index=stored.index, columns=FACTORS)
    weights = pie_weights(tables)
    per_pie, total = scenario_impact(ordered, betas, weights)
    row = per_pie.to_dict()
    row.update({f"Block {b}": (per_pie[pies] * weights[pies]).sum() / weights[pies].sum() for b, pies in blocks.items()})
    row["Portfolio"] = total
    return pd.Series(row, dtype="float64")
