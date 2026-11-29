"""Market data: downloads, raw storage, EUR conversion and quality checks (build step 2).

- yahoo.py    prices and the symbol check (yfinance)
- ecb.py      ECB exchange rates, EUR STR and HICP
- fred.py     US 10-year real yield (FRED DFII10)
- raw.py      the raw downloads of one date, stored once and never overwritten
- eur.py      price overrides, EUR conversion, proxy splicing
- quality.py  jumps and spikes, stale data, gaps, coverage
"""
