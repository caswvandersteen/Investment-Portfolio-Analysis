-- bronze: the uploaded files unchanged, plus where each row came from and when it was loaded
CREATE OR REPLACE TABLE workspace.portfolio.bronze_returns AS
SELECT date, ticker, return_eur, source,
       _metadata.file_name AS source_file, current_timestamp() AS loaded_at
FROM read_files('/Volumes/workspace/portfolio/raw/returns_eur_20261130.parquet', format => 'parquet');

CREATE OR REPLACE TABLE workspace.portfolio.bronze_instruments AS
SELECT ticker, isin, name, asset_class, price_currency,
       _metadata.file_name AS source_file, current_timestamp() AS loaded_at
FROM read_files('/Volumes/workspace/portfolio/raw/instruments_20261130.parquet', format => 'parquet');
