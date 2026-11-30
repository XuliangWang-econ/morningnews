import os
import re
import glob
import json
from typing import List, Optional
import httpx
from jinja2 import Environment, FileSystemLoader
from premailer import transform
from src.models import MorningDigest
from src.timezone_utils import get_helsinki_now

TEMPLATE_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "templates")
_DATE_SLUG_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

def get_jinja_env() -> Environment:
    return Environment(loader=FileSystemLoader(TEMPLATE_DIR), autoescape=True)

def render_email_html(digest: MorningDigest, site_url: str = "") -> str:
    env = get_jinja_env()
    tmpl = env.get_template("email.html.j2")
    raw_html = tmpl.render(digest=digest, site_url=site_url)
    return transform(raw_html)

def render_web_html(
    digest: MorningDigest,
    archive_dates: List[str],
    site_url: str = "",
    base_prefix: str = ""
) -> str:
    env = get_jinja_env()
    tmpl = env.get_template("web.html.j2")
    return tmpl.render(
        digest=digest,
        archive_dates=archive_dates,
        site_url=site_url,
        base_prefix=base_prefix
    )

def fetch_remote_archive_dates(site_url: str) -> List[str]:
    """Fetch existing archive date list from remote GitHub Pages data/archives.json."""
    if not site_url:
        return []
    try:
        url = site_url.rstrip("/") + "/data/archives.json"
        headers = {"User-Agent": "MorningNewsBot/1.0"}
        with httpx.Client(timeout=5.0, follow_redirects=True) as client:
            resp = client.get(url, headers=headers)
            if resp.status_code == 200:
                data = resp.json()
                if isinstance(data, list):
                    return [d for d in data if isinstance(d, str) and _DATE_SLUG_RE.match(d)]
    except Exception:
        pass
    return []

def get_archive_dates(
    archive_dir: str,
    current_date_slug: str,
    remote_dates: Optional[List[str]] = None
) -> List[str]:
    dates = set()
    if os.path.exists(archive_dir):
        for path in glob.glob(os.path.join(archive_dir, "*.html")):
            base = os.path.splitext(os.path.basename(path))[0]
            if _DATE_SLUG_RE.match(base):
                dates.add(base)
    if remote_dates:
        for d in remote_dates:
            if isinstance(d, str) and _DATE_SLUG_RE.match(d):
                dates.add(d)
    dates.add(current_date_slug)
    return sorted(list(dates), reverse=True)

def save_web_artifacts(
    digest: MorningDigest,
    output_dir: str = "public",
    site_url: str = "",
    remote_archive_dates: Optional[List[str]] = None
) -> None:
    os.makedirs(output_dir, exist_ok=True)
    archive_dir = os.path.join(output_dir, "archive")
    data_dir = os.path.join(output_dir, "data")
    os.makedirs(archive_dir, exist_ok=True)
    os.makedirs(data_dir, exist_ok=True)

    today_str = get_helsinki_now().strftime("%Y-%m-%d")

    # 合并本地与线上归档历史列表，确保 GitHub Actions 全新环境中下拉框也有历史日期
    archive_dates = get_archive_dates(archive_dir, today_str, remote_dates=remote_archive_dates)

    # 渲染当前主页 index.html（根路径前缀为空）
    index_html = render_web_html(digest, archive_dates=archive_dates, site_url=site_url, base_prefix="")
    with open(os.path.join(output_dir, "index.html"), "w", encoding="utf-8") as f:
        f.write(index_html)

    # 渲染当日归档页（位于 archive/ 下，路径前缀为 ../）
    archive_html = render_web_html(digest, archive_dates=archive_dates, site_url=site_url, base_prefix="../")
    archive_path = os.path.join(archive_dir, f"{today_str}.html")
    with open(archive_path, "w", encoding="utf-8") as f:
        f.write(archive_html)

    # 保存归档日期索引 JSON，供后续 CI 运行时合并历史日期
    archives_json_path = os.path.join(data_dir, "archives.json")
    with open(archives_json_path, "w", encoding="utf-8") as f:
        json.dump(archive_dates, f, indent=2, ensure_ascii=False)

    # 存最新 JSON 数据备份
    json_path = os.path.join(data_dir, "latest.json")
    with open(json_path, "w", encoding="utf-8") as f:
        f.write(digest.model_dump_json(indent=2))
