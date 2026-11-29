-- no return is dated before the backtest start
SELECT r.date, r.ticker
FROM returns AS r
CROSS JOIN params AS p
WHERE r.date < p.backtest_start
ORDER BY r.date, r.ticker
