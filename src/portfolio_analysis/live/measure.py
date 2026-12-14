"""Positions, cash, valuation and returns of the live portfolio (docs/measurement_rules.md, sections 2 and 3).

- Opening positions: the quantity snapshot minus the net shares bought between
  inception and the snapshot.
- Opening cash: the cash recorded on the first measurement date minus the net
  cash effect of every transaction between inception and that recording.
- Valuation on every day of the calendar: positions x closing price (the
  listing held) x ECB rate, plus cash. On a weekend or holiday the last price
  and rate before it are used.
- Time-weighted return (TWR): daily returns between cash flows, chain-linked;
  deposits and withdrawals are the only external flows and arrive at the end of
  the day.
- Money-weighted return (MWR): the internal rate of return per day on the dated
  external flows, with the opening value as the first flow, expressed over the
  period (Cas, build step 3: never annualised before 12 months).
"""

import datetime as dt
from dataclasses import dataclass

import numpy as np
import pandas as pd

from ..data import quality
from . import rules
from .broker import EXTERNAL, TRADES, opening_positions


class MeasureError(Exception):
    """The live record cannot be measured with this data; the message says why (never with amounts)."""


@dataclass
class Market:
    """Market data the live measurement uses, from data/processed/market/."""

    close: pd.DataFrame  # local closing prices per Yahoo symbol (after documented corrections)
    fx: pd.DataFrame  # ECB reference rates, units of currency per EUR
    returns_total: pd.DataFrame  # daily EUR total returns per instrument_id (Adj Close), for benchmarks and the model
    downloaded_at: pd.Timestamp  # when the raw download was made (with its time zone)
    raw_folder: str = ""


def calendar(start: dt.date, end: dt.date) -> pd.DatetimeIndex:
    """Inception, every weekday after it, every calendar month-end (also on a weekend) and the end date.

    Every month-end must be a date of the calendar, so that a month always ends
    on its own measurement date and later runs chain the same monthly results.
    """
    days = pd.bdate_range(start + dt.timedelta(days=1), end)
    month_ends = pd.date_range(pd.Timestamp(start) + pd.Timedelta(days=1), end, freq="ME")
    return pd.DatetimeIndex([pd.Timestamp(start), *days, *month_ends, pd.Timestamp(end)]).unique().sort_values()


def valuation_symbols(instruments: pd.DataFrame) -> pd.DataFrame:
    """Per instrument the Yahoo symbol and currency of the live valuation: the listing held where it is known."""
    inst = instruments.set_index("instrument_id")
    live = inst["live_symbol"].notna()
    return pd.DataFrame({
        "symbol": inst["live_symbol"].where(live, inst["price_symbol"]),
        "currency": inst["live_currency"].where(live, inst["price_currency"]),
        "held_listing": live | (inst["series_type"] == "listing"),
    })


def last_on_or_before(series: pd.Series, dates: pd.DatetimeIndex, what: str, max_stale: int) -> pd.Series:
    """The last value on or before each date; an error when it is older than `max_stale` business days or missing."""
    s = series.dropna()
    position = s.index.searchsorted(dates, side="right") - 1
    if (position < 0).any():
        raise MeasureError(f"{what}: no value on or before {dates[position < 0][0].date()}")
    used = s.index[position]
    stale = [(d.date(), u.date()) for d, u in zip(dates, used) if quality.business_days_between(u.date(), d.date()) > max_stale]
    if stale:
        raise MeasureError(f"{what}: the last value before {stale[0][0]} is of {stale[0][1]}, more than {max_stale} business days earlier")
    return pd.Series(s.values[position], index=dates)


def eur_prices(instruments: pd.DataFrame, ids: list[str], market: Market, dates: pd.DatetimeIndex, max_stale: int) -> pd.DataFrame:
    """Price per share in EUR for each instrument and date: closing price of the listing held, at the ECB rate."""
    symbols = valuation_symbols(instruments)
    out = {}
    for instrument_id in ids:
        symbol, currency = symbols.loc[instrument_id, "symbol"], symbols.loc[instrument_id, "currency"]
        if symbol not in market.close.columns:
            raise MeasureError(f"{instrument_id}: no prices for {symbol} in the market data; run `portfolio data` again")
        local = last_on_or_before(market.close[symbol], dates, f"price {symbol} ({instrument_id})", max_stale)
        if currency == "GBp":
            local, currency = local / 100, "GBP"
        if currency != "EUR":
            if currency not in market.fx.columns:
                raise MeasureError(f"{instrument_id}: no ECB rate for {currency}")
            local = local / last_on_or_before(market.fx[currency], dates, f"ECB rate {currency}", max_stale)
        out[instrument_id] = local
    return pd.DataFrame(out, index=dates)


@dataclass
class Ledger:
    """Positions and cash rebuilt from the opening position and the transactions."""

    opening: pd.Series  # shares per instrument_id at inception
    opening_cash: float
    transactions: pd.DataFrame  # from inception on, with instrument_id where the ISIN is known


def build_ledger(snapshot: pd.DataFrame, transactions: pd.DataFrame, instruments: pd.DataFrame, first_recorded,
                 until: dt.date) -> Ledger:
    """Opening positions and opening cash (rules section 2) and the transactions of the live record up to `until`.

    `first_recorded` is the Recorded of the first measurement date. Transactions
    before inception or after `until` (the measurement date) are not used.
    """
    start = rules.inception_start()
    tx = transactions[(transactions["time"] >= start) & (transactions["date"] <= pd.Timestamp(until))].copy()
    # Only instruments with an ISIN: physical gold has none (D35), and an empty key would match the rows without one
    with_isin = instruments.dropna(subset=["isin"])
    tx["instrument_id"] = tx["ISIN"].map(dict(zip(with_isin["isin"], with_isin["instrument_id"])))

    trades = tx[tx["category"].isin(TRADES)]
    unknown = sorted(set(trades.loc[trades["instrument_id"].isna(), "ISIN"]))
    if unknown:
        raise MeasureError(f"buys or sells of ISINs that are not in instruments.csv: {unknown}; add them (and a portfolio version) first")
    in_window = trades[trades["time"].between(rules.NO_TRADES_FROM, rules.NO_TRADES_UNTIL, inclusive="left")]
    if not in_window.empty:
        raise MeasureError(f"the export has buys or sells between {rules.NO_TRADES_FROM:%Y-%m-%d %H:%M} and "
                           f"{rules.NO_TRADES_UNTIL:%Y-%m-%d %H:%M}, so the snapshot is not the position at its time: "
                           f"{in_window['instrument_id'].tolist()}")

    opening = opening_positions(snapshot, tx, start, rules.SNAPSHOT_TIME)
    shares = pd.Series(opening["opening_quantity"].values, index=snapshot["instrument_id"].values, dtype="float64")

    until = tx["time"] < first_recorded.recorded_at
    opening_cash = first_recorded.cash - float(tx.loc[until, "cash_eur"].sum())
    return Ledger(opening=shares, opening_cash=opening_cash, transactions=tx)


def positions(ledger: Ledger, dates: pd.DatetimeIndex, until: pd.Timestamp | None = None) -> pd.DataFrame:
    """Shares per instrument after each day's transactions (or, with `until`, after those before that moment)."""
    tx = ledger.transactions[ledger.transactions["category"].isin(TRADES)]
    if until is not None:
        tx = tx[tx["time"] < until]
    ids = sorted(set(ledger.opening.index) | set(tx["instrument_id"]))
    daily = tx.groupby(["date", "instrument_id"])["shares_delta"].sum().unstack(fill_value=0.0).reindex(columns=ids, fill_value=0.0)
    cumulative = daily.cumsum().reindex(dates.union(daily.index)).ffill().fillna(0.0).reindex(dates)
    held = cumulative + ledger.opening.reindex(ids, fill_value=0.0)
    if (held < -1e-9).any().any():
        raise MeasureError(f"more shares sold than held for {sorted(held.columns[(held < -1e-9).any()])}")
    return held.clip(lower=0.0)


def cash(ledger: Ledger, dates: pd.DatetimeIndex) -> pd.Series:
    """Cash after each day's transactions."""
    daily = ledger.transactions.groupby("date")["cash_eur"].sum()
    cumulative = daily.cumsum().reindex(dates.union(daily.index)).ffill().fillna(0.0).reindex(dates)
    return ledger.opening_cash + cumulative


def external_flows(ledger: Ledger, dates: pd.DatetimeIndex) -> pd.Series:
    """Deposits (+) and withdrawals (-) per day; a flow on a weekend counts on the next date of the calendar."""
    tx = ledger.transactions[ledger.transactions["category"].isin(EXTERNAL) & (ledger.transactions["date"] <= dates[-1])]
    position = dates.searchsorted(tx["date"], side="left")
    return pd.Series(tx["cash_eur"].values, index=dates[position]).groupby(level=0).sum().reindex(dates, fill_value=0.0)


@dataclass
class Valuation:
    quantities: pd.DataFrame
    prices: pd.DataFrame
    values: pd.DataFrame
    cash: pd.Series
    flows: pd.Series

    @property
    def total(self) -> pd.Series:
        return self.values.sum(axis=1) + self.cash


def value(ledger: Ledger, instruments: pd.DataFrame, market: Market, dates: pd.DatetimeIndex, max_stale: int) -> Valuation:
    quantities = positions(ledger, dates)
    held = [c for c in quantities.columns if (quantities[c] > 0).any()]
    quantities = quantities[held]
    prices = eur_prices(instruments, held, market, dates, max_stale)
    return Valuation(quantities, prices, quantities * prices, cash(ledger, dates), external_flows(ledger, dates))


def daily_returns(total: pd.Series, flows: pd.Series) -> pd.Series:
    """r_t = (V_t - CF_t) / V_(t-1) - 1, with the external flow CF_t at the end of the day (rules section 3)."""
    previous = total.shift(1)
    if (previous.iloc[1:] <= 0).any():
        raise MeasureError("the portfolio value is zero or negative on a day, so a daily return is undefined")
    return ((total - flows) / previous - 1).iloc[1:]


def chain(returns: pd.Series, start: dt.date, end: dt.date) -> float:
    """Chain-linked return over the days after `start` up to and including `end`."""
    window = returns[(returns.index > pd.Timestamp(start)) & (returns.index <= pd.Timestamp(end))]
    return float((1 + window).prod() - 1)


def mwr(total: pd.Series, flows: pd.Series, start: dt.date, end: dt.date) -> float:
    """Money-weighted return over the period (not annualised): the daily internal rate of return, compounded.

    Flows: the value at `start` paid in, every deposit paid in and withdrawal
    taken out on its day, and the value at `end` taken out. Days are calendar days.
    """
    s, e = pd.Timestamp(start), pd.Timestamp(end)
    v0, v1 = float(total.loc[s]), float(total.loc[e])
    f = flows[(flows.index > s) & (flows.index <= e) & (flows != 0)]
    t = np.array([(d - s).days for d in f.index], dtype="float64")
    amounts = f.values.astype("float64")
    horizon = (e - s).days
    if horizon <= 0:
        raise MeasureError("the MWR needs a period of at least one day")
    if f.empty:
        return v1 / v0 - 1
    if v1 == v0 + float(amounts.sum()):
        return 0.0  # the flows and the end value balance exactly: the rate is 0

    def npv(log_growth: float) -> float:  # per day; growth = exp(log_growth)
        return -v0 - float(np.sum(amounts * np.exp(-log_growth * t))) + v1 * np.exp(-log_growth * horizon)

    grid = np.linspace(-0.05, 0.05, 4000)  # an even number of points: 0 is not a grid point
    values = np.array([npv(x) for x in grid])
    exact = np.where(values == 0)[0]
    signs = np.sign(values)
    nonzero = np.where(signs != 0)[0]
    changes = [i for i, j in zip(nonzero[:-1], nonzero[1:]) if signs[i] != signs[j] and j == i + 1]
    roots = len(changes) + len(exact)
    if roots != 1:
        raise MeasureError(f"the money-weighted return cannot be computed: the cash-flow equation has {roots} solutions "
                           "between -5% and +5% per day; the report stops until this is investigated")
    if len(exact):
        return float(np.exp(grid[exact[0]] * horizon) - 1)
    lo, hi = grid[changes[0]], grid[changes[0] + 1]
    for _ in range(200):
        mid = (lo + hi) / 2
        if np.sign(npv(mid)) == np.sign(npv(lo)):
            lo = mid
        else:
            hi = mid
    return float(np.exp((lo + hi) / 2 * horizon) - 1)


def pie_position_returns(valuation: Valuation, ledger: Ledger, pie_of: dict[str, str]) -> pd.DataFrame:
    """Daily return of the positions of each pie (rules v1.2, section 4.1), without the cash inside the pie.

    r_t = (P_t + D_t + T_t) / P_(t-1) - 1, where P is the value of the pie's
    positions, D the dividends received on them and T the net cash of their
    trades (a buy negative, a sell positive), all at the end of the day.
    """
    tx = ledger.transactions[ledger.transactions["instrument_id"].isin(pie_of)].copy()
    tx["pie"] = tx["instrument_id"].map(pie_of)
    dates = valuation.values.index
    income = tx[tx["category"].isin(TRADES | {"dividend"}) & (tx["date"] <= dates[-1])]
    position = dates.searchsorted(income["date"], side="left")
    flows = pd.Series(income["cash_eur"].values, index=pd.MultiIndex.from_arrays([dates[position], income["pie"].values]))
    flows = flows.groupby(level=[0, 1]).sum().unstack(fill_value=0.0)
    out = {}
    for pie in sorted(set(pie_of.values())):
        members = [i for i in valuation.values.columns if pie_of.get(i) == pie]
        p = valuation.values[members].sum(axis=1)
        cf = flows[pie].reindex(dates, fill_value=0.0) if pie in flows else pd.Series(0.0, index=dates)
        previous = p.shift(1)
        out[pie] = ((p + cf) / previous - 1).where(previous > 0).iloc[1:]
    return pd.DataFrame(out)
