from datetime import datetime, timezone
from email.utils import format_datetime
from unittest.mock import patch, MagicMock
from src.models import RawArticle
from src.sources import (
    parse_rss_content,
    load_sources_config,
    fetch_all_categories_with_health,
    fetch_meta_description,
    enrich_empty_summaries,
)

def get_sample_rss(desc_text: str = "The ECB kept benchmark rates unchanged today."):
    now_rfc822 = format_datetime(datetime.now(timezone.utc))
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0">
  <channel>
    <title>Sample Feed</title>
    <item>
      <title>ECB Holds Rates Steady</title>
      <link>https://example.com/ecb-rates</link>
      <description>&lt;p&gt;{desc_text}&lt;/p&gt;</description>
      <pubDate>{now_rfc822}</pubDate>
    </item>
  </channel>
</rss>
"""

def test_parse_rss_content():
    sample_rss = get_sample_rss()
    articles = parse_rss_content(sample_rss, source_name="Test Source", max_items=5)
    assert len(articles) == 1
    assert articles[0].title == "ECB Holds Rates Steady"
    assert articles[0].url == "https://example.com/ecb-rates"
    assert "The ECB kept benchmark rates" in articles[0].summary
    assert articles[0].source_name == "Test Source"

def test_parse_rss_content_summary_limit_650():
    long_desc = "A" * 800
    sample_rss = get_sample_rss(desc_text=long_desc)
    articles = parse_rss_content(sample_rss, source_name="Test Source", max_items=5)
    assert len(articles) == 1
    assert len(articles[0].summary) == 650

def test_load_sources_config():
    config = load_sources_config("config/sources.yaml")
    assert "finance_markets" in config
    assert "global_news" in config
    assert "finland_nordic" in config
    assert len(config["finance_markets"]) >= 2
    assert len(config["finland_nordic"]) >= 3

def test_fetch_all_categories_with_health():
    fake_config = {
        "finance_markets": [
            {"name": "GoodSource", "url": "https://good.example/rss"},
            {"name": "BadSource", "url": "https://bad.example/rss"},
        ]
    }
    def fake_fetch(src, **kwargs):
        if src["name"] == "GoodSource":
            return [RawArticle(title="News", summary="Sum", url="https://good.example/1", source_name="GoodSource")], True
        return [], False

    with patch("src.sources.load_sources_config", return_value=fake_config), \
         patch("src.sources.fetch_feed_with_status", side_effect=fake_fetch):
        results, health = fetch_all_categories_with_health()

    assert len(results["finance_markets"]) == 1
    assert health.total == 2
    assert health.succeeded == 1
    assert health.failed_sources == ["BadSource"]

def test_fetch_meta_description_variants():
    mock_resp1 = MagicMock()
    mock_resp1.text = '<html><head><meta property="og:description" content="Vice Premier &amp; Zhang Guoqing takes Shanghai post."></head></html>'
    mock_resp2 = MagicMock()
    mock_resp2.text = "<html><head><meta content='Reversed attr order description.' name='description'></head></html>"

    client1 = MagicMock()
    client1.__enter__.return_value.get.return_value = mock_resp1
    client2 = MagicMock()
    client2.__enter__.return_value.get.return_value = mock_resp2

    with patch("src.sources.httpx.Client", return_value=client1):
        assert fetch_meta_description("https://asia.nikkei.com/article") == "Vice Premier & Zhang Guoqing takes Shanghai post."

    with patch("src.sources.httpx.Client", return_value=client2):
        assert fetch_meta_description("https://asia.nikkei.com/article2") == "Reversed attr order description."

    with patch("src.sources.httpx.Client", side_effect=RuntimeError("timeout")):
        assert fetch_meta_description("https://asia.nikkei.com/fail") == ""

def test_enrich_empty_summaries():
    articles_by_cat = {
        "global_news": [
            RawArticle(title="Direct Empty", summary="", url="https://asia.nikkei.com/1", source_name="Nikkei"),
            RawArticle(title="Google News Empty", summary="", url="https://news.google.com/rss/articles/123", source_name="WSJ"),
            RawArticle(title="Has Summary", summary="Already present", url="https://bbc.co.uk/1", source_name="BBC"),
        ]
    }
    with patch("src.sources.fetch_meta_description", return_value="Fetched lead summary") as mock_meta:
        enrich_empty_summaries(articles_by_cat)

    mock_meta.assert_called_once_with("https://asia.nikkei.com/1")
    assert articles_by_cat["global_news"][0].summary == "Fetched lead summary"
    assert articles_by_cat["global_news"][1].summary == ""
    assert articles_by_cat["global_news"][2].summary == "Already present"
