-- every (date, ticker) has at most one return (a guard: fails only if a download has a date twice)
SELECT date, ticker, COUNT(*) AS n_rows
FROM returns
GROUP BY date, ticker
HAVING COUNT(*) > 1
ORDER BY date, ticker
