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

RSS_SOURCES = [
    {"name": "CISA", "country": "US", "url": "https://www.cisa.gov/news.xml"},
    {"name": "The Record", "country": "US", "url": "https://therecord.media/feed"},
    {"name": "The Hacker News", "country": "Global", "url": "https://feeds.feedburner.com/TheHackersNews"},
    {"name": "BleepingComputer", "country": "US", "url": "https://www.bleepingcomputer.com/feed/"},
    {"name": "Bellingcat", "country": "Global", "url": "https://www.bellingcat.com/feed/"},
    {"name": "NCSC UK", "country": "UK", "url": "https://www.ncsc.gov.uk/api/1/services/v1/all-rss-feed.xml"},
    {"name": "Microsoft Security", "country": "US", "url": "https://www.microsoft.com/en-us/security/blog/feed/"},
    {"name": "Unit 42", "country": "US", "url": "https://unit42.paloaltonetworks.com/feed/"},
    {"name": "Cisco Talos", "country": "US", "url": "https://blog.talosintelligence.com/rss/"},
    {"name": "Lawfare", "country": "US", "url": "https://www.lawfaremedia.org/rss.xml"},
]

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "").strip()

MAX_ITEMS_PER_RUN = 20
MAX_ARCHIVE_ITEMS = 200

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml, text/html, */*",
}


def clean_text(raw: str, max_len: int = 900) -> str:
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


def normalize_country(tag: str, fallback: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_-]", "", (tag or "").strip())
    if not cleaned:
        return fallback
    if cleaned.lower() == "global":
        return "Global"
    return cleaned.upper()[:10]


def strip_json_fence(raw_text: str) -> str:
    text = (raw_text or "").strip()
    text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*```$", "", text)
    return text.strip()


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


def scrape_article_body(url: str, fallback_summary: str) -> str:
    if not url or not url.startswith("http"):
        return fallback_summary
    try:
        resp = requests.get(url, headers=HEADERS, timeout=15)
        resp.raise_for_status()
        paragraphs = re.findall(r"<p[^>]*>(.*?)</p>", resp.text, flags=re.S | re.I)
        cleaned_paras = [clean_text(p, 350) for p in paragraphs]
        meaningful = [p for p in cleaned_paras if len(p) > 50]
        if meaningful:
            return " ".join(meaningful[:4])[:900]
        return fallback_summary
    except Exception:
        return fallback_summary


def enrich_with_gemini(title_en: str, body_en: str, default_country: str) -> dict:
    fallback = {
        "title_fa": title_en,
        "summary_fa": body_en[:280] if body_en else title_en,
        "country": normalize_country(default_country, "Global"),
    }
    if not GEMINI_API_KEY:
        return fallback

    prompt = (
        "You are a bilingual security and intelligence news editor. "
        "Given an English title and text, return ONLY valid JSON with keys: "
        "'title_fa', 'summary_fa' (1-2 accurate Persian sentences), and 'country' (US, UK, IL, RU, IR, CN, EU, or Global).\n\n"
        f"Default Country: {default_country}\n"
        f"Title (EN): {title_en}\n"
        f"Text (EN): {body_en[:500]}"
    )
    endpoint = (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        f"gemini-2.5-flash:generateContent?key={GEMINI_API_KEY}"
    )
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"responseMimeType": "application/json"},
    }
    try:
        resp = requests.post(endpoint, json=payload, timeout=25)
        resp.raise_for_status()
        raw_out = resp.json()["candidates"][0]["content"]["parts"][0]["text"]
        parsed = json.loads(strip_json_fence(raw_out))
        return {
            "title_fa": str(parsed.get("title_fa") or title_en).strip(),
            "summary_fa": str(parsed.get("summary_fa") or fallback["summary_fa"]).strip(),
            "country": normalize_country(str(parsed.get("country") or ""), default_country),
        }
    except Exception as exc:
        print(f"[WARN] Gemini fallback: {exc}")
        return fallback


def send_to_telegram(item: dict) -> None:
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        return
    msg = (
        f"🛡 <b>SentinelBrief</b>\n"
        f"🏷 <code>{html.escape(item['source'])}</code> | 🌍 <code>#{html.escape(item['country'])}</code>\n\n"
        f"<b>{html.escape(item['title_fa'])}</b>\n"
        f"{html.escape(item['summary_fa'])}\n\n"
        f"🇬🇧 <i>{html.escape(item['title_en'])}</i>\n"
        f"🔗 <a href=\"{html.escape(item['link'], quote=True)}\">منبع اصلی</a>"
    )
    try:
        requests.post(
            f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage",
            json={"chat_id": TELEGRAM_CHAT_ID, "text": msg, "parse_mode": "HTML"},
            timeout=20,
        )
    except Exception as exc:
        print(f"[WARN] Telegram error: {exc}")


def main() -> None:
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
            enriched = enrich_with_gemini(title, body_text, src["country"])

            collected.append({
                "id": item_id,
                "published_at": format_date(entry),
                "source": src["name"],
                "country": enriched["country"],
                "title_fa": enriched["title_fa"],
                "title_en": title,
                "summary_fa": enriched["summary_fa"],
                "summary_en": body_text[:320],
                "body": body_text,
                "link": link,
            })
            seen_ids.add(item_id)

            if len(collected) >= MAX_ITEMS_PER_RUN:
                break
        if len(collected) >= MAX_ITEMS_PER_RUN:
            break

    merged = (collected + existing)[:MAX_ARCHIVE_ITEMS]
    NEWS_FILE.parent.mkdir(parents=True, exist_ok=True)
    NEWS_FILE.write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[DONE] New={len(collected)}, Total={len(merged)}")

    for item in reversed(collected):
        send_to_telegram(item)
        time.sleep(1)


if __name__ == "__main__":
    main()
