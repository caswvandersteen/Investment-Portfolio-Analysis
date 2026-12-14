import pandas as pd
import pytest

from portfolio_analysis.live.broker import (
    check_listing_currency,
    classify_action,
    opening_positions,
    read_t212_export,
)

HEADER = (
    "Action,Time (UTC),ISIN,Ticker,Name,ID,No. of shares,Price / share,Currency (Price / share),"
    "Exchange rate,Result,Currency (Result),Total,Currency (Total),Withholding tax,"
    "Currency (Withholding tax),Currency conversion fee,Currency (Currency conversion fee)"
)
ROWS = [
    "Deposit,2026-11-02 08:00:00,,,,D1,,,,,,,100.00,EUR,,,,",
    "Market buy,2026-11-03 14:30:00,US0000000001,AAA,Alpha,O1,1.5000000000,20.0000000000,USD,1.16000000,,,25.88,EUR,,,0.02,EUR",
    "Dividend (Dividend),2026-11-10 13:00:00,US0000000001,AAA,Alpha,,1.5000000000,0.500000,USD,0.86000000,,,0.65,EUR,0.11,USD,,",
    "Market sell,2026-11-20 15:00:00,IE0000000002,BBB,Beta,O2,0.5000000000,400.0000000000,GBX,85.00000000,0.10,EUR,2.35,EUR,,,0.01,EUR",
    "Interest on cash,2026-11-28 00:10:00,,,,I1,,,,,,,0.05,EUR,,,,",
]


@pytest.fixture
def export_file(tmp_path):
    path = tmp_path / "export.csv"
    path.write_text("\n".join([HEADER, *ROWS]) + "\n", encoding="utf-8")
    return path


def test_categories_and_signs(export_file):
    df = read_t212_export(export_file)
    assert df["category"].tolist() == ["deposit", "buy", "dividend", "sell", "interest"]
    assert df["cash_eur"].tolist() == pytest.approx([100.00, -25.88, 0.65, 2.35, 0.05])
    assert df["shares_delta"].tolist() == pytest.approx([0.0, 1.5, 0.0, -0.5, 0.0])


def test_rejects_excel_resaved_file(tmp_path):
    path = tmp_path / "resaved.csv"
    path.write_text(HEADER.replace(",", ";") + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="semicolon"):
        read_t212_export(path)


def test_unknown_action_raises():
    with pytest.raises(ValueError, match="Unknown"):
        classify_action("Stock split")


def test_opening_positions_subtracts_trades_since_inception(export_file):
    df = read_t212_export(export_file)
    snapshot = pd.DataFrame({"isin": ["US0000000001", "IE0000000002"], "quantity": [11.5, 4.5]})
    opening = opening_positions(snapshot, df, "2026-11-01", "2026-11-29").set_index("isin")
    assert opening.loc["US0000000001", "opening_quantity"] == pytest.approx(10.0)
    assert opening.loc["IE0000000002", "opening_quantity"] == pytest.approx(5.0)


def test_opening_positions_rejects_unknown_isin(export_file):
    df = read_t212_export(export_file)
    snapshot = pd.DataFrame({"isin": ["US0000000001"], "quantity": [11.5]})
    with pytest.raises(ValueError, match="not in the snapshot"):
        opening_positions(snapshot, df, "2026-11-01", "2026-11-29")


def test_listing_currency_check_maps_gbx_to_gbp_pence(export_file):
    df = read_t212_export(export_file)
    holdings = pd.DataFrame({
        "isin": ["US0000000001", "IE0000000002"],
        "ticker": ["AAA", "BBB"],
        "listing_currency": ["USD", "GBp"],
    })
    assert check_listing_currency(df, holdings).empty

    holdings.loc[1, "listing_currency"] = "EUR"
    mismatch = check_listing_currency(df, holdings)
    assert mismatch["ticker"].tolist() == ["BBB"]


def test_an_instrument_without_isin_never_matches_a_trade_without_one(export_file):
    # Physical gold has no ISIN (D35); pandas joins empty keys to each other, so it must be left out of the match
    df = read_t212_export(export_file)
    holdings = pd.DataFrame({"isin": ["US0000000001", "IE0000000002", None], "ticker": ["AAA", "BBB", "GOLD"],
                             "listing_currency": ["USD", "GBp", "EUR"]})
    assert check_listing_currency(df, holdings).empty
    buy = df.index[df["category"] == "buy"][0]
    df.loc[buy, "ISIN"] = None
    mismatch = check_listing_currency(df, holdings)
    assert len(mismatch) == 1 and pd.isna(mismatch["ticker"].iloc[0]) and pd.isna(mismatch["listing_currency"].iloc[0])
