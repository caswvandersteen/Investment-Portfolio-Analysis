-- the source of every return is 'actual' or 'proxy'
SELECT date, ticker, source
FROM returns
WHERE source IS NULL OR source NOT IN ('actual', 'proxy')
ORDER BY date, ticker
