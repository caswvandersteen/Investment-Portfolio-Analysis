import pandas as pd
import pytest

from portfolio_analysis.model.performance import drawdown, metrics, to_weekly


def test_weekly_returns_compound_daily_returns():
    dates = pd.bdate_range("2024-01-01", periods=5)  # Monday to Friday
    weekly = to_weekly(pd.Series(0.01, index=dates))
    assert weekly.iloc[0] == pytest.approx(1.01 ** 5 - 1)


def test_max_drawdown():
    dates = pd.bdate_range("2024-01-01", periods=3)
    r = pd.Series([0.10, -0.50, 0.20], index=dates)
    stats = metrics(r, pd.Series(0.0, index=dates))
    assert stats["max_drawdown"] == pytest.approx(-0.50)


def test_a_fall_on_the_first_day_counts_in_the_drawdown():
    """D50: the starting value of 1 is a peak. Wealth 0.90, 0.945, 0.9261: drawdowns -10%, -5.5% and -7.39%,
    so the maximum drawdown is -10% (measured from the second day it would be -2%)."""
    dates = pd.bdate_range("2024-01-01", periods=3)
    r = pd.Series([-0.10, 0.05, -0.02], index=dates)
    assert drawdown(r).tolist() == pytest.approx([-0.10, -0.055, 0.9 * 1.05 * 0.98 - 1], rel=1e-12)
    assert metrics(r, pd.Series(0.0, index=dates))["max_drawdown"] == pytest.approx(-0.10, rel=1e-12)


def test_the_drawdown_of_a_rise_on_the_first_day_starts_at_zero():
    r = pd.Series([0.10, -0.05], index=pd.bdate_range("2024-01-01", periods=2))
    assert drawdown(r).tolist() == pytest.approx([0.0, 0.95 - 1], rel=1e-12, abs=1e-15)
