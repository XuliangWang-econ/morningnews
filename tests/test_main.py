import json
from unittest.mock import patch, MagicMock
from src.models import RawArticle, SourceHealth, MarketQuote
from src.main import (
    run_pipeline,
    check_already_sent_today,
    extract_previous_digest_context,
    filter_previously_sent_articles,
    send_failure_alert
)

@patch("src.main.fetch_latest_metadata", return_value=None)
@patch("src.main.fetch_remote_archive_dates", return_value=[])
@patch("src.main.fetch_polymarket_highlights", return_value=[])
@patch("src.main.fetch_market_snapshot")
@patch("src.main.fetch_all_categories_with_health")
@patch("src.main.generate_morning_digest")
@patch("src.main.save_web_artifacts")
@patch("src.main.send_email")
def test_run_pipeline_dry_run(
    mock_send, mock_save, mock_digest, mock_fetch, mock_market, mock_pm, mock_remote_arch, mock_latest
):
    mock_fetch.return_value = (
        {"finance_markets": [RawArticle(title="News", summary="S", url="https://wsj.com/1", source_name="WSJ")]},
        SourceHealth(total=1, succeeded=1, failed_sources=[])
    )
    mock_market.return_value = [
        MarketQuote(name="S&P 500", symbol="^GSPC", price_str="6,000.00", change_pct=0.5, change_str="+0.50%")
    ]
    mock_digest.return_value = MagicMock(headline_quote="测试", date_str="2026-11-03")
    
    code = run_pipeline(dry_run=True, no_email=False, test_sources=False)
    assert code == 0
    mock_fetch.assert_called_once()
    mock_market.assert_called_once()
    mock_digest.assert_called_once()
    mock_save.assert_called_once()
    mock_send.assert_not_called()

@patch("src.main.fetch_latest_metadata", return_value=None)
@patch("src.main.fetch_all_categories_with_health")
def test_run_pipeline_zero_articles_abort(mock_fetch, mock_latest):
    mock_fetch.return_value = (
        {"finance_markets": [], "global_news": []},
        SourceHealth(total=2, succeeded=0, failed_sources=["A", "B"])
    )
    
    code = run_pipeline(dry_run=True, no_email=False, test_sources=False)
    assert code == 1
    mock_fetch.assert_called_once()

@patch("src.main.check_already_sent_today")
@patch("src.main.fetch_all_categories_with_health")
def test_run_pipeline_skip_duplicate(mock_fetch, mock_check):
    mock_check.return_value = True
    
    # 已经被标记为今天已发送，且未传 force=True 时，应该直接跳过并返回 0
    code = run_pipeline(dry_run=False, no_email=False, test_sources=False, force=False)
    assert code == 0
    mock_fetch.assert_not_called()

def test_check_already_sent_today_local(tmp_path, monkeypatch):
    data_dir = tmp_path / "public" / "data"
    data_dir.mkdir(parents=True)
    latest_file = data_dir / "latest.json"
    
    latest_file.write_text(json.dumps({"date_str": "2026年11月05日 星期四", "email_sent": False}), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    assert check_already_sent_today("2026年11月05日 星期四", "") is False

    latest_file.write_text(json.dumps({"date_str": "2026年11月05日 星期四", "email_sent": True}), encoding="utf-8")
    assert check_already_sent_today("2026年11月05日 星期四", "") is True

def test_cross_day_deduplication_helpers():
    latest = {
        "date_str": "2026年11月29日 星期日",
        "macro_markets": [{"title": "Old Macro", "url": "https://ft.com/old"}],
        "global_affairs": [{"title": "Old Global", "url": "https://bbc.com/old"}],
        "finland_nordic": []
    }
    urls, titles = extract_previous_digest_context(latest, "2026年11月30日 星期一")
    assert urls == {"https://ft.com/old", "https://bbc.com/old"}
    assert titles == ["Old Macro", "Old Global"]

    # 当 latest 就是今天自己时，不做跨天过滤
    same_urls, same_titles = extract_previous_digest_context(latest, "2026年11月29日 星期日")
    assert same_urls == set() and same_titles == []

    # 验证 URL 过滤及清空保护
    raw = {
        "macro_markets": [
            RawArticle(title="Old", summary="", url="https://ft.com/old", source_name="FT"),
            RawArticle(title="New", summary="", url="https://ft.com/new", source_name="FT"),
        ],
        "global_affairs": [
            RawArticle(title="Only Old", summary="", url="https://bbc.com/old", source_name="BBC"),
        ]
    }
    filtered = filter_previously_sent_articles(raw, urls)
    assert [a.url for a in filtered["macro_markets"]] == ["https://ft.com/new"]
    # global_affairs 若全过滤为空，则保留原列表防断档
    assert [a.url for a in filtered["global_affairs"]] == ["https://bbc.com/old"]

@patch("src.main.send_email", return_value=True)
def test_send_failure_alert(mock_send):
    code = send_failure_alert("2026年11月30日 星期一", run_url="https://github.com/test/runs/1")
    assert code == 0
    mock_send.assert_called_once()
    args, _ = mock_send.call_args
    assert "告警" in args[0]
    assert "https://github.com/test/runs/1" in args[1]
