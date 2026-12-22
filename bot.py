import base64
import html
import logging
import os
import re
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import quote
from zoneinfo import ZoneInfo

import requests
from openai import OpenAI

from content import build_post

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
log = logging.getLogger("free-biz")

COMMONS_API = "https://commons.wikimedia.org/w/api.php"
TELEGRAM_API = "https://api.telegram.org"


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


def fetch_cloudflare_image(post, destination):
    account_id = os.getenv("CLOUDFLARE_ACCOUNT_ID")
    api_token = os.getenv("CLOUDFLARE_API_TOKEN")
    if not account_id or not api_token:
        raise RuntimeError("Cloudflare credentials are not configured in GitHub Secrets.")

    subject = image_search_term(post)
    prompt = (
        f"Professional editorial business photography about {subject}, "
        "realistic modern small business environment, natural cinematic lighting, "
        "premium composition, people if appropriate, no text, no letters, no logos, "
        "no watermark, square composition"
    )
    endpoint = (
        f"https://api.cloudflare.com/client/v4/accounts/{account_id}"
        "/ai/run/@cf/black-forest-labs/flux-1-schnell"
    )
    response = requests.post(
        endpoint,
        headers={
            "Authorization": f"Bearer {api_token}",
            "Content-Type": "application/json",
        },
        json={"prompt": prompt, "steps": 4},
        timeout=180,
    )
    response.raise_for_status()
    payload = response.json()
    image_b64 = (payload.get("result") or {}).get("image")
    if not image_b64:
        raise RuntimeError(f"Cloudflare AI returned no image: {payload.get('errors')}")
    image_bytes = base64.b64decode(image_b64, validate=True)
    if len(image_bytes) < 10_000:
        raise RuntimeError("Cloudflare AI image response was unexpectedly small.")
    Path(destination).write_bytes(image_bytes)
    return {"path": destination, "source": "Cloudflare Workers AI"}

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
                "source": "Wikimedia Commons",
                "url": description_url,
                "license": license_name[:60],
                "artist": artist,
            }
    raise RuntimeError(f"No usable Wikimedia Commons image found for: {term}")


def clean_for_speech(post):
    plain = re.sub(r"<[^>]+>", " ", post)
    plain = html.unescape(plain)
    plain = re.sub(r"#\S+", " ", plain)
    plain = re.sub(r"\s+", " ", plain).strip()
    return plain


def telegram_upload_photo(token, channel, file_path, caption):
    url = f"{TELEGRAM_API}/bot{token}/sendPhoto"
    with open(file_path, "rb") as media:
        response = requests.post(
            url,
            data={"chat_id": channel, "caption": caption, "parse_mode": "HTML"},
            files={"photo": media},
            timeout=90,
        )
    response.raise_for_status()
    result = response.json()
    if not result.get("ok"):
        raise RuntimeError(f"Telegram sendPhoto failed: {result}")
    return result["result"]


def telegram_upload_message(token, channel, text):
    url = f"{TELEGRAM_API}/bot{token}/sendMessage"
    response = requests.post(
        url,
        data={"chat_id": channel, "text": text, "parse_mode": "HTML", "disable_web_page_preview": True},
        timeout=60,
    )
    response.raise_for_status()
    result = response.json()
    if not result.get("ok"):
        raise RuntimeError(f"Telegram sendMessage failed: {result}")
    return result["result"]


def publish_one(now):
    token = os.environ["TELEGRAM_BOT_TOKEN"]
    channel = os.getenv("TELEGRAM_CHANNEL", "@free_biz_ar")
    api_key = os.getenv("OPENAI_API_KEY")
    model = os.getenv("OPENAI_MODEL") or "gpt-4o-mini"
    timezone = os.getenv("TIMEZONE", "Africa/Khartoum")

    client = OpenAI(api_key=api_key) if api_key else None
    post = build_post(client, model, now)

    with tempfile.TemporaryDirectory(prefix="free-biz-") as tmp:
        image_path = str(Path(tmp) / "post-image.jpg")
        image = None
        try:
            image = fetch_cloudflare_image(post, image_path)
            log.info("Generated image using Cloudflare Workers AI.")
        except Exception as exc:
            log.warning("Cloudflare image generation failed; trying Wikimedia Commons: %s", exc)
            try:
                image = fetch_commons_image(post, image_path)
            except Exception as commons_exc:
                log.warning("Image sources unavailable; publishing the written post without an image: %s", commons_exc)

        if image:
            # Do not label AI-generated images in the public post.
            # Keep attribution only for Wikimedia Commons assets when required.
            if image.get("source") == "Cloudflare Workers AI":
                photo_caption = post
            else:
                credit_parts = []
                if image.get("artist"):
                    credit_parts.append(image["artist"])
                if image.get("license"):
                    credit_parts.append(f"({image['license']})")
                if image.get("url"):
                    credit_parts.append(f"المصدر: {image['url']}")
                photo_caption = post if not credit_parts else f"{post}\n\n" + " — ".join(credit_parts)
            photo_result = telegram_upload_photo(token, channel, image["path"], photo_caption)
            log.info("Published photo message_id=%s at %s", photo_result.get("message_id"), now.isoformat())
        else:
            message_result = telegram_upload_message(token, channel, post)
            log.info("Published text-only fallback message_id=%s at %s", message_result.get("message_id"), now.isoformat())




def publish():
    timezone = os.getenv("TIMEZONE", "Africa/Khartoum")
    event = os.getenv("GITHUB_EVENT_NAME", "")
    count = 10 if event == "workflow_dispatch" else 1
    start = datetime.now(ZoneInfo(timezone))
    log.info("Starting %s post batch (event=%s).", count, event or "local")
    for index in range(count):
        publish_one(start + timedelta(minutes=index))
        if index < count - 1:
            log.info("Completed %s/%s posts.", index + 1, count)


if __name__ == "__main__":
    publish()
