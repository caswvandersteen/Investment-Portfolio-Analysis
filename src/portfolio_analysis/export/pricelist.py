"""The price list: `portfolio pricelist --date YYYY-MM-DD` (build step 5, D30).

A reference of closing prices on one date, for calculations by hand (for
example the DCA amounts in the workbook). It is not pasted into the workbook:
its `Koersdata` and `Archief` sheets stopped on 31 October 2026, because six of
their rows follow another listing than the tool (Cas, build step 5).

Per instrument of config/instruments.csv, in that order:

- the closing price (Close, not adjusted for dividends) of the listing the live
  valuation uses: the listing held where it is known (`live_symbol`),
  otherwise the price series; pence are converted to pounds;
- the date of that price: the last trading day on or before the date;
- the ECB reference rate of the same rule and the price in EUR; the FX sheet
  lists the currencies of these listings only.

A price or rate older than `max_stale_days` business days stops the command,
and so does market data downloaded before 22:30 Amsterdam time on the date,
because Yahoo shows the running price as the close during trading (the same
rules as `portfolio live`; for a weekend date, a download on the Saturday is
therefore refused although the Friday closes are final). A date before the
first portfolio version is refused, because the pie of each holding comes from
the version valid on the date. The prices come from data/processed/market/,
after the documented corrections the run that wrote it applied (named in the
About sheet and the manifest).
"""

import datetime as dt
import os
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from ..config import Config
from ..live import rules
from ..live.measure import Market, MeasureError, last_on_or_before, valuation_symbols

PRICE_COLUMNS = ["instrument_id", "name", "isin", "role", "pie", "symbol", "currency", "price", "price_date",
                 "fx_rate", "fx_date", "price_eur", "note"]
FX_COLUMNS = ["currency", "rate", "rate_date"]
OTHER_LISTING = "price of another listing of the same security: the listing held is not on Yahoo"
SEPARATE_LAYER = "Separate layer"  # physical gold, priced per gram (D35, D37)


@dataclass
class PriceList:
    date: dt.date
    prices: pd.DataFrame  # PRICE_COLUMNS, one row per instrument
    fx: pd.DataFrame  # FX_COLUMNS: units of the currency per EUR
    downloaded_at: pd.Timestamp
    raw_folder: str


def _on_or_before(series: pd.Series, date: dt.date, what: str, max_stale: int) -> tuple[float, dt.date]:
    """The last value on or before `date` and its date; MeasureError when missing or too old."""
    day = pd.DatetimeIndex([pd.Timestamp(date)])
    value = float(last_on_or_before(series, day, what, max_stale).iloc[0])
    s = series.dropna()
    used = s.index[s.index.searchsorted(day[0], side="right") - 1]
    return value, used.date()


def build_pricelist(cfg: Config, market: Market, date: dt.date) -> PriceList:
    """The price list on `date`; raises MeasureError when a price or rate cannot be given."""
    not_before = pd.Timestamp(dt.datetime.combine(date, rules.DOWNLOAD_NOT_BEFORE)).tz_localize(rules.TIMEZONE)
    if market.downloaded_at < not_before:
        raise MeasureError(f"the market data was downloaded at {market.downloaded_at}, before {not_before:%Y-%m-%d %H:%M} "
                           "Amsterdam time: the closing prices of that date may not be final. Run `portfolio data` again")
    max_stale = cfg.analysis["data_checks"]["max_stale_days"]
    try:
        version = cfg.portfolio.version_on(date)
    except ValueError as exc:
        raise MeasureError(str(exc)) from None
    pie_of = {i: name for name, pie in version.pies.items() for i in pie.holdings}

    symbols = valuation_symbols(cfg.instruments)
    # only the currencies of the listings priced here (pence are quoted in pounds)
    currencies = sorted({"GBP" if c == "GBp" else c for c in symbols["currency"]} - {"EUR"})
    fx = {}
    for currency in currencies:
        if currency not in market.fx.columns:
            raise MeasureError(f"no ECB rate for {currency} in the market data; run `portfolio data` again")
        fx[currency] = _on_or_before(market.fx[currency], date, f"ECB rate {currency}", max_stale)

    rows = []
    for inst in cfg.instruments.itertuples(index=False):
        symbol, currency = symbols.loc[inst.instrument_id, "symbol"], symbols.loc[inst.instrument_id, "currency"]
        if symbol not in market.close.columns:
            raise MeasureError(f"{inst.instrument_id}: no prices for {symbol} in the market data; run `portfolio data` again")
        price, price_date = _on_or_before(market.close[symbol], date, f"price {symbol} ({inst.instrument_id})", max_stale)
        if currency == "GBp":
            price, currency = price / 100, "GBP"
        rate, rate_date = (1.0, None) if currency == "EUR" else fx[currency]
        if inst.instrument_role == "benchmark":
            pie, note = "Benchmark", ""
        elif inst.instrument_role == "separate_layer":
            pie, note = SEPARATE_LAYER, f"price per {inst.unit}"
        else:
            pie = pie_of.get(inst.instrument_id, f"not in version {version.version}")
            note = "" if bool(symbols.loc[inst.instrument_id, "held_listing"]) else OTHER_LISTING
        rows.append({
            "instrument_id": inst.instrument_id, "name": inst.name, "isin": inst.isin, "role": inst.instrument_role,
            "pie": pie, "symbol": symbol, "currency": currency, "price": price, "price_date": price_date,
            "fx_rate": rate, "fx_date": rate_date, "price_eur": price / rate, "note": note,
        })
    prices = pd.DataFrame(rows, columns=PRICE_COLUMNS)
    fx_table = pd.DataFrame([(c, *fx[c]) for c in currencies], columns=FX_COLUMNS)
    return PriceList(date, prices, fx_table, market.downloaded_at, market.raw_folder)


def write_pricelist(pl: PriceList, out_dir: Path, market_run: str) -> Path:
    """<out_dir>/<date>.xlsx with the sheets Prices, FX rates and About; written in full, then put in place.

    `market_run` names the run that wrote data/processed/market/ (its run.json), and so the corrections it applied.
    """
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / f"{pl.date.isoformat()}.xlsx"
    tmp = out_dir / f"{pl.date.isoformat()}.tmp.xlsx"
    about = pd.DataFrame({"item": ["date", "market data downloaded at", "raw download", "market data written by", "prices", "rates",
                                   "pence"], "value": [
        pl.date.isoformat(), pl.downloaded_at.isoformat(), pl.raw_folder, market_run,
        "Close (not adjusted for dividends) of the listing the live valuation uses, last trading day on or before the date, "
        "after the corrections of data/reference/price_overrides.csv applied by that run",
        "ECB reference rates in units of the currency per EUR, last rate on or before the date; price_eur = price / fx_rate",
        "London prices quoted in pence (GBp) are given in pounds (GBP)",
    ]})
    try:
        with pd.ExcelWriter(tmp, engine="openpyxl") as writer:
            for sheet, table in [("Prices", pl.prices), ("FX rates", pl.fx), ("About", about)]:
                table.to_excel(writer, sheet_name=sheet, index=False)
                ws = writer.sheets[sheet]
                ws.freeze_panes = "A2"
                for column in ws.columns:
                    name = column[0].value
                    for cell in column[1:]:  # display only; the stored values keep full precision
                        if name in ("price", "price_eur", "fx_rate", "rate"):
                            cell.number_format = "0.0000"
                        elif name in ("price_date", "fx_date", "rate_date"):
                            cell.number_format = "yyyy-mm-dd"
                    width = max(len(str(c.value)) if c.value is not None else 0 for c in column)
                    ws.column_dimensions[column[0].column_letter].width = min(max(width, 8) + 2, 60)
        os.replace(tmp, target)
    except OSError:
        tmp.unlink(missing_ok=True)  # never leave a half-written file behind; an older price list stays as it was
        raise
    return target
