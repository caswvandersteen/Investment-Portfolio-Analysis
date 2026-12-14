"""Read and check Trading 212 exports for the live measurement.

The raw Trading 212 export is comma-separated with a decimal point. A file that
has been opened and saved again in a Dutch Excel installation becomes
semicolon-separated, and numbers such as 1.0515532800 are turned into
10.515.532.800. That damage cannot be undone reliably, so such files are
rejected instead of repaired.

Several exports may overlap (docs/tool_design.md, section 3.5). A transaction
that appears in more than one export is kept once (Cas, build step 3): rows
with an `ID` are matched on it, and two different rows with the same ID are an
error; rows without an ID (dividends, or any row of an export without an ID
column) are matched on all their key columns, also against rows with an ID, and
two identical rows inside one export are an error, because it cannot be told
whether they are one transaction or two.
"""

from pathlib import Path

import pandas as pd

from .rules import TIMEZONE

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

# The columns that identify a transaction without an ID (C7); only those present in every export are used
KEY_COLUMNS = ["Action", "time", "ISIN", "No. of shares", "Price / share", "Total", "Currency (Total)"]

EXTERNAL = {"deposit", "withdrawal"}  # rules section 3: the only external cash flows
TRADES = {"buy", "sell"}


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

    # Total is the net amount in EUR, after fees and withholding tax, written without a sign; the sign comes
    # from the category. A negative Total would mean another convention, which would turn a withdrawal into a deposit.
    negative = df.loc[df["Total"] < 0, "Action"]
    if not negative.empty:
        raise ValueError(f"{path}: negative Total for {sorted(set(negative))}; the sign convention of this export is "
                         "unknown, so it is not guessed. Check the export and adjust read_t212_export")
    sign = df["category"].map({"buy": -1, "withdrawal": -1}).fillna(1)
    df["cash_eur"] = sign * df["Total"]
    return df.sort_values("time", ignore_index=True)


def read_exports(folder: Path) -> pd.DataFrame:
    """Every export in data/raw/live/t212/, each transaction once, with its Amsterdam date in ``date``."""
    files = sorted(Path(folder).glob("*.csv"))
    if not files:
        raise ValueError(f"no Trading 212 export (*.csv) in {folder}")
    frames = [read_t212_export(f).assign(source_file=f.name) for f in files]
    keys = [c for c in KEY_COLUMNS if all(c in f.columns for f in frames)]
    df = pd.concat(frames, ignore_index=True)
    if "ID" not in df:
        df["ID"] = ""
    df["ID"] = df["ID"].fillna("")

    with_id = df[df["ID"] != ""]
    for id_, group in with_id.groupby("ID"):
        if len(group) > 1 and len(group[keys].drop_duplicates()) > 1:
            raise ValueError(f"transaction ID {id_} appears with different contents in {sorted(set(group['source_file']))}")
    without_id = df[df["ID"] == ""]
    counts = without_id.groupby([*keys, "source_file"], dropna=False).size()
    twice = counts[counts > 1]
    if not twice.empty:
        raise ValueError(f"identical rows without an ID inside one export, so it cannot be told whether they are one "
                         f"transaction or two: {twice.index.tolist()[:3]}")
    # A transaction with an ID in one export can appear without one in an export that has no ID column
    with_id = with_id.drop_duplicates("ID")
    id_keys = set(map(tuple, with_id[keys].astype(str).values))
    without_id = without_id[[tuple(k) not in id_keys for k in without_id[keys].astype(str).values]]
    df = pd.concat([with_id, without_id.drop_duplicates(keys)], ignore_index=True)

    df["local_time"] = df["time"].dt.tz_convert(TIMEZONE)
    df["date"] = df["local_time"].dt.normalize().dt.tz_localize(None)
    return df.sort_values(["time", "Action"], ignore_index=True)


def opening_positions(
    snapshot: pd.DataFrame,
    transactions: pd.DataFrame,
    inception,
    snapshot_time,
) -> pd.DataFrame:
    """Derive the number of shares per ISIN at inception.

    ``snapshot`` has the columns ``isin`` and ``quantity`` at ``snapshot_time``.
    Opening quantity = snapshot quantity − net shares traded between
    ``inception`` and ``snapshot_time``. Times without a time zone are UTC.
    """
    start, end = _utc(inception), _utc(snapshot_time)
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


def _utc(moment) -> pd.Timestamp:
    ts = pd.Timestamp(moment)
    return ts.tz_localize("UTC") if ts.tzinfo is None else ts.tz_convert("UTC")


def _pounds(currency: str) -> str:
    currency = CURRENCY_ALIASES.get(currency, currency)
    return "GBP" if currency == "GBp" else currency


def check_listing_currency(transactions: pd.DataFrame, holdings: pd.DataFrame) -> pd.DataFrame:
    """Compare the trading currency in the export with the listing currency of each holding.

    ``holdings`` needs the columns ``isin``, ``ticker`` and ``listing_currency``.
    Pence (GBX, GBp) and pounds (GBP) count as one currency: a London listing in
    GBP is quoted in pence. Returns one row per mismatch; an empty table means
    every trade was made in the listing the analysis assumes.
    """
    traded = transactions.loc[transactions["category"].isin(["buy", "sell"]), ["ISIN", "Currency (Price / share)"]]
    traded = traded.drop_duplicates().rename(columns={"ISIN": "isin", "Currency (Price / share)": "trade_currency"})
    traded["trade_currency"] = traded["trade_currency"].replace(CURRENCY_ALIASES)

    # Only instruments with an ISIN: pandas joins empty keys to each other, and physical gold has none (D35)
    merged = traded.merge(holdings.dropna(subset=["isin"])[["isin", "ticker", "listing_currency"]], on="isin", how="left")
    mismatch = merged["listing_currency"].isna() | (
        merged["trade_currency"].map(_pounds) != merged["listing_currency"].fillna("").map(_pounds))
    return merged.loc[mismatch].reset_index(drop=True)
