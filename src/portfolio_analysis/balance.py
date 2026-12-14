"""The local balance sheet: `portfolio balance --date YYYY-MM-DD` (D36, D38).

The equity portfolio and its cash at the broker, as the live measurement valued
them on a measurement date (output/live/<date>/), together with the physical
gold, valued at the Xetra-Gold close of that date (D37). The result is private:
it is written to output/balance/<date>/ only, never committed and never on a
dashboard, and the command prints neither shares nor amounts.

Input: data/raw/balance.xlsx (never tracked), two sheets:

- `precious_metals`: one row per product held: instrument_id (an instrument of
  the separate layer, for example GOLD), product, pieces, gross_weight_g,
  fineness (0 to 1), custody, in_financial_system (yes or no) and jurisdiction
  (two capitals, for example NL);
- `accounts`: one row per account: account, in_financial_system and
  jurisdiction. The equity portfolio and its cash are held at `Trading 212`.

The fine weight is pieces x gross weight x fineness; its value is the fine
weight x the price per gram, without a dealer discount (D37). The file holds
the current holding only (D38), so the overview of an older date values today's
holding at that date's price; that is stated in the output.

Views, each in EUR and as a share of the total: asset class; currency, with the
economic currency split of each position, cash in EUR and gold as its own
currency XAU (D38); inside or outside the financial system; jurisdiction.
"""

import datetime as dt
import re
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

from .config import ECON_COLUMNS, METAL_ECON_COLUMNS, METAL_LABELS, Config, separate_layers
from .live import rules
from .live.measure import Market, MeasureError, eur_prices

FILE = "balance.xlsx"
METAL_COLUMNS = ["instrument_id", "product", "pieces", "gross_weight_g", "fineness", "custody", "in_financial_system", "jurisdiction"]
ACCOUNT_COLUMNS = ["account", "in_financial_system", "jurisdiction"]
BROKER = "Trading 212"
YES_NO = {"yes": True, "no": False}
JURISDICTION = re.compile(r"^[A-Z]{2}$")
CASH = "cash"
NOTE_CURRENT_HOLDING = ("the precious metals are the holding in data/raw/balance.xlsx today (D38: no purchase history); "
                        "for an older date they are valued at that date's price")


class BalanceError(Exception):
    """An input that cannot be used; the overview is not made."""


@dataclass
class Balance:
    date: dt.date
    lines: pd.DataFrame  # one row per item: item, asset_class, value_eur, in_financial_system, jurisdiction
    metals: pd.DataFrame  # per product: the input plus fine_weight_g, price_eur_per_g, price_date, value_eur
    currency: pd.Series  # value in EUR per currency
    notes: list[str] = field(default_factory=list)

    @property
    def total(self) -> float:
        return float(self.lines["value_eur"].sum())

    def view(self, column: str) -> pd.DataFrame:
        values = self.lines.groupby(column, sort=True)["value_eur"].sum() if column != "currency" else self.currency
        return pd.DataFrame({"value_eur": values, "share": values / self.total}).rename_axis(column).reset_index()


def template(path: Path) -> None:
    """An empty balance.xlsx with the two sheets and their columns, for Cas to fill in."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with pd.ExcelWriter(path) as writer:
        pd.DataFrame(columns=METAL_COLUMNS).to_excel(writer, sheet_name="precious_metals", index=False)
        pd.DataFrame(columns=ACCOUNT_COLUMNS).to_excel(writer, sheet_name="accounts", index=False)


def read_input(path: Path, cfg: Config) -> tuple[pd.DataFrame, pd.DataFrame]:
    """The two sheets of balance.xlsx, checked; BalanceError lists every problem found."""
    try:
        sheets = pd.read_excel(path, sheet_name=["precious_metals", "accounts"], dtype=object)
    except ValueError as exc:
        raise BalanceError(f"{path.name}: {exc}; it needs the sheets precious_metals and accounts") from None
    metals, accounts = sheets["precious_metals"], sheets["accounts"]
    problems = []
    for name, sheet, columns in [("precious_metals", metals, METAL_COLUMNS), ("accounts", accounts, ACCOUNT_COLUMNS)]:
        if list(sheet.columns) != columns:
            problems.append(f"sheet {name} must have the columns {columns}, found {list(sheet.columns)}")
    if problems:
        raise BalanceError("; ".join(problems))
    metals = metals.dropna(how="all").reset_index(drop=True)
    accounts = accounts.dropna(how="all").reset_index(drop=True)

    layers = set(separate_layers(cfg.instruments))
    for i, row in metals.iterrows():
        loc = f"precious_metals row {i + 2}"
        empty = [c for c in METAL_COLUMNS if pd.isna(row[c]) or str(row[c]).strip() == ""]
        if empty:
            problems.append(f"{loc}: {empty} empty")
            continue
        if row["instrument_id"] not in layers:
            problems.append(f"{loc}: instrument_id {row['instrument_id']!r} is not in the separate layer of instruments.csv {sorted(layers)}")
        if not _number(row["pieces"]) or float(row["pieces"]) <= 0 or float(row["pieces"]) != int(float(row["pieces"])):
            problems.append(f"{loc}: pieces must be a whole number above 0")
        if not _number(row["gross_weight_g"]) or float(row["gross_weight_g"]) <= 0:
            problems.append(f"{loc}: gross_weight_g must be a number above 0 (grams)")
        if not _number(row["fineness"]) or not 0 < float(row["fineness"]) <= 1:
            problems.append(f"{loc}: fineness must be above 0 and at most 1 (for example 0.9999)")
        problems += _place(row, loc)
    if metals.empty:
        problems.append("precious_metals has no rows; add the products held")
    for i, row in accounts.iterrows():
        loc = f"accounts row {i + 2}"
        empty = [c for c in ACCOUNT_COLUMNS if pd.isna(row[c]) or str(row[c]).strip() == ""]
        if empty:
            problems.append(f"{loc}: {empty} empty")
            continue
        problems += _place(row, loc)
    if list(accounts["account"]) != [BROKER]:
        problems.append(f"accounts needs exactly one row, for {BROKER!r}, where the equity portfolio and its cash are held "
                        f"(other accounts are not part of the overview yet), found {list(accounts['account'])}")
    if problems:
        raise BalanceError("; ".join(problems))
    metals["pieces"] = [int(float(v)) for v in metals["pieces"]]  # checked above to be whole; text such as "2.0" too
    metals = metals.astype({"pieces": "int64", "gross_weight_g": "float64", "fineness": "float64"})
    for frame in (metals, accounts):
        frame["in_financial_system"] = frame["in_financial_system"].str.strip().str.lower().map(YES_NO)
    return metals, accounts


def _number(value) -> bool:
    try:
        float(value)
    except (TypeError, ValueError):
        return False
    return not isinstance(value, bool) and pd.notna(float(value))


def _place(row, loc: str) -> list[str]:
    problems = []
    if str(row["in_financial_system"]).strip().lower() not in YES_NO:
        problems.append(f"{loc}: in_financial_system must be yes or no, found {row['in_financial_system']!r}")
    if not JURISDICTION.match(str(row["jurisdiction"])):
        problems.append(f"{loc}: jurisdiction must be two capitals (a country code, for example NL)")
    return problems


def build_balance(cfg: Config, date: dt.date, live_dir: Path, market: Market, metals: pd.DataFrame,
                  accounts: pd.DataFrame) -> Balance:
    """The balance sheet on a measurement date; BalanceError or MeasureError when it cannot be made."""
    if not rules.is_month_end(date) or date < rules.FIRST_MEASUREMENT:
        raise BalanceError(f"{date} is not a measurement date (a calendar month-end from {rules.FIRST_MEASUREMENT})")
    not_before = pd.Timestamp(dt.datetime.combine(date, rules.DOWNLOAD_NOT_BEFORE)).tz_localize(rules.TIMEZONE)
    if market.downloaded_at < not_before:
        raise BalanceError(f"the market data was downloaded at {market.downloaded_at}, before {not_before:%Y-%m-%d %H:%M} "
                           "Amsterdam time: the closing prices of that date may not be final. Run `portfolio data` again")
    folder = Path(live_dir) / date.isoformat()
    paths = {name: folder / f"{name}.parquet" for name in ["daily", "values"]}
    missing = [str(p) for p in paths.values() if not p.exists()]
    if missing:
        raise BalanceError(f"no final live results for {date} ({', '.join(missing)}); run `portfolio live --date {date}` first")
    daily, values = pd.read_parquet(paths["daily"]), pd.read_parquet(paths["values"])
    day = pd.Timestamp(date)
    if day not in daily.index or day not in values.index:
        raise BalanceError(f"the live results in {folder} do not include {date}")
    positions = values.loc[day]
    positions = positions[positions != 0].dropna()
    cash = float(daily.loc[day, "cash"])
    assert abs(positions.sum() + cash - daily.loc[day, "total"]) < 0.005, "the live positions and cash do not add up to the live total"

    inst = cfg.instruments.set_index("instrument_id")
    unknown = sorted(set(positions.index) - set(inst.index))
    if unknown:
        raise BalanceError(f"positions in the live results that are not in instruments.csv: {unknown}")
    broker = accounts.set_index("account").loc[BROKER]
    lines = [{"item": i, "asset_class": inst.loc[i, "asset_class"], "value_eur": float(v),
              "in_financial_system": bool(broker["in_financial_system"]), "jurisdiction": broker["jurisdiction"]}
             for i, v in positions.items()]
    lines.append({"item": f"{BROKER} cash", "asset_class": CASH, "value_eur": cash,
                  "in_financial_system": bool(broker["in_financial_system"]), "jurisdiction": broker["jurisdiction"]})

    max_stale = cfg.analysis["data_checks"]["max_stale_days"]
    metals = metals.copy()
    metals["fine_weight_g"] = metals["pieces"] * metals["gross_weight_g"] * metals["fineness"]
    price_rows = []
    for layer in metals["instrument_id"].unique():
        if inst.loc[layer, "unit"] != "gram":
            raise BalanceError(f"{layer} is priced per {inst.loc[layer, 'unit']}, the overview needs a price per gram")
        price = eur_prices(cfg.instruments, [layer], market, pd.DatetimeIndex([day]), max_stale)[layer].iloc[0]
        symbol = inst.loc[layer, "price_symbol"]
        s = market.close[symbol].dropna()
        price_rows.append({"instrument_id": layer, "price_eur_per_g": float(price),
                           "price_date": s.index[s.index.searchsorted(day, side="right") - 1].date()})
    metals = metals.merge(pd.DataFrame(price_rows), on="instrument_id", how="left")
    metals["value_eur"] = metals["fine_weight_g"] * metals["price_eur_per_g"]
    for row in metals.itertuples():
        lines.append({"item": f"{row.instrument_id}: {row.product}", "asset_class": inst.loc[row.instrument_id, "asset_class"],
                      "value_eur": float(row.value_eur), "in_financial_system": bool(row.in_financial_system),
                      "jurisdiction": row.jurisdiction})
    lines = pd.DataFrame(lines)
    lines["in_financial_system"] = lines["in_financial_system"].map({True: "inside", False: "outside"})

    # Currency: the economic split of each position, cash in EUR, a metal in its own currency (D38)
    labels = {**cfg.analysis["display"]["econ_labels"], **METAL_LABELS}
    split = inst.loc[positions.index, ECON_COLUMNS + METAL_ECON_COLUMNS]
    assert split.notna().all().all(), "a held position has no complete currency split"
    currency = split.mul(positions, axis=0).sum().rename(index=labels)
    currency[labels["econ_eur"]] += cash
    metal_split = inst.loc[metals["instrument_id"], ECON_COLUMNS + METAL_ECON_COLUMNS].reset_index(drop=True)
    currency += metal_split.mul(metals["value_eur"], axis=0).sum().rename(index=labels)
    currency = currency[currency != 0]
    assert abs(currency.sum() - lines["value_eur"].sum()) < 0.005, "the currency view does not add up to the total"

    notes = [NOTE_CURRENT_HOLDING, "precious metals are valued without a dealer discount (D37)"]
    return Balance(date, lines, metals, currency, notes)


def write_balance(balance: Balance, out_dir: Path, info: dict) -> Path:
    """output/balance/<date>/balance.xlsx (private): written in full, then put in place."""
    out_dir = Path(out_dir) / balance.date.isoformat()
    out_dir.mkdir(parents=True, exist_ok=True)
    target, tmp = out_dir / "balance.xlsx", out_dir / "balance.tmp.xlsx"
    about = pd.DataFrame({"item": ["date", *info, *[f"note {i + 1}" for i in range(len(balance.notes))]],
                          "value": [balance.date.isoformat(), *map(str, info.values()), *balance.notes]})
    with pd.ExcelWriter(tmp) as writer:
        for name, column in [("Asset class", "asset_class"), ("Currency", "currency"),
                             ("Financial system", "in_financial_system"), ("Jurisdiction", "jurisdiction")]:
            balance.view(column).to_excel(writer, sheet_name=name, index=False)
        balance.lines.to_excel(writer, sheet_name="Items", index=False)
        balance.metals.to_excel(writer, sheet_name="Precious metals", index=False)
        about.to_excel(writer, sheet_name="About", index=False)
    tmp.replace(target)
    return target
