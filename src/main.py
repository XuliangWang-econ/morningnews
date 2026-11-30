import os
import sys

# 确保项目根目录在 sys.path 中，支持 python src/main.py 直接运行
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import json
import html as html_lib
import argparse
from typing import Dict, List, Optional, Set, Tuple
import httpx
from dotenv import load_dotenv

from src.timezone_utils import get_helsinki_now
from src.models import RawArticle
from src.sources import fetch_all_categories_with_health, load_sources_config, fetch_feed
from src.market_data import fetch_market_snapshot
from src.polymarket import fetch_polymarket_highlights
from src.llm_pipeline import generate_morning_digest, translate_prediction_markets
from src.renderer import render_email_html, save_web_artifacts, fetch_remote_archive_dates
from src.notifier import send_email

load_dotenv()

def get_current_date_str() -> str:
    """获取赫尔辛基时区当前规范中文日期字符串"""
    weekdays = ["星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日"]
    now = get_helsinki_now()
    return f"{now.strftime('%Y年%m月%d日')} {weekdays[now.weekday()]}"

def fetch_latest_metadata(site_url: str = "") -> Optional[dict]:
    """获取最近一次已发布的 latest.json（优先远程站点，回退本地文件）"""
    if site_url:
        try:
            url = site_url.rstrip("/") + "/data/latest.json"
            headers = {"User-Agent": "MorningNewsBot/1.0"}
            with httpx.Client(timeout=6.0, follow_redirects=True) as client:
                resp = client.get(url, headers=headers)
                if resp.status_code == 200:
                    data = resp.json()
                    if isinstance(data, dict):
                        return data
        except Exception as exc:
            print(f"[INFO] Remote latest.json fetch skipped/failed ({exc})")

    local_latest = os.path.join("public", "data", "latest.json")
    if os.path.exists(local_latest):
        try:
            with open(local_latest, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    return data
        except Exception as exc:
            print(f"[WARN] Failed to read local latest.json: {exc}")

    return None

def check_already_sent_today(date_str: str, site_url: str = "") -> bool:
    """检查今天是否已经成功发信过，避免双重 Cron 触发导致重复发信"""
    local_latest = os.path.join("public", "data", "latest.json")
    if os.path.exists(local_latest):
        try:
            with open(local_latest, "r", encoding="utf-8") as f:
                data = json.load(f)
                if data.get("date_str") == date_str and data.get("email_sent") is True:
                    return True
        except Exception as exc:
            print(f"[WARN] Failed to read local latest.json: {exc}")

    if site_url:
        try:
            url = site_url.rstrip("/") + "/data/latest.json"
            headers = {"User-Agent": "MorningNewsBot/1.0"}
            with httpx.Client(timeout=6.0, follow_redirects=True) as client:
                resp = client.get(url, headers=headers)
                if resp.status_code == 200:
                    data = resp.json()
                    if data.get("date_str") == date_str and data.get("email_sent") is True:
                        return True
        except Exception as exc:
            print(f"[INFO] Remote latest.json check skipped/failed ({exc})")

    return False

def extract_previous_digest_context(
    latest_data: Optional[dict],
    current_date_str: str
) -> Tuple[Set[str], List[str]]:
    """从前一天的 latest.json 提取已推送过的 URL 集合与标题列表，用于跨天去重"""
    if not latest_data or latest_data.get("date_str") == current_date_str:
        return set(), []

    urls: Set[str] = set()
    titles: List[str] = []
    for section in ("macro_markets", "global_affairs", "finland_nordic"):
        for item in latest_data.get(section) or []:
            if not isinstance(item, dict):
                continue
            url = item.get("url")
            title = item.get("title")
            if url:
                urls.add(str(url))
            if title:
                titles.append(str(title))
    return urls, titles

def filter_previously_sent_articles(
    articles_by_cat: Dict[str, List[RawArticle]],
    prev_urls: Set[str]
) -> Dict[str, List[RawArticle]]:
    """过滤昨日已推送过的文章 URL；若某分类过滤后清空则保留原列表以防断档"""
    if not prev_urls:
        return articles_by_cat
    filtered: Dict[str, List[RawArticle]] = {}
    for cat, articles in articles_by_cat.items():
        remaining = [a for a in articles if a.url not in prev_urls]
        filtered[cat] = remaining if remaining else articles
    return filtered

def send_failure_alert(date_str: str, run_url: str = "") -> int:
    """流水线失败时发送简短 SMTP 告警邮件"""
    try:
        safe_date = html_lib.escape(date_str)
        safe_url = html_lib.escape(run_url) if run_url else ""
        link_html = (
            f'<p>请点击查看 GitHub Actions 运行日志：<a href="{safe_url}">{safe_url}</a></p>'
            if safe_url
            else "<p>请登录 GitHub Actions 页面检查最新运行日志。</p>"
        )
        alert_html = (
            "<html><body>"
            f"<h3>⚠️ 今日早报自动化流水线运行失败 ({safe_date})</h3>"
            "<p>自动化抓取、LLM 生成或邮件推送步骤出现异常，本次早报未能发出。</p>"
            f"{link_html}"
            "</body></html>"
        )
        subject = f"[告警] 今日早报自动化流水线运行失败 ({date_str})"
        send_email(subject, alert_html)
    except Exception as exc:
        print(f"[WARN] Failed to send failure alert email: {exc}")
    return 0

def run_pipeline(dry_run: bool = False, no_email: bool = False, test_sources: bool = False, force: bool = False) -> int:
    if test_sources:
        print("[INFO] Testing sources connectivity...")
        config = load_sources_config()
        total_items = 0
        for cat, sources in config.items():
            print(f"\n--- Checking category: {cat} ---")
            for s in sources:
                articles = fetch_feed(s, max_items=5)
                print(f"[{s['name']}] fetched {len(articles)} items.")
                total_items += len(articles)
        print(f"\n[DONE] Finished sources check, total valid articles: {total_items}")
        return 0

    date_str = get_current_date_str()
    site_url = os.getenv("SITE_URL", "https://XuliangWang-econ.github.io/morningnews")

    # 防重复发信机制：如果今天已经成功生成发信过，且非强制模式，则跳过
    if not force and not dry_run and check_already_sent_today(date_str, site_url):
        print(f"[INFO] Morning news for {date_str} has already been sent today. Skipping duplicate dispatch.")
        return 0

    print(f"[INFO] Starting Morning News pipeline for {date_str}...")

    # 获取前一日已推送记录用于跨天去重
    latest_data = fetch_latest_metadata(site_url)
    prev_urls, prev_titles = extract_previous_digest_context(latest_data, date_str)
    if prev_titles:
        print(f"      Loaded {len(prev_titles)} previous titles ({len(prev_urls)} URLs) for cross-day deduplication.")

    # 1. 并发抓取所有源并收集健康统计
    print("[1/4] Fetching news from RSS feeds concurrently...")
    articles_by_cat, source_health = fetch_all_categories_with_health()
    total_fetched = sum(len(v) for v in articles_by_cat.values())
    print(f"      Total fetched: {total_fetched} raw articles ({source_health.succeeded}/{source_health.total} sources healthy).")
    if total_fetched == 0:
        print("[ERROR] Total fetched articles is 0 across all sources! Aborting pipeline to avoid hallucinated digest.")
        return 1

    articles_by_cat = filter_previously_sent_articles(articles_by_cat, prev_urls)

    # 弱依赖拉取隔夜行情快照（失败不影响主流程）
    market_snapshot = fetch_market_snapshot()
    if market_snapshot:
        print(f"      Fetched {len(market_snapshot)} overnight market quotes.")

    # 弱依赖拉取 Polymarket 热门时政与宏观预测赔率（失败不影响主流程）
    prediction_markets = fetch_polymarket_highlights(limit=4)
    if prediction_markets:
        print(f"      Fetched {len(prediction_markets)} Polymarket highlights, translating to Chinese...")
        prediction_markets = translate_prediction_markets(prediction_markets)

    # 2. LLM 提炼
    print("[2/4] Processing through LLM pipeline...")
    digest = generate_morning_digest(
        articles_by_cat,
        target_date_str=date_str,
        previous_titles=prev_titles
    )
    digest.market_snapshot = market_snapshot
    digest.source_health = source_health
    digest.prediction_markets = prediction_markets
    print(f"      LLM Digest generated: '{digest.headline_quote}'")

    # 3. 邮件推送（先发送并确认成功，发信成功后才标记 email_sent=True）
    if dry_run or no_email:
        print("[3/4] Email sending skipped (--dry-run or --no-email flag active).")
    else:
        print("[3/4] Rendering email and dispatching via SMTP...")
        email_html = render_email_html(digest, site_url=site_url)
        subject = f"今日早报 · {digest.headline_quote} ({digest.date_str})"
        success = send_email(subject, email_html)
        if not success:
            print("[ERROR] Failed to send email via SMTP! Aborting pipeline with exit code 1.")
            return 1
        digest.email_sent = True
        print("      [SUCCESS] Email sent successfully.")

    # 4. 渲染并保存 Web 产物（合并线上历史归档索引）
    print("[4/4] Rendering Web dashboard and saving artifacts to public/...")
    remote_archive_dates = fetch_remote_archive_dates(site_url)
    save_web_artifacts(
        digest,
        output_dir="public",
        site_url=site_url,
        remote_archive_dates=remote_archive_dates
    )

    print("[SUCCESS] Morning News pipeline finished successfully!")
    return 0

def main():
    parser = argparse.ArgumentParser(description="Personal Morning News Platform")
    parser.add_argument("--dry-run", action="store_true", help="Run pipeline and save web artifacts without sending email")
    parser.add_argument("--no-email", action="store_true", help="Skip sending email")
    parser.add_argument("--test-sources", action="store_true", help="Test news sources connectivity only")
    parser.add_argument("--force", action="store_true", help="Force run even if today's digest was already sent")
    parser.add_argument("--send-failure-alert", action="store_true", help="Send a short failure alert email via SMTP")
    parser.add_argument("--run-url", type=str, default="", help="GitHub Actions run URL for failure alert")
    args = parser.parse_args()

    if args.send_failure_alert:
        sys.exit(send_failure_alert(get_current_date_str(), run_url=args.run_url))

    sys.exit(run_pipeline(dry_run=args.dry_run, no_email=args.no_email, test_sources=args.test_sources, force=args.force))

if __name__ == "__main__":
    main()
