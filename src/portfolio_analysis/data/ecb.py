"""ECB data portal: reference exchange rates, EUR STR and HICP.

Each source has a URL builder and a parser. The parser reads the exact bytes of
a download, so a stored raw file gives the same result as the original download
(offline mode). The parsing lines are those of notebooks 02 (FX) and 04 (EUR STR,
HICP) in version 1.0.

The ECB discontinued the ICP dataset on 4 February 2026, when Eurostat changed
the HICP method; that series ends in December 2025. Since build step 4 a new
download takes the HICP from Eurostat (eurostat.py, D23); the URL builder here
is kept for the frozen baseline, and parse_hicp reads both downloads.
"""

import datetime as dt
import io
import urllib.request

import pandas as pd

API = "https://data-api.ecb.europa.eu/service/data"
ESTR_KEY = "EST/B.EU000A2X2A25.WT"  # EUR short-term rate, volume-weighted trimmed mean
HICP_KEY = "ICP/M.U2.N.000000.4.INX"  # euro area HICP, overall index (2015 = 100); discontinued, see above


def fetch(url: str, timeout: float = 120) -> bytes:
    """The bytes of one URL; raises on any HTTP or network error."""
    with urllib.request.urlopen(url, timeout=timeout) as response:
        return response.read()


def fx_url(currencies: list[str], start: dt.date) -> str:
    return f"{API}/EXR/D.{'+'.join(currencies)}.EUR.SP00.A?format=csvdata&startPeriod={start.isoformat()}"


def estr_url(start: dt.date) -> str:
    return f"{API}/{ESTR_KEY}?format=csvdata&startPeriod={start.isoformat()}"


def hicp_url(start: dt.date) -> str:
    """From the month before the start: a real return over the first month needs the index of the month before."""
    previous = (pd.Period(start, freq="M") - 1).strftime("%Y-%m")
    return f"{API}/{HICP_KEY}?format=csvdata&startPeriod={previous}"


def parse_fx(data: bytes) -> pd.DataFrame:
    """Daily ECB reference rates (1 EUR = X currency) as a date x currency table."""
    raw = pd.read_csv(io.BytesIO(data))
    rates = raw.pivot(index="TIME_PERIOD", columns="CURRENCY", values="OBS_VALUE")
    rates.index = pd.to_datetime(rates.index)
    return rates.sort_index()


def parse_estr(data: bytes) -> pd.Series:
    """EUR STR in percent per business day."""
    raw = pd.read_csv(io.BytesIO(data))
    return raw.set_index(pd.to_datetime(raw["TIME_PERIOD"]))["OBS_VALUE"].sort_index()


def parse_hicp(data: bytes) -> pd.Series:
    """HICP index per month (PeriodIndex)."""
    raw = pd.read_csv(io.BytesIO(data))
    return raw.set_index(pd.PeriodIndex(raw["TIME_PERIOD"], freq="M"))["OBS_VALUE"].sort_index()


def fetch_ecb_rates(currencies: list[str], start: str) -> pd.DataFrame:
    """Download and parse the ECB rates (the function notebook 02 uses)."""
    return parse_fx(fetch(fx_url(currencies, dt.date.fromisoformat(str(start)))))
