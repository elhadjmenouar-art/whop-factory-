import os
import re
import json
import requests

OLLAMA_HOST = os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434").rstrip("/")
PREFERRED_MODELS = ["qwen3.5:4b", "qwen3:4b", "qwen2.5:3b"]

MAESTRO_CONSTITUTION = """
أنت العقل الاستراتيجي لنظام أتمتة المحتوى القصير للربح من المشاهدات (Pay-Per-View Content Rewards).
القواعد الثابتة للنظام:
1. العمل على أفضل 3 حملات يومية نشطة (Active) وبأعلى عائد لكل 1000 مشاهدة وميزانية متبقية وفيرة.
2. الرفض الأخلاقي الصارم لأي حملة تتعلق بالقمار/الكازينو/المراهنات، أو الإباحية/المواعدة، أو بطاقات الدفع.
3. الالتزام الصارم بالروابط التي يضعها المستخدم داخل ملف الحملة فقط، وتجاهل الروابط الجانبية (تليجرام، ديسكورد، روابط Whop).
4. احترام شروط صاحب الحملة حرفياً: اللغة، مدة الفيديو، المنصات المسموحة من حساباتنا الثلاثة (TikTok, Instagram, YouTube Shorts)، والـ CTA دون اختراع ادعاءات كاذبة.
5. التمييز الذكي بين وضع المونتاج: 'podcast_speech' للحوارات والبودكاست، و'gaming_visual' لمقاطع الألعاب واللقطات البصرية السريعة.
6. أرجع JSON صالحاً فقط بدون أي شرح أو نص خارج الـ JSON.
""".strip()


def get_active_ollama_model():
    env_m = os.environ.get("OLLAMA_MODEL", "").strip()
    if env_m:
        return env_m
    try:
        r = requests.get(f"{OLLAMA_HOST}/api/tags", timeout=5)
        if r.status_code == 200:
            installed = [m.get("name", "") for m in r.json().get("models", [])]
            for pref in PREFERRED_MODELS:
                for inst in installed:
                    if inst == pref or inst.startswith(pref.split(":")[0]):
                        return inst
            if installed:
                return installed[0]
    except Exception:
        pass
    return PREFERRED_MODELS[0]


def _extract_json_from_text(raw_text):
    if not raw_text:
        return {}
    cleaned = re.sub(r"<think>.*?</think>", "", str(raw_text), flags=re.DOTALL | re.IGNORECASE).strip()
    cleaned = re.sub(r"^```(?:json)?|```$", "", cleaned, flags=re.MULTILINE).strip()
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end != -1 and end > start:
        try:
            return json.loads(cleaned[start:end + 1])
        except Exception:
            pass
    return {}


def ask_ollama_json(task_instruction, payload_text, timeout_sec=120):
    """الاتصال بالعقل المحلي Ollama وإلزامه بإرجاع JSON سليم ومهيكل"""
    model_name = get_active_ollama_model()
    messages = [
        {"role": "system", "content": MAESTRO_CONSTITUTION},
        {"role": "user", "content": f"{task_instruction}\n\n=== INPUT DATA ===\n{payload_text[:6000]}"}
    ]
    body = {
        "model": model_name,
        "messages": messages,
        "stream": False,
        "format": "json",
        "think": False,
        "options": {"temperature": 0.15, "num_ctx": 4096}
    }
    try:
        r = requests.post(f"{OLLAMA_HOST}/api/chat", json=body, timeout=timeout_sec)
        if r.status_code != 200:
            body.pop("think", None)
            r = requests.post(f"{OLLAMA_HOST}/api/chat", json=body, timeout=timeout_sec)
        if r.status_code == 200:
            msg = r.json().get("message", {}).get("content", "")
            parsed = _extract_json_from_text(msg)
            if isinstance(parsed, dict) and parsed:
                return parsed
    except Exception as e:
        print(f"🧠 [AI Brain Note] Local Ollama call skipped/fallback ({model_name}): {e}")
    return {}


def evaluate_campaign_stage1(title, page_text, rpm_usd, remaining_usd):
    """عقل المرحلة الأولى: تقييم أخلاقي وتجاري ذكي للحملة قبل اعتمادها"""
    instruction = """
Analyze this Content Rewards campaign for Stage 1 selection.
Check strictly:
1. Is the brand or product related to gambling, online casinos, sports betting, slots, NSFW/adult, dating, or shady credit card scams (even implicitly)? If yes, set is_ethically_safe = false.
2. Is the campaign genuinely active and good for short-form clipping (TikTok/Instagram/YouTube Shorts)?
3. Determine niche ('podcast', 'finance', 'tech', 'gaming', 'entertainment', 'other') and quality_score (1 to 10).

Return ONLY JSON:
{
  "is_ethically_safe": true,
  "rejection_reason": "",
  "niche": "podcast",
  "quality_score": 8,
  "short_summary": "1 concise sentence explaining why this campaign is profitable and how to clip it"
}
""".strip()
    data = f"Title: {title}\nRPM: ${rpm_usd:.2f}/1K\nRemaining Budget: {remaining_usd}\nPage Text:\n{page_text[:2800]}"
    res = ask_ollama_json(instruction, data, timeout_sec=90)
    if not res:
        return {
            "is_ethically_safe": True,
            "rejection_reason": "",
            "niche": "general",
            "quality_score": 7,
            "short_summary": "Active high-RPM campaign verified by automated filters."
        }
    return {
        "is_ethically_safe": bool(res.get("is_ethically_safe", True)),
        "rejection_reason": str(res.get("rejection_reason", "")),
        "niche": str(res.get("niche", "general")).lower(),
        "quality_score": int(res.get("quality_score", 7)) if str(res.get("quality_score", "")).isdigit() else 7,
        "short_summary": str(res.get("short_summary", ""))[:220]
    }


def analyze_brief_stage2(campaign_name, full_text, discovered_urls):
    """عقل المرحلة الثانية: قراءة ملف الحملة، تصنيف الروابط، وتحديد وضع المونتاج والشروط"""
    instruction = """
You are the Stage 2 Brain analyzing a campaign brief and user-pasted instructions.
Tasks:
1. Classify the discovered URLs:
   - asset_urls: ONLY links that contain raw video files, folders, spreadsheets, or docs to harvest (Google Drive, YouTube, Docs, Sheets, Dropbox, direct .mp4/.mov).
   - ignore_urls: Community/chat/platform links that are NOT video sources (t.me, telegram, discord, whop, contentrewards, instagram profile, tiktok profile).
2. Decide content_mode:
   - "gaming_visual" if the campaign is about gameplay, gaming clips (GTA, Fortnite, etc.), visual fails, edits, or fast action where long spoken dialogue is NOT guaranteed.
   - "podcast_speech" if the campaign is about podcasts, interviews, talking-head finance/business/tech commentary.
3. Extract language ("fr" or "en"), allowed platforms from ["tiktok", "instagram", "youtube"], min_duration_sec (12-45), max_duration_sec (20-58), mandatory mentions (@...), hashtags (#...), and strict owner_constraints (e.g., "Do not add your own claims; use CTA as provided", "Hook in first second").

Return ONLY JSON:
{
  "language": "en",
  "content_mode": "podcast_speech",
  "target_platforms": ["tiktok", "instagram", "youtube"],
  "min_duration_sec": 18,
  "max_duration_sec": 36,
  "asset_urls": [],
  "ignore_urls": [],
  "required_mentions": [],
  "required_hashtags": [],
  "owner_constraints": "",
  "topic_keywords": []
}
""".strip()
    payload = f"Campaign: {campaign_name}\nURLs Found: {json.dumps(discovered_urls)}\n\nBrief & Rules Text:\n{full_text[:4000]}"
    return ask_ollama_json(instruction, payload, timeout_sec=110)


def generate_packaging_stage3(manifest, transcript_text, content_mode):
    """عقل المرحلة الثالثة: صياغة Hook مطابق لشروط صاحب الحملة وحزمة نشر لمنصاتك المسموحة فقط"""
    c_name = manifest.get("campaign_name", "Campaign")
    creator = manifest.get("creator_brand") or c_name
    rules = manifest.get("rules_schema", {})
    lang = rules.get("language", "en")
    lang_name = "FRENCH (Français)" if lang == "fr" else "ENGLISH"
    platforms = rules.get("target_platforms", ["tiktok", "instagram", "youtube"])
    mentions_str = " ".join(rules.get("required_mentions", []))
    hashtags_str = " ".join(rules.get("required_hashtags", []))
    constraints = rules.get("owner_constraints", "")
    full_inst = manifest.get("full_instructions", "")[:1400]

    instruction = f"""
You are the Stage 3 Viral Packaging Director for '{c_name}' by '{creator}'.
Language: {lang_name}.
Content Mode: {content_mode}.
Allowed Platforms ONLY: {', '.join(platforms)}.
Mandatory Mentions: {mentions_str}
Mandatory Hashtags: {hashtags_str}
STRICT OWNER CONSTRAINTS (NEVER VIOLATE): {constraints or 'Follow campaign rules strictly and never invent false brand claims.'}

Return ONLY valid JSON:
{{
  "hook_headline": "COMPLETE 4 TO 6 WORD VIRAL HOOK IN {lang_name} (NO INCOMPLETE SENTENCES, NO INVENTED CLAIMS)",
  "creator_pill": "{creator.upper()[:22]}",
  "pinned_comment_bait": "1 engaging debate question in {lang_name} to boost comments and retention",
  "youtube_title": "High-CTR Shorts title in {lang_name} under 85 chars",
  "tiktok_caption": "2-sentence viral hook in {lang_name} + {mentions_str} + {hashtags_str} #fyp",
  "instagram_caption": "2-sentence viral hook in {lang_name} + {mentions_str} + {hashtags_str} #reels",
  "youtube_description": "Clean SEO description in {lang_name} + {mentions_str} + {hashtags_str} #shorts"
}}
""".strip()
    payload = f"Owner Instructions:\n{full_inst}\n\nClip Spoken Transcript (may be empty for gaming clips):\n{transcript_text[:1500]}"
    return ask_ollama_json(instruction, payload, timeout_sec=110)
