import os
import json
import re
import time
from typing import Dict, List, Optional
from openai import OpenAI
from src.models import RawArticle, MorningDigest, PredictionMarketItem

SYSTEM_PROMPT = """你是一位顶尖的国际宏观经济、全球要闻与北欧商业晨报总编。
你的任务是将提供的最新一手英文和国际新闻素材，精炼整理成一份高质量、高信息密度的中文早间晨报。

核心编辑原则：
1. 真实客观与信源平衡：严格基于提供的素材提炼，严禁捏造。每个板块必须均衡采纳不同权威媒体的报道，避免单一信源独占（财经板块均衡覆盖彭博、WSJ、FT、MarketWatch、CNBC；国际板块均衡覆盖 SCMP、Nikkei、BBC、France 24；北欧板块覆盖 Yle、Helsinki Times、Euronews 等）。
2. 事件合并与跨天去重：若多家媒体同时报道了同一个重大核心事件，请合并为一条深度综合报道，并注明关键媒体与原文链接。若提供了“昨日已推送要闻”列表，除非今日出现实质性新进展，否则不得重复入选。
3. 深度传导机制：每条新闻的 impact 字段必须点出具体传导机制（如对利率、美债收益率、汇率、大宗商品、特定行业或北欧/欧洲经济体的影响），避免空泛套话。
4. 时效性第一：严格聚焦过去24小时内的最新即时动态与今日看点，优先提炼最新发生的重大事件。
5. 数量与质量约束：
   - macro_markets（欧美财经与全球市场）：精选 3-5 条核心事件
   - global_affairs（国际焦点大事）：精选 3-5 条核心事件
   - finland_nordic（芬兰与北欧观察）：精选 2-4 条核心事件
   - quick_bites（一句话快讯）：精炼 3-5 条短讯
6. 专业术语精准：采用标准的财经与国际关系中文规范词汇（如 美联储利率决议、美债收益率、欧洲央行、赫尔辛基证券交易所等）。
7. 输出格式：必须输出严格合法的 JSON 对象，不包含任何 Markdown 代码块标签（如 ```json ... ```），直接返回纯 JSON 字符串。
"""

def sample_articles_round_robin(articles: List[RawArticle], max_total: int = 28, max_per_source: int = 5) -> List[RawArticle]:
    """按新闻源轮询抽样，确保每个信源都能进入模型 Prompt，打破单一源截断垄断"""
    by_source: Dict[str, List[RawArticle]] = {}
    for a in articles:
        by_source.setdefault(a.source_name, []).append(a)
    
    selected: List[RawArticle] = []
    indices = {k: 0 for k in by_source}
    added_any = True
    
    while added_any and len(selected) < max_total:
        added_any = False
        for src, src_articles in by_source.items():
            idx = indices[src]
            if idx < len(src_articles) and idx < max_per_source and len(selected) < max_total:
                selected.append(src_articles[idx])
                indices[src] += 1
                added_any = True
                
    return selected

def build_llm_prompt(
    articles_by_cat: Dict[str, List[RawArticle]],
    target_date_str: str,
    previous_titles: Optional[List[str]] = None
) -> str:
    lines = [
        f"【今日晨报日期】: {target_date_str}\n",
        "以下是经过多信源平衡轮询采样的最新一手新闻素材（全部在24-36小时以内）：\n"
    ]
    if previous_titles:
        lines.append("【昨日已推送要闻（无实质新进展请勿重复入选）】:")
        for title in previous_titles[:15]:
            lines.append(f"- {title}")
        lines.append("")

    for cat, articles in articles_by_cat.items():
        sampled = sample_articles_round_robin(articles, max_total=28, max_per_source=5)
        lines.append(f"### 板块: {cat} (共采纳 {len(sampled)} 条素材)")
        for idx, art in enumerate(sampled, 1):
            lines.append(f"{idx}. [{art.source_name}] {art.title}")
            if art.summary:
                lines.append(f"   摘要: {art.summary}")
            lines.append(f"   链接: {art.url}")
        lines.append("")
    
    lines.append("""请基于以上素材，生成包含以下字段的 JSON 对象（注意：合并重复事件，跨信源均衡选取，每个板块3-5条）：
{
  "date_str": "日期字符串",
  "headline_quote": "今日核心一句话概括（晨报金句/全盘脉搏）",
  "macro_markets": [
    {
      "title": "中文核心标题",
      "summary": "2-3句中文核心事件事实",
      "impact": "深度解读/市场商业影响/后续看点",
      "source_name": "媒体名称",
      "url": "原文链接"
    }
  ],
  "global_affairs": [同上],
  "finland_nordic": [同上],
  "quick_bites": [
    "一句话简讯1",
    "一句话简讯2"
  ]
}
""")
    return "\n".join(lines)

def _strip_json_fences(raw_text: str) -> str:
    cleaned = raw_text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    return cleaned

def parse_llm_response(raw_text: str) -> MorningDigest:
    data = json.loads(_strip_json_fences(raw_text))
    return MorningDigest.model_validate(data)

def translate_prediction_markets(
    items: List[PredictionMarketItem],
    client: Optional[OpenAI] = None
) -> List[PredictionMarketItem]:
    """Translate Polymarket titles and outcome summaries into concise Chinese; falls back to English on any error."""
    if not items:
        return []

    try:
        model = os.getenv("LLM_MODEL", "deepseek-chat")
        if client is None:
            api_key = os.getenv("LLM_API_KEY", "")
            base_url = os.getenv("LLM_BASE_URL", "https://api.deepseek.com")
            client = OpenAI(api_key=api_key, base_url=base_url, timeout=25.0)

        payload = [
            {"idx": i, "title": item.title, "outcome_summary": item.outcome_summary}
            for i, item in enumerate(items)
        ]
        prompt = (
            "请将以下 Polymarket 预测市场事件标题和结果概率翻译为简洁、地道、专业的财经时政中文。\n"
            "要求：\n"
            "1. 严格保留原有百分比数字与选项分隔符“·”（例如 \"No change 62% · 25 bps decrease 35%\" -> \"维持不变 62% · 降息25bp 35%\"，\"Yes 68%\" -> \"是 68%\"）。\n"
            "2. 仅返回纯 JSON 对象：{\"items\": [{\"idx\": 0, \"title\": \"...\", \"outcome_summary\": \"...\"}, ...]}\n\n"
            f"输入数据：\n{json.dumps(payload, ensure_ascii=False)}"
        )

        response = client.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": "你是一位严谨的财经与国际时政翻译编辑，只返回合法 JSON。"},
                {"role": "user", "content": prompt}
            ],
            temperature=0.1,
            response_format={"type": "json_object"}
        )
        raw_content = response.choices[0].message.content or "{}"
        parsed = json.loads(_strip_json_fences(raw_content))
        translated_map = {
            int(entry["idx"]): entry
            for entry in (parsed.get("items") or [])
            if isinstance(entry, dict) and "idx" in entry
        }

        result: List[PredictionMarketItem] = []
        for idx, item in enumerate(items):
            tr = translated_map.get(idx)
            if tr and tr.get("title") and tr.get("outcome_summary"):
                result.append(item.model_copy(update={
                    "title": str(tr["title"]).strip(),
                    "outcome_summary": str(tr["outcome_summary"]).strip(),
                }))
            else:
                result.append(item)
        return result
    except Exception as exc:
        print(f"[WARN] Polymarket translation failed, falling back to English: {exc}")
        return items

def generate_morning_digest(
    articles_by_cat: Dict[str, List[RawArticle]],
    target_date_str: str,
    client: Optional[OpenAI] = None,
    retries: int = 2,
    previous_titles: Optional[List[str]] = None
) -> MorningDigest:
    if client is None:
        api_key = os.getenv("LLM_API_KEY", "")
        base_url = os.getenv("LLM_BASE_URL", "https://api.deepseek.com")
        model = os.getenv("LLM_MODEL", "deepseek-chat")
        client = OpenAI(api_key=api_key, base_url=base_url, timeout=90.0)
    else:
        model = os.getenv("LLM_MODEL", "deepseek-chat")

    prompt = build_llm_prompt(articles_by_cat, target_date_str, previous_titles=previous_titles)
    
    last_err: Optional[Exception] = None
    for attempt in range(1, retries + 1):
        try:
            response = client.chat.completions.create(
                model=model,
                messages=[
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": prompt}
                ],
                temperature=0.3,
                response_format={"type": "json_object"}
            )
            raw_content = response.choices[0].message.content or "{}"
            digest = parse_llm_response(raw_content)
            # 强制覆盖日期，避免 LLM 幻觉生成错误或过期的日期
            digest.date_str = target_date_str
            return digest
        except Exception as exc:
            last_err = exc
            print(f"[WARN] LLM API attempt {attempt}/{retries} failed: {exc}")
            if attempt < retries:
                time.sleep(2.0)
                
    raise RuntimeError(f"Failed to generate morning digest from LLM after {retries} attempts: {last_err}")
