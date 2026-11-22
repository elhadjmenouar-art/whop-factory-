import json
import os
import re
import requests

OLLAMA_HOST = os.environ.get("OLLAMA_HOST", "http://" + "127.0.0.1:11434").rstrip("/")
PREFERRED_MODELS = ["qwen2.5:3b", "qwen2.5:1.5b"]

SYSTEM_ROLE = (
    "You are a precise JSON decision engine for a short-form video clipping workflow "
    "(TikTok, Instagram Reels, YouTube Shorts). Never echo placeholder instructions; "
    "always return real, ready-to-use values in strictly valid JSON only."
)

EXPLICIT_BANNED_SPONSORS = [
    "1win", "1xbet", "luxdrop", "rainbet", "rollbit", "gamdom", "duelbits",
    "bc.game", "stake.com", "roobet", "bet365", "shuffle.com", "packdraw",
    "csgoroll", "clash.gg", "prizepicks", "draftkings", "fanduel", "betmgm",
    "casino", "sportsbook", "gambling", "slot machine", "slots", "blackjack",
    "roulette", "poker", "onlyfans", "nsfw", "porn", "porno", "escort",
    "tinder", "bumble", "dating app", "puffco", "vape", "vaping",
]

SAFE_GAMING_TERMS = {
    "pool", "prize pool", "pool campaign", "gta", "gta 6", "gta vi",
    "marathon", "clipping", "campaign", "gaming", "stream", "streamer",
    "views", "budget", "reward", "rewards", "money", "cash", "win",
}

BANNED_META_PHRASES = [
    "complete 4", "4 to 6", "word hook", "reflecting the clip", "hook headline",
    "viral hook", "catchy shorts", "short engaging", "clean description",
    "placeholder", "insert ", "your hook", "in english", "in french", "json",
]


def is_meta_placeholder(text):
    low = (text or "").strip().lower()
    if not low or len(low) < 6:
        return True
    return any(p in low for p in BANNED_META_PHRASES)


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


def ask_ollama_json(instruction, payload_text, timeout_sec=75):
    model_name = get_active_ollama_model()
    body = {
        "model": model_name,
        "messages": [
            {"role": "system", "content": SYSTEM_ROLE},
            {"role": "user", "content": f"{instruction}\n\nINPUT:\n{payload_text[:3600]}"},
        ],
        "stream": False,
        "format": "json",
        "options": {"temperature": 0.15, "num_ctx": 2560, "num_predict": 320},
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


def _find_explicit_banned_term(text):
    low = (text or "").lower()
    for term in EXPLICIT_BANNED_SPONSORS:
        if re.search(r"(?<![a-z0-9])" + re.escape(term) + r"(?![a-z0-9])", low):
            return term
    return ""


def evaluate_campaign_stage1(title, page_text, rpm_usd, remaining_label):
    combined_text = f"{title}\n{page_text[:2500]}"
    hit = _find_explicit_banned_term(combined_text)
    if hit:
        return {
            "is_ethically_safe": False,
            "rejection_reason": f"Explicit banned brand/topic found: '{hit}'",
            "niche": "banned",
            "quality_score": 1,
            "short_summary": "",
        }

    instruction = """
Evaluate this short-form video clipping campaign for Stage 1.
CLARIFICATIONS:
- "Pool Campaign", "Prize Pool", "$5,000 Pool", "Marathon", "GTA 6", "GTA VI" are NORMAL creator clipping budgets — NOT gambling.
- Set is_ethically_safe = false ONLY if the text explicitly promotes a real online casino, sports betting, mystery-box gambling, adult/NSFW, dating app, or alcohol/vaping.
- If false, copy the exact offending word from the text into "evidence_term".

Return JSON ONLY matching this example format:
{
  "is_ethically_safe": true,
  "evidence_term": "",
  "rejection_reason": "",
  "niche": "gaming",
  "quality_score": 8,
  "short_summary": "Active GTA 6 creator marathon clipping campaign with strong payout."
}
""".strip()
    data = f"Title: {title}\nRPM: ${rpm_usd:.2f}/1K\nBudget Left: {remaining_label}\nText:\n{page_text[:1800]}"
    res = ask_ollama_json(instruction, data, timeout_sec=65)
    if not res:
        return {
            "is_ethically_safe": True,
            "rejection_reason": "",
            "niche": "general",
            "quality_score": 7,
            "short_summary": "Active high-RPM campaign verified by automated filters.",
        }

    is_safe = bool(res.get("is_ethically_safe", True))
    evidence = str(res.get("evidence_term", "")).strip().lower()
    reason = str(res.get("rejection_reason", "")).strip()

    if not is_safe:
        evidence_in_text = bool(evidence and len(evidence) >= 3 and evidence in combined_text.lower())
        is_harmless_word = (
            evidence in SAFE_GAMING_TERMS
            or "pool" in evidence
            or "gta" in evidence
            or "marathon" in evidence
        )
        if not evidence_in_text or is_harmless_word:
            print(f"   🛡️ [Hallucination Guard] Overrode false rejection on '{title[:38]}'")
            is_safe = True
            reason = ""

    try:
        q_score = int(res.get("quality_score", 7))
    except Exception:
        q_score = 7

    return {
        "is_ethically_safe": is_safe,
        "rejection_reason": reason,
        "niche": str(res.get("niche", "general")).lower(),
        "quality_score": max(1, min(10, q_score)),
        "short_summary": str(res.get("short_summary", ""))[:220],
    }


def analyze_brief_stage2(campaign_name, full_text, discovered_urls):
    instruction = """
Analyze this campaign brief and classify EVERY URL.
- source_video_urls: Real footage sources (YouTube channels/live/streams/videos, Google Drive folders/files, Dropbox, .mp4).
- rule_doc_urls: Google Docs or Sheets links.
- example_urls: Example clips (TikTok, Reels, Shorts).
- ignore_urls: Community/platform links (t.me, discord, whop, contentrewards).
- content_mode: MUST be "gaming_visual" for gaming/streams/VODs/marathons/GTA/Fortnite, OR "podcast_speech" for podcasts/interviews.
- allow_top_hook_overlay: false for gaming streams or if rules forbid extra branding/watermarks; true for clean podcasts.

Return JSON ONLY matching this example format:
{
  "language": "en",
  "content_mode": "gaming_visual",
  "target_platforms": ["tiktok", "instagram", "youtube"],
  "min_duration_sec": 18,
  "max_duration_sec": 35,
  "source_video_urls": ["https://www.youtube.com/@creator/live"],
  "rule_doc_urls": [],
  "example_urls": [],
  "ignore_urls": [],
  "required_mentions": [],
  "required_hashtags": ["#CreatorTag"],
  "allow_top_hook_overlay": false,
  "owner_constraints": "Creator must remain visible; no third-party branding; English subtitles.",
  "topic_keywords": ["gta", "marathon", "stream"]
}
""".strip()
    payload = (
        f"Campaign: {campaign_name}\n"
        f"Discovered URLs: {json.dumps(discovered_urls)}\n\n"
        f"Brief & Instructions:\n{full_text[:2800]}"
    )
    return ask_ollama_json(instruction, payload, timeout_sec=75)


def generate_packaging_stage3(manifest, transcript_text, active_mode):
    c_name = manifest.get("campaign_name", "Campaign")
    creator = manifest.get("creator_brand") or c_name
    rules = manifest.get("rules_schema", {})
    lang = rules.get("language", "en")
    lang_name = "French" if lang == "fr" else "English"
    mentions_str = " ".join(rules.get("required_mentions", []))
    hashtags_str = " ".join(rules.get("required_hashtags", []))
    constraints = rules.get("owner_constraints", "")

    ex_hook = "IL NE S'ATTENDAIT PAS À ÇA" if lang == "fr" else "HE DID NOT EXPECT THIS"
    ex_title = f"{creator} n'en croit pas ses yeux #shorts" if lang == "fr" else f"{creator} could not believe what just happened #shorts"
    ex_q = "Vous auriez réagi comment à sa place ?" if lang == "fr" else "How would you have reacted to this moment?"

    instruction = f"""
Write real, natural social media copy in {lang_name} for this clip from '{c_name}' by '{creator}'.
Mode: {active_mode}.
Mandatory Mentions: {mentions_str or 'none'}
Mandatory Hashtags: {hashtags_str or 'none'}
Owner Rules: {constraints or 'Accurately reflect the clip; no false claims.'}

CRITICAL: Write ACTUAL catchy copy based on the transcript below. Never output instructions or placeholders.

Return JSON ONLY (values below are style examples only — replace with real copy for this clip):
{{
  "hook_headline": "{ex_hook}",
  "pinned_comment_bait": "{ex_q}",
  "youtube_title": "{ex_title}",
  "tiktok_caption": "{ex_title} {mentions_str} {hashtags_str} #fyp",
  "instagram_caption": "{ex_title} {mentions_str} {hashtags_str} #reels",
  "youtube_description": "{ex_title} {mentions_str} {hashtags_str} #shorts"
}}
""".strip()
    payload = (
        f"Owner Rules:\n{manifest.get('full_instructions', '')[:900]}\n\n"
        f"Actual Clip Transcript:\n{transcript_text[:1200] or '(Fast action gaming clip with live streamer reaction)'}"
    )
    res = ask_ollama_json(instruction, payload, timeout_sec=75)
    if res and is_meta_placeholder(res.get("hook_headline", "")):
        res["hook_headline"] = ""
    return res
