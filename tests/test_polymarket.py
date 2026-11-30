from unittest.mock import patch, MagicMock
from src.polymarket import (
    is_macro_or_politics_event,
    parse_polymarket_event,
    fetch_polymarket_highlights,
)

def test_is_macro_or_politics_event():
    politics_event = {
        "volume24hr": 2500000,
        "tags": [{"slug": "politics", "label": "Politics"}, {"slug": "fed", "label": "Fed"}],
    }
    esports_event = {
        "volume24hr": 1800000,
        "tags": [{"slug": "esports", "label": "Esports"}, {"slug": "counter-strike-2"}],
    }
    low_vol_politics = {
        "volume24hr": 12000,
        "tags": [{"slug": "politics"}],
    }
    assert is_macro_or_politics_event(politics_event) is True
    assert is_macro_or_politics_event(esports_event) is False
    assert is_macro_or_politics_event(low_vol_politics) is False

def test_parse_polymarket_event_binary():
    event = {
        "title": "Will the US and Iran reach a deal?",
        "slug": "us-iran-deal",
        "volume24hr": 1250000.0,
        "markets": [
            {
                "active": True,
                "closed": False,
                "outcomes": '["Yes", "No"]',
                "outcomePrices": '["0.68", "0.32"]',
                "oneDayPriceChange": 0.045,
            }
        ],
    }
    item = parse_polymarket_event(event)
    assert item is not None
    assert item.title == "Will the US and Iran reach a deal?"
    assert item.outcome_summary == "Yes 68%"
    assert item.change_24h_str == "+4.5%"
    assert item.volume_24h_str == "$1.2M" or item.volume_24h_str == "$1.3M"
    assert item.url == "https://polymarket.com/event/us-iran-deal"

def test_parse_polymarket_event_multi_outcome():
    event = {
        "title": "Fed Decision in December?",
        "slug": "fed-december",
        "volume24hr": 803000.0,
        "markets": [
            {
                "active": True,
                "closed": False,
                "groupItemTitle": "50+ bps cut",
                "outcomes": '["Yes", "No"]',
                "outcomePrices": '["0.02", "0.98"]',
                "oneDayPriceChange": -0.001,
            },
            {
                "active": True,
                "closed": False,
                "groupItemTitle": "No change",
                "outcomes": '["Yes", "No"]',
                "outcomePrices": '["0.62", "0.38"]',
                "oneDayPriceChange": -0.024,
            },
            {
                "active": True,
                "closed": False,
                "groupItemTitle": "25 bps cut",
                "outcomes": '["Yes", "No"]',
                "outcomePrices": '["0.36", "0.64"]',
                "oneDayPriceChange": 0.025,
            },
        ],
    }
    item = parse_polymarket_event(event)
    assert item is not None
    assert item.outcome_summary == "No change 62% · 25 bps cut 36%"
    assert item.change_24h_str == "-2.4%"
    assert item.volume_24h_str == "$803K"

def test_fetch_polymarket_highlights_network_failure():
    with patch("src.polymarket.httpx.Client", side_effect=RuntimeError("timeout")):
        items = fetch_polymarket_highlights(limit=4)
    assert items == []

def test_fetch_polymarket_highlights_filters_sports():
    fake_events = [
        {
            "title": "NBA Game",
            "slug": "nba-game",
            "volume24hr": 3000000,
            "tags": [{"slug": "sports"}, {"slug": "nba"}],
            "markets": [{"outcomes": '["Yes","No"]', "outcomePrices": '["0.5","0.5"]'}],
        },
        {
            "title": "Fed Decision in December?",
            "slug": "fed-dec",
            "volume24hr": 2000000,
            "tags": [{"slug": "fed"}, {"slug": "economy"}],
            "markets": [{"outcomes": '["Yes","No"]', "outcomePrices": '["0.75","0.25"]', "oneDayPriceChange": 0.03}],
        },
    ]
    mock_resp = MagicMock()
    mock_resp.json.return_value = fake_events
    mock_client = MagicMock()
    mock_client.__enter__.return_value.get.return_value = mock_resp

    with patch("src.polymarket.httpx.Client", return_value=mock_client):
        items = fetch_polymarket_highlights(limit=4)
    assert len(items) == 1
    assert items[0].title == "Fed Decision in December?"
