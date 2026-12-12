import json
from unittest.mock import MagicMock
from src.models import RawArticle, MorningDigest, PredictionMarketItem
from src.llm_pipeline import (
    SYSTEM_PROMPT,
    build_llm_prompt,
    build_llm_prompt_with_index,
    parse_llm_response,
    generate_morning_digest,
    sample_articles_round_robin,
    translate_prediction_markets
)

def test_sample_articles_round_robin():
    articles = []
    for i in range(5):
        articles.append(RawArticle(title=f"A{i}", summary="", url=f"http://a/{i}", source_name="SourceA"))
    for i in range(5):
        articles.append(RawArticle(title=f"B{i}", summary="", url=f"http://b/{i}", source_name="SourceB"))
    for i in range(5):
        articles.append(RawArticle(title=f"C{i}", summary="", url=f"http://c/{i}", source_name="SourceC"))

    sampled = sample_articles_round_robin(articles, max_total=6, max_per_source=2)
    assert len(sampled) == 6
    sources = [a.source_name for a in sampled]
    assert sources == ["SourceA", "SourceB", "SourceC", "SourceA", "SourceB", "SourceC"]

def test_build_llm_prompt():
    articles = {
        "finance_markets": [
            RawArticle(title="S&P 500 Rallies", summary="Tech leads gains.", url="https://wsj.com/1", source_name="WSJ")
        ]
    }
    prompt = build_llm_prompt(articles, "2026年11月03日 星期二")
    assert "S&P 500 Rallies" in prompt
    assert "WSJ" in prompt
    assert "2026年11月03日 星期二" in prompt

def test_build_llm_prompt_with_previous_titles():
    articles = {
        "finance_markets": [
            RawArticle(title="ECB Meeting", summary="Rates.", url="https://ft.com/1", source_name="FT")
        ]
    }
    prompt = build_llm_prompt(articles, "2026年11月30日 星期一", previous_titles=["昨日旧闻标题A"])
    assert "昨日已推送要闻" in prompt
    assert "昨日旧闻标题A" in prompt

def test_parse_llm_response_valid_json():
    mock_json = json.dumps({
        "date_str": "2026年11月03日 星期二",
        "headline_quote": "全球市场科技股领涨",
        "macro_markets": [{
            "title": "标普500指数因科技板块上涨",
            "summary": "标普500指数隔夜涨超1.2%，科技巨头领涨。",
            "impact": "提振了亚太早盘的风险偏好。",
            "source_name": "WSJ",
            "url": "https://wsj.com/1"
        }],
        "global_affairs": [],
        "finland_nordic": [],
        "quick_bites": ["美欧长端国债收益率微跌"]
    })
    digest = parse_llm_response(mock_json)
    assert isinstance(digest, MorningDigest)
    assert digest.headline_quote == "全球市场科技股领涨"
    assert digest.macro_markets[0].source_name == "WSJ"

def test_generate_morning_digest_with_mock_client():
    mock_client = MagicMock()
    mock_completion = MagicMock()
    mock_completion.choices = [
        MagicMock(message=MagicMock(content=json.dumps({
            "date_str": "2026-11-03",
            "headline_quote": "早安要闻",
            "macro_markets": [],
            "global_affairs": [],
            "finland_nordic": [],
            "quick_bites": []
        })))
    ]
    mock_client.chat.completions.create.return_value = mock_completion
    
    digest = generate_morning_digest(
        {},
        "2026年11月05日 星期四",
        client=mock_client,
        previous_titles=["昨日焦点"]
    )
    assert digest.date_str == "2026年11月05日 星期四"
    assert digest.headline_quote == "早安要闻"

def test_translate_prediction_markets_with_mock_client():
    mock_client = MagicMock()
    mock_completion = MagicMock()
    mock_completion.choices = [
        MagicMock(message=MagicMock(content=json.dumps({
            "items": [
                {"idx": 0, "title": "12月美联储利率决议", "outcome_summary": "维持不变 62% · 降息25bp 36%"}
            ]
        })))
    ]
    mock_client.chat.completions.create.return_value = mock_completion

    raw_items = [
        PredictionMarketItem(
            title="Fed Decision in December?",
            original_title="Fed Decision in December?",
            outcome_summary="No change 62% · 25 bps cut 36%",
            change_24h_str="+1.5%",
            change_24h_pct=1.5,
            volume_24h_str="$2.5M",
            url="https://polymarket.com/event/fed-dec"
        )
    ]
    translated = translate_prediction_markets(raw_items, client=mock_client)
    assert len(translated) == 1
    assert translated[0].title == "12月美联储利率决议"
    assert translated[0].outcome_summary == "维持不变 62% · 降息25bp 36%"
    assert translated[0].original_title == "Fed Decision in December?"

def test_translate_prediction_markets_fallback_on_error():
    mock_client = MagicMock()
    mock_client.chat.completions.create.side_effect = RuntimeError("api down")
    raw_items = [
        PredictionMarketItem(
            title="Fed Decision in December?",
            original_title="Fed Decision in December?",
            outcome_summary="Yes 75%",
            url="https://polymarket.com/event/fed-dec"
        )
    ]
    res = translate_prediction_markets(raw_items, client=mock_client)
    assert res == raw_items

def test_system_prompt_has_proper_noun_rule():
    assert "严禁凭自身记忆猜测或补全中文全名" in SYSTEM_PROMPT

def test_build_llm_prompt_with_index_and_empty_summary_notice():
    articles = {
        "global_news": [
            RawArticle(title="China picks Vice Premier Zhang", summary="", url="https://asia.nikkei.com/1", source_name="Nikkei Asia"),
            RawArticle(title="Fed holds steady", summary="Detailed text.", url="https://ft.com/1", source_name="FT"),
        ]
    }
    prompt, id_map = build_llm_prompt_with_index(articles, "2026年12月07日 星期一")
    assert "[A1] [Nikkei Asia] China picks Vice Premier Zhang" in prompt
    assert "无正文摘要，仅标题，严禁脑补未提及的人名与细节" in prompt
    assert "[A2] [FT] Fed holds steady" in prompt
    assert "https://asia.nikkei.com/1" not in prompt
    assert id_map["A1"].url == "https://asia.nikkei.com/1"
    assert id_map["A2"].url == "https://ft.com/1"

def test_parse_llm_response_maps_source_id_and_blocks_truncated_urls():
    id_map = {
        "A1": RawArticle(title="Real News", summary="Details", url="https://www.bloomberg.com/news/articles/2026-12-07/real-story", source_name="Bloomberg"),
        "A2": RawArticle(title="Other News", summary="Details", url="https://asia.nikkei.com/Politics/Real-Story", source_name="Nikkei Asia"),
    }
    mock_json = json.dumps({
        "date_str": "2026年12月07日 星期一",
        "headline_quote": "要闻综述",
        "macro_markets": [
            {
                "title": "标题1",
                "summary": "摘要1",
                "impact": "影响1",
                "source_name": "Bloomberg",
                "source_id": "A1"
            },
            {
                "title": "标题2",
                "summary": "摘要2",
                "impact": "影响2",
                "source_name": "Nikkei Asia",
                "url": "https://asia.nikkei.com/..."
            },
            {
                "title": "标题3",
                "summary": "摘要3",
                "impact": "影响3",
                "source_name": "Unknown",
                "url": "https://fake.example.com/..."
            }
        ],
        "global_affairs": [],
        "finland_nordic": [],
        "quick_bites": []
    })
    digest = parse_llm_response(mock_json, id_map=id_map)
    assert digest.macro_markets[0].url == "https://www.bloomberg.com/news/articles/2026-12-07/real-story"
    assert digest.macro_markets[1].url == "https://asia.nikkei.com/Politics/Real-Story"
    assert digest.macro_markets[2].url == ""
