"""The model analysis: how the current selection at its target weights would have behaved (docs/tool_design.md, section 7).

    backtest      backtest engine (weights drift between rebalance dates)
    performance   return statistics
    risk          regression, VaR/ES, VaR backtest, risk contribution, scenarios
    analysis      the stage of notebook 04: backtest, benchmarks, performance, real returns
    risk_stage    the stage of notebook 05: correlation, real-rate sensitivity, VaR, stress, scenarios

The logic is moved unchanged from notebooks 04 and 05 of version 1.0; the
constants they held come from config/. The golden tests in tests/test_model.py
show that the results on the frozen baseline are identical.
"""
