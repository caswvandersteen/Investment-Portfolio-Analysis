"""The calculation of the what-if lab (D47, build step L1).

    proposal   the weights Cas proposes, in hundredths of a percent, turned into
               a portfolio version in memory and checked like `portfolio check`
    basis      the stored market data and model tables of the latest `portfolio run`
    calculate  the tested model and risk functions on that market data, and the
               own scenario from the factor betas of the pies
    compare    the current version and the what-if side by side, with their difference

Nothing here writes a file: a what-if exists in memory only, and a real change
is a new version in config/portfolio.yaml, typed by hand with its reason. The
results are a backtest of a selection made knowing the period.
"""
