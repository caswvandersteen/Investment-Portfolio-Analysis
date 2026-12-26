-- the same three checks on a copy with one error built in per check: each must find exactly its own row
CREATE OR REPLACE TABLE workspace.portfolio.silver_returns_broken AS
SELECT date, ticker, return_eur,
       CASE WHEN ticker = 'GRID' AND date = DATE '2026-11-25' THEN 'proxy' ELSE source END AS source  -- breaks check 03
FROM workspace.portfolio.silver_returns
WHERE NOT (ticker = 'EIMI' AND date = DATE '2026-11-30')  -- breaks check 05
UNION ALL
SELECT date, ticker, return_eur, source
FROM workspace.portfolio.silver_returns
WHERE ticker = 'IWDA' AND date = DATE '2026-11-27';  -- breaks check 01

-- check 01: every (date, ticker) has at most one return
CREATE OR REPLACE VIEW workspace.portfolio.check_01_returns_unique_broken AS
SELECT date, ticker, COUNT(*) AS n_rows
FROM workspace.portfolio.silver_returns_broken
GROUP BY date, ticker
HAVING COUNT(*) > 1
ORDER BY date, ticker;

-- check 03: a proxy return is only used before the first return of the instrument itself
CREATE OR REPLACE VIEW workspace.portfolio.check_03_proxy_only_before_actual_broken AS
WITH first_actual AS (
    SELECT ticker, MIN(date) AS first_actual_date
    FROM workspace.portfolio.silver_returns_broken
    WHERE source = 'actual'
    GROUP BY ticker
)
SELECT r.date, r.ticker, f.first_actual_date
FROM workspace.portfolio.silver_returns_broken AS r
JOIN first_actual AS f ON r.ticker = f.ticker
WHERE r.source = 'proxy' AND r.date >= f.first_actual_date
ORDER BY r.ticker, r.date;

-- check 05: every instrument has returns, and a return on the last date of the data
CREATE OR REPLACE VIEW workspace.portfolio.check_05_every_instrument_has_returns_broken AS
WITH last_day_of_data AS (
    SELECT MAX(date) AS last_date FROM workspace.portfolio.silver_returns_broken
)
SELECT i.ticker, COUNT(r.date) AS n_returns, MAX(r.date) AS last_return_date, l.last_date
FROM workspace.portfolio.silver_instruments AS i
CROSS JOIN last_day_of_data AS l
LEFT JOIN workspace.portfolio.silver_returns_broken AS r ON r.ticker = i.ticker
GROUP BY i.ticker, l.last_date
HAVING COUNT(r.date) = 0 OR MAX(r.date) < l.last_date
ORDER BY i.ticker;

-- the number of rows that break each rule
SELECT '01_returns_unique' AS check_name, COUNT(*) AS n_violations FROM workspace.portfolio.check_01_returns_unique_broken
UNION ALL
SELECT '03_proxy_only_before_actual', COUNT(*) FROM workspace.portfolio.check_03_proxy_only_before_actual_broken
UNION ALL
SELECT '05_every_instrument_has_returns', COUNT(*) FROM workspace.portfolio.check_05_every_instrument_has_returns_broken
ORDER BY check_name;
