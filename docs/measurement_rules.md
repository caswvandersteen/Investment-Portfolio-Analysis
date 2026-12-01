# Live measurement rules

Version 1.2 · 30 November 2026; it adds the definition of the return of a pie
(section 4) and applies from the measurement date of 31 December 2026
(section 8). Version 1.1 was fixed on 29 November 2026, before the first
measurement date (30 November 2026), and applies to that date. Version 1.0 was
fixed on 27 November 2026.

These rules are fixed **before** any live result is known, so that the method
cannot be chosen afterwards to make the results look better. The commit date of
this file on GitHub is the record of that. Changes are only allowed under the
rules in section 8.

## 1. Scope

- **Inception of the live record:** 31 October 2026. Everything before that date
  is a backtest of the current selection and is reported separately (see
  section 7).
- **Frequency:** monthly, on every calendar month-end (the *measurement date*).
- **Currency:** all results in EUR.

## 2. Data and valuation

- **Broker:** Trading 212. The full account history is not used: it contains
  the restructuring from about 145 to 55 positions before inception.
- **Opening positions:** the number of shares per position on 31 October 2026.
  They are derived once from a snapshot of the quantities, minus the net
  purchases between 1 November 2026 and the snapshot time taken from the
  broker export. The snapshot was taken on 27 November 2026 after the US close
  (`quantities_20261127.xlsx`). It is stored with its date and is not changed
  afterwards.
- **Transactions from 1 November 2026** come from the Trading 212 export:
  buys, sells, deposits, withdrawals, dividends, interest on cash, fees and
  taxes.
- **Cash** in the account is part of the portfolio. Uninvested deposits count
  as cash at 0% return until invested; interest on cash counts as income.
- **Opening cash:** the cash on 31 October 2026 is derived in the same way as
  the opening positions: the cash recorded on the first measurement date
  (inside and outside the pies) minus the net cash effect of all transactions
  between 1 November 2026 and that date. As a consequence, the cash comparison
  of the first measurement date agrees by construction; the first independent
  cash comparison is on the second measurement date.
- **Prices:** closing price in the listing currency on the last trading day on
  or before the valuation date (Yahoo Finance, with the same jump and spike
  checks as notebook `02` in version 1.0: a daily return above 40% is flagged,
  and a daily return above 15% followed by an opposite move that undoes more
  than half of it is flagged as a possible spike).
- **Exchange rates:** ECB reference rate of the last ECB business day on or
  before the valuation date. The difference in timing with US closing prices is
  a known source of noise.
- **Valuation:** reconstructed positions × closing price × ECB rate, on every
  trading day.
- **Reconciliation:** on every measurement date, between 22:30 and 23:00
  Amsterdam time (after the US close), the following values as shown in the
  Trading 212 app are recorded: the total value, the value of each of the six
  pies, the cash inside each pie and the cash outside the pies. The value of a
  pie in the app includes the cash inside that pie.
  - *Total:* the reconstructed total value (positions and cash, both
    reconstructed from the opening position and the broker export) is
    compared with the recorded total.
  - *Per pie:* the broker export does not show in which pie cash is held, so
    the reconstructed value of a pie is its reconstructed positions plus the
    recorded cash inside that pie. The check per pie therefore tests the
    positions; cash is tested in the total.
  - *Cash:* the reconstructed cash is compared with the recorded cash (inside
    and outside the pies), and the difference is reported.

  A difference above **0.5%** in total or **1%** for a pie is investigated
  before results are reported, and the cause is logged. The check per pie
  catches errors that cancel out in the total.

## 3. Return measures

- **Primary measure: time-weighted return (TWR).** Daily returns between
  cash flows, chain-linked:
  `R = (1 + r1)(1 + r2)…(1 + rn) − 1`, where on a day with an external cash
  flow `r = (V_end − CF) / V_start − 1` and the cash flow is assumed to arrive
  at the end of the day. TWR measures the investment decisions and is not
  affected by the size or timing of deposits. It is the only measure compared
  with benchmarks.
- **Secondary measure: money-weighted return (MWR).** The internal rate of
  return on the actual external cash flows and the end value. It measures the
  personal result, including the timing of deposits, and is never compared with
  a benchmark.
- **Net of costs:** returns are measured after broker fees, currency conversion
  costs and withholding taxes, as they actually occurred.
- **External cash flows** are deposits and withdrawals only. Dividends, fees
  and taxes stay inside the portfolio.

## 4. Comparisons on every measurement date

1. **Portfolio versus benchmarks:** the main benchmark (50% IWDA, 35% CMOD,
   15% EIMI, rebalanced monthly) and the look-through benchmark per pie, as
   defined in notebook `04` in version 1.0 and rebalanced monthly: Kwaliteit
   100% IWQU; Thematisch 100% IWDA; AI Boom 100% AIQU; Energie 70% WNRG and
   30% NUCL; Mijnbouw 65% GDX and 35% COPX; Multipolaire Wereldorde 100% EIMI.
   *From the measurement date of 31 December 2026 (version 1.2):* each pie is
   compared with its look-through benchmark on the return of its positions,
   without the cash inside the pie (that cash is only known on measurement
   dates). Daily, `r = (P_t + D_t + T_t) / P_(t-1) − 1`, where `P` is the
   reconstructed value of the pie's positions, `D` the dividends received on
   them and `T` the net cash of their buys (negative) and sells (positive), all
   at the end of the day; chain-linked like the TWR. Version 1.1 did not define
   the return of a pie, so the report of 30 November 2026 has none.
2. **Portfolio versus model portfolio:** the target weights that apply on each
   date (section 8), rebalanced to target at every month-end close, without
   costs. The difference measures
   implementation: deviation from target weights, timing of deposits and costs.
3. **Weight deviation per pie** against the target weight and the bands of the
   DCA rules, copied unchanged from the workbook into `config/portfolio.yaml`.
   The weight of a pie is its reconstructed value (section 2) divided by the
   reconstructed total value.

Known asymmetry: benchmark and model returns are total returns before
withholding tax (Yahoo adjusted close), while the portfolio is measured after
tax and costs. This works slightly against the portfolio and is not corrected.

## 5. Reporting

- Every month is reported, whatever the outcome.
- Returns are reported for the month, year-to-date and since inception.
- **No annualised returns until the live record covers at least 12 months.**
  An annualised figure over a shorter period suggests a precision that does not
  exist.
- Risk measures (volatility, drawdown) are reported from the live data only once
  at least 6 months are available, and always with the number of observations.

## 6. Data and privacy

- Broker exports, the quantity snapshot, the recorded pie values and anything
  else showing amounts (values, deposits, quantities) stay in `data/raw/live/`
  and `output/` and are never committed.
- Only returns, weights and the price list are published.

## 7. Backtest and live record

- The backtest (from 2019) and the live record (from 31 October 2026) are never
  chained into one series. Charts and tables show them separately, with the
  inception date marked.
- Backtest results describe how the current selection *would have behaved*;
  only the live record says something about how the portfolio *is managed*.

## 8. Changes and corrections

- **Data errors** may be corrected afterwards. Every correction is logged in
  `data/reference/live_corrections.csv` with date, measurement date, what
  changed and why, and is only made after checking a third source.
- **Method changes** apply only to measurement dates after the change, never
  to earlier ones. They raise the version number of this file and are
  described below.
- Changes to holdings or target weights are logged as a new version in
  `config/portfolio.yaml`, with the date from which they apply and the reason,
  and committed before the analysis is run on them. Benchmarks are not changed
  because of results.

## Change log

| Version | Date | Change |
|---|---|---|
| 1.0 | 2026-11-27 | First version, before the first measurement date |
| 1.1 | 2026-11-29 | Before the first measurement date. Added how opening cash is derived; the recording time; recording of cash inside each pie; how pie values are reconstructed; the cash comparison. References to notebooks and the workbook replaced by the definitions they contained, or by their new location (no change in method). Snapshot file renamed from `quantities_20261128.xlsx` to `quantities_20261127.xlsx` to match the date it was taken; quantities unchanged, no trades in between (checked against the broker export by the tool). Written while the November result was already partly visible in the app. |
| 1.2 | 2026-11-30 | Defined the return of a pie for the comparison with its look-through benchmark (section 4.1): version 1.1 required the comparison but did not define the return of a pie, and the cash inside a pie is not known at inception. Written after the first measurement date (the pie values in the app were visible, the tool had not computed any live result), so under section 8 it applies from 31 December 2026; the report of 30 November 2026 has no pie returns. Decided by Cas. |
