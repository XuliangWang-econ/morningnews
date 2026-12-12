import sys
import re
import html
import calendar
from concurrent.futures import ThreadPoolExecutor
import yaml
import httpx
import feedparser
from datetime import datetime, timezone
from typing import List, Dict, Optional, Tuple
from src.models import RawArticle, SourceHealth

# 确保在 Windows 控制台输出 Unicode 字符时不崩溃
if sys.stdout and hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

def clean_html_tags(raw_html: str) -> str:
    if not raw_html:
        return ""
    clean = re.sub(r"<[^>]+>", "", raw_html)
    clean = html.unescape(clean)
    return " ".join(clean.split()).strip()

def extract_published_datetime(entry) -> Optional[datetime]:
    if getattr(entry, "published_parsed", None):
        try:
            # feedparser 提供的 published_parsed 是 UTC 9 元组，用 calendar.timegm 转换为 UTC 时间戳
            secs = calendar.timegm(entry.published_parsed)
            return datetime.fromtimestamp(secs, tz=timezone.utc)
        except Exception:
            pass
    if getattr(entry, "updated_parsed", None):
        try:
            secs = calendar.timegm(entry.updated_parsed)
            return datetime.fromtimestamp(secs, tz=timezone.utc)
        except Exception:
            pass
    return None

def is_within_max_age(pub_dt: Optional[datetime], max_age_hours: int = 36) -> bool:
    if pub_dt is None:
        # 如果源本身完全不带日期，默认保留
        return True
    now = datetime.now(timezone.utc)
    # 如果文章发布时间早于当前时间 max_age_hours 以前，视为陈旧内容过滤掉
    age_seconds = (now - pub_dt).total_seconds()
    if age_seconds > max_age_hours * 3600:
        return False
    return True

def parse_rss_content(content_bytes_or_str, source_name: str, max_items: int = 10, max_age_hours: int = 36) -> List[RawArticle]:
    feed = feedparser.parse(content_bytes_or_str)
    articles: List[RawArticle] = []
    
    for entry in feed.entries:
        if len(articles) >= max_items:
            break
            
        pub_dt = extract_published_datetime(entry)
        if not is_within_max_age(pub_dt, max_age_hours=max_age_hours):
            continue

        title = clean_html_tags(getattr(entry, "title", ""))
        url = getattr(entry, "link", "")
        summary = clean_html_tags(getattr(entry, "summary", getattr(entry, "description", "")))
        if not title or not url:
            continue
        articles.append(RawArticle(
            title=title,
            summary=summary[:650],
            url=url,
            source_name=source_name,
            published_at=pub_dt
        ))
    return articles

def load_sources_config(config_path: str = "config/sources.yaml") -> Dict[str, List[Dict]]:
    with open(config_path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)

def fetch_feed_with_status(
    source_info: Dict,
    timeout_secs: float = 12.0,
    max_items: int = 10,
    retries: int = 2
) -> Tuple[List[RawArticle], bool]:
    """Fetch a single RSS feed and return (articles, succeeded_bool)."""
    name = source_info.get("name", "Unknown")
    url = source_info.get("url", "")
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
        "Accept": "application/rss+xml, application/xml, text/xml, */*"
    }
    
    last_err: Optional[Exception] = None
    for attempt in range(1, retries + 1):
        try:
            with httpx.Client(timeout=timeout_secs, follow_redirects=True, headers=headers) as client:
                resp = client.get(url)
                resp.raise_for_status()
                # 使用 resp.content 字节流让 feedparser 自主探测编码，避免多语言乱码
                return parse_rss_content(resp.content, source_name=name, max_items=max_items), True
        except Exception as exc:
            last_err = exc
            if attempt < retries:
                # 瞬时错误短暂重试
                continue
    
    safe_msg = str(last_err).encode("ascii", "replace").decode("ascii")
    print(f"[WARN] Failed to fetch feed '{name}' after {retries} attempts: {safe_msg}")
    return [], False

def fetch_feed(source_info: Dict, timeout_secs: float = 12.0, max_items: int = 10, retries: int = 2) -> List[RawArticle]:
    articles, _ = fetch_feed_with_status(
        source_info,
        timeout_secs=timeout_secs,
        max_items=max_items,
        retries=retries,
    )
    return articles

_META_DESC_PATTERNS = [
    re.compile(
        r'<meta\b[^>]*?(?:property|name)\s*=\s*["\'](?:og:description|twitter:description|description)["\'][^>]*?content\s*=\s*["\']([^"\']+)["\']',
        re.IGNORECASE | re.DOTALL,
    ),
    re.compile(
        r'<meta\b[^>]*?content\s*=\s*["\']([^"\']+)["\'][^>]*?(?:property|name)\s*=\s*["\'](?:og:description|twitter:description|description)["\']',
        re.IGNORECASE | re.DOTALL,
    ),
]

def fetch_meta_description(url: str, timeout_secs: float = 3.0) -> str:
    """Fetch og:description or meta description from a direct publisher URL; returns '' on any failure."""
    if not url:
        return ""
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    }
    try:
        with httpx.Client(timeout=timeout_secs, follow_redirects=True, headers=headers) as client:
            resp = client.get(url)
            resp.raise_for_status()
            head_html = resp.text[:32768]
            for pattern in _META_DESC_PATTERNS:
                match = pattern.search(head_html)
                if match:
                    cleaned = clean_html_tags(match.group(1))
                    if cleaned:
                        return cleaned[:650]
    except Exception:
        pass
    return ""

def enrich_empty_summaries(
    articles_by_cat: Dict[str, List[RawArticle]],
    max_enrich: int = 12,
    max_workers: int = 6
) -> Dict[str, List[RawArticle]]:
    """Concurrently enrich up to max_enrich direct-URL articles whose RSS summary is empty."""
    targets: List[RawArticle] = []
    for articles in articles_by_cat.values():
        for art in articles:
            if not art.summary and not art.url.startswith("https://news.google.com/"):
                targets.append(art)
                if len(targets) >= max_enrich:
                    break
        if len(targets) >= max_enrich:
            break

    if not targets:
        return articles_by_cat

    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = [(art, executor.submit(fetch_meta_description, art.url)) for art in targets]
        for art, fut in futures:
            try:
                desc = fut.result()
                if desc:
                    art.summary = desc
            except Exception:
                continue

    return articles_by_cat

def fetch_all_categories_with_health(
    config_path: str = "config/sources.yaml",
    max_workers: int = 6
) -> Tuple[Dict[str, List[RawArticle]], SourceHealth]:
    """Concurrently fetch all configured RSS feeds and report source health."""
    config = load_sources_config(config_path)
    results: Dict[str, List[RawArticle]] = {cat: [] for cat in config.keys()}
    tasks = []

    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        for category, sources in config.items():
            for src in sources:
                fut = executor.submit(fetch_feed_with_status, src)
                tasks.append((category, src.get("name", "Unknown"), fut))

    total = len(tasks)
    succeeded = 0
    failed_sources: List[str] = []

    for category, name, fut in tasks:
        articles, ok = fut.result()
        results[category].extend(articles)
        if ok:
            succeeded += 1
        else:
            failed_sources.append(name)

    enrich_empty_summaries(results)
    health = SourceHealth(total=total, succeeded=succeeded, failed_sources=failed_sources)
    return results, health

def fetch_all_categories(config_path: str = "config/sources.yaml") -> Dict[str, List[RawArticle]]:
    results, _ = fetch_all_categories_with_health(config_path=config_path)
    return results
