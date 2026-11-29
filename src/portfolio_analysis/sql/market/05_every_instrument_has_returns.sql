-- every instrument (holding or benchmark) has returns, and a return on the last date of the data
SELECT i.ticker,
       COUNT(r.date) AS n_returns,
       MAX(r.date) AS last_return_date,
       (SELECT MAX(date) FROM returns) AS last_date
FROM instruments AS i
LEFT JOIN returns AS r ON r.ticker = i.ticker
GROUP BY i.ticker
HAVING COUNT(r.date) = 0 OR MAX(r.date) < (SELECT MAX(date) FROM returns)
ORDER BY i.ticker
