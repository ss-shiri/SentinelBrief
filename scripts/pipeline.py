import hashlib
import html
import json
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path

import feedparser
import requests

ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT_DIR / "data"
NEWS_FILE = DATA_DIR / "news.json"
SEEN_FILE = DATA_DIR / "seen_ids.json"

SOURCES = [
    {"name": "CISA", "country": "US", "url": "[https://www.cisa.gov/news.xml](https://www.cisa.gov/news.xml)"},
    {"name": "The Record", "country": "US", "url": "[https://therecord.media/feed](https://therecord.media/feed)"},
    {"name": "The Hacker News", "country": "Global", "url": "[https://feeds.feedburner.com/TheHackersNews](https://feeds.feedburner.com/TheHackersNews)"},
    {"name": "BleepingComputer", "country": "US", "url": "[https://www.bleepingcomputer.com/feed/](https://www.bleepingcomputer.com/feed/)"},
    {"name": "Bellingcat", "country": "Global", "url": "[https://www.bellingcat.com/feed/](https://www.bellingcat.com/feed/)"},
    {"name": "NCSC UK", "country": "UK", "url": "[https://www.ncsc.gov.uk/api/1/services/v1/all-rss-feed.xml](https://www.ncsc.gov.uk/api/1/services/v1/all-rss-feed.xml)"},
    {"name": "Microsoft Security", "country": "US", "url": "[https://www.microsoft.com/en-us/security/blog/feed/](https://www.microsoft.com/en-us/security/blog/feed/)"},
    {"name": "Unit 42", "country": "US", "url": "[https://unit42.paloaltonetworks.com/feed/](https://unit42.paloaltonetworks.com/feed/)"},
    {"name": "Cisco Talos", "country": "US", "url": "[https://blog.talosintelligence.com/rss/](https://blog.talosintelligence.com/rss/)"},
    {"name": "Securelist", "country": "RU", "url": "[https://securelist.com/feed/](https://securelist.com/feed/)"},
    {"name": "Lawfare", "country": "US", "url": "[https://www.lawfaremedia.org/rss.xml](https://www.lawfaremedia.org/rss.xml)"},
]

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "").strip()

MAX_ITEMS_PER_RUN = 15
MAX_ARCHIVE_ITEMS = 240
MAX_SEEN_IDS = 2000
REQUEST_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml, */*",
}


def make_id(link: str, title: str) -> str:
    raw = f"{link.strip()}|{title.strip()}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:16]


def clean_html_text(raw_html: str, max_len: int = 320) -> str:
    if not raw_html:
        return ""
    no_tags = re.sub(r"<[^>]+>", " ", raw_html)
    unescaped = html.unescape(no_tags)
    return re.sub(r"\s+", " ", unescaped).strip()[:max_len]


def normalize_country(tag: str, fallback: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_-]", "", (tag or "").strip())
    if not cleaned:
        return fallback
    if cleaned.lower() == "global":
        return "Global"
    return cleaned.upper()[:10]


def load_json(path: Path, default):
    if not path.exists():
        return default
    try:
        with path.open("r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, type(default)) else default
    except Exception as exc:
        print(f"[WARN] Failed reading {path.name}: {exc}")
        return default


def save_json(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)


def fetch_entries(src: dict) -> list:
    try:
        resp = requests.get(src["url"], headers=REQUEST_HEADERS, timeout=20)
        resp.raise_for_status()
        parsed = feedparser.parse(resp.content)
        entries = getattr(parsed, "entries", []) or []
        print(f"[FEED] {src['name']}: HTTP {resp.status_code}, {len(entries)} entries")
        return entries
    except Exception as exc:
        print(f"[ERROR] {src['name']} ({src['url']}): {exc}")
        return []


def format_published_date(entry: dict) -> str:
    parsed_time = entry.get("published_parsed") or entry.get("updated_parsed")
    if parsed_time:
        try:
            dt = datetime(*parsed_time[:6], tzinfo=timezone.utc)
            return dt.strftime("%Y-%m-%d %H:%M UTC")
        except Exception:
            pass
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def strip_json_fence(raw_text: str) -> str:
    text = (raw_text or "").strip()
    text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*```$", "", text)
    return text.strip()


def enrich_with_gemini(title_en: str, summary_en: str, default_country: str) -> dict:
    fallback = {
        "title_fa": title_en,
        "summary_fa": summary_en[:240] if summary_en else title_en,
        "country": normalize_country(default_country, "Global"),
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
        "[https://generativelanguage.googleapis.com/v1beta/models/](https://generativelanguage.googleapis.com/v1beta/models/)"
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
        parsed = json.loads(strip_json_fence(text_out))
        return {
            "title_fa": str(parsed.get("title_fa") or title_en).strip(),
            "summary_fa": str(parsed.get("summary_fa") or fallback["summary_fa"]).strip(),
            "country": normalize_country(str(parsed.get("country") or ""), default_country),
        }
    except Exception as exc:
        print(f"[WARN] Gemini skipped/fallback: {exc}")
        return fallback


def send_to_telegram(item: dict) -> bool:
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        return False

    source_esc = html.escape(item["source"])
    country_esc = html.escape(item["country"])
    title_fa_esc = html.escape(item["title_fa"])
    summary_fa_esc = html.escape(item["summary_fa"])
    title_en_esc = html.escape(item["title_en"])
    link_esc = html.escape(item["link"], quote=True)

    message = (
        f"🛡 <b>SentinelBrief</b>\n"
        f"🏷 منبع: <code>{source_esc}</code> | 🌍 کشور: <code>#{country_esc}</code>\n\n"
        f"<b>{title_fa_esc}</b>\n"
        f"{summary_fa_esc}\n\n"
        f"🇬🇧 <i>{title_en_esc}</i>\n"
        f"🔗 <a href=\"{link_esc}\">مشاهده منبع اصلی</a>"
    )

    url = f"[https://api.telegram.org/bot](https://api.telegram.org/bot){TELEGRAM_BOT_TOKEN}/sendMessage"
    payload = {
        "chat_id": TELEGRAM_CHAT_ID,
        "text": message,
        "parse_mode": "HTML",
        "disable_web_page_preview": False,
    }
    try:
        r = requests.post(url, json=payload, timeout=20)
        if not r.ok:
            print(f"[WARN] Telegram API {r.status_code}: {r.text[:160]}")
        return r.ok
    except Exception as exc:
        print(f"[WARN] Telegram failed: {exc}")
        return False


def main() -> None:
    archive = load_json(NEWS_FILE, [])
    seen_list = load_json(SEEN_FILE, [])
    seen_set = set(seen_list)
    new_items = []

    for src in SOURCES:
        entries = fetch_entries(src)
        for entry in entries[:6]:
            title_en = clean_html_text(entry.get("title") or "", max_len=240)
            link = (entry.get("link") or "").strip()
            summary_raw = entry.get("summary") or entry.get("description") or ""
            summary_clean = clean_html_text(summary_raw, max_len=320)

            if not title_en or not link:
                continue

            item_id = make_id(link, title_en)
            if item_id in seen_set:
                continue

            enriched = enrich_with_gemini(title_en, summary_clean, src["country"])
            pub_date = format_published_date(entry)

            record = {
                "id": item_id,
                "published_at": pub_date,
                "source": src["name"],
                "country": enriched["country"],
                "title_fa": enriched["title_fa"],
                "title_en": title_en,
                "summary_fa": enriched["summary_fa"],
                "summary_en": summary_clean,
                "link": link,
            }
            new_items.append(record)
            seen_set.add(item_id)
            seen_list.append(item_id)

            if len(new_items) >= MAX_ITEMS_PER_RUN:
                break

        if len(new_items) >= MAX_ITEMS_PER_RUN:
            break

    print(f"[INFO] Real new items collected: {len(new_items)}")
    if new_items:
        updated_archive = (new_items + archive)[:MAX_ARCHIVE_ITEMS]
        trimmed_seen = list(dict.fromkeys(seen_list))[-MAX_SEEN_IDS:]
        save_json(NEWS_FILE, updated_archive)
        save_json(SEEN_FILE, trimmed_seen)

        for item in reversed(new_items):
            send_to_telegram(item)
            time.sleep(1.2)


if __name__ == "__main__":
    main()
