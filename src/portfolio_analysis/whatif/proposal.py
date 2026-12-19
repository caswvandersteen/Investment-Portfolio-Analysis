"""A proposal: the target weights of the pies and the weights of the positions within each pie (D47, points 1 and 2).

Weights are whole hundredths of a percent (2700 is 27.00%), so a sum of 100.00%
is exact and nothing is rounded or scaled without being asked: a sum that is
not 100.00% is an error that says by how much. A proposal can only use the
pies of the current version and, within each pie, its current positions; a new
instrument, or a position moved to another pie, is a new version in
portfolio.yaml. A weight of 0 takes a position out; a pie at 0 leaves its
block, and every block keeps at least one pie.

The checked proposal becomes a PortfolioVersion in memory, checked with the
same `_check_version` as `portfolio check`: its errors stop the calculation,
its warnings (block A outside its range, a position below the minimum weight)
are shown and the calculation runs, so the cost of a rule can be seen.
"""

import math
import numbers
from dataclasses import dataclass, replace

from ..check import Collector, Finding, _check_version
from ..config import Config, PortfolioVersion

GRID = 10_000  # 100% in hundredths of a percent
WHAT_IF = "what-if"


@dataclass(frozen=True)
class Proposal:
    pies: dict[str, int]  # pie -> target weight in the portfolio, in hundredths of a percent
    holdings: dict[str, dict[str, int]]  # pie -> instrument -> weight in the pie, in hundredths of a percent


def percent(units: int) -> str:
    """Hundredths of a percent as text: 2700 -> '27.00%'."""
    sign = "-" if units < 0 else ""
    return f"{sign}{abs(units) // 100}.{abs(units) % 100:02d}%"


def from_percent(value, where: str) -> int:
    """A weight typed in percent with at most two decimals as hundredths of a percent (27.5 -> 2750).

    A value with more decimals is an error, never rounded; the range is checked by `to_version`. The result is a
    Python int, which `to_version` asks for (a numpy number is converted here). The tolerance of a millionth of a
    hundredth only absorbs the binary representation of a typed decimal (0.1 + 0.2 is 0.30000000000000004).
    """
    if isinstance(value, bool) or not isinstance(value, numbers.Real) or not math.isfinite(value):
        raise ValueError(f"{where}: {value!r} is not a weight in percent")
    hundredths = float(value) * 100
    units = round(hundredths)
    if abs(hundredths - units) > 1e-6:
        raise ValueError(f"{where}: {float(value)!r}% has more than two decimals; a weight is a whole hundredth of a percent")
    return int(units)


def _units(weight: float, where: str) -> int:
    units = round(weight * GRID)
    assert units / GRID == weight, f"{where}: weight {weight} is not a whole hundredth of a percent"
    return units


def current_proposal(version: PortfolioVersion) -> Proposal:
    """The weights of a portfolio version as a proposal (every weight in portfolio.yaml is a whole hundredth of a percent)."""
    return Proposal(
        pies={name: _units(p.target_weight, f"pie {name}") for name, p in version.pies.items()},
        holdings={name: {h: _units(w, f"{h} in pie {name}") for h, w in p.holdings.items()} for name, p in version.pies.items()},
    )


def _valid(units) -> bool:
    return isinstance(units, int) and not isinstance(units, bool) and 0 <= units <= GRID


def _sum_error(total: int, what: str) -> str | None:
    if total == GRID:
        return None
    gap = GRID - total
    return f"{what} sum to {percent(total)}: {percent(abs(gap))} {'short' if gap > 0 else 'too much'}"


def to_version(proposal: Proposal, version: PortfolioVersion, cfg: Config) -> tuple[PortfolioVersion | None, list[Finding]]:
    """The proposal as a version of the portfolio in memory, and the findings; None when there is an error."""
    out = Collector()
    if not isinstance(proposal.pies, dict) or not isinstance(proposal.holdings, dict) or not all(
            isinstance(h, dict) for h in proposal.holdings.values()):
        out.error(WHAT_IF, "a proposal gives the pies, and the positions of each pie, as a mapping of name to weight")
        return None, out.findings
    for pie in proposal.pies.keys() - version.pies.keys():
        out.error(WHAT_IF, f"pie {pie} is not in the current version")
    for pie in version.pies.keys() - proposal.pies.keys():
        out.error(WHAT_IF, f"pie {pie} has no weight")
    for pie, units in proposal.pies.items():
        if not _valid(units):
            out.error(WHAT_IF, f"the weight of pie {pie} is {units!r}; it must be a whole number of hundredths of a percent from 0 to {GRID}")
    for pie in proposal.holdings.keys() - version.pies.keys():
        out.error(WHAT_IF, f"positions are given for pie {pie}, which is not in the current version")
    if out.findings:
        return None, out.findings

    message = _sum_error(sum(proposal.pies.values()), "the target weights of the pies")
    if message:
        out.error(WHAT_IF, message)
    kept = {pie for pie, units in proposal.pies.items() if units > 0}
    for block, pies in version.blocks.items():
        if not kept & set(pies):
            out.error(WHAT_IF, f"block {block} has no pie left; every block keeps at least one pie")
    for pie in version.pies:
        # the positions of every pie are checked; only a pie that stays needs its positions to sum to 100%
        mine, current = proposal.holdings.get(pie, {}), version.pies[pie].holdings
        loc = f"{WHAT_IF} pie {pie}"
        for h in mine.keys() - current.keys():
            out.error(loc, f"{h} is not a position of pie {pie} in the current version; a new or moved position is a new "
                           "version in portfolio.yaml")
        valid = mine.keys() <= current.keys()
        for h, units in mine.items():
            if not _valid(units):
                out.error(loc, f"the weight of {h} is {units!r}; it must be a whole number of hundredths of a percent from 0 to {GRID}")
                valid = False
        if pie not in kept:
            continue  # a pie at 0 leaves the portfolio with its positions
        for h in current.keys() - mine.keys():
            out.error(loc, f"{h} has no weight")
            valid = False
        if valid:
            message = _sum_error(sum(mine.values()), f"the positions of pie {pie}")
            if message:
                out.error(loc, message)
    if out.findings:
        return None, out.findings

    pies = {}
    for name, pie in version.pies.items():  # the order of portfolio.yaml, so unchanged weights give the same calculation
        if name in kept:
            holdings = {h: proposal.holdings[name][h] / GRID for h in pie.holdings if proposal.holdings[name][h] > 0}
            pies[name] = replace(pie, target_weight=proposal.pies[name] / GRID, holdings=holdings)
    blocks = {block: [p for p in members if p in kept] for block, members in version.blocks.items()}
    what_if = replace(version, reason=f"{WHAT_IF} (in memory only)", pies=pies, blocks=blocks)

    checked = Collector()
    _check_version(what_if, cfg.instruments, cfg.analysis["checks"]["tolerance"], checked)
    prefix = f"portfolio.yaml version {what_if.version}"
    findings = [Finding(f.level, f.location.replace(prefix, WHAT_IF), f.message) for f in checked.findings]
    if any(f.level == "ERROR" for f in findings):
        return None, findings
    return what_if, findings
