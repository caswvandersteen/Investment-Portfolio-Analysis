"""FRED: US 10-year real yield (DFII10, TIPS), used by the real-rate sensitivity of notebook 05."""

import io

import pandas as pd

DFII10_URL = "https://fred.stlouisfed.org/graph/fredgraph.csv?id=DFII10"


def parse_dfii10(data: bytes) -> pd.Series:
    """Daily real yield in percent; FRED writes '.' for a missing day (parsing lines of notebook 05)."""
    fred = pd.read_csv(io.BytesIO(data), na_values=".")
    return fred.set_index(pd.to_datetime(fred.iloc[:, 0]))["DFII10"].astype(float)
