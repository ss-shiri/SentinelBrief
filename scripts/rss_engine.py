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
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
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
    try:
        resp = requests.get(source["url"], headers=HEADERS, timeout=20)
        resp.raise_for_status()
        parsed = feedparser.parse(resp.content)
        entries = getattr(parsed, "entries", []) or []
        print(f"[CRAWL] {source['name']}: HTTP {resp.status_code}, entries={len(entries)}")
        return entries
    except Exception as exc:
        print(f"[CRAWL-ERR] {source['name']}: {exc}")
        return []


def collect_from_rss(max_items: int = 20) -> list:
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
    raw_seen_count = 0
    skipped_empty = 0
    skipped_duplicate = 0

    for src in RSS_SOURCES:
        entries = crawl_rss(src)
        raw_seen_count += len(entries[:5])
        for entry in entries[:5]:
            title = clean_text(entry.get("title")
