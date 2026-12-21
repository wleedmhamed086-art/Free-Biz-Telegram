import os
import logging
from datetime import datetime
from zoneinfo import ZoneInfo

import requests
from openai import OpenAI

from content import build_post

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
log = logging.getLogger("free-biz")

def publish():
    token = os.environ["TELEGRAM_BOT_TOKEN"]
    channel = os.environ["TELEGRAM_CHANNEL"]
    api_key = os.environ["OPENAI_API_KEY"]
    model = os.getenv("OPENAI_MODEL") or "gpt-4o-mini"
    timezone = os.getenv("TIMEZONE", "Africa/Khartoum")

    client = OpenAI(api_key=api_key)
    now = datetime.now(ZoneInfo(timezone))
    post = build_post(client, model, now)

    response = requests.post(
        f"https://api.telegram.org/bot{token}/sendMessage",
        json={
            "chat_id": channel,
            "text": post,
            "parse_mode": "HTML",
            "disable_web_page_preview": False,
        },
        timeout=30,
    )
    response.raise_for_status()
    result = response.json()
    if not result.get("ok"):
        raise RuntimeError(f"Telegram API error: {result}")
    log.info("Published message_id=%s at %s", result["result"]["message_id"], now.isoformat())

if __name__ == "__main__":
    publish()
