-- gold: one return per ticker per calendar month, chained from the daily returns
-- SUM(LN(1 + r)) and EXP chain the days: the product of (1 + r) written as a sum
-- a month counts only when the ticker has a return on every date in the data.
-- The first month never counts, because the data may start after its first day
CREATE OR REPLACE TABLE workspace.portfolio.gold_monthly_returns AS
WITH calendar AS (
    SELECT LAST_DAY(date) AS month_end, COUNT(DISTINCT date) AS n_calendar_days
    FROM workspace.portfolio.silver_returns
    GROUP BY LAST_DAY(date)
),
first_month AS (
    SELECT MIN(month_end) AS first_month_end FROM calendar
),
monthly AS (
    SELECT ticker, LAST_DAY(date) AS month_end, COUNT(*) AS n_days,
           EXP(SUM(LN(1 + return_eur))) - 1 AS chained_return
    FROM workspace.portfolio.silver_returns
    GROUP BY ticker, LAST_DAY(date)
)
SELECT m.ticker, m.month_end, m.n_days, c.n_calendar_days,
       m.n_days = c.n_calendar_days AND m.month_end > f.first_month_end AS is_complete,
       CASE WHEN m.n_days = c.n_calendar_days AND m.month_end > f.first_month_end
            THEN m.chained_return END AS return_eur
FROM monthly AS m
JOIN calendar AS c ON c.month_end = m.month_end
CROSS JOIN first_month AS f;
