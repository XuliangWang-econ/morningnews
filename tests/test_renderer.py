import os
import json
from src.models import MorningDigest, NewsItem, MarketQuote, SourceHealth, PredictionMarketItem
from src.renderer import render_email_html, render_web_html, save_web_artifacts, get_archive_dates
from src.timezone_utils import get_helsinki_now

def make_sample_digest(with_extras: bool = False):
    item = NewsItem(
        title="测试标题",
        summary="测试摘要内容。",
        impact="市场影响正面。",
        source_name="FT",
        url="https://ft.com"
    )
    market_snapshot = []
    source_health = None
    prediction_markets = []
    if with_extras:
        market_snapshot = [
            MarketQuote(name="S&P 500", symbol="^GSPC", price_str="6,050.25", change_pct=0.84, change_str="+0.84%"),
            MarketQuote(name="EUR/USD", symbol="EURUSD=X", price_str="1.0562", change_pct=-0.36, change_str="-0.36%"),
        ]
        source_health = SourceHealth(total=12, succeeded=11, failed_sources=["Helsinki Times"])
        prediction_markets = [
            PredictionMarketItem(
                title="12月美联储利率决议",
                original_title="Fed Decision in December?",
                outcome_summary="维持不变 62%",
                change_24h_str="+1.2%",
                change_24h_pct=1.2,
                volume_24h_str="$2.5M",
                url="https://polymarket.com/event/fed-dec"
            )
        ]

    return MorningDigest(
        date_str="2026年11月03日 星期二",
        headline_quote="测试金句一句话",
        macro_markets=[item],
        global_affairs=[item],
        finland_nordic=[item],
        quick_bites=["快讯1：测试条目"],
        market_snapshot=market_snapshot,
        source_health=source_health,
        prediction_markets=prediction_markets
    )

def test_render_email_html():
    digest = make_sample_digest(with_extras=True)
    html = render_email_html(digest, site_url="https://example.com")
    assert "测试金句一句话" in html
    assert "测试标题" in html
    assert "FT" in html
    assert "快讯1：测试条目" in html
    assert "S&amp;P 500" in html or "S&P 500" in html
    assert "6,050.25" in html
    assert "11/12 正常" in html
    assert "12月美联储利率决议" in html
    assert "维持不变 62%" in html
    assert "Helsinki Times" in html
    assert "12月美联储利率决议" in html
    assert "维持不变 62%" in html
    assert "style=" in html

def test_render_web_html():
    digest = make_sample_digest(with_extras=True)
    html = render_web_html(digest, archive_dates=["2026-11-02", "2026-11-03"], site_url="https://example.com")
    assert "<!DOCTYPE html>" in html
    assert "测试金句一句话" in html
    assert "测试标题" in html
    assert 'value="archive/2026-11-02.html"' in html
    assert "← 返回最新一期" not in html
    assert "6,050.25" in html
    assert "11/12 正常" in html
    assert "12月美联储利率决议" in html
    assert "维持不变 62%" in html

def test_get_archive_dates_merges_local_and_remote(tmp_path):
    arch_dir = tmp_path / "archive"
    arch_dir.mkdir()
    (arch_dir / "2026-11-01.html").write_text("<html></html>", encoding="utf-8")
    (arch_dir / "ignore-me.html").write_text("<html></html>", encoding="utf-8")

    dates = get_archive_dates(str(arch_dir), "2026-11-30", remote_dates=["2026-11-29", "2026-11-01"])
    assert dates == ["2026-11-30", "2026-11-29", "2026-11-01"]

def test_save_web_artifacts(tmp_path):
    digest = make_sample_digest(with_extras=True)
    out_dir = str(tmp_path / "public")
    save_web_artifacts(
        digest,
        output_dir=out_dir,
        site_url="https://example.com",
        remote_archive_dates=["2026-11-28", "2026-11-29"]
    )
    
    today_slug = get_helsinki_now().strftime("%Y-%m-%d")
    index_path = os.path.join(out_dir, "index.html")
    arch_path = os.path.join(out_dir, "archive", f"{today_slug}.html")
    archives_json_path = os.path.join(out_dir, "data", "archives.json")
    latest_json_path = os.path.join(out_dir, "data", "latest.json")

    assert os.path.exists(index_path)
    assert os.path.exists(arch_path)
    assert os.path.exists(archives_json_path)
    assert os.path.exists(latest_json_path)

    with open(index_path, "r", encoding="utf-8") as f:
        index_html = f.read()
    assert 'value="archive/2026-11-29.html"' in index_html
    assert "../archive/" not in index_html

    with open(arch_path, "r", encoding="utf-8") as f:
        arch_html = f.read()
    assert 'value="../archive/2026-11-29.html"' in arch_html
    assert 'href="../index.html"' in arch_html

    with open(archives_json_path, "r", encoding="utf-8") as f:
        saved_dates = json.load(f)
    assert today_slug in saved_dates
    assert "2026-11-29" in saved_dates
    assert "2026-11-28" in saved_dates
