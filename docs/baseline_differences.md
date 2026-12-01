# Differences between version 1.0 and version 2 of the analysis

Version 1.0 of the analysis ran in six notebooks. Version 2 runs the same
calculations in the package (`portfolio run`). On the same data it gives the
same results exactly: the golden tests prove it for every table of the
notebooks and for the 18 Power BI tables, from the raw downloads of the
baseline frozen on 29 November 2026.

The figures of version 2 still differ from those of version 1.0, for three
reasons that were decided before the analysis was run on them. This document
shows each effect separately (D28 in `docs/tool_design.md`). It contains
returns, percentages and ratios only.

## Method

The same analysis runs in four states, and each state changes one thing:

| State | Raw download | Price corrections | HICP |
|---|---|---|---|
| S0 | baseline (prices up to 27 November 2026) | as in the baseline | ECB, up to December 2025 |
| S1 | baseline | current: two more corrections | ECB, up to December 2025 |
| S2 | 1 December 2026 (`20261201-2223`) | current | ECB, up to December 2025 |
| S3 | 1 December 2026 | current | Eurostat, up to October 2026 |

S0 is equal to the baseline, exactly. S3 is the first run of version 2: these
are the figures that Power BI and the notebooks now show. The differences are:

- **S1 − S0:** the price corrections;
- **S2 − S1:** the new download;
- **S3 − S2:** the new HICP.

The script `scripts/explain_differences.py` produces the tables in the
appendix. It needs the private baseline and the raw download.

## Summary

| Figure | Version 1.0 (S0) | Version 2 (S3) | Corrections | New download | HICP |
|---|---|---|---|---|---|
| Portfolio, annualised return | 20.50% | 20.82% | 0.00 | +0.32 | 0.00 |
| Portfolio, volatility | 17.17% | 17.11% | −0.06 | 0.00 | 0.00 |
| Portfolio, Sharpe ratio | 1.105 | 1.124 | +0.003 | +0.016 | 0.000 |
| Main benchmark, annualised return | 12.22% | 12.54% | 0.00 | +0.32 | 0.00 |
| Portfolio, maximum drawdown | −35.32% | −35.32% | 0.00 | 0.00 | 0.00 |
| Portfolio, real return | 18.28% | 17.48% | 0.00 | 0.00 | −0.80 |
| Main benchmark, real return | 7.91% | 9.55% | 0.00 | 0.00 | +1.63 |
| Portfolio, real return 2023–now | 22.28% | 19.73% | 0.00 | 0.00 | −2.55 |
| Main benchmark, real return 2023–now | 8.25% | 11.55% | 0.00 | 0.00 | +3.30 |
| Inflation (HICP), a year | 3.18% | 3.37% | 0.00 | 0.00 | +0.19 |
| 99% one-day VaR, historical, full period | 2.96% | 2.96% | 0.00 | 0.00 | 0.00 |
| 99% one-day ES, historical, full period | 4.74% | 4.71% | −0.03 | 0.00 | 0.00 |
| Correlation of block A with block B | 0.630 | 0.629 | −0.001 | 0.000 | 0.000 |
| EWMA volatility for the next trading day | 25.19% | 24.53% | 0.00 | −0.66 | 0.00 |

The three effect columns are in percentage points, except for the Sharpe ratio
and the correlation. The portfolio is the monthly rebalanced backtest.

## 1. The price corrections (S1 − S0)

In build step 2, two bad prints from March 2020 were dropped. Each was checked
against a third source, and the reasons are in
`data/reference/price_overrides.csv`:

- INDO.PA on 13 March 2020, the price series of LYXI (the same fund on
  another exchange);
- IKSA.L on 16 March 2020, the price series of IUSS (the same fund on another
  exchange).

The dropped price is carried forward from the day before. The return over the
corrected days is therefore unchanged; only its split over the days changes.
Only the returns of LYXI and IUSS on those days change, both in the
Multipolaire Wereldorde pie.

- Returns over longer periods do not change (0.00 pp).
- Measures built on daily returns change a little:
  - the volatility of the portfolio is −0.06 pp, and −0.15 pp in 2019–2021;
  - the volatility of Multipolaire Wereldorde is −0.51 pp;
  - the 99% one-day ES is −0.03 pp;
  - the correlation of the blocks in 2019–2021 is −0.003;
  - the effective USD exposure is +0.003;
  - the risk contribution of Multipolaire Wereldorde is +0.08 pp.
- The VaR backtest counts one more exceedance for the historical and the normal
  250-day VaR (30 instead of 29, and 43 instead of 42).

## 2. The new download (S2 − S1)

The download of 1 December 2026 differs from the baseline download in two ways.

**Two more trading days: 30 November and 1 December 2026.**

| Series | 30 November | 1 December |
|---|---|---|
| Portfolio | +1.40% | +0.94% |
| Main benchmark | +1.11% | +1.31% |
| AI Boom | +3.31% | +2.25% |

Two strong days raise the annualised returns:
- the portfolio and the main benchmark by +0.32 pp each, and MSCI World by
  +0.26 pp;
- in 2023–now, the portfolio by +0.66 pp and the benchmark by +0.65 pp.

The largest change is in the AI Boom pie: +3.06 pp. Its figures are compared
with its benchmark from September 2024 only, when the AI benchmark starts. Over
that short period, two days weigh heavily. The EWMA volatility for the next
trading day is −0.66 pp, and the VaR for the next day is about −0.1 pp, because
the latest days count most in these measures.

**History revised by Yahoo.** Yahoo rescales its adjusted closing prices after
every dividend. Over the 2045 days that both downloads contain, 56,220 daily
returns of 39 instruments differ. The largest difference is 0.0000012 (0.00012
percentage points). The two causes are not separated because this one is
negligible.

## 3. The HICP from Eurostat (S3 − S2)

The ECB stopped its HICP series in February 2026. Version 2 therefore takes the
HICP from Eurostat (D23).

**The source alone has almost no effect.** Between December 2018 and December
2025, 82 of the 85 months are equal. The largest difference is 0.02 index
points, and the effect on the real returns is about −0.003 pp. These figures
come from the independent review of step 4a.

**The longer series moves the real returns.** The real returns now run to
October 2026 instead of December 2025. The euro-area HICP rose 4.1% from
December 2025 to October 2026 (4.0% year on year in October). As a result,
average inflation rises from 3.18% to 3.37% a year.

| Series | Nominal, to Dec 2025 | Nominal, to Oct 2026 | Real, to Dec 2025 | Real, to Oct 2026 | Change |
|---|---|---|---|---|---|
| Portfolio (monthly rebalanced) | 22.04% | 21.45% | 18.28% | 17.48% | −0.80 pp |
| Portfolio (buy-and-hold) | 22.14% | 21.19% | 18.38% | 17.23% | −1.15 pp |
| Main benchmark (monthly) | 11.34% | 13.24% | 7.91% | 9.55% | +1.63 pp |
| MSCI World (IWDA) | 14.50% | 15.03% | 10.97% | 11.28% | +0.31 pp |
| Cash (EUR STR) | 1.07% | 1.18% | −2.04% | −2.12% | −0.08 pp |

The change is not caused by the method. It comes from the ten extra months:
- the portfolio grew more slowly in January to October 2026 than its average
  since 2019;
- the main benchmark, 35% of which is commodities, grew faster than its
  average.

The same ten months weigh more heavily in the sub-period 2023–now. It is
shorter, so its real returns move most:

| Series | Real 2023–now, to Dec 2025 | Real 2023–now, to Oct 2026 | Change |
|---|---|---|---|
| Portfolio (monthly rebalanced) | 22.28% | 19.73% | −2.55 pp |
| Portfolio (buy-and-hold) | 22.37% | 19.10% | −3.27 pp |
| Main benchmark (monthly) | 8.25% | 11.55% | +3.30 pp |
| MSCI World (IWDA) | 14.80% | 14.60% | −0.20 pp |
| Cash (EUR STR) | 0.65% | −0.10% | −0.75 pp |

Inflation in 2023–now rises from 2.43% to 2.99% a year. The real returns of
2019–2021 and 2022 do not change, because both periods end before December
2025.

Apart from the real returns, no figure depends on the HICP: all other
differences in S3 − S2 are zero.

## What did not change

These figures are the same in all four states:
- the maximum drawdowns;
- the stress results (Covid crash, rate shock 2022);
- every figure measured over 2022 alone (the 2022 check of the factor model
  does change a little, because its betas are estimated over the whole
  period);
- the Taiwan shock in local currency.

## Limitations

- The new download (S2 − S1) combines the two extra days with the revisions by
  Yahoo. Their effects are not separated, because the revisions are smaller than
  0.0000012 per day.
- The download was made at 22:23 Amsterdam time on 1 December 2026, after the
  US close at 22:00. For the live measurement the tool waits until 22:30,
  because Yahoo can still adjust closing prices shortly after the close. A
  later download may show slightly different closes for 1 December, and these
  are the prices of one of the two extra days.
- This record compares the baseline with the download of 1 December 2026. Later
  runs differ through later data. That is expected, and it is not recorded here.
- All figures come from the backtest of today's selection. The backtest applies
  that selection to the past (look-ahead bias). The live record since 31 October
  2026 is in `docs/live/`, and it is never combined with the backtest into one
  series.

## Appendix: the full comparison

The output of `python scripts/explain_differences.py 20261201-2223`. Figures are
in percent, and the differences in percentage points. Sharpe ratios,
information ratios, beta, correlations and the USD exposure are shown as
numbers, and the VaR backtest as a count of days.

Backtest end: S0/S1 2026-11-27, S2/S3 2026-12-01; HICP last month: S0-S2 2025-12, S3 2026-10

### Daily returns on common days (S1 against S3)

2045 common days, 63 instruments; returns that differ by more than 1e-12: 56220 in 39 instruments; largest difference 1.15e-06

| instrument | largest difference | days changed |
|---|---|---|
| EOG | 1.15e-06 | 1723 |
| FNV | 1.09e-06 | 1617 |
| SYK | 1.07e-06 | 1660 |
| CB | 1.00e-06 | 1634 |
| CSU | 9.85e-07 | 1698 |
| GRID | 9.76e-07 | 789 |
| MCO | 9.67e-07 | 1669 |
| MSFT | 9.65e-07 | 1672 |
| TSM | 9.62e-07 | 1668 |
| BWXT | 9.16e-07 | 1613 |

### Performance 2019-now

| item | S0 | S1 | S2 | S3 | S1-S0 | S2-S1 | S3-S2 | S3-S0 |
|---|---|---|---|---|---|---|---|---|
| Portfolio (monthly rebalanced): ann_return | 20.50% | 20.50% | 20.82% | 20.82% | +0.00 | +0.32 | +0.00 | +0.32 |
| Portfolio (monthly rebalanced): ann_vol | 17.17% | 17.11% | 17.11% | 17.11% | -0.06 | +0.00 | +0.00 | -0.06 |
| Portfolio (monthly rebalanced): sharpe | 1.105 | 1.108 | 1.124 | 1.124 | +0.003 | +0.016 | +0.000 | +0.019 |
| Portfolio (monthly rebalanced): max_drawdown | -35.32% | -35.32% | -35.32% | -35.32% | -0.00 | -0.00 | +0.00 | -0.00 |
| Portfolio (buy-and-hold): ann_return | 20.07% | 20.07% | 20.42% | 20.42% | +0.00 | +0.34 | +0.00 | +0.34 |
| Portfolio (buy-and-hold): ann_vol | 17.38% | 17.33% | 17.33% | 17.33% | -0.06 | +0.00 | +0.00 | -0.06 |
| Portfolio (buy-and-hold): sharpe | 1.073 | 1.076 | 1.092 | 1.092 | +0.003 | +0.016 | +0.000 | +0.019 |
| Portfolio (buy-and-hold): max_drawdown | -34.65% | -34.65% | -34.65% | -34.65% | +0.00 | -0.00 | +0.00 | -0.00 |
| Main benchmark (monthly): ann_return | 12.22% | 12.22% | 12.54% | 12.54% | +0.00 | +0.32 | +0.00 | +0.32 |
| Main benchmark (monthly): ann_vol | 13.93% | 13.93% | 13.94% | 13.94% | +0.00 | +0.01 | +0.00 | +0.01 |
| Main benchmark (monthly): sharpe | 0.814 | 0.814 | 0.834 | 0.834 | +0.000 | +0.020 | +0.000 | +0.020 |
| Main benchmark (monthly): max_drawdown | -28.62% | -28.62% | -28.62% | -28.62% | +0.00 | +0.00 | +0.00 | +0.00 |
| MSCI World (IWDA): ann_return | 14.20% | 14.20% | 14.46% | 14.46% | +0.00 | +0.26 | +0.00 | +0.26 |
| MSCI World (IWDA): ann_vol | 16.66% | 16.66% | 16.66% | 16.66% | +0.00 | -0.00 | +0.00 | -0.00 |
| MSCI World (IWDA): sharpe | 0.811 | 0.811 | 0.825 | 0.825 | +0.000 | +0.014 | +0.000 | +0.014 |
| MSCI World (IWDA): max_drawdown | -33.97% | -33.97% | -33.97% | -33.97% | +0.00 | +0.00 | +0.00 | +0.00 |
| Portfolio (monthly rebalanced): beta | 1.000 | 0.998 | 0.998 | 0.998 | -0.003 | -0.000 | +0.000 | -0.003 |
| Portfolio (monthly rebalanced): tracking_error | 10.03% | 9.97% | 9.97% | 9.97% | -0.06 | -0.00 | +0.00 | -0.06 |
| Portfolio (monthly rebalanced): information_ratio | 0.761 | 0.764 | 0.763 | 0.763 | +0.003 | -0.001 | +0.000 | +0.002 |

### Sub-periods

| item | S0 | S1 | S2 | S3 | S1-S0 | S2-S1 | S3-S2 | S3-S0 |
|---|---|---|---|---|---|---|---|---|
| Portfolio 2019-2021: ann_return | 28.48% | 28.48% | 28.48% | 28.48% | +0.00 | -0.00 | +0.00 | -0.00 |
| Portfolio 2019-2021: ann_vol | 19.67% | 19.53% | 19.53% | 19.53% | -0.15 | +0.00 | +0.00 | -0.15 |
| Portfolio 2019-2021: sharpe | 1.401 | 1.410 | 1.410 | 1.410 | +0.009 | -0.000 | +0.000 | +0.009 |
| Benchmark 2019-2021: ann_return | 16.16% | 16.16% | 16.16% | 16.16% | +0.00 | +0.00 | +0.00 | +0.00 |
| Benchmark 2019-2021: ann_vol | 15.77% | 15.77% | 15.77% | 15.77% | +0.00 | +0.00 | +0.00 | +0.00 |
| Benchmark 2019-2021: sharpe | 1.064 | 1.064 | 1.064 | 1.064 | +0.000 | +0.000 | +0.000 | +0.000 |
| Portfolio 2022: ann_return | -4.93% | -4.93% | -4.93% | -4.93% | +0.00 | -0.00 | +0.00 | -0.00 |
| Portfolio 2022: ann_vol | 20.26% | 20.26% | 20.26% | 20.26% | +0.00 | +0.00 | +0.00 | +0.00 |
| Portfolio 2022: sharpe | -0.148 | -0.148 | -0.148 | -0.148 | +0.000 | -0.000 | +0.000 | -0.000 |
| Benchmark 2022: ann_return | -1.78% | -1.78% | -1.78% | -1.78% | +0.00 | +0.00 | +0.00 | +0.00 |
| Benchmark 2022: ann_vol | 16.42% | 16.42% | 16.42% | 16.42% | +0.00 | +0.00 | +0.00 | +0.00 |
| Benchmark 2022: sharpe | -0.027 | -0.027 | -0.027 | -0.027 | +0.000 | +0.000 | +0.000 | +0.000 |
| Portfolio 2023-now: ann_return | 21.87% | 21.87% | 22.53% | 22.53% | +0.00 | +0.66 | +0.00 | +0.66 |
| Portfolio 2023-now: ann_vol | 13.94% | 13.94% | 13.95% | 13.95% | +0.00 | +0.01 | +0.00 | +0.01 |
| Portfolio 2023-now: sharpe | 1.290 | 1.290 | 1.328 | 1.328 | +0.000 | +0.038 | +0.000 | +0.038 |
| Benchmark 2023-now: ann_return | 13.07% | 13.07% | 13.72% | 13.72% | +0.00 | +0.65 | +0.00 | +0.65 |
| Benchmark 2023-now: ann_vol | 11.53% | 11.53% | 11.55% | 11.55% | +0.00 | +0.02 | +0.00 | +0.02 |
| Benchmark 2023-now: sharpe | 0.883 | 0.883 | 0.931 | 0.931 | +0.000 | +0.048 | +0.000 | +0.048 |

### Pies

| item | S0 | S1 | S2 | S3 | S1-S0 | S2-S1 | S3-S2 | S3-S0 |
|---|---|---|---|---|---|---|---|---|
| Kwaliteit: ann_return | 17.80% | 17.80% | 17.67% | 17.67% | +0.00 | -0.13 | +0.00 | -0.13 |
| Kwaliteit: bench_ann_return | 14.13% | 14.13% | 14.28% | 14.28% | +0.00 | +0.14 | +0.00 | +0.14 |
| Kwaliteit: ann_vol | 17.27% | 17.27% | 17.26% | 17.26% | +0.00 | -0.01 | +0.00 | -0.01 |
| Kwaliteit: information_ratio | 0.253 | 0.253 | 0.234 | 0.234 | +0.000 | -0.018 | +0.000 | -0.018 |
| Thematisch: ann_return | 16.57% | 16.57% | 17.38% | 17.38% | +0.00 | +0.80 | +0.00 | +0.80 |
| Thematisch: bench_ann_return | 14.30% | 14.30% | 14.56% | 14.56% | +0.00 | +0.26 | +0.00 | +0.26 |
| Thematisch: ann_vol | 24.83% | 24.83% | 24.86% | 24.86% | +0.00 | +0.03 | +0.00 | +0.03 |
| Thematisch: information_ratio | 0.255 | 0.255 | 0.287 | 0.287 | +0.000 | +0.032 | +0.000 | +0.032 |
| AI Boom: ann_return | 29.38% | 29.38% | 32.44% | 32.44% | +0.00 | +3.06 | +0.00 | +3.06 |
| AI Boom: bench_ann_return | 22.95% | 22.95% | 25.02% | 25.02% | +0.00 | +2.06 | +0.00 | +2.06 |
| AI Boom: ann_vol | 32.16% | 32.16% | 32.21% | 32.21% | +0.00 | +0.04 | +0.00 | +0.04 |
| AI Boom: information_ratio | 0.268 | 0.268 | 0.295 | 0.295 | +0.000 | +0.027 | +0.000 | +0.027 |
| Energie: ann_return | 22.17% | 22.17% | 22.74% | 22.74% | +0.00 | +0.57 | +0.00 | +0.57 |
| Energie: bench_ann_return | 14.32% | 14.32% | 14.81% | 14.81% | +0.00 | +0.49 | +0.00 | +0.49 |
| Energie: ann_vol | 21.78% | 21.78% | 21.79% | 21.79% | +0.00 | +0.01 | +0.00 | +0.01 |
| Energie: information_ratio | 0.311 | 0.311 | 0.313 | 0.313 | +0.000 | +0.002 | +0.000 | +0.002 |
| Mijnbouw: ann_return | 21.20% | 21.20% | 21.49% | 21.49% | +0.00 | +0.29 | +0.00 | +0.29 |
| Mijnbouw: bench_ann_return | 18.00% | 18.00% | 18.33% | 18.33% | +0.00 | +0.33 | +0.00 | +0.33 |
| Mijnbouw: ann_vol | 29.69% | 29.69% | 29.68% | 29.68% | +0.00 | -0.01 | +0.00 | -0.01 |
| Mijnbouw: information_ratio | 0.086 | 0.086 | 0.084 | 0.084 | +0.000 | -0.003 | +0.000 | -0.003 |
| Multipolaire Wereldorde: ann_return | 5.34% | 5.34% | 5.54% | 5.54% | +0.00 | +0.20 | +0.00 | +0.20 |
| Multipolaire Wereldorde: bench_ann_return | 8.56% | 8.56% | 9.19% | 9.19% | +0.00 | +0.63 | +0.00 | +0.63 |
| Multipolaire Wereldorde: ann_vol | 17.05% | 16.53% | 16.53% | 16.53% | -0.51 | -0.00 | +0.00 | -0.52 |
| Multipolaire Wereldorde: information_ratio | -0.348 | -0.364 | -0.403 | -0.403 | -0.016 | -0.038 | +0.000 | -0.054 |

### Real returns

| item | S0 | S1 | S2 | S3 | S1-S0 | S2-S1 | S3-S2 | S3-S0 |
|---|---|---|---|---|---|---|---|---|
| Portfolio (monthly rebalanced): real | 18.28% | 18.28% | 18.28% | 17.48% | +0.00 | -0.00 | -0.80 | -0.80 |
| Portfolio (buy-and-hold): real | 18.38% | 18.38% | 18.38% | 17.23% | +0.00 | +0.00 | -1.15 | -1.15 |
| Main benchmark (monthly): real | 7.91% | 7.91% | 7.91% | 9.55% | +0.00 | +0.00 | +1.63 | +1.63 |
| MSCI World (IWDA): real | 10.97% | 10.97% | 10.97% | 11.28% | +0.00 | +0.00 | +0.31 | +0.31 |
| Cash (€STR): real | -2.04% | -2.04% | -2.04% | -2.12% | +0.00 | +0.00 | -0.08 | -0.08 |
| inflation (HICP) | 3.18% | 3.18% | 3.18% | 3.37% | +0.00 | +0.00 | +0.19 | +0.19 |

### Real returns per sub-period

| item | S0 | S1 | S2 | S3 | S1-S0 | S2-S1 | S3-S2 | S3-S0 |
|---|---|---|---|---|---|---|---|---|
| Portfolio (monthly rebalanced) 2019-2021: real | 26.77% | 26.77% | 26.77% | 26.77% | +0.00 | -0.00 | +0.00 | -0.00 |
| Portfolio (buy-and-hold) 2019-2021: real | 26.94% | 26.94% | 26.94% | 26.94% | +0.00 | -0.00 | +0.00 | -0.00 |
| Main benchmark (monthly) 2019-2021: real | 14.32% | 14.32% | 14.32% | 14.32% | +0.00 | +0.00 | +0.00 | +0.00 |
| MSCI World (IWDA) 2019-2021: real | 19.82% | 19.82% | 19.82% | 19.82% | +0.00 | +0.00 | +0.00 | +0.00 |
| Cash (€STR) 2019-2021: real | -2.50% | -2.50% | -2.50% | -2.50% | +0.00 | +0.00 | +0.00 | +0.00 |
| Portfolio (monthly rebalanced) 2022: real | -13.05% | -13.05% | -13.05% | -13.05% | +0.00 | -0.00 | +0.00 | -0.00 |
| Portfolio (buy-and-hold) 2022: real | -13.08% | -13.08% | -13.08% | -13.08% | -0.00 | -0.00 | +0.00 | -0.00 |
| Main benchmark (monthly) 2022: real | -10.09% | -10.09% | -10.09% | -10.09% | +0.00 | +0.00 | +0.00 | +0.00 |
| MSCI World (IWDA) 2022: real | -20.37% | -20.37% | -20.37% | -20.37% | +0.00 | +0.00 | +0.00 | +0.00 |
| Cash (€STR) 2022: real | -8.43% | -8.43% | -8.43% | -8.43% | +0.00 | +0.00 | +0.00 | +0.00 |
| Portfolio (monthly rebalanced) 2023-now: real | 22.28% | 22.28% | 22.28% | 19.73% | +0.00 | +0.00 | -2.55 | -2.55 |
| Portfolio (buy-and-hold) 2023-now: real | 22.37% | 22.37% | 22.37% | 19.10% | +0.00 | +0.00 | -3.27 | -3.27 |
| Main benchmark (monthly) 2023-now: real | 8.25% | 8.25% | 8.25% | 11.55% | +0.00 | +0.00 | +3.30 | +3.30 |
| MSCI World (IWDA) 2023-now: real | 14.80% | 14.80% | 14.80% | 14.60% | +0.00 | +0.00 | -0.20 | -0.20 |
| Cash (€STR) 2023-now: real | 0.65% | 0.65% | 0.65% | -0.10% | +0.00 | +0.00 | -0.75 | -0.75 |
| inflation (HICP) 2019-2021 | 1.99% | 1.99% | 1.99% | 1.99% | +0.00 | +0.00 | +0.00 | +0.00 |
| inflation (HICP) 2022 | 9.20% | 9.20% | 9.20% | 9.20% | +0.00 | +0.00 | +0.00 | +0.00 |
| inflation (HICP) 2023-now | 2.43% | 2.43% | 2.43% | 2.99% | +0.00 | +0.00 | +0.56 | +0.56 |

### VaR and ES

| item | S0 | S1 | S2 | S3 | S1-S0 | S2-S1 | S3-S2 | S3-S0 |
|---|---|---|---|---|---|---|---|---|
| full period 99% Historical: VaR 1d | 2.96% | 2.96% | 2.96% | 2.96% | +0.00 | -0.00 | +0.00 | -0.00 |
| full period 99% Historical: ES 1d | 4.74% | 4.71% | 4.71% | 4.71% | -0.03 | +0.00 | +0.00 | -0.03 |
| full period 99% Historical: VaR 1m | 12.97% | 12.97% | 12.97% | 12.97% | +0.00 | -0.00 | +0.00 | -0.00 |
| full period 99% Parametric (normal): VaR 1d | 2.44% | 2.43% | 2.43% | 2.43% | -0.01 | -0.00 | +0.00 | -0.01 |
| full period 99% Parametric (normal): ES 1d | 2.80% | 2.79% | 2.79% | 2.79% | -0.01 | -0.00 | +0.00 | -0.01 |
| full period 99% Parametric (normal): VaR 1m | 9.85% | 9.81% | 9.79% | 9.79% | -0.04 | -0.02 | +0.00 | -0.06 |
| full period 99% Monte Carlo (normal): VaR 1d | 2.43% | 2.42% | 2.42% | 2.42% | -0.01 | +0.00 | +0.00 | -0.01 |
| full period 99% Monte Carlo (normal): ES 1d | 2.78% | 2.78% | 2.78% | 2.78% | -0.00 | -0.00 | +0.00 | -0.01 |
| full period 99% Monte Carlo (normal): VaR 1m | 9.35% | 9.32% | 9.26% | 9.26% | -0.03 | -0.07 | +0.00 | -0.09 |
| last 2 years 99% Historical: VaR 1d | 2.33% | 2.33% | 2.33% | 2.33% | +0.00 | +0.00 | +0.00 | +0.00 |
| last 2 years 99% Historical: ES 1d | 4.04% | 4.04% | 4.04% | 4.04% | +0.00 | +0.00 | +0.00 | +0.00 |
| last 2 years 99% Historical: VaR 1m | 10.17% | 10.17% | 10.17% | 10.17% | +0.00 | +0.00 | +0.00 | +0.00 |
| last 2 years 99% Parametric (normal): VaR 1d | 2.20% | 2.20% | 2.19% | 2.19% | +0.00 | -0.00 | +0.00 | -0.00 |
| last 2 years 99% Parametric (normal): ES 1d | 2.52% | 2.52% | 2.52% | 2.52% | +0.00 | -0.00 | +0.00 | -0.00 |
| last 2 years 99% Parametric (normal): VaR 1m | 9.12% | 9.12% | 9.02% | 9.02% | +0.00 | -0.10 | +0.00 | -0.10 |
| last 2 years 99% Monte Carlo (normal): VaR 1d | 2.18% | 2.18% | 2.20% | 2.20% | +0.00 | +0.01 | +0.00 | +0.01 |
| last 2 years 99% Monte Carlo (normal): ES 1d | 2.50% | 2.50% | 2.51% | 2.51% | +0.00 | +0.00 | +0.00 | +0.00 |
| last 2 years 99% Monte Carlo (normal): VaR 1m | 8.83% | 8.83% | 8.76% | 8.76% | +0.00 | -0.07 | +0.00 | -0.07 |

### VaR backtest

| item | S0 | S1 | S2 | S3 | S1-S0 | S2-S1 | S3-S2 | S3-S0 |
|---|---|---|---|---|---|---|---|---|
| Historical (250d): exceedances | 29 | 30 | 30 | 30 | +1 | +0 | +0 | +1 |
| Historical (250d): days | 1793 | 1793 | 1795 | 1795 | +0 | +2 | +0 | +2 |
| Normal (250d): exceedances | 42 | 43 | 43 | 43 | +1 | +0 | +0 | +1 |
| Normal (250d): days | 1793 | 1793 | 1795 | 1795 | +0 | +2 | +0 | +2 |
| EWMA (normal): exceedances | 40 | 40 | 40 | 40 | +0 | +0 | +0 | +0 |
| EWMA (normal): days | 1793 | 1793 | 1795 | 1795 | +0 | +2 | +0 | +2 |
| Filtered historical (250d): exceedances | 20 | 20 | 20 | 20 | +0 | +0 | +0 | +0 |
| Filtered historical (250d): days | 1793 | 1793 | 1795 | 1795 | +0 | +2 | +0 | +2 |

### Correlation

| item | S0 | S1 | S2 | S3 | S1-S0 | S2-S1 | S3-S2 | S3-S0 |
|---|---|---|---|---|---|---|---|---|
| block A with block B, full period | 0.630 | 0.629 | 0.629 | 0.629 | -0.001 | +0.000 | +0.000 | -0.001 |
| block A with block B, 2019-2021 | 0.766 | 0.763 | 0.763 | 0.763 | -0.003 | +0.000 | +0.000 | -0.003 |
| block A with block B, 2022 | 0.450 | 0.450 | 0.450 | 0.450 | +0.000 | +0.000 | +0.000 | +0.000 |
| block A with block B, 2023-now | 0.575 | 0.575 | 0.577 | 0.577 | +0.000 | +0.001 | +0.000 | +0.001 |

### Risk contribution

| item | S0 | S1 | S2 | S3 | S1-S0 | S2-S1 | S3-S2 | S3-S0 |
|---|---|---|---|---|---|---|---|---|
| Kwaliteit, full period | 22.53% | 22.49% | 22.42% | 22.42% | -0.04 | -0.07 | +0.00 | -0.10 |
| Thematisch, full period | 15.36% | 15.35% | 15.39% | 15.39% | -0.01 | +0.03 | +0.00 | +0.02 |
| AI Boom, full period | 11.69% | 11.66% | 11.68% | 11.68% | -0.03 | +0.02 | +0.00 | -0.01 |
| Energie, full period | 17.15% | 17.14% | 17.17% | 17.17% | -0.00 | +0.02 | +0.00 | +0.02 |
| Mijnbouw, full period | 22.88% | 22.88% | 22.86% | 22.86% | -0.00 | -0.02 | +0.00 | -0.02 |
| Multipolaire Wereldorde, full period | 10.40% | 10.48% | 10.48% | 10.48% | +0.08 | +0.00 | +0.00 | +0.08 |

### Stress

| item | S0 | S1 | S2 | S3 | S1-S0 | S2-S1 | S3-S2 | S3-S0 |
|---|---|---|---|---|---|---|---|---|
| Portfolio: Covid crash (2020-02-19 to 2020-03-23) | -35.32% | -35.32% | -35.32% | -35.32% | -0.00 | -0.00 | +0.00 | -0.00 |
| Portfolio: Rate shock 2022 (2022-01-03 to 2022-10-12) | -7.40% | -7.40% | -7.40% | -7.40% | +0.00 | +0.00 | +0.00 | +0.00 |
| Main benchmark: Covid crash (2020-02-19 to 2020-03-23) | -28.62% | -28.62% | -28.62% | -28.62% | +0.00 | +0.00 | +0.00 | +0.00 |
| Main benchmark: Rate shock 2022 (2022-01-03 to 2022-10-12) | 1.86% | 1.86% | 1.86% | 1.86% | +0.00 | +0.00 | +0.00 | +0.00 |

### Scenarios

| item | S0 | S1 | S2 | S3 | S1-S0 | S2-S1 | S3-S2 | S3-S0 |
|---|---|---|---|---|---|---|---|---|
| Portfolio: Repression and inflation | 3.51% | 3.50% | 3.48% | 3.48% | -0.01 | -0.03 | +0.00 | -0.03 |
| Portfolio: Market discipline (high real rates) | -14.19% | -14.24% | -14.20% | -14.20% | -0.04 | +0.04 | +0.00 | -0.01 |
| Portfolio: Productivity boom | 25.84% | 25.88% | 25.91% | 25.91% | +0.04 | +0.03 | +0.00 | +0.08 |
| Portfolio: Deflationary crisis | -30.82% | -30.82% | -30.86% | -30.86% | +0.00 | -0.04 | +0.00 | -0.04 |
| Portfolio: Stagflationary energy shock | -9.47% | -9.52% | -9.46% | -9.46% | -0.05 | +0.06 | +0.00 | +0.00 |

### Taiwan

| item | S0 | S1 | S2 | S3 | S1-S0 | S2-S1 | S3-S2 | S3-S0 |
|---|---|---|---|---|---|---|---|---|
| Block A: Invasion | -8.66% | -8.66% | -8.66% | -8.66% | +0.00 | +0.00 | +0.00 | +0.00 |
| Block B: Invasion | -2.10% | -2.10% | -2.10% | -2.10% | +0.00 | +0.00 | +0.00 | +0.00 |
| Portfolio (local currency): Invasion | -10.76% | -10.76% | -10.76% | -10.76% | +0.00 | +0.00 | +0.00 | +0.00 |
| Portfolio incl. USD +5%: Invasion | -7.37% | -7.35% | -7.35% | -7.35% | +0.01 | +0.00 | +0.00 | +0.02 |

### Currency

| item | S0 | S1 | S2 | S3 | S1-S0 | S2-S1 | S3-S2 | S3-S0 |
|---|---|---|---|---|---|---|---|---|
| Effective USD exposure | 0.679 | 0.682 | 0.683 | 0.683 | +0.003 | +0.001 | +0.000 | +0.004 |

### Risk now

| item | S0 | S1 | S2 | S3 | S1-S0 | S2-S1 | S3-S2 | S3-S0 |
|---|---|---|---|---|---|---|---|---|
| EWMA volatility for the next trading day | 25.19% | 25.19% | 24.53% | 24.53% | +0.00 | -0.66 | +0.00 | -0.66 |
| 99% VaR next day: Historical (full period) | 2.96% | 2.96% | 2.96% | 2.96% | +0.00 | -0.00 | +0.00 | -0.00 |
| 99% VaR next day: Historical (last 250d) | 2.00% | 2.00% | 2.00% | 2.00% | +0.00 | +0.00 | +0.00 | +0.00 |
| 99% VaR next day: EWMA (normal) | 3.69% | 3.69% | 3.60% | 3.60% | +0.00 | -0.10 | +0.00 | -0.10 |
| 99% VaR next day: Filtered historical | 4.08% | 4.08% | 3.97% | 3.97% | +0.00 | -0.11 | +0.00 | -0.11 |
