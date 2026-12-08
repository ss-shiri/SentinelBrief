import hashlib
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path

import feedparser
import requests

ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT_DIR / "data"
NEWS_FILE = DATA_DIR / "news.json"
SEEN_FILE = DATA_DIR / "seen_ids.json"

# لیست منابع اولیه با تگ پیش‌فرض منبع و کشور (قابل توسعه)
SOURCES = [
    {"name": "The Record", "country": "US", "url": "https://therecord.media/feed"},
    {"name": "Bellingcat", "country": "Global", "url": "https://www.bellingcat.com/feed/"},
    {"name": "ISW", "country": "Global", "url": "https://www.understandingwar.org/rss.xml"},
    {"name": "CISA", "country": "US", "url": "https://www.cisa.gov/news.xml"},
    {"name": "NCSC UK", "country": "UK", "url": "https://www.ncsc.gov.uk/api/1/services/v1/all-rss-feed.xml"},
    {"name": "War on the Rocks", "country": "US", "url": "https://warontherocks.com/feed/"},
    {"name": "Defense News", "country": "US", "url": "https://www.defensenews.com/arc/outboundfeeds/rss/"},
    {"name": "Lawfare", "country": "US", "url": "https://www.lawfaremedia.org/rss.xml"},
]

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "").strip()

MAX_ITEMS_PER_RUN = 12
MAX_ARCHIVE_ITEMS = 240


def make_id(link: str, title: str) -> str:
    raw = f"{link.strip()}|{title.strip()}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:16]


def load_json(path: Path, default):
    if not path.exists():
        return default
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def save_json(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)


def enrich_with_gemini(title_en: str, summary_en: str, default_country: str) -> dict:
    fallback = {
        "title_fa": title_en,
        "summary_fa": summary_en[:240] if summary_en else title_en,
        "country": default_country,
    }
    if not GEMINI_API_KEY:
        return fallback

    prompt = (
        "You are a bilingual intelligence and security news editor. "
        "Given an English news headline and snippet, return ONLY valid JSON with keys: "
        "'title_fa' (concise accurate Persian headline), "
        "'summary_fa' (1-2 sentence accurate Persian summary using precise security/military/cyber terms), "
        "and 'country' (short tag like US, UK, IL, RU, IR, CN, EU, or Global).\n\n"
        f"Default Country: {default_country}\n"
        f"Title (EN): {title_en}\n"
        f"Summary (EN): {summary_en}"
    )

    endpoint = (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        f"gemini-2.5-flash:generateContent?key={GEMINI_API_KEY}"
    )
    body = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"responseMimeType": "application/json"},
    }

    try:
        resp = requests.post(endpoint, json=body, timeout=25)
        resp.raise_for_status()
        data = resp.json()
        text_out = data["candidates"][0]["content"]["parts"][0]["text"]
        parsed = json.loads(text_out)
        return {
            "title_fa": str(parsed.get("title_fa") or title_en).strip(),
            "summary_fa": str(parsed.get("summary_fa") or fallback["summary_fa"]).strip(),
            "country": str(parsed.get("country") or default_country).strip() or default_country,
        }
    except Exception:
        return fallback


def send_to_telegram(item: dict) -> bool:
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        return False

    message = (
        f"🛡 *SentinelBrief*\n"
        f"🏷 منبع: `{item['source']}` | 🌍 کشور: `#{item['country']}`\n\n"
        f"*{item['title_fa']}*\n"
        f"{item['summary_fa']}\n\n"
        f"🇬🇧 _{item['title_en']}_\n"
        f"🔗 [مشاهده منبع اصلی]({item['link']})"
    )

    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    payload = {
        "chat_id": TELEGRAM_CHAT_ID,
        "text": message,
        "parse_mode": "Markdown",
        "disable_web_page_preview": False,
    }
    try:
        r = requests.post(url, json=payload, timeout=20)
        return r.ok
    except Exception:
        return False


def main() -> None:
    archive = load_json(NEWS_FILE, [])
    seen_ids = set(load_json(SEEN_FILE, []))
    new_items = []

    for src in SOURCES:
        try:
            parsed = feedparser.parse(src["url"])
        except Exception:
            continue

        for entry in parsed.entries[:5]:
            title_en = (entry.get("title") or "").strip()
            link = (entry.get("link") or "").strip()
            summary_raw = (entry.get("summary") or entry.get("description") or "").strip()
            summary_clean = " ".join(summary_raw.replace("\n", " ").split())[:320]

            if not title_en or not link:
                continue

            item_id = make_id(link, title_en)
            if item_id in seen_ids:
                continue

            enriched = enrich_with_gemini(title_en, summary_clean, src["country"])
            now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

            record = {
                "id": item_id,
                "published_at": now_iso,
                "source": src["name"],
                "country": enriched["country"],
                "title_fa": enriched["title_fa"],
                "title_en": title_en,
                "summary_fa": enriched["summary_fa"],
                "summary_en": summary_clean,
                "link": link,
            }
            new_items.append(record)
            seen_ids.add(item_id)

            if len(new_items) >= MAX_ITEMS_PER_RUN:
                break
        if len(new_items) >= MAX_ITEMS_PER_RUN:
            break

    if new_items:
        updated_archive = (new_items + archive)[:MAX_ARCHIVE_ITEMS]
        save_json(NEWS_FILE, updated_archive)
        save_json(SEEN_FILE, sorted(seen_ids))

        for item in reversed(new_items):
            send_to_telegram(item)
            time.sleep(1.2)


if __name__ == "__main__":
    main()
