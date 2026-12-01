"""The euro area HICP from Eurostat (decided by Cas in build step 4, E1).

The ECB discontinued its ICP dataset on 4 February 2026 (Eurostat moved the
HICP to the ECOICOP version 2 classification); its series ends in December
2025. Eurostat publishes the successor in `prc_hicp_minr`: the all-items index
of the euro area (changing composition, `EA`), 2015 = 100, monthly. Over 2024
and 2025, where both exist, it differs from the ECB series by at most 0.02
index points (checked on 1 December 2026).

The SDMX-CSV download has the columns TIME_PERIOD and OBS_VALUE, like the ECB
download, so it is parsed with the same line (ecb.parse_hicp). A raw folder
keeps the URL it was downloaded from, so the baseline (ECB) is still processed
as it was.
"""

import datetime as dt

import pandas as pd

from .ecb import parse_hicp  # noqa: F401  (the same columns: TIME_PERIOD, OBS_VALUE)

HICP_SERIES = "prc_hicp_minr/M.I15.TOTAL.EA"
API = "https://ec.europa.eu/eurostat/api/dissemination/sdmx/2.1/data"


def hicp_url(start: dt.date) -> str:
    """From the month before the backtest start, so the first month has a base value (as the ECB URL)."""
    previous = (pd.Period(start, freq="M") - 1).strftime("%Y-%m")
    return f"{API}/{HICP_SERIES}?format=SDMX-CSV&startPeriod={previous}"


def is_eurostat(url: str) -> bool:
    return url.startswith(API)
