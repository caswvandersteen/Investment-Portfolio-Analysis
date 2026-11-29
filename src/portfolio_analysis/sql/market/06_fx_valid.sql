-- every ECB rate is positive (and, as a guard, every date and currency appears once)
SELECT date, currency, eur_rate, COUNT(*) OVER (PARTITION BY date, currency) AS n_rows
FROM fx
QUALIFY eur_rate IS NULL OR eur_rate <= 0 OR COUNT(*) OVER (PARTITION BY date, currency) > 1
ORDER BY date, currency
