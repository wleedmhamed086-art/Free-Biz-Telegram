import os
import random
import re
import requests
import feedparser
from html import escape

FEEDS = [
    "https://openai.com/news/rss.xml",
    "https://blog.google/technology/ai/rss/",
    "https://www.shopify.com/blog.atom",
    "https://blog.hubspot.com/marketing/rss.xml",
]
CATEGORIES = [
    "أدوات الذكاء الاصطناعي العملية",
    "التجارة الإلكترونية للمبتدئين",
    "العمل الحر وبناء معرض الأعمال",
    "التسويق وصناعة المحتوى",
    "مصادر التعلم المجانية",
    "قوالب وموارد رقمية مجانية",
    "الإنتاجية وأتمتة الأعمال",
    "بناء مشروع رقمي بتكلفة منخفضة",
    "مهارات البيع وخدمة العملاء",
    "أمن الحسابات والعمل عبر الإنترنت",
]

def collect_sources(limit=8):
    items = []
    for url in FEEDS:
        try:
            feed = feedparser.parse(url)
            for entry in feed.entries[:4]:
                title = re.sub(r"\s+", " ", entry.get("title", "")).strip()
                summary = re.sub(r"<[^>]+>", " ", entry.get("summary", ""))
                summary = re.sub(r"\s+", " ", summary).strip()[:650]
                link = entry.get("link", "")
                if title and link.startswith("http"):
                    items.append({"title": title, "summary": summary, "link": link})
        except Exception:
            continue
    random.shuffle(items)
    return items[:limit]

def build_post(client, model, now):
    category = CATEGORIES[(now.timetuple().tm_yday + now.hour) % len(CATEGORIES)]
    sources = collect_sources()
    source_text = "\n".join(
        f"- {x['title']} | {x['summary']} | {x['link']}" for x in sources
    ) or "لا توجد أخبار موثوقة متاحة الآن. أنشئ منشوراً تعليمياً عاماً لا يتضمن ادعاءات حديثة أو أرقاماً غير موثقة."

    prompt = f"""
اكتب منشوراً عربياً احترافياً لقناة تيليجرام اسمها Free Biz AR (بيزنس ببلاش).
المجال اليوم: {category}.
التوقيت: {now.strftime('%Y-%m-%d %H:%M')} بتوقيت السودان.
المصادر المتاحة:
{source_text}

المطلوب:
- منشور واحد مفيد وقابل للتطبيق، بين 120 و190 كلمة.
- له عنوان جذاب غير مضلل، ثم شرح واضح، ثم 2 إلى 4 خطوات أو نقاط عملية.
- اختم بنصيحة أو سؤال تفاعلي قصير.
- إذا استخدمت معلومة من مصدر، أضف رابط المصدر كما هو في سطر "المصدر".
- لا تخترع أسعاراً أو روابط أو ميزات أو نتائج أو إحصاءات.
- لا تكرر صياغة عنوان المصدر حرفياً.
- إذا لم توجد مادة مناسبة، اكتب درساً عملياً دائماً في المجال دون ادعاء أنه خبر جديد.
- لا تذكر أنك نموذج ذكاء اصطناعي.
- استخدم HTML بسيطاً متوافقاً مع Telegram: <b> و <i> فقط. لا تستخدم Markdown ولا وسوم أخرى.
- لا تضع أكثر من 3 هاشتاقات في النهاية، ومن ضمنها #بيزنس_ببلاش.
"""
    response = client.chat.completions.create(
        model=model,
        temperature=0.75,
        messages=[
            {"role": "system", "content": "أنت محرر محتوى عربي متخصص في الأعمال الرقمية. الدقة والوضوح أهم من الإثارة."},
            {"role": "user", "content": prompt},
        ],
    )
    text = (response.choices[0].message.content or "").strip()
    if not text:
        raise RuntimeError("The content provider returned an empty post.")
    # Telegram messages are limited; keep a safety margin.
    return text[:3900]
