-- silver: fixed types and only the columns the analysis needs
-- no DISTINCT: a double row must stay visible for check 01, never be repaired silently
CREATE OR REPLACE TABLE workspace.portfolio.silver_returns AS
SELECT CAST(date AS DATE) AS date,
       CAST(ticker AS STRING) AS ticker,
       CAST(return_eur AS DOUBLE) AS return_eur,
       CAST(source AS STRING) AS source
FROM workspace.portfolio.bronze_returns;

CREATE OR REPLACE TABLE workspace.portfolio.silver_instruments AS
SELECT ticker, isin, name, asset_class, price_currency
FROM workspace.portfolio.bronze_instruments;
