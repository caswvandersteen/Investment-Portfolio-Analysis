-- three data-quality checks of src/portfolio_analysis/sql/market/ on the silver table
-- each view returns the rows that break a rule: no rows means the check passes

-- check 01: every (date, ticker) has at most one return
CREATE OR REPLACE VIEW workspace.portfolio.check_01_returns_unique AS
SELECT date, ticker, COUNT(*) AS n_rows
FROM workspace.portfolio.silver_returns
GROUP BY date, ticker
HAVING COUNT(*) > 1
ORDER BY date, ticker;

-- check 03: a proxy return is only used before the first return of the instrument itself
CREATE OR REPLACE VIEW workspace.portfolio.check_03_proxy_only_before_actual AS
WITH first_actual AS (
    SELECT ticker, MIN(date) AS first_actual_date
    FROM workspace.portfolio.silver_returns
    WHERE source = 'actual'
    GROUP BY ticker
)
SELECT r.date, r.ticker, f.first_actual_date
FROM workspace.portfolio.silver_returns AS r
JOIN first_actual AS f ON r.ticker = f.ticker
WHERE r.source = 'proxy' AND r.date >= f.first_actual_date
ORDER BY r.ticker, r.date;

-- check 05: every instrument has returns, and a return on the last date of the data
CREATE OR REPLACE VIEW workspace.portfolio.check_05_every_instrument_has_returns AS
WITH last_day_of_data AS (
    SELECT MAX(date) AS last_date FROM workspace.portfolio.silver_returns
)
SELECT i.ticker, COUNT(r.date) AS n_returns, MAX(r.date) AS last_return_date, l.last_date
FROM workspace.portfolio.silver_instruments AS i
CROSS JOIN last_day_of_data AS l
LEFT JOIN workspace.portfolio.silver_returns AS r ON r.ticker = i.ticker
GROUP BY i.ticker, l.last_date
HAVING COUNT(r.date) = 0 OR MAX(r.date) < l.last_date
ORDER BY i.ticker;

-- the number of rows that break each rule
SELECT '01_returns_unique' AS check_name, COUNT(*) AS n_violations FROM workspace.portfolio.check_01_returns_unique
UNION ALL
SELECT '03_proxy_only_before_actual', COUNT(*) FROM workspace.portfolio.check_03_proxy_only_before_actual
UNION ALL
SELECT '05_every_instrument_has_returns', COUNT(*) FROM workspace.portfolio.check_05_every_instrument_has_returns
ORDER BY check_name;
