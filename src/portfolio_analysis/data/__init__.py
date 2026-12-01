"""Market data: downloads, raw storage, EUR conversion and quality checks (build step 2).

- yahoo.py    prices and the symbol check (yfinance)
- ecb.py      ECB exchange rates and EUR STR (and the HICP of the frozen baseline)
- eurostat.py the euro area HICP (since build step 4)
- fred.py     US 10-year real yield (FRED DFII10)
- raw.py      the raw downloads of one date, stored once and never overwritten
- eur.py      price overrides, EUR conversion, proxy splicing
- quality.py  jumps and spikes, stale data, gaps, coverage
"""
