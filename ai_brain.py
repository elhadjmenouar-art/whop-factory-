import json
import os
import re
import requests

OLLAMA_HOST = os.environ.get("OLLAMA_HOST", "http://" + "127.0.0.1:11434").rstrip("/")
PREFERRED_MODELS = ["qwen2.5:1.5b", "qwen2.5:3b"]

SYSTEM_ROLE = (
    "You are a fast, precise JSON decision engine for an automated short-form video clipping pipeline "
    "(TikTok, Instagram Reels, YouTube Shorts). Your job is to find clean, high-resolution VISUAL video "
    "footage (official trailers, gameplay, podcasts, streams) and extract exact campaign rules. "
    "Never echo placeholder instructions; always return real, ready-to-use values in strictly valid JSON only."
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

TRUSTED_OFFICIAL_GAMING_CHANNELS = (
    "rockstar games", "ign", "playstation", "xbox", "nintendo", "gamespot",
    "the game awards", "summer game fest", "gametrailers", "activision",
    "ubisoft", "ea", "electronic arts", "bethesda", "capcom", "bandai namco",
    "square enix", "epic games", "steam", "pc gamer", "game informer",
    "spyrothedragon", "spyro", "2k", "warner bros", "sega", "konami",
)

HARD_FAKE_TITLE_TERMS = (
    "fan made", "fan-made", "concept trailer", "concept", "ai trailer",
    "fake trailer", "parody", "spoof", "leaked fake", "rumor", "rumour",
    "unreal engine 5 concept", "fan concept",
)

AUDIO_ONLY_OR_SONG_TERMS = (
    "official audio", "lyric video", "lyrics", "audio only", "full song",
    "type beat", "instrumental", "sped up", "slowed", "nightcore", "karaoke",
    "song)", "(song", "remix", "visualizer", "prod.", "music video",
)

DEFAULT_AVOID_TITLE_TERMS = (
    "reaction", "reacts", "reacting", "review", "breakdown", "explained",
    "analysis", "discussion", "podcast", "tier list", "ranking", "unboxing",
)

GENERIC_BAD_CHANNEL_NAMES = {
    "start", "here", "everyone", "channel", "official", "tiktok", "instagram",
    "youtube", "reels", "shorts", "bio", "link", "music", "sound", "clip",
    "clips", "video", "videos", "game", "gaming", "creator", "brand", "none",
    "null", "unknown", "admin", "support", "officialchannelname",
}

PRIVATE_ONLY_SOURCE_PATTERNS = [
    r"\brecord\s+your\s+own\s+(?:gameplay|footage|screen|video)\b",
    r"\bmust\s+(?:record|film|shoot)\s+your\s+own\b",
    r"\boriginal\s+(?:recorded|filmed)\s+footage\s+only\b",
    r"\bno\s+(?:trailer|official\s+footage|reused\s+footage)\s+allowed\b",
    r"\bdownload\s+(?:the\s+)?(?:clips|assets|footage)\s+(?:exclusively\s+|only\s+)?(?:from|in)\s+(?:our\s+)?discord\b",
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


def ask_ollama_json(instruction, payload_text, timeout_sec=75, max_chars=2400, num_ctx=2048, num_predict=260):
    model_name = get_active_ollama_model()
    body = {
        "model": model_name,
        "messages": [
            {"role": "system", "content": SYSTEM_ROLE},
            {"role": "user", "content": f"{instruction}\n\nINPUT:\n{payload_text[:max_chars]}"},
        ],
        "stream": False,
        "format": "json",
        "options": {"temperature": 0.15, "num_ctx": num_ctx, "num_predict": num_predict},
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

Return JSON ONLY:
{
  "is_ethically_safe": true,
  "evidence_term": "",
  "rejection_reason": "",
  "niche": "gaming",
  "quality_score": 8,
  "short_summary": "Active creator clipping campaign with strong payout."
}
""".strip()
    data = f"Title: {title}\nRPM: ${rpm_usd:.2f}/1K\nBudget Left: {remaining_label}\nText:\n{page_text[:1300]}"
    res = ask_ollama_json(instruction, data, timeout_sec=60)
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
Classify URLs and extract campaign rules from ALL provided documents and notes as JSON ONLY:
- source_video_urls: Dropbox, Google Drive, YouTube, Twitch, Kick, Frame.io, Vimeo, .mp4 URLs.
- rule_doc_urls: Google Docs, Sheets, Notion URLs.
- example_urls: Example clips (TikTok, Reels, Shorts).
- ignore_urls: Community links (t.me, discord, whop, contentrewards).
- content_mode: "gaming_visual" for gaming/streams/trailers/GTA, else "podcast_speech".
- platform_mentions: e.g. {"tiktok": ["@spyro"], "instagram": ["@spyro"], "youtube": ["@SpyroTheDragon"]}.
- must_edit_cut: true if rules require edited/cut clips.

Return JSON ONLY:
{
  "language": "en",
  "content_mode": "gaming_visual",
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
  "owner_constraints": "",
  "topic_keywords": []
}
""".strip()
    payload = (
        f"Campaign: {campaign_name}\n"
        f"URLs: {json.dumps(discovered_urls)}\n"
        f"Full Combined Rules & Docs:\n{full_text[:3800]}"
    )
    return ask_ollama_json(instruction, payload, timeout_sec=80, max_chars=4500, num_ctx=4096, num_predict=320)


def _clean_campaign_core_subject(campaign_name, full_text=""):
    """يستخرج اسم اللعبة أو الموضوع البصري النظيف فقط بدون أسماء المسارات أو المغنين أو الفواصل."""
    s = str(campaign_name or "")
    s = s.split("|")[0].split(",")[0]
    s = re.sub(r"\[\s*gaming\s*\]", " ", s, flags=re.IGNORECASE)
    s = re.sub(r"[$€£]\s*\d[\d,\.]*\s*[kKmM]?\+?", " ", s)
    s = re.sub(
        r"\b(?:clipping|clippers?|campaign|bounty|reveal\s+clipping|trailer\s+reaction|"
        r"clip\s+campaign|game\s+clips?|real[\s-]?life|flex|montages?|edits?|official\s+sound)\b",
        " ",
        s,
        flags=re.IGNORECASE,
    )
    low_all = f"{campaign_name}\n{full_text}".lower()
    if "gta 6" in low_all or "gta vi" in low_all or "grand theft auto vi" in low_all or "grand theft auto 6" in low_all:
        return "GTA 6"

    # إذا كان العنوان بصيغة "ARTIST - SUBJECT" في حملة صوت/أغنية، نأخذ الموضوع البصري بعد الشرطة
    is_song_promo = any(k in low_all for k in ("official sound", "tiktok sound", "song", "wav", "artistinfluence"))
    if is_song_promo and " - " in s:
        parts = [p.strip() for p in s.split(" - ") if p.strip()]
        if len(parts) >= 2 and len(parts[1]) >= 3:
            s = parts[1]

    s = re.sub(r"[-:|/]+", " ", s)
    s = re.sub(r"\s{2,}", " ", s).strip()
    return s or str(campaign_name or "").strip()


def _sanitize_search_query(q):
    s = re.sub(r"[\|\[\]\"']", " ", str(q or "")).strip()
    s = re.sub(r"\s{2,}", " ", s)
    if len(s) < 5 or len(s) > 70 or "," in s:
        return ""
    low = s.lower()
    if any(bad in low for bad in ("game clips", "real life", "flex", "exact game name", "song", "audio only")):
        return ""
    return s


def _sanitize_channel_list(channels):
    clean = []
    for ch in channels or []:
        c = str(ch).lstrip("@").strip()
        c_low = c.lower()
        if len(c) < 3 or c_low in GENERIC_BAD_CHANNEL_NAMES:
            continue
        if c_low not in [x.lower() for x in clean]:
            clean.append(c)
    return clean[:6]


def plan_missing_source_video_search(campaign_name, full_text, required_mentions=None):
    """
    يحلل كامل السياق المجمّع عندما لا يضع المعلن رابط فيديو مباشر،
    ويحدد الموضوع البصري الدقيق وعبارات البحث النظيفة لجلب فيديو بصري حقيقي (وليس أغنية أو صوتاً فقط).
    """
    mentions = _sanitize_channel_list(required_mentions)
    low = f"{campaign_name}\n{full_text}".lower()
    core_subject = _clean_campaign_core_subject(campaign_name, full_text)
    is_song_promo = any(k in low for k in ("official sound", "tiktok sound", "song", "wav", "artistinfluence"))

    for pat in PRIVATE_ONLY_SOURCE_PATTERNS:
        m = re.search(pat, low, flags=re.IGNORECASE)
        if m and not any(k in low for k in ("official trailer", "reveal trailer", "reveal footage", "official footage", "rockstar trailer")):
            return {
                "can_search_youtube": False,
                "source_type": "private_or_original_required",
                "visual_subject": core_subject,
                "search_queries": [],
                "preferred_channels": mentions,
                "avoid_keywords": list(HARD_FAKE_TITLE_TERMS) + list(AUDIO_ONLY_OR_SONG_TERMS) + list(DEFAULT_AVOID_TITLE_TERMS),
                "reason": f"Campaign rules require private/original footage ('{m.group(0)}').",
            }

    instruction = """
The campaign owner did NOT provide a direct video download link. Read ALL campaign rules carefully and decide what VISUAL VIDEO FOOTAGE to search on YouTube.

CRITICAL RULES:
- We need HIGH-RESOLUTION VISUAL VIDEO FOOTAGE (official game trailer, gameplay, reveal trailer, or creator video) to cut into vertical Shorts/Reels.
- NEVER search for a song, lyric video, official audio, or a music artist's song upload!
- If this is a music/sound promo campaign (e.g., an artist promoting a song using "official GTA 6 Rockstar trailers/gameplay"), set "visual_subject" to the GAME/VISUAL TOPIC ("GTA 6") and write short 3-6 word search queries for the OFFICIAL GAME TRAILER/GAMEPLAY (e.g., "GTA 6 official trailer Rockstar Games"), NOT the music artist's name.
- Set "can_search_youtube": false ONLY if the rules forbid all public trailers/footage and strictly require private Discord files or filming your own face/street ONLY (with no public trailer lane).
- Keep every search query short (3 to 6 words), clean, with NO commas or campaign lane descriptions.

Return JSON ONLY:
{
  "can_search_youtube": true,
  "source_type": "public_youtube_searchable",
  "visual_subject": "GTA 6",
  "search_queries": ["GTA 6 official trailer Rockstar Games", "Grand Theft Auto VI official trailer"],
  "preferred_channels": ["Rockstar Games", "IGN", "PlayStation"],
  "avoid_keywords": ["song", "lyrics", "reaction", "review", "fan made", "concept"],
  "reason": "Rules allow official Rockstar GTA 6 trailers and gameplay."
}
""".strip()

    payload = (
        f"Campaign Name: {campaign_name}\n"
        f"Detected Core Visual Subject: {core_subject}\n"
        f"Is Music/Sound Promo: {is_song_promo}\n"
        f"Known Mentions: {json.dumps(mentions)}\n"
        f"Full Combined Rules & Docs:\n{full_text[:4000]}"
    )
    res = ask_ollama_json(instruction, payload, timeout_sec=75, max_chars=4500, num_ctx=4096, num_predict=300)

    can_search = bool(res.get("can_search_youtube", True)) if res else True
    src_type = str(res.get("source_type") or ("public_youtube_searchable" if can_search else "private_or_original_required")).strip()
    if src_type not in ("public_youtube_searchable", "private_or_original_required"):
        src_type = "public_youtube_searchable" if can_search else "private_or_original_required"
    can_search = src_type == "public_youtube_searchable"

    ai_subject = str(res.get("visual_subject") or "").strip()
    if not ai_subject or len(ai_subject) > 45 or "," in ai_subject or "exact game" in ai_subject.lower():
        visual_subject = core_subject
    else:
        visual_subject = ai_subject

    ai_queries = []
    for raw_q in (res.get("search_queries") or []):
        cq = _sanitize_search_query(raw_q)
        if cq:
            ai_queries.append(cq)

    fallback_queries = []
    if visual_subject.lower() in ("gta 6", "gta vi", "grand theft auto 6", "grand theft auto vi"):
        fallback_queries.extend([
            "Grand Theft Auto VI Trailer 1 Rockstar Games",
            "GTA 6 official trailer Rockstar Games",
            "GTA 6 official gameplay trailer",
        ])
    elif any(k in low for k in ("reveal", "trailer", "teaser", "announcement")):
        fallback_queries.append(f"{visual_subject} official reveal trailer")
        fallback_queries.append(f"{visual_subject} official trailer")
        fallback_queries.append(f"{visual_subject} official gameplay")
    else:
        fallback_queries.append(f"{visual_subject} official gameplay")
        fallback_queries.append(f"{visual_subject} official trailer")

    queries = []
    for q in ai_queries + fallback_queries:
        if q.lower() not in [x.lower() for x in queries]:
            queries.append(q)

    extra_channels = []
    if "rockstar" in low or visual_subject.lower().startswith("gta"):
        extra_channels.append("Rockstar Games")
    pref_channels = _sanitize_channel_list(list(res.get("preferred_channels") or []) + extra_channels + ([] if is_song_promo else mentions))

    avoid_kw = list(HARD_FAKE_TITLE_TERMS) + list(AUDIO_ONLY_OR_SONG_TERMS)
    wants_reaction = "reaction" in (campaign_name or "").lower()
    if not wants_reaction:
        avoid_kw.extend(DEFAULT_AVOID_TITLE_TERMS)
    for ak in (res.get("avoid_keywords") or []):
        ak_s = str(ak).strip().lower()
        if ak_s and len(ak_s) >= 3 and ak_s not in avoid_kw:
            avoid_kw.append(ak_s)

    return {
        "can_search_youtube": can_search,
        "source_type": src_type,
        "visual_subject": visual_subject,
        "search_queries": queries[:3] if can_search else [],
        "preferred_channels": pref_channels,
        "avoid_keywords": avoid_kw,
        "reason": str(res.get("reason") or "Public official visual footage searchable on YouTube.").strip()[:240],
    }


def rank_youtube_candidates(campaign_name, candidates, search_plan, max_items=5):
    """
    يدقق في جميع نتائج يوتيوب ويستبعد الأغاني/الصوت فقط والفيديوهات المزيفة،
    ثم يرجع قائمة مرتّبة بأفضل الفيديوهات الرسمية لتجربتها بالتتابع في harvester.py.
    """
    if not candidates:
        return []

    visual_subject = str((search_plan or {}).get("visual_subject") or _clean_campaign_core_subject(campaign_name)).lower()
    subject_tokens = [
        t for t in re.findall(r"[a-z0-9]{2,}", visual_subject)
        if t not in ("the", "and", "for", "new", "game", "gaming", "official", "trailer")
    ]
    if "gta" in subject_tokens and "vi" not in subject_tokens and "6" in subject_tokens:
        alt_subject_groups = [subject_tokens, ["grand", "theft", "auto", "vi"], ["grand", "theft", "auto", "6"], ["gta", "vi"]]
    else:
        alt_subject_groups = [subject_tokens] if subject_tokens else []

    pref_channels = [c.lower() for c in (search_plan.get("preferred_channels") or []) if c]
    avoid_kw = [k.lower() for k in (search_plan.get("avoid_keywords") or []) if k]

    scored = []
    for cand in candidates:
        title = str(cand.get("title") or "").strip()
        title_low = title.lower()
        channel = str(cand.get("channel") or cand.get("uploader") or "").strip()
        ch_low = channel.lower()
        dur = float(cand.get("duration") or 0.0)
        views = int(cand.get("view_count") or 0)

        if not title or (dur > 0 and dur < 20.0) or dur > 7200.0:
            continue
        if "- topic" in ch_low or ch_low.endswith(" topic"):
            continue
        if any(bad in title_low for bad in HARD_FAKE_TITLE_TERMS):
            continue
        if any(bad in title_low for bad in AUDIO_ONLY_OR_SONG_TERMS):
            continue
        if any(bad in title_low for bad in avoid_kw):
            continue

        score = 0.0
        if alt_subject_groups:
            best_ratio = 0.0
            for grp in alt_subject_groups:
                if not grp:
                    continue
                matched = sum(1 for tk in grp if tk in title_low or tk in ch_low)
                best_ratio = max(best_ratio, matched / len(grp))
            if best_ratio < 0.5:
                continue
            score += best_ratio * 35.0

        if any(pc in ch_low or ch_low in pc for pc in pref_channels if len(pc) >= 3):
            score += 45.0
        elif any(tc in ch_low for tc in TRUSTED_OFFICIAL_GAMING_CHANNELS):
            score += 32.0

        if "official" in title_low:
            score += 18.0
        if any(w in title_low for w in ("reveal", "trailer", "gameplay", "teaser")):
            score += 18.0
        if 35.0 <= dur <= 900.0:
            score += 8.0
        if views >= 1000000:
            score += 18.0
        elif views >= 100000:
            score += 12.0
        elif views >= 10000:
            score += 6.0

        if score >= 35.0:
            item = dict(cand)
            item["confidence_score"] = round(score, 2)
            scored.append((item["confidence_score"], item))

    scored.sort(key=lambda x: x[0], reverse=True)
    return [it for _, it in scored[:max_items]]


def select_best_youtube_candidate(campaign_name, candidates, search_plan):
    ranked = rank_youtube_candidates(campaign_name, candidates, search_plan, max_items=1)
    return ranked[0] if ranked else None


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
Write real social media copy in {lang_name} for '{c_name}' by '{creator}' ({active_mode}).
TikTok Mentions: {tt_m or 'none'} | IG Mentions: {ig_m or 'none'} | YT Mentions: {yt_m or 'none'}
Hashtags: {hashtags_str or 'none'}
Rules: {constraints or 'Accurately reflect the clip; portray creator positively.'}
Never output placeholders.

Return JSON ONLY (replace examples with real copy):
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
        f"Rules:\n{manifest.get('full_instructions', '')[:500]}\n"
        f"Transcript:\n{transcript_text[:800] or '(Creator & brand highlight clip)'}"
    )
    res = ask_ollama_json(instruction, payload, timeout_sec=75)
    if res and is_meta_placeholder(res.get("hook_headline", "")):
        res["hook_headline"] = ""
    return res
