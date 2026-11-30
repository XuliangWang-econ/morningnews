from unittest.mock import patch, MagicMock
from src.market_data import fetch_single_quote, fetch_market_snapshot

def test_fetch_single_quote_success():
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {
        "chart": {
            "result": [
                {
                    "meta": {
                        "regularMarketPrice": 6050.25,
                        "chartPreviousClose": 6000.00
                    },
                    "indicators": {
                        "quote": [
                            {"close": [6000.0, 6050.25]}
                        ]
                    }
                }
            ]
        }
    }
    mock_client = MagicMock()
    mock_client.__enter__.return_value.get.return_value = mock_resp

    with patch("src.market_data.httpx.Client", return_value=mock_client):
        quote = fetch_single_quote("S&P 500", "^GSPC", "price")

    assert quote is not None
    assert quote.name == "S&P 500"
    assert quote.price_str == "6,050.25"
    assert quote.change_pct == 0.84
    assert quote.change_str == "+0.84%"

def test_fetch_single_quote_fx_and_yield():
    mock_resp_fx = MagicMock()
    mock_resp_fx.json.return_value = {
        "chart": {
            "result": [{
                "meta": {"regularMarketPrice": 1.0562},
                "indicators": {"quote": [{"close": [1.0600, 1.0562]}]}
            }]
        }
    }
    mock_client = MagicMock()
    mock_client.__enter__.return_value.get.return_value = mock_resp_fx

    with patch("src.market_data.httpx.Client", return_value=mock_client):
        fx = fetch_single_quote("EUR/USD", "EURUSD=X", "fx")
        yld = fetch_single_quote("10Y 美债", "^TNX", "yield")

    assert fx is not None and fx.price_str == "1.0562" and fx.change_pct < 0
    assert yld is not None and yld.price_str == "1.06%"

def test_fetch_single_quote_failure_returns_none():
    with patch("src.market_data.httpx.Client", side_effect=RuntimeError("network down")):
        quote = fetch_single_quote("S&P 500", "^GSPC", "price")
    assert quote is None

def test_fetch_market_snapshot_graceful_fallback():
    with patch("src.market_data.fetch_single_quote", return_value=None):
        quotes = fetch_market_snapshot()
    assert quotes == []
