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
            {"role": "user", "content": f"{instruction}\n\nINPUT:\n{payload_text[:3800]}"},
        ],
        "stream": False,
        "format": "json",
        "options": {"temperature": 0.15, "num_ctx": 2560, "num_predict": 380},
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
  "short_summary": "Active creator clipping campaign with strong payout."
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
Analyze this campaign brief and classify EVERY URL and instruction accurately.
URL Classification:
- source_video_urls: Real footage sources (Dropbox folders/files, Google Drive folders/files, YouTube channels/live/streams/videos, Frame.io, Vimeo, Streamable, .mp4/.mov).
- rule_doc_urls: Google Docs, Google Sheets, or Notion pages (notion.site, notion.so) containing guidelines or links.
- example_urls: Links meant only as style examples (TikTok, Reels, Shorts example clips).
- ignore_urls: Community/platform links (t.me, discord, whop, contentrewards).

Platform & Editing Rules:
- content_mode: "gaming_visual" for gaming/streams/VODs/marathons/GTA/Fortnite, OR "podcast_speech" for podcasts/interviews/lifestyle/brand clips.
- platform_mentions: Map @handles per platform if rules specify different handles (e.g., {"tiktok": ["@kitsch"], "instagram": ["@mykitsch"], "youtube": ["@mykitsch"]}).
- must_edit_cut: true if rules say "no raw clips", "must be edited", or "cut".
- product_keywords: brand/product names that should appear or be highlighted (e.g., ["kitsch"]).
- allow_top_hook_overlay: false for gaming streams or if rules forbid extra branding/watermarks; true otherwise.

Return JSON ONLY:
{
  "language": "en",
  "content_mode": "podcast_speech",
  "target_platforms": ["tiktok", "instagram", "youtube"],
  "min_duration_sec": 18,
  "max_duration_sec": 35,
  "source_video_urls": [],
  "rule_doc_urls": [],
  "example_urls": [],
  "ignore_urls": [],
  "platform_mentions": {"tiktok": [], "instagram": [], "youtube": []},
  "required_mentions": [],
  "required_hashtags": [],
  "must_edit_cut": true,
  "product_keywords": [],
  "allow_top_hook_overlay": true,
  "owner_constraints": "Summarize all owner constraints clearly.",
  "topic_keywords": []
}
""".strip()
    payload = (
        f"Campaign: {campaign_name}\n"
        f"Discovered URLs: {json.dumps(discovered_urls)}\n\n"
        f"Brief & Instructions:\n{full_text[:3000]}"
    )
    return ask_ollama_json(instruction, payload, timeout_sec=75)


def generate_packaging_stage3(manifest, transcript_text, active_mode):
    c_name = manifest.get("campaign_name", "Campaign")
    creator = manifest.get("creator_brand") or c_name
    rules = manifest.get("rules_schema", {})
    lang = rules.get("language", "en")
    lang_name = "French" if lang == "fr" else "English"
    plat_mentions = rules.get("platform_mentions", {})
    tt_m = " ".join(plat_mentions.get("tiktok") or rules.get("required_mentions", []))
    ig_m = " ".join(plat_mentions.get("instagram") or rules.get("required_mentions", []))
    yt_m = " ".join(plat_mentions.get("youtube") or rules.get("required_mentions", []))
    hashtags_str = " ".join(rules.get("required_hashtags", []))
    constraints = rules.get("owner_constraints", "")

    ex_hook = "IL NE S'ATTENDAIT PAS À ÇA" if lang == "fr" else "HE DID NOT EXPECT THIS"
    ex_title = f"{creator} — un moment fort #shorts" if lang == "fr" else f"{creator} — best moment #shorts"
    ex_q = "Vous en pensez quoi en commentaire ?" if lang == "fr" else "What do you think about this? Drop a comment!"

    instruction = f"""
Write real, natural social media copy in {lang_name} for this clip from '{c_name}' by '{creator}'.
Mode: {active_mode}.
TikTok Mentions: {tt_m or 'none'}
Instagram Mentions: {ig_m or 'none'}
YouTube Mentions: {yt_m or 'none'}
Mandatory Hashtags: {hashtags_str or 'none'}
STRICT OWNER CONSTRAINTS (OBEY 100%): {constraints or 'Accurately reflect the clip; portray the creator positively; no false claims.'}

CRITICAL: Write ACTUAL catchy copy based on the transcript below. Never output instructions or placeholders.

Return JSON ONLY (values below are style examples only — replace with real copy for this clip):
{{
  "hook_headline": "{ex_hook}",
  "pinned_comment_bait": "{ex_q}",
  "youtube_title": "{ex_title}",
  "tiktok_caption": "{ex_title} {tt_m} {hashtags_str} #fyp",
  "instagram_caption": "{ex_title} {ig_m} {hashtags_str} #reels",
  "youtube_description": "{ex_title} {yt_m} {hashtags_str} #shorts"
}}
""".strip()
    payload = (
        f"Owner Rules:\n{manifest.get('full_instructions', '')[:1000]}\n\n"
        f"Actual Clip Transcript:\n{transcript_text[:1200] or '(High-energy creator & brand highlight clip)'}"
    )
    res = ask_ollama_json(instruction, payload, timeout_sec=75)
    if res and is_meta_placeholder(res.get("hook_headline", "")):
        res["hook_headline"] = ""
    return res
