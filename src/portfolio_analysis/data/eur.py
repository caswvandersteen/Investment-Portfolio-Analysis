"""Price overrides, EUR conversion and proxy splicing (moved unchanged from market_data.py)."""

import pandas as pd


def apply_overrides(prices: pd.DataFrame, overrides: pd.DataFrame) -> pd.DataFrame:
    """Set prices to NaN for every (yahoo_symbol, start_date, end_date) row in overrides."""
    prices = prices.copy()
    for _, row in overrides.iterrows():
        mask = (prices.index >= row["start_date"]) & (prices.index <= row["end_date"])
        prices.loc[mask, row["yahoo_symbol"]] = float("nan")
    return prices


def to_eur(prices: pd.DataFrame, currency_by_symbol: pd.Series, fx: pd.DataFrame, max_fill_days: int = 5) -> pd.DataFrame:
    """Convert local prices to EUR column by column.

    Pence (GBp) become pounds; short gaps are forward-filled, never backward, so
    dates before a series starts stay NaN.
    """
    fx_aligned = fx.reindex(prices.index).ffill(limit=max_fill_days)
    eur = pd.DataFrame(index=prices.index)
    for symbol in prices.columns:
        local = prices[symbol].ffill(limit=max_fill_days)
        currency = currency_by_symbol[symbol]
        if currency == "GBp":
            local = local / 100
            currency = "GBP"
        eur[symbol] = local if currency == "EUR" else local / fx_aligned[currency]
    return eur


def ticker_returns(eur_prices: pd.DataFrame, series: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Daily EUR returns per ticker, with proxy returns only before the actual series starts.

    `series` has one row per (ticker, series) with columns ticker, yahoo_symbol
    and series ("actual" or "proxy"). Returns are spliced, not prices, so a level
    difference between two funds does not create a jump.
    """
    returns = eur_prices.pct_change(fill_method=None)
    out, source = {}, {}
    for ticker, rows in series.groupby("ticker"):
        actual = returns[rows.loc[rows["series"] == "actual", "yahoo_symbol"].iloc[0]]
        combined = actual.copy()
        used = pd.Series("actual", index=returns.index).where(actual.notna())
        proxy_rows = rows[rows["series"] == "proxy"]
        if not proxy_rows.empty:
            proxy = returns[proxy_rows["yahoo_symbol"].iloc[0]]
            before_start = returns.index < actual.first_valid_index()
            combined[before_start] = proxy[before_start]
            used[before_start & proxy.notna()] = "proxy"
        out[ticker] = combined
        source[ticker] = used
    return pd.DataFrame(out), pd.DataFrame(source)
