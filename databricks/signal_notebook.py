"""The signal em_vs_world over 12 months, recomputed in a Databricks notebook (Python).

Paste this file into one notebook cell. `spark` exists in every Databricks notebook.
It chains the daily returns of the silver table with a product; the gold table uses
logarithms. So the signal is computed in two ways, next to the local reference.
"""

import calendar
import datetime as dt

from pyspark.sql import functions as F

SCHEMA = "workspace.portfolio"
END = dt.date(2026, 11, 30)
START = dt.date(2025, 11, 30)  # the close of this month-end is the starting point
EMERGING, WORLD = "EIMI", "IWDA"

silver = spark.table(f"{SCHEMA}.silver_returns")
gold = spark.table(f"{SCHEMA}.gold_monthly_returns")
window = silver.where((F.col("date") > F.lit(START)) & (F.col("date") <= F.lit(END)))

# 1. The month-ends the window must have, and the number of days with data in each month
months = [dt.date(y, m, calendar.monthrange(y, m)[1])
          for y, m in [(2025, 12)] + [(2026, m) for m in range(1, 12)]]
calendar_days = {r["month_end"]: r["n"] for r in
                 window.groupBy(F.last_day("date").alias("month_end")).agg(F.countDistinct("date").alias("n")).collect()}
assert sorted(calendar_days) == months, "a month is missing in the data"

# 2. The daily returns of each month chained: the product of (1 + r), minus 1
rows = (window.where(F.col("ticker").isin(EMERGING, WORLD))
        .groupBy("ticker", F.last_day("date").alias("month_end"))
        .agg((F.product(1 + F.col("return_eur")) - 1).alias("monthly"), F.count("*").alias("n"))
        .collect())
for r in rows:
    assert r["n"] == calendar_days[r["month_end"]], f"{r['ticker']} misses a day in {r['month_end']}"
from_silver = {(r["ticker"], r["month_end"]): r["monthly"] for r in rows}
from_gold = {(r["ticker"], r["month_end"]): r["return_eur"] for r in
             gold.where(F.col("ticker").isin(EMERGING, WORLD) & F.col("month_end").isin(months)).collect()}


# 3. Twelve months chained, and emerging markets relative to the world
def chained(monthly, ticker):
    growth = 1.0
    for month in months:
        growth *= 1 + monthly[(ticker, month)]
    return growth - 1


def em_vs_world(monthly):
    return (1 + chained(monthly, EMERGING)) / (1 + chained(monthly, WORLD)) - 1


# 4. One overview of every outcome, as text to copy
overview = [
    ("bronze rows", spark.table(f"{SCHEMA}.bronze_returns").count()),
    ("silver rows", silver.count()),
    ("tickers", silver.select("ticker").distinct().count()),
    ("instruments", spark.table(f"{SCHEMA}.silver_instruments").count()),
    ("first date", silver.agg(F.min("date")).first()[0]),
    ("last date", silver.agg(F.max("date")).first()[0]),
    ("source actual", silver.where("source = 'actual'").count()),
    ("source proxy", silver.where("source = 'proxy'").count()),
    ("gold complete ticker-months", gold.where("is_complete").count()),
]
for suffix in ["", "_broken"]:
    for check in ["check_01_returns_unique", "check_03_proxy_only_before_actual", "check_05_every_instrument_has_returns"]:
        overview.append((f"{check}{suffix}", spark.table(f"{SCHEMA}.{check}{suffix}").count()))
for ticker in [EMERGING, WORLD]:
    overview += [(f"{ticker} {month}", from_silver[(ticker, month)]) for month in months]
    overview.append((f"{ticker} 12m", chained(from_silver, ticker)))
overview += [
    ("em_vs_world 12m from silver", em_vs_world(from_silver)),
    ("em_vs_world 12m from gold", em_vs_world(from_gold)),
    ("largest monthly difference silver - gold", max(abs(from_silver[k] - from_gold[k]) for k in from_silver)),
]
for name, value in overview:
    print(f"{name} | {value!r}" if isinstance(value, float) else f"{name} | {value}")
