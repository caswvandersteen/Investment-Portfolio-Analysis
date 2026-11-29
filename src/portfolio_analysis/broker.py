"""Read and check Trading 212 exports for the live measurement.

The raw Trading 212 export is comma-separated with a decimal point. A file that
has been opened and saved again in a Dutch Excel installation becomes
semicolon-separated, and numbers such as 1.0515532800 are turned into
10.515.532.800. That damage cannot be undone reliably, so such files are
rejected instead of repaired.
"""

from pathlib import Path

import pandas as pd

# Trading 212 action labels mapped to the categories used in the measurement.
# Matching is on the start of the label, because Trading 212 adds details in
# brackets, for example "Dividend (Dividend)" or "Dividend (Ordinary)".
ACTION_PREFIXES = {
    "Market buy": "buy",
    "Limit buy": "buy",
    "Stop buy": "buy",
    "Market sell": "sell",
    "Limit sell": "sell",
    "Stop sell": "sell",
    "Dividend": "dividend",
    "Deposit": "deposit",
    "Withdrawal": "withdrawal",
    "Interest on cash": "interest",
}

NUMERIC_COLUMNS = [
    "No. of shares", "Price / share", "Exchange rate", "Result", "Total",
    "Withholding tax", "Stamp duty reserve tax", "Currency conversion fee",
    "French transaction tax",
]

# Pence sterling is written as GBX by Trading 212 and as GBp elsewhere.
CURRENCY_ALIASES = {"GBX": "GBp", "GBP": "GBP"}


def classify_action(action: str) -> str:
    """Map a Trading 212 action label to a measurement category."""
    for prefix, category in ACTION_PREFIXES.items():
        if action.startswith(prefix):
            return category
    raise ValueError(f"Unknown Trading 212 action: {action!r}. Add it to ACTION_PREFIXES.")


def read_t212_export(path: Path) -> pd.DataFrame:
    """Read a raw Trading 212 export and return one row per transaction.

    Adds the columns ``time`` (UTC), ``category``, ``shares_delta`` (positive
    for buys, negative for sells) and ``cash_eur`` (signed cash effect in EUR:
    money into the account is positive).
    """
    header = Path(path).read_text(encoding="utf-8-sig").splitlines()[0]
    if ";" in header and "," not in header:
        raise ValueError(
            f"{path} is semicolon-separated: it was probably opened and saved in Excel, "
            "which damages the numbers. Download the export again and do not save it in Excel."
        )

    df = pd.read_csv(path, dtype=str, keep_default_na=False, encoding="utf-8-sig")
    for column in NUMERIC_COLUMNS:
        if column in df:
            df[column] = pd.to_numeric(df[column].replace("", None), errors="raise")

    if not df["Currency (Total)"].isin(["EUR"]).all():
        other = sorted(set(df["Currency (Total)"]) - {"EUR"})
        raise ValueError(f"Expected all totals in EUR, found: {other}")

    # Recent exports call the column "Time (UTC)", older ones "Time".
    time_column = next(c for c in df.columns if c.startswith("Time"))
    df["time"] = pd.to_datetime(df[time_column], utc=True)
    df["category"] = df["Action"].map(classify_action)

    shares = df["No. of shares"].fillna(0.0)
    df["shares_delta"] = shares.where(df["category"] == "buy", 0.0) - shares.where(df["category"] == "sell", 0.0)

    # Total is the net amount in EUR, after fees and withholding tax.
    sign = df["category"].map({"buy": -1, "withdrawal": -1}).fillna(1)
    df["cash_eur"] = sign * df["Total"]
    return df.sort_values("time", ignore_index=True)


def opening_positions(
    snapshot: pd.DataFrame,
    transactions: pd.DataFrame,
    inception: str,
    snapshot_time: str,
) -> pd.DataFrame:
    """Derive the number of shares per ISIN at inception.

    ``snapshot`` has the columns ``isin`` and ``quantity`` at ``snapshot_time``.
    Opening quantity = snapshot quantity − net shares traded between
    ``inception`` and ``snapshot_time``.
    """
    start = pd.Timestamp(inception, tz="UTC")
    end = pd.Timestamp(snapshot_time, tz="UTC")
    in_window = transactions["time"].between(start, end, inclusive="left") & transactions["category"].isin(["buy", "sell"])
    traded = transactions.loc[in_window].groupby("ISIN")["shares_delta"].sum()

    unknown = sorted(set(traded.index) - set(snapshot["isin"]))
    if unknown:
        raise ValueError(f"Trades between inception and snapshot for ISINs not in the snapshot: {unknown}")

    opening = snapshot[["isin", "quantity"]].copy()
    opening["traded_since_inception"] = opening["isin"].map(traded).fillna(0.0)
    opening["opening_quantity"] = opening["quantity"] - opening["traded_since_inception"]

    negative = opening.loc[opening["opening_quantity"] < -1e-9, "isin"].tolist()
    if negative:
        raise ValueError(f"Negative opening quantity for: {negative}")
    return opening


def check_listing_currency(transactions: pd.DataFrame, holdings: pd.DataFrame) -> pd.DataFrame:
    """Compare the trading currency in the export with the listing currency of each holding.

    ``holdings`` needs the columns ``isin``, ``ticker`` and ``listing_currency``.
    Returns one row per mismatch; an empty table means every trade was made in
    the listing the analysis assumes.
    """
    traded = transactions.loc[transactions["category"].isin(["buy", "sell"]), ["ISIN", "Currency (Price / share)"]]
    traded = traded.drop_duplicates().rename(columns={"ISIN": "isin", "Currency (Price / share)": "trade_currency"})
    traded["trade_currency"] = traded["trade_currency"].replace(CURRENCY_ALIASES)

    merged = traded.merge(holdings[["isin", "ticker", "listing_currency"]], on="isin", how="left")
    mismatch = merged["listing_currency"].isna() | (merged["trade_currency"] != merged["listing_currency"])
    return merged.loc[mismatch].reset_index(drop=True)
