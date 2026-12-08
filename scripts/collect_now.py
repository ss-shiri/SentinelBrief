import hashlib
import html
import json
import re
from datetime import datetime, timezone
from pathlib import Path

import feedparser
import requests

ROOT_DIR = Path(__file__).resolve().parent.parent
NEWS_FILE = ROOT_DIR / "data" / "news.json"

FEEDS = [
    {"name": "The Hacker News", "country": "Global", "url": "https://feeds.feedburner.com/TheHackersNews"},
    {"name": "BleepingComputer", "country": "US", "url": "https://www.bleepingcomputer.com/feed/"},
    {"name": "CISA", "country": "US", "url": "https://www.cisa.gov/news.xml"},
    {"name": "The Record", "country": "US", "url": "https://therecord.media/feed"},
    {"name": "Bellingcat", "country": "Global", "url": "https://www.bellingcat.com/feed/"},
]

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Accept": "application/rss+xml, application/xml, text/xml, */*",
}


def clean(text: str, limit: int = 300) -> str:
    if not text:
        return ""
    no_tags = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", html.unescape(no_tags)).strip()[:limit]


def make_id(link: str, title: str) -> str:
    return hashlib.sha256(f"{link}|{title}".encode("utf-8")).hexdigest()[:16]


def main() -> None:
    existing = []
    if NEWS_FILE.exists():
        try:
            loaded = json.loads(NEWS_FILE.read_text(encoding="utf-8"))
            if isinstance(loaded, list):
                existing = loaded
        except Exception:
            existing = []

    seen_ids = {item.get("id") for item in existing if isinstance(item, dict) and item.get("id")}
    collected = []

    for feed in FEEDS:
        try:
            resp = requests.get(feed["url"], headers=HEADERS, timeout=20)
            resp.raise_for_status()
            parsed = feedparser.parse(resp.content)
            entries = getattr(parsed, "entries", []) or []
            print(f"[OK] {feed['name']}: {len(entries)} entries")

            for entry in entries[:5]:
                title = clean(entry.get("title") or "", 220)
                link = (entry.get("link") or "").strip()
                summary = clean(entry.get("summary") or entry.get("description") or title, 300)
                if not title:
                    continue
                if not link:
                    link = feed["url"]

                item_id = make_id(link, title)
                if item_id in seen_ids:
                    continue

                seen_ids.add(item_id)
                collected.append({
                    "id": item_id,
                    "published_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
                    "source": feed["name"],
                    "country": feed["country"],
                    "title_fa": title,
                    "title_en": title,
                    "summary_fa": summary,
                    "summary_en": summary,
                    "link": link,
                })
        except Exception as exc:
            print(f"[FAIL] {feed['name']}: {exc}")

    merged = (collected + existing)[:100]
    NEWS_FILE.parent.mkdir(parents=True, exist_ok=True)
    NEWS_FILE.write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[DONE] Added {len(collected)} new items. Total in data/news.json: {len(merged)}")


if __name__ == "__main__":
    main()
