import html
import logging
import os
import re
import tempfile
from datetime import datetime
from pathlib import Path
from urllib.parse import quote
from zoneinfo import ZoneInfo

import requests
from openai import OpenAI

from content import build_post

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
log = logging.getLogger("free-biz")

COMMONS_API = "https://commons.wikimedia.org/w/api.php"
POLLINATIONS_IMAGE_API = "https://image.pollinations.ai/prompt/"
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


def fetch_ai_image(post, destination):
    subject = image_search_term(post)
    prompt = (
        f"Professional editorial business photography about {subject}, "
        "realistic modern small business environment, natural cinematic lighting, "
        "premium composition, people if appropriate, no text, no letters, no logos, "
        "no watermark, square image"
    )
    url = POLLINATIONS_IMAGE_API + quote(prompt, safe="")
    response = requests.get(
        url,
        params={"width": 768, "height": 768},
        headers={"User-Agent": "FreeBizARPublisher/1.0"},
        timeout=120,
    )
    response.raise_for_status()
    if not response.headers.get("Content-Type", "").startswith("image/"):
        raise RuntimeError("AI image service did not return an image.")
    Path(destination).write_bytes(response.content)
    if Path(destination).stat().st_size < 10_000:
        raise RuntimeError("AI image response was unexpectedly small.")
    return {"path": destination, "source": "Pollinations AI"}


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


def create_speech(text, destination):
    hf_token = os.getenv("HF_TOKEN")
    if not hf_token:
        raise RuntimeError("HF_TOKEN is not configured; skipping SILMA audio.")

    # Official SILMA demo Space. Its UI uses these exact three inputs:
    # reference audio, reference transcript, and generated Arabic text.
    from gradio_client import Client, handle_file

    space_id = "silma-ai/silma-tts-v1-demo"
    reference_audio = (
        "https://huggingface.co/spaces/silma-ai/silma-tts-v1-demo/"
        "resolve/main/ar.ref.24k.wav"
    )
    reference_text = (
        "ويدقق النظر في القرآن الكريم وسائر الكتب السماوية "
        "ويتبع مسالك الرسل العظام عليهم الصلاة والسلام."
    )

    log.info("Requesting Arabic speech from the official SILMA TTS demo.")
    client = Client(space_id, token=hf_token)
    result = client.predict(
        handle_file(reference_audio),
        reference_text,
        text,
        api_name="/do_inference",
    )

    # Gradio audio outputs are normally returned as a local cached filepath.
    # Handle FileData dictionaries and URL outputs as well.
    candidates = [result]
    if isinstance(result, (tuple, list)):
        candidates = list(result)

    audio_source = None
    for item in candidates:
        if isinstance(item, dict):
            audio_source = item.get("path") or item.get("url") or item.get("name")
        elif isinstance(item, (str, Path)):
            audio_source = str(item)
        if audio_source:
            break

    if not audio_source:
        raise RuntimeError(f"SILMA returned no audio file: {type(result).__name__}")

    source_path = Path(str(audio_source))
    if source_path.is_file():
        Path(destination).write_bytes(source_path.read_bytes())
    elif str(audio_source).startswith(("http://", "https://")):
        audio_response = requests.get(
            str(audio_source),
            headers={"Authorization": f"Bearer {hf_token}"},
            timeout=120,
        )
        audio_response.raise_for_status()
        if not audio_response.headers.get("Content-Type", "").startswith("audio/"):
            raise RuntimeError("SILMA result URL did not return an audio file.")
        Path(destination).write_bytes(audio_response.content)
    else:
        raise RuntimeError("SILMA returned an audio path that could not be accessed.")

    if Path(destination).stat().st_size < 1000:
        raise RuntimeError("SILMA audio file is empty or unexpectedly small.")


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


def telegram_upload_audio(token, channel, file_path, caption):
    url = f"{TELEGRAM_API}/bot{token}/sendAudio"
    with open(file_path, "rb") as media:
        response = requests.post(
            url,
            data={"chat_id": channel, "caption": caption, "title": "Free Biz AR"},
            files={"audio": ("free-biz-ar.mp3", media, "audio/mpeg")},
            timeout=120,
        )
    response.raise_for_status()
    result = response.json()
    if not result.get("ok"):
        raise RuntimeError(f"Telegram sendAudio failed: {result}")
    return result["result"]


def publish():
    token = os.environ["TELEGRAM_BOT_TOKEN"]
    channel = os.getenv("TELEGRAM_CHANNEL", "@free_biz_ar")
    api_key = os.getenv("OPENAI_API_KEY")
    model = os.getenv("OPENAI_MODEL") or "gpt-4o-mini"
    timezone = os.getenv("TIMEZONE", "Africa/Khartoum")

    client = OpenAI(api_key=api_key) if api_key else None
    now = datetime.now(ZoneInfo(timezone))
    post = build_post(client, model, now)

    with tempfile.TemporaryDirectory(prefix="free-biz-") as tmp:
        image_path = str(Path(tmp) / "post-image.jpg")
        image = None
        try:
            image = fetch_ai_image(post, image_path)
            log.info("Generated image using Pollinations AI.")
        except Exception as exc:
            log.warning("AI image generation failed; trying Wikimedia Commons: %s", exc)
            try:
                image = fetch_commons_image(post, image_path)
            except Exception as commons_exc:
                log.warning("Image sources unavailable; publishing the written post without an image: %s", commons_exc)

        if image:
            # Do not label AI-generated images in the public post.
            # Keep attribution only for Wikimedia Commons assets when required.
            if image.get("source") == "Pollinations AI":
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

        audio_path = str(Path(tmp) / "post-audio.mp3")
        try:
            speech_text = clean_for_speech(post)
            create_speech(speech_text, audio_path)
            if Path(audio_path).is_file() and Path(audio_path).stat().st_size > 1000:
                audio_result = telegram_upload_audio(
                    token, channel, audio_path, "استمع إلى ملخص اليوم الصوتي"
                )
                log.info("Published Arabic audio message_id=%s", audio_result.get("message_id"))
            else:
                log.warning("TTS did not produce a usable audio file.")
        except Exception:
            log.exception("Audio generation/upload failed; image post was still published.")


if __name__ == "__main__":
    publish()
