"""The live measurement of the actual portfolio (docs/measurement_rules.md; docs/tool_design.md, section 6).

    rules     values fixed by the measurement rules
    broker    Trading 212 exports
    inputs    the quantity snapshot and the recorded app values
    measure   positions, cash, valuation, TWR and MWR
    compare   benchmarks, model portfolio, weights per pie, reconciliation
    report    the public monthly report (percentages only)
    run       the stage behind `portfolio live`
"""
