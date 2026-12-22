import random
import re
import html
import feedparser

FEEDS = [
    "https://www.shopify.com/blog.atom",
    "https://blog.hubspot.com/marketing/rss.xml",
    "https://openai.com/news/rss.xml",
]

CATEGORIES = [
    "اختبار الأفكار والمشروعات قبل الإنفاق",
    "التسويق وجذب العملاء بميزانية صغيرة",
    "مهارات البيع والتفاوض وإغلاق الصفقات",
    "خدمة العملاء وبناء الثقة",
    "التجارة الإلكترونية وتحسين المتجر",
    "إدارة التكاليف والأرباح والتدفق النقدي",
    "العمل الحر وتسعير الخدمات",
    "بناء علامة تجارية ومحتوى يجذب الجمهور",
    "دراسة السوق وفهم المنافسين",
    "استخدام الذكاء الاصطناعي لتوفير وقت أصحاب الأعمال",
]

def collect_sources(limit=6):
    items = []
    for url in FEEDS:
        try:
            feed = feedparser.parse(url)
            for entry in feed.entries[:3]:
                title = re.sub(r"\\s+", " ", entry.get("title", "")).strip()
                summary = re.sub(r"<[^>]+>", " ", entry.get("summary", ""))
                summary = re.sub(r"\\s+", " ", html.unescape(summary)).strip()[:350]
                link = entry.get("link", "")
                if title and link.startswith("http"):
                    items.append({"title": title, "summary": summary, "link": link})
        except Exception:
            continue
    random.shuffle(items)
    return items[:limit]

def word_count(value):
    plain = re.sub(r"<[^>]+>", " ", value)
    plain = html.unescape(plain)
    return len(re.findall(r"\\S+", plain))

def build_post(client, model, now):
    # Give practical business skills priority; AI is one category, not the whole channel.
    category_index = (now.timetuple().tm_yday * 3 + now.hour) % len(CATEGORIES)
    category = CATEGORIES[category_index]
    sources = collect_sources()
    source_text = "\\n".join(
        f"- {x['title']} | {x['summary']}" for x in sources
    ) or "لا توجد مواد حديثة؛ اكتب درساً تعليمياً دائماً ولا تدّعِ أنه خبر."

    base_prompt = f"""
أنت محرر ومدرب أعمال عربي لقناة Free Biz AR (بيزنس ببلاش).
المجال المحدد لهذا المنشور: {category}
التاريخ: {now.strftime('%Y-%m-%d %H:%M')} بتوقيت السودان.

استفد من العناوين والملخصات التالية كإلهام عند صلتها بالموضوع، ولا تنقلها حرفياً:
{source_text}

اكتب منشوراً واحداً فقط وفق الشروط الصارمة:
- من 40 إلى 70 كلمة عربية إجمالاً، بما فيها العنوان والهاشتاقات. لا تتجاوز 70 كلمة.
- مناسب تماماً لتحويله إلى مقطع صوتي مدته 20 إلى 35 ثانية.
- فكرة واحدة محددة، وليست مقالاً أو قائمة طويلة.
- عنوان قصير وجذاب، ثم معلومة عملية واضحة، ثم خطوة تطبيقية واحدة يبدأ بها القارئ اليوم.
- اجعل المحتوى مفيداً للمبتدئ، دقيقاً، واقعياً، وقابلاً للتنفيذ دون ميزانية كبيرة.
- ركّز على البزنس والتسويق والمبيعات والعملاء والأرباح. استخدم الذكاء الاصطناعي فقط عندما يخدم الفكرة.
- لا تخترع أرقاماً أو أسعاراً أو نتائج أو وعوداً. لا تقدم ادعاءً حديثاً دون مصدر واضح.
- استخدم HTML البسيط المتوافق مع تيليجرام: <b> و <i> فقط.
- اختم بهاشتاقين كحد أقصى، ويجب أن يتضمنا #بيزنس_ببلاش.
- لا تضف مقدمة أو شرحاً خارج نص المنشور.
"""
    for attempt in range(2):
        prompt = base_prompt
        if attempt:
            prompt += "\\nأعد الصياغة الآن. النص السابق لم يطابق حد الكلمات. اجعل الناتج بين 40 و70 كلمة فقط."
        response = client.chat.completions.create(
            model=model,
            temperature=0.55,
            messages=[
                {"role": "system", "content": "اكتب محتوى أعمال عربي موجزاً وعملياً. التزم بعدد الكلمات حرفياً."},
                {"role": "user", "content": prompt},
            ],
        )
        post = (response.choices[0].message.content or "").strip()
        count = word_count(post)
        if post and 40 <= count <= 70:
            return post
    raise RuntimeError(f"Generated post did not meet the 40-70 word limit (last count: {count}).")
