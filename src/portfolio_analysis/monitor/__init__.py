"""The thesis monitor (docs/tool_design.md, D45 and D46).

- theses.py    reads config/theses.yaml and checks its content
- recorded.py  the date each thesis version and review was first committed (Git)
- signals.py   the eleven signals at calendar month-ends
- evaluate.py  the criteria and the status of each thesis
- stage.py     the monitor stage of `portfolio run` (data/processed/monitor/)

The monitor reports; it never calls a thesis wrong and never gives a buy or sell
signal. Every output is a level, a return or a correlation, never an amount.
"""
