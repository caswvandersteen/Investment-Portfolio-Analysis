"""Values fixed by docs/measurement_rules.md and docs/tool_design.md (section 3.5).

They are constants, not configuration: changing one is a method change under
section 8 of the rules (a new version of the rules, for later measurement
dates only), never only an edit here.
"""

import datetime as dt

import pandas as pd

from ..config import LIVE_INCEPTION

TIMEZONE = "Europe/Amsterdam"  # a transaction belongs to the Amsterdam calendar day it happened on (Cas, build step 3)

INCEPTION = LIVE_INCEPTION  # section 1: 31 October 2026
FIRST_MEASUREMENT = dt.date(2026, 11, 30)  # section 1; opening cash is derived from the cash recorded on this date

# Section 2: the quantity snapshot and its checks (tool_design.md, section 3.5)
SNAPSHOT_FILE = "quantities_20261127.xlsx"
SNAPSHOT_TIME = pd.Timestamp("2026-11-27 22:12", tz=TIMEZONE)  # file saved (Cas, build step 3)
NO_TRADES_FROM = pd.Timestamp("2026-11-27 19:00", tz=TIMEZONE)  # US markets closed early that day
NO_TRADES_UNTIL = pd.Timestamp("2026-11-30 00:00", tz=TIMEZONE)

# Section 2: recording of the app values and the reconciliation
RECORDING_WINDOW = (dt.time(22, 30), dt.time(23, 0))
RECONCILE_TOTAL = 0.005  # a difference above 0.5% in total is investigated before results are reported
RECONCILE_PIE = 0.01  # and above 1% for a pie
NOTE_TOLERANCE = 0.001  # a reconciliation note must state the difference it explains, within 0.1 percentage point

# Section 5: reporting
MONTHS_BEFORE_ANNUALISED = 12
MONTHS_BEFORE_RISK = 6

# Section 4.1, version 1.2: the return of a pie (its positions) is compared with its benchmark from this measurement date
PIE_RETURN_FROM = dt.date(2026, 12, 31)
# Its first month starts at the close of this date; under section 8 version 1.2 does not apply to November 2026,
# so "since inception" (section 5) for a pie starts here, a month after the portfolio (D34)
PIE_INCEPTION = dt.date(2026, 11, 30)

# The download must have been made after the close of the measurement date, or a later day; Yahoo shows the
# running price as the day's close during trading. The start of the recording window is used as that moment.
DOWNLOAD_NOT_BEFORE = RECORDING_WINDOW[0]

CASH_OUTSIDE = "Cash outside pies"
TOTAL = "Total"


def rules_version(measurement_date: dt.date) -> str:
    """The version of docs/measurement_rules.md that applies to a measurement date."""
    return "1.2" if measurement_date >= PIE_RETURN_FROM else "1.1"


def inception_start() -> pd.Timestamp:
    """The first moment of the live record: transactions from this moment on are measured."""
    return pd.Timestamp(INCEPTION + dt.timedelta(days=1)).tz_localize(TIMEZONE)


def is_month_end(date: dt.date) -> bool:
    return (date + dt.timedelta(days=1)).day == 1
