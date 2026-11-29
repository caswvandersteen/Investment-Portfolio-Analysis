-- a proxy return is only used before the first return of the instrument itself (a guard on the splicing)
WITH first_actual AS (
    SELECT ticker, MIN(date) AS first_actual_date
    FROM returns
    WHERE source = 'actual'
    GROUP BY ticker
)
SELECT r.date, r.ticker, f.first_actual_date
FROM returns AS r
JOIN first_actual AS f ON r.ticker = f.ticker
WHERE r.source = 'proxy' AND r.date >= f.first_actual_date
ORDER BY r.ticker, r.date
