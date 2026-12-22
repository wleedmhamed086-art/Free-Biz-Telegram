import html
import logging
import os
import re
import tempfile
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import requests
from openai import OpenAI

from content import build_post

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
log = logging.getLogger("free-biz")

COMMONS_API = "https://commons.wikimedia.org/w/api.php"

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
    for page in pages.values():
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

def telegram_upload_photo(token, channel, file_path, caption):
    url = f"https://api.telegram.org/bot{token}/sendPhoto"
    with open(file_path, "rb") as media:
        response = requests.post(
            url,
            data={"chat_id": channel, "caption": caption},
            files={"photo": media},
            timeout=90,
        )
    response.raise_for_status()
    result = response.json()
    if not result.get("ok"):
        raise RuntimeError(f"Telegram sendPhoto failed: {result}")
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

    with tempfile.TemporaryDirectory(prefix="free-biz-") as tmp:
        image = fetch_commons_image(post, str(Path(tmp) / "post-image.jpg"))

        credit = "الصورة: Wikimedia Commons"
        if image["artist"]:
            credit += f" — {image['artist']}"
        if image["license"]:
            credit += f" ({image['license']})"
        if image["url"]:
            credit += f"\\nالمصدر: {image['url']}"
        photo_caption = f"{post}\\n\\n{credit}"

        photo_result = telegram_upload_photo(
            token, channel, image["path"], photo_caption
        )
        log.info(
            "Published photo message_id=%s at %s",
            photo_result.get("message_id"),
            now.isoformat(),
        )

if __name__ == "__main__":
    publish()
