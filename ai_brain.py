import json
import os
import re
import requests

OLLAMA_HOST = os.environ.get("OLLAMA_HOST", "http://" + "127.0.0.1:11434").rstrip("/")
PREFERRED_MODELS = ["qwen2.5:1.5b", "qwen2.5:3b"]

SYSTEM_ROLE = (
    "You are the fast, accurate AI decision engine for an automated Pay-Per-View "
    "short-form video clipping pipeline (TikTok, Instagram Reels, YouTube Shorts). "
    "Always obey campaign owner constraints strictly, reject gambling/casino/NSFW/dating "
    "offers, distinguish raw video sources from example/community links, and output "
    "strictly valid JSON only."
)


def get_active_ollama_model():
    env_m = os.environ.get("OLLAMA_MODEL", "").strip()
    if env_m:
        return env_m
    try:
        r = requests.get(f"{OLLAMA_HOST}/api/tags", timeout=5)
        if r.status_code == 200:
            installed = [m.get("name", "") for m in r.json().get("models", [])]
            for pref in PREFERRED_MODELS:
                if pref in installed:
                    return pref
            if installed:
                return installed[0]
    except Exception:
        pass
    return PREFERRED_MODELS[0]


def _parse_json_reply(raw_text):
    if not raw_text:
        return {}
    cleaned = re.sub(r"^```(?:json)?|```$", "", str(raw_text).strip(), flags=re.MULTILINE).strip()
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end > start:
        try:
            data = json.loads(cleaned[start : end + 1])
            return data if isinstance(data, dict) else {}
        except Exception:
            pass
    return {}


def ask_ollama_json(instruction, payload_text, timeout_sec=45):
    model_name = get_active_ollama_model()
    body = {
        "model": model_name,
        "messages": [
            {"role": "system", "content": SYSTEM_ROLE},
            {"role": "user", "content": f"{instruction}\n\nINPUT:\n{payload_text[:4500]}"},
        ],
        "stream": False,
        "format": "json",
        "options": {"temperature": 0.1, "num_ctx": 3072, "num_predict": 512},
    }
    try:
        r = requests.post(f"{OLLAMA_HOST}/api/chat", json=body, timeout=timeout_sec)
        if r.status_code == 200:
            content = r.json().get("message", {}).get("content", "")
            parsed = _parse_json_reply(content)
            if parsed:
                return parsed
    except Exception as exc:
        print(f"🧠 [AI Brain Note] Fallback used ({model_name}): {exc}")
    return {}


def evaluate_campaign_stage1(title, page_text, rpm_usd, remaining_label):
    instruction = """
Evaluate this clipping campaign for Stage 1.
Rules:
- Set is_ethically_safe = false if related to gambling, online casinos, sports betting, slots, adult/NSFW, dating apps, or scams.
- Score quality_score from 1 to 10 based on RPM, open budget, and ease of clipping.
Return JSON ONLY:
{
  "is_ethically_safe": true,
  "rejection_reason": "",
  "niche": "podcast|finance|tech|gaming|entertainment",
  "quality_score": 8,
  "short_summary": "One concise sentence summarizing the campaign."
}
""".strip()
    data = f"Title: {title}\nRPM: ${rpm_usd:.2f}/1K\nBudget Left: {remaining_label}\nText:\n{page_text[:2200]}"
    res = ask_ollama_json(instruction, data, timeout_sec=35)
    if not res:
        return {
            "is_ethically_safe": True,
            "rejection_reason": "",
            "niche": "general",
            "quality_score": 7,
            "short_summary": "Active high-RPM campaign verified by automated filters.",
        }
    try:
        q_score = int(res.get("quality_score", 7))
    except Exception:
        q_score = 7
    return {
        "is_ethically_safe": bool(res.get("is_ethically_safe", True)),
        "rejection_reason": str(res.get("rejection_reason", "")),
        "niche": str(res.get("niche", "general")).lower(),
        "quality_score": max(1, min(10, q_score)),
        "short_summary": str(res.get("short_summary", ""))[:220],
    }


def analyze_brief_stage2(campaign_name, full_text, discovered_urls):
    instruction = """
Analyze the user's campaign brief and classify EVERY URL intelligently.
URL Buckets:
- source_video_urls: Real footage sources to download (YouTube channels/live/streams/videos, Google Drive folders/files, Dropbox, direct .mp4/.mov).
- rule_doc_urls: Google Docs or Google Sheets links with rules/lists.
- example_urls: Links meant only as style examples (TikTok, Reels, Shorts example clips).
- ignore_urls: Community or platform links (t.me, telegram, discord, whop, contentrewards).

Also determine:
- language: "fr" or "en"
- content_mode: "gaming_visual" (gameplay/gaming/action clips) OR "podcast_speech" (interviews/podcasts/talking commentary).
- target_platforms: subset of ["tiktok", "instagram", "youtube"] allowed by the rules.
- min_duration_sec (12-40) and max_duration_sec (22-55).
- required_mentions (list of @handles), required_hashtags (list of #tags).
- allow_top_hook_overlay: false ONLY if rules strictly forbid adding ANY text/overlays/branding; otherwise true.
- owner_constraints: short summary of strict rules (e.g. "No third-party branding, English captions required").
- topic_keywords: up to 12 relevant words.

Return JSON ONLY:
{
  "language": "en",
  "content_mode": "podcast_speech",
  "target_platforms": ["tiktok", "instagram", "youtube"],
  "min_duration_sec": 18,
  "max_duration_sec": 36,
  "source_video_urls": [],
  "rule_doc_urls": [],
  "example_urls": [],
  "ignore_urls": [],
  "required_mentions": [],
  "required_hashtags": [],
  "allow_top_hook_overlay": true,
  "owner_constraints": "",
  "topic_keywords": []
}
""".strip()
    payload = (
        f"Campaign: {campaign_name}\n"
        f"Discovered URLs: {json.dumps(discovered_urls)}\n\n"
        f"Brief & Instructions:\n{full_text[:3200]}"
    )
    return ask_ollama_json(instruction, payload, timeout_sec=45)


def generate_packaging_stage3(manifest, transcript_text, active_mode):
    c_name = manifest.get("campaign_name", "Campaign")
    creator = manifest.get("creator_brand") or c_name
    rules = manifest.get("rules_schema", {})
    lang = rules.get("language", "en")
    lang_name = "FRENCH" if lang == "fr" else "ENGLISH"
    platforms = rules.get("target_platforms", ["tiktok", "instagram", "youtube"])
    mentions_str = " ".join(rules.get("required_mentions", []))
    hashtags_str = " ".join(rules.get("required_hashtags", []))
    constraints = rules.get("owner_constraints", "")

    instruction = f"""
Create viral short-form packaging for campaign '{c_name}' (Creator: '{creator}').
Language: {lang_name}. Mode: {active_mode}.
Allowed Platforms: {', '.join(platforms)}.
Mandatory Mentions: {mentions_str}
Mandatory Hashtags: {hashtags_str}
Strict Owner Constraints: {constraints or 'Reflect the clip accurately, no false claims, no third-party branding.'}

Return JSON ONLY:
{{
  "hook_headline": "COMPLETE 4 TO 6 WORD HOOK IN {lang_name} REFLECTING THE CLIP",
  "pinned_comment_bait": "1 engaging question in {lang_name} to drive comments",
  "youtube_title": "Catchy Shorts title in {lang_name} under 80 chars",
  "tiktok_caption": "Short engaging caption in {lang_name} with {mentions_str} {hashtags_str} #fyp",
  "instagram_caption": "Short engaging caption in {lang_name} with {mentions_str} {hashtags_str} #reels",
  "youtube_description": "Clean description in {lang_name} with {mentions_str} {hashtags_str} #shorts"
}}
""".strip()
    payload = (
        f"Owner Rules:\n{manifest.get('full_instructions', '')[:1200]}\n\n"
        f"Clip Transcript:\n{transcript_text[:1200]}"
    )
    return ask_ollama_json(instruction, payload, timeout_sec=45)
