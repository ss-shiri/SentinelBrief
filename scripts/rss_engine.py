import hashlib
import html
import json
import re
from datetime import datetime, timezone
from pathlib import Path

import feedparser
import requests

ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT_DIR / "data"
NEWS_FILE = DATA_DIR / "news.json"

RSS_SOURCES = [
    {"name": "CISA", "country": "US", "url": "https://www.cisa.gov/news.xml"},
    {"name": "The Record", "country": "US", "url": "https://therecord.media/feed"},
    {"name": "BleepingComputer", "country": "US", "url": "https://www.bleepingcomputer.com/feed/"},
    {"name": "Bellingcat", "country": "Global", "url": "https://www.bellingcat.com/feed/"},
    {"name": "NCSC UK", "country": "UK", "url": "https://www.ncsc.gov.uk/api/1/services/v1/all-rss-feed.xml"},
    {"name": "Microsoft Security", "country": "US", "url": "https://www.microsoft.com/en-us/security/blog/feed/"},
    {"name": "Unit 42", "country": "US", "url": "https://unit42.paloaltonetworks.com/feed/"},
    {"name": "Cisco Talos", "country": "US", "url": "https://blog.talosintelligence.com/rss/"},
    {"name": "Lawfare", "country": "US", "url": "https://www.lawfaremedia.org/rss.xml"},
]

HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; SentinelBriefBot/1.0; +https://github.com/ss-shiri/SentinelBrief)",
    "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml, text/html, */*",
}


def clean_text(raw: str, max_len: int = 1200) -> str:
    if not raw:
        return ""
    no_scripts = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", raw, flags=re.S | re.I)
    no_tags = re.sub(r"<[^>]+>", " ", no_scripts)
    unescaped = html.unescape(no_tags)
    return re.sub(r"\s+", " ", unescaped).strip()[:max_len]


def make_id(link: str, title: str) -> str:
    return hashlib.sha256(f"{link.strip()}|{title.strip()}".encode("utf-8")).hexdigest()[:16]


def format_date(entry: dict) -> str:
    parsed_time = entry.get("published_parsed") or entry.get("updated_parsed")
    if parsed_time:
        try:
            dt = datetime(*parsed_time[:6], tzinfo=timezone.utc)
            return dt.strftime("%Y-%m-%d %H:%M UTC")
        except Exception:
            pass
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def crawl_rss(source: dict) -> list:
    """کرالر: فید RSS را واکشی و آیتم‌ها را استخراج می‌کند."""
    try:
        resp = requests.get(source["url"], headers=HEADERS, timeout=20)
        resp.raise_for_status()
        parsed = feedparser.parse(resp.content)
        entries = getattr(parsed, "entries", []) or []
        print(f"[CRAWL] {source['name']}: HTTP {resp.status_code}, {len(entries)} entries")
        return entries
    except Exception as exc:
        print(f"[CRAWL-ERR] {source['name']}: {exc}")
        return []


def scrape_article_body(url: str, fallback_summary: str) -> str:
    """اسکرپر: پاراگراف‌های اصلی صفحه خبر را می‌گیرد؛ در صورت خطا به خلاصه RSS برمی‌گردد."""
    if not url or not url.startswith("http"):
        return fallback_summary
    try:
        resp = requests.get(url, headers=HEADERS, timeout=15)
        resp.raise_for_status()
        paragraphs = re.findall(r"<p[^>]*>(.*?)</p>", resp.text, flags=re.S | re.I)
        cleaned_paras = [clean_text(p, 400) for p in paragraphs]
        meaningful = [p for p in cleaned_paras if len(p) > 50]
        if meaningful:
            return " ".join(meaningful[:4])[:900]
        return fallback_summary
    except Exception:
        return fallback_summary


def collect_from_rss(max_items: int = 20) -> list:
    """کالکتور: آیتم‌های جدید را از کرالر می‌گیرد و با متن اسکرپ‌شده می‌سازد."""
    existing = []
    if NEWS_FILE.exists():
        try:
            loaded = json.loads(NEWS_FILE.read_text(encoding="utf-8"))
            if isinstance(loaded, list):
                existing = loaded
        except Exception:
            existing = []

    seen_ids = {row.get("id") for row in existing if isinstance(row, dict) and row.get("id")}
    collected = []

    for src in RSS_SOURCES:
        entries = crawl_rss(src)
        for entry in entries[:5]:
            title = clean_text(entry.get("title") or "", 240)
            link = (entry.get("link") or "").strip()
            rss_summary = clean_text(entry.get("summary") or entry.get("description") or title, 400)

            if not title:
                continue
            if not link:
                link = src["url"]

            item_id = make_id(link, title)
            if item_id in seen_ids:
                continue

            body_text = scrape_article_body(link, rss_summary)
            record = {
                "id": item_id,
                "published_at": format_date(entry),
                "source": src["name"],
                "country": src["country"],
                "title_fa": title,
                "title_en": title,
                "summary_fa": body_text[:320],
                "summary_en": body_text[:320],
                "body": body_text,
                "link": link,
            }
            collected.append(record)
            seen_ids.add(item_id)

            if len(collected) >= max_items:
                break
        if len(collected) >= max_items:
            break

    merged = (collected + existing)[:150]
    NEWS_FILE.parent.mkdir(parents=True, exist_ok=True)
    NEWS_FILE.write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[COLLECT] Added {len(collected)} new items -> Total: {len(merged)}")
    return collected


if __name__ == "__main__":
    collect_from_rss()
