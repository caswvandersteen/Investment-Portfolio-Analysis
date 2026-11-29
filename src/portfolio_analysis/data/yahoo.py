"""Yahoo Finance: daily Close and Adj Close, and a check of one symbol (moved unchanged from market_data.py)."""

import pandas as pd


def check_symbol(symbol: str, start: str) -> dict:
    """Availability, currency and history length of one Yahoo symbol."""
    import yfinance as yf

    ticker = yf.Ticker(symbol)
    try:
        hist = ticker.history(start=start, auto_adjust=False)
    except Exception as exc:  # network or parsing errors are reported, not raised
        return {"available": False, "error": str(exc)}
    if hist.empty:
        return {"available": False, "error": "no data"}
    return {
        "available": True,
        "yahoo_currency": ticker.history_metadata.get("currency"),
        "first_date": hist.index.min().date(),
        "n_obs": len(hist),
    }


def download_prices(symbols: list[str], start: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Daily Close and Adj Close (dividend and split adjusted) for a list of Yahoo symbols."""
    import yfinance as yf

    data = yf.download(symbols, start=start, auto_adjust=False, progress=False)
    return data["Close"], data["Adj Close"]
