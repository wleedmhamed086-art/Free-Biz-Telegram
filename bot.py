import asyncio
import html
import logging
import os
import re
import tempfile
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import edge_tts
import requests
from mutagen.mp3 import MP3
from openai import OpenAI

from content import build_post

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
log = logging.getLogger("free-biz")

COMMONS_API = "https://commons.wikimedia.org/w/api.php"
VOICE = os.getenv("TTS_VOICE", "ar-SA-HamedNeural")

def clean_for_speech(value):
    value = re.sub(r"<[^>]+>", " ", value)
    value = html.unescape(value)
    value = re.sub(r"#\S+", "", value)
    return re.sub(r"\s+", " ", value).strip()

def image_search_term(post):
    p = post.lower()
    topics = [
        (("بيع", "مبيعات", "تفاوض", "عميل"), "small business sales customer conversation"),
        (("تسويق", "إعلان", "محتوى", "جمهور"), "small business marketing strategy planning"),
        (("متجر", "تجارة إلكترونية", "منتج"), "ecommerce small business online shop"),
        (("ربح", "تكلفة", "ميزانية", "مال", "تدفق"), "small business finance bookkeeping"),
        (("عمل حر", "خدمة", "مهارة"), "freelancer working laptop home office"),
        (("مشروع", "فكرة", "سوق", "منافس"), "entrepreneur startup business planning"),
        (("ذكاء اصطناعي", "أتمتة"), "artificial intelligence business computer"),
    ]
    for words, term in topics:
        if any(w in p for w in words):
            return term
    return "small business entrepreneurship"

def fetch_commons_image(post, destination):
    term = image_search_term(post)
    params = {
        "action": "query",
        "format": "json",
        "generator": "search",
        "gsrsearch": f"filetype:bitmap {term}",
        "gsrnamespace": 6,
        "gsrlimit": 8,
        "prop": "imageinfo",
        "iiprop": "url|extmetadata",
        "iiurlwidth": 1200,
    }
    response = requests.get(
        COMMONS_API, params=params,
        headers={"User-Agent": "FreeBizARPublisher/1.0 (Telegram channel publisher)"},
        timeout=30,
    )
    response.raise_for_status()
    pages = response.json().get("query", {}).get("pages", {})
    candidates = list(pages.values())
    for page in candidates:
        info = (page.get("imageinfo") or [{}])[0]
        url = info.get("thumburl") or info.get("url")
        if not url:
            continue
        image = requests.get(url, timeout=45, headers={"User-Agent": "FreeBizARPublisher/1.0"})
        if image.ok and image.headers.get("Content-Type", "").startswith("image/"):
            Path(destination).write_bytes(image.content)
            meta = info.get("extmetadata", {})
            license_name = html.unescape(meta.get("LicenseShortName", {}).get("value", ""))
            description_url = info.get("descriptionurl", "")
            artist = re.sub(r"<[^>]+>", "", meta.get("Artist", {}).get("value", ""))
            artist = html.unescape(artist).strip()[:120]
            return {
                "path": destination,
                "url": description_url,
                "license": license_name[:60],
                "artist": artist,
            }
    raise RuntimeError(f"No usable Wikimedia Commons image found for: {term}")

async def create_speech(text, destination):
    # Measure the generated MP3 and adjust speaking rate to target 20–35 seconds.
    rates = ["+0%", "-10%", "+10%", "-20%", "+20%"]
    best = None
    best_gap = float("inf")
    for rate in rates:
        communicate = edge_tts.Communicate(text, VOICE, rate=rate)
        await communicate.save(destination)
        duration = MP3(destination).info.length
        gap = 0 if 20 <= duration <= 35 else min(abs(duration - 20), abs(duration - 35))
        if gap < best_gap:
            best, best_gap = (rate, duration), gap
        if 20 <= duration <= 35:
            log.info("Audio duration %.1fs at rate %s", duration, rate)
            return duration
    raise RuntimeError(
        f"Audio duration could not be brought into 20–35 seconds; best was "
        f"{best[1]:.1f}s at {best[0]}."
    )

def telegram_upload(token, method, channel, file_path, caption, field_name):
    url = f"https://api.telegram.org/bot{token}/{method}"
    with open(file_path, "rb") as media:
        response = requests.post(
            url,
            data={"chat_id": channel, "caption": caption},
            files={field_name: media},
            timeout=90,
        )
    response.raise_for_status()
    result = response.json()
    if not result.get("ok"):
        raise RuntimeError(f"Telegram {method} failed: {result}")
    return result["result"]

def publish():
    token = os.environ["TELEGRAM_BOT_TOKEN"]
    channel = os.environ["TELEGRAM_CHANNEL"]
    api_key = os.environ["OPENAI_API_KEY"]
    model = os.getenv("OPENAI_MODEL") or "gpt-4o-mini"
    timezone = os.getenv("TIMEZONE", "Africa/Khartoum")

    client = OpenAI(api_key=api_key)
    now = datetime.now(ZoneInfo(timezone))
    post = build_post(client, model, now)
    speech_text = clean_for_speech(post)
    if not speech_text:
        raise RuntimeError("Generated post is empty after text cleanup.")

    with tempfile.TemporaryDirectory(prefix="free-biz-") as tmp:
        image = fetch_commons_image(post, str(Path(tmp) / "post-image.jpg"))
        audio_path = str(Path(tmp) / "post-audio.mp3")
        duration = asyncio.run(create_speech(speech_text, audio_path))

        credit = "الصورة: Wikimedia Commons"
        if image["artist"]:
            credit += f" — {image['artist']}"
        if image["license"]:
            credit += f" ({image['license']})"
        if image["url"]:
            credit += f"\nالمصدر: {image['url']}"
        photo_caption = f"{post}\n\n{credit}"

        photo_result = telegram_upload(
            token, "sendPhoto", channel, image["path"], photo_caption, "photo"
        )
        audio_caption = f"بودكاست بيزنس ببلاش | {duration:.0f} ثانية"
        audio_result = telegram_upload(
            token, "sendAudio", channel, audio_path, audio_caption, "audio"
        )
        log.info(
            "Published photo message_id=%s and audio message_id=%s at %s",
            photo_result.get("message_id"),
            audio_result.get("message_id"),
            now.isoformat(),
        )

if __name__ == "__main__":
    publish()
