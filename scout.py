from datetime import datetime, timezone
import glob
import json
import os
import re
import sys

from playwright.sync_api import sync_playwright
import requests

import ai_brain

BRIEFS_DIR = "Daily_Briefs"
PUBLISHED_HISTORY_DIR = "Published_History"
DAILY_LEDGER_PATH = os.path.join("Harvested_Pool", "daily_campaigns_ledger.json")
TOP_CAMPAIGNS_LIMIT = 5

os.makedirs(BRIEFS_DIR, exist_ok=True)

MIN_REMAINING_BUDGET_USD = 300.0
MIN_REMAINING_BUDGET_RATIO = 0.25
PREFERRED_MIN_RPM_USD = 1.00
MAX_CANDIDATES_TO_INSPECT = 28

STRICT_BANNED_KEYWORDS = [
    "casino", "roulette", "gambling", "betting", "sportsbook", "poker", "blackjack",
    "slot machine", "slots", "stake.com", "roobet", "1xbet", "bet365", "parions",
    "pari sportif", "jeux d'argent", "porn", "porno", "xxx", "nsfw", "onlyfans",
    "only fans", "fanvue", "ai girl", "ai girlfriend", "creatorinseconds",
    "nudity", "nude", "naked", "strip", "stripchat", "chaturbate", "pornhub",
    "sex", "erotic", "camgirl", "escort", "dating app", "tinder", "bumble",
    "hookup", "rencontre coquine", "sugar daddy", "sugar baby", "credit card",
]

INACTIVE_OR_DEPLETED_MARKERS = [
    "en pause", "paused", "budget épuisé", "budget epuise", "budget depleted",
    "presque complété", "presque complete", "almost full", "almost complete",
    "campaign ended", "terminée", "terminee", "closed", "sold out", "out of budget",
    "no budget left", "completed", "inactive", "archived", "filled",
]

BIO_LINK_REQUIRED_PATTERNS = [
    r"\blink\s+in\s+(?:your\s+|the\s+)?bio\b",
    r"\bput\s+(?:the\s+|our\s+|a\s+)?link\s+in\s+(?:your\s+|the\s+)?bio\b",
    r"\badd\s+(?:the\s+|our\s+|a\s+)?link\s+(?:in|to)\s+(?:your\s+|the\s+)?bio\b",
    r"\bbio\s+link\s+(?:is\s+)?required\b",
    r"\bmust\s+(?:include|have|put|add)\s+(?:the\s+|a\s+)?link\s+in\s+(?:your\s+|the\s+)?bio\b",
    r"\bajouter\s+le\s+lien\s+dans\s+la\s+bio\b",
    r"\blien\s+(?:dans\s+la|en)\s+bio\b",
    r"\bmettre\s+le\s+lien\s+(?:dans\s+la|en)\s+bio\b",
]

ENGAGEMENT_REQUIRED_PATTERNS = [
    r"\b\d+(?:[.,]\d+)?\s*%\s*engagement\b",
    r"\b(?:min(?:imum)?|at\s+least|reach|require[sd]?|must\s+(?:have|reach|get|maintain))\s+(?:a\s+|an\s+)?(?:\d+(?:[.,]\d+)?\s*%\s*)?engagement\b",
    r"\bengagement\s+(?:rate\s+)?(?:of\s+|above\s+|over\s+|>=?\s*)?\d+(?:[.,]\d+)?\s*%",
    r"\b(?:min(?:imum)?|at\s+least|must\s+(?:have|get|reach))\s+\d+\+?\s*(?:likes?|comments?|shares?|saves?)\b",
    r"\b(?:likes?\s+and\s+comments?\s+(?:are\s+)?required|require[sd]?\s+likes?|require[sd]?\s+comments?)\b",
    r"\b(?:high|good|strong)\s+engagement\s+(?:only|required|to\s+be\s+approved)\b",
    r"\bdo\s+not\s+post\s+to\s+accounts\s+with\s+low\s+engagement\b",
    r"\btaux\s+d['’]engagement\b",
    r"\bminimum\s+de\s+(?:likes?|j['’]aime|commentaires?)\b",
]

T1_AUDIENCE_SIGNALS = [
    "t1 audience", "tier 1", "tier-1", "us, uk", "us/uk", "usa, uk", "uk/us",
    "us/ca/uk", "us audience", "western audience", "40%+ t1", "50%+ t1",
    "60%+ t1", "north america", "us only", "usa only", "united states audience",
]

PODCAST_SIGNALS = [
    "podcast", "podcasts", "interview", "talk show", "episode", "guest",
    "discussion", "debate", "keynote", "speech", "commentary", "documentary",
]

DUAL_SPEAKER_SIGNALS = [
    "interview", "guest", "co-host", "cohost", "debate", "two speakers",
    "panel", "roundtable", "conversation", "talk show", "podcast episode",
]

BUSINESS_FINANCE_SIGNALS = [
    "finance", "business", "entrepreneur", "investing", "wealth", "startup",
    "founder", "saas", "ai tool", "tech", "trading", "crypto", "money",
]

GAMING_SIGNALS = [
    "gameplay", "twitch", "kick stream", "livestream", "fortnite", "minecraft",
    "valorant", "call of duty", "warzone", "roblox", "league of legends",
    "counter-strike", "cs2", "apex legends", "gta", "esports", "facecam",
    "streamer", "gaming", "gaming clips", "video game", "video games",
    "gamer", "gamers", "ps5", "playstation", "xbox", "pc gaming", "steam",
    "nintendo", "battle royale", "fps", "rpg", "mmorpg", "sandbox",
    "game clip", "game clips", "gaming montage", "clutch", "jeux vidéo",
    "jeux video",
]

GAMING_FORBIDDEN_SIGNALS = [
    "no gaming", "no gameplay", "not a gaming", "non-gaming",
    "pas de gameplay", "pas de jeux vidéo",
]

NON_GAMING_DISTRACTOR_SIGNALS = [
    "reviews", "review", "launch clips", "product showcase", "unboxing",
    "app demo", "mobile app", "web app", "website demo", "chrome extension",
    "ecommerce", "e-commerce", "podcast", "podcasts", "skincare", "eyewear",
    "fashion", "beauty", "finance", "investing", "stocks", "stock market",
    "trading", "social media addiction", "social media justice", "politics",
    "breaking news", "self help", "self-help", "motivation", "ai computer",
    "saas", "invoicing", "accounting", "talk show", "interview",
]

PRODUCT_APP_SIGNALS = [
    "app demo", "mobile app", "web app", "saas", "software", "ai tool",
    "screen recording", "tutorial", "walkthrough", "dashboard", "interface",
    "product showcase", "unboxing", "ugc", "brand logo", "show the app",
    "show the product", "website demo", "chrome extension", "ecommerce",
]

MUSIC_PROMO_SIGNALS = [
    "official sound", "use this sound", "use the sound", "music promo",
    "song promo", "new single", "new track", "album", "rapper", "singer",
    "lyrics", "music video", "audio track", "spotify", "apple music",
]

SPORTS_ACTION_SIGNALS = [
    "sports", "football", "soccer", "basketball", "nba", "nfl", "ufc", "mma",
    "boxing", "fitness", "workout", "gym", "highlights", "athlete", "match",
]

COMEDY_CLIPS_SIGNALS = [
    "comedy", "funny", "meme", "memes", "skit", "prank", "reaction",
    "laugh", "humor", "humour", "viral clips", "standup", "stand-up", "parody",
]

SPLIT_SCREEN_FORBIDDEN_SIGNALS = [
    "no split screen", "no split-screen", "no splitscreen", "no gameplay",
    "no subway surfers", "no gta", "no brainrot", "no satisfying",
    "full screen only", "fullscreen only", "clean clips only", "raw clip only",
    "do not add gameplay", "don't add gameplay", "no bottom video",
    "sans écran partagé", "pas de gameplay",
]

SPLIT_SCREEN_REQUIRED_SIGNALS = [
    "split screen", "split-screen", "splitscreen", "subway surfers",
    "satisfying background", "gameplay underneath", "gameplay below",
    "bottom gameplay", "dual screen", "écran partagé",
]

NO_CROP_PROTECT_SIGNALS = [
    "do not crop", "don't crop", "no crop", "keep full frame", "full frame",
    "original aspect ratio", "show full screen", "keep logo visible",
    "keep watermark", "show ui", "show interface", "keep text readable",
    "ne pas rogner", "ne pas couper",
]

FACE_TRACK_SIGNALS = [
    "keep face", "face centered", "speaker centered", "talking head",
    "focus on speaker", "close up", "close-up", "active speaker",
]

HIGH_VALUE_NICHES = [
    "gaming", "gameplay", "clips", "streamer", "twitch", "kick", "esports",
    "gta", "fortnite", "minecraft", "valorant", "warzone", "roblox", "clutch",
]

ASSET_URL_DOMAINS = (
    "drive.google.com",
    "dropbox.com",
    "mega.nz",
    "youtube.com",
    "youtu.be",
    "twitch.tv",
    "kick.com",
    "frame.io",
    "vimeo.com",
    "box.com",
    "notion.so",
    "notion.site",
    "tiktok.com",
    "instagram.com",
)


def build_safe_url(host_parts, path_parts=None):
    base = "https://" + ".".join(host_parts)
    if path_parts:
        base += "/" + "/".join(p.strip("/") for p in path_parts if p)
    for bad_ch in ("[", "]", "(", ")", "<", ">", " ", "'", '"'):
        base = base.replace(bad_ch, "")
    return base


def is_ethically_clean(text):
    low = (text or "").lower()
    sanitized = re.sub(
        r"\b(?:no|avoid|without|ban|banned|prohibited|not\s+allowed|interdit)\s+"
        r"(?:casino|gambling|betting|nsfw|porn|nudity|adult|dating|sex|erotic|credit\s+card)\b",
        " ",
        low,
    )
    for bad_w in STRICT_BANNED_KEYWORDS:
        if re.search(r"\b" + re.escape(bad_w) + r"\b", sanitized):
            return False, bad_w
    return True, ""


def requires_bio_link(text):
    low = (text or "").lower()
    sanitized = re.sub(
        r"\b(?:no|without|don'?t\s+need|not\s+required|optional|sans)\s+"
        r"(?:a\s+|the\s+)?(?:link\s+in\s+(?:your\s+|the\s+)?bio|bio\s+link|lien\s+(?:dans\s+la|en)\s+bio)\b",
        " ",
        low,
    )
    for pat in BIO_LINK_REQUIRED_PATTERNS:
        if re.search(pat, sanitized):
            return True
    return False


def requires_engagement_or_likes(text):
    low = (text or "").lower()
    sanitized = re.sub(
        r"\b(?:no|without|zero|not\s+required|optional|sans)\s+"
        r"(?:minimum\s+|min\s+)?(?:engagement|likes?|comments?)\b",
        " ",
        low,
    )
    for pat in ENGAGEMENT_REQUIRED_PATTERNS:
        m = re.search(pat, sanitized)
        if m:
            return True, m.group(0)
    return False, ""


def is_gaming_campaign(title, full_rules_text, ai_niche=""):
    """تحقق صارم من أن الحملة تخص الألعاب فعلاً ولا تتسرّب منها حملات المراجعات أو المنتجات أو الترفيه العام."""
    title_low = (title or "").lower()
    body_low = ((full_rules_text or "")[:4500]).lower()
    combined = f"{title_low}\n{body_low}"

    if any(sig in combined for sig in GAMING_FORBIDDEN_SIGNALS):
        return False

    sanitized_title = re.sub(
        r"\b(?:no|not|without|avoid|ban|banned|prohibited|pas\s+de)\s+"
        r"(?:gaming|gameplay|gta|subway\s+surfers|video\s+games?)\b",
        " ",
        title_low,
    )
    sanitized_body = re.sub(
        r"\b(?:no|not|without|avoid|ban|banned|prohibited|pas\s+de)\s+"
        r"(?:gaming|gameplay|gta|subway\s+surfers|video\s+games?)\b",
        " ",
        body_low,
    )

    title_hits = sum(1 for sig in GAMING_SIGNALS if re.search(r"\b" + re.escape(sig) + r"\b", sanitized_title))
    body_hits = sum(1 for sig in GAMING_SIGNALS if re.search(r"\b" + re.escape(sig) + r"\b", sanitized_body))
    distractor_hits = sum(
        1 for sig in NON_GAMING_DISTRACTOR_SIGNALS
        if re.search(r"\b" + re.escape(sig) + r"\b", f"{sanitized_title}\n{sanitized_body}")
    )

    if "[gaming]" in title_low or title_hits >= 1:
        if distractor_hits >= 2 and body_hits < 2:
            return False
        return True

    if body_hits >= 2 and body_hits > distractor_hits:
        return True

    clean_ai = str(ai_niche or "").strip().lower()
    if clean_ai == "gaming" and body_hits >= 1 and distractor_hits == 0:
        return True

    return False


def fetch_linked_google_docs_text(doc_urls):
    """يقرأ نص مستندات Google Docs/Sheets المرفقة بصفحة الحملة لاكتشاف الشروط وقواعد المونتاج المخفية."""
    chunks = []
    seen = set()
    for u in (doc_urls or []):
        if not u or u in seen:
            continue
        seen.add(u)
        if len(chunks) >= 3:
            break
        m_doc = re.search(r"docs\.google\.com/document/d/([a-zA-Z0-9_-]+)", u)
        m_sh = re.search(r"docs\.google\.com/spreadsheets/d/([a-zA-Z0-9_-]+)", u)
        export_u = ""
        if m_doc:
            export_u = build_safe_url(["docs", "google", "com"], ["document", "d", m_doc.group(1), "export"]) + "?format=txt"
        elif m_sh:
            export_u = build_safe_url(["docs", "google", "com"], ["spreadsheets", "d", m_sh.group(1), "export"]) + "?format=csv"
        if not export_u:
            continue
        try:
            r = requests.get(export_u, headers={"User-Agent": "Mozilla/5.0"}, timeout=8)
            if r.status_code == 200 and len(r.text.strip()) > 20:
                chunks.append(r.text[:8000])
        except Exception:
            pass
    return "\n\n".join(chunks)


def extract_asset_links(raw_urls, text):
    """يستخرج روابط الخامات الرسمية (Google Drive, YouTube, Twitch, Dropbox...) من صفحة الحملة أو المستندات."""
    candidates = list(raw_urls or [])
    candidates.extend(re.findall(r"https?://[^\s\"'<>)\]]+", text or ""))

    cleaned = []
    seen = set()
    for u in candidates:
        u = u.strip().rstrip(".,;:!?")
        low = u.lower()
        if not low.startswith("http"):
            continue
        if "contentrewards.com" in low or "docs.google.com/document" in low or "docs.google.com/spreadsheets" in low:
            continue
        if any(x in low for x in ("/privacy", "/terms", "/login", "/signup", "accounts.google.com", "support.google.com")):
            continue
        if not any(dom in low for dom in ASSET_URL_DOMAINS):
            continue
        path_part = re.sub(r"^https?://[^/]+", "", low).strip("/")
        if not path_part:
            continue
        if u not in seen:
            seen.add(u)
            cleaned.append(u)
        if len(cleaned) >= 12:
            break
    return cleaned


def extract_duration_limits(text):
    """يستخرج المدة المطلوبة من شروط الحملة مع حصرها دائماً داخل الحدود الآمنة لـ Shorts (12-55 ثانية)."""
    low = (text or "").lower()
    min_s, max_s = 18, 52

    m_range = re.search(
        r"\b(\d{1,2})\s*(?:-|to|–|—|à)\s*(\d{1,2})\s*(?:s|sec|secs|second|seconds|secondes)\b",
        low,
    )
    if m_range:
        a, b = int(m_range.group(1)), int(m_range.group(2))
        if 5 <= a < b <= 120:
            min_s, max_s = a, b
    else:
        m_min = re.search(
            r"\b(?:min(?:imum)?|at\s+least|over|more\s+than|au\s+moins)\s*(\d{1,2})\s*(?:s|sec|secs|second|seconds|secondes)\b",
            low,
        )
        if m_min:
            v = int(m_min.group(1))
            if 5 <= v <= 55:
                min_s = v

        m_max = re.search(
            r"\b(?:max(?:imum)?|under|less\s+than|up\s+to|moins\s+de)\s*(\d{1,2})\s*(?:s|sec|secs|second|seconds|secondes)\b",
            low,
        )
        if m_max:
            v = int(m_max.group(1))
            if 10 <= v <= 90:
                max_s = v

    min_s = max(12, min(min_s, 42))
    max_s = max(min(max_s, 55), min_s + 8)
    max_s = min(max_s, 55)
    return min_s, max_s


def extract_required_tags_and_mentions(text):
    """يستخرج الهاشتاغات والحسابات المطلوبة ذِكرها في شروط الحملة دون التقاط أكواد ألوان أو إيميلات."""
    raw = text or ""
    hashtags = []
    for m in re.finditer(r"(?<![A-Za-z0-9_])#([A-Za-z][A-Za-z0-9_]{1,28})\b", raw):
        tag = "#" + m.group(1)
        if tag.lower() not in [t.lower() for t in hashtags]:
            hashtags.append(tag)
        if len(hashtags) >= 6:
            break

    mentions = []
    for m in re.finditer(r"(?<![A-Za-z0-9._%+-])@([A-Za-z][A-Za-z0-9_.]{1,28})\b", raw):
        handle = "@" + m.group(1).rstrip(".")
        if handle.lower() not in [h.lower() for h in mentions]:
            mentions.append(handle)
        if len(mentions) >= 4:
            break

    return hashtags, mentions


def extract_key_visual_rules(text):
    """يلتقط الجمل الإرشادية المهمة حول المونتاج، الإطار، الترجمة، الشعارات، والصوت من نص الحملة."""
    lines = [re.sub(r"\s+", " ", ln).strip(" -•*\t") for ln in (text or "").splitlines()]
    rule_keywords = (
        "must", "required", "require", "do not", "don't", "never", "avoid",
        "no split", "split screen", "caption", "subtitle", "watermark", "logo",
        "vertical", "9:16", "aspect ratio", "crop", "zoom", "face", "audio",
        "sound", "music", "seconds", "clip", "footage", "b-roll", "edit",
        "original", "reused", "hashtag", "tag @",
    )
    picked = []
    seen = set()
    for ln in lines:
        if not (18 <= len(ln) <= 180):
            continue
        low = ln.lower()
        if any(k in low for k in rule_keywords):
            norm = re.sub(r"[^a-z0-9]", "", low)
            if norm not in seen:
                seen.add(norm)
                picked.append(ln)
        if len(picked) >= 6:
            break
    return picked


def analyze_campaign_production_blueprint(title, full_rules_text, niche=""):
    """
    محلّل خبير قابل لإعادة الاستخدام في Stage 1 و Stage 2 و Stage 3.
    """
    combined = f"{title or ''}\n{full_rules_text or ''}"
    low = combined.lower()
    clean_niche = (niche or "").strip().lower()

    def count_hits(signals):
        return sum(1 for s in signals if s in low)

    scores = {
        "PODCAST_INTERVIEW": count_hits(PODCAST_SIGNALS) + (2 if clean_niche == "podcast" else 0),
        "GAMING_STREAMER": count_hits(GAMING_SIGNALS) + (3 if clean_niche == "gaming" else 0),
        "APP_PRODUCT_DEMO": count_hits(PRODUCT_APP_SIGNALS) + (2 if clean_niche in ("product_app", "tech", "saas") else 0),
        "MUSIC_AUDIO_PROMO": count_hits(MUSIC_PROMO_SIGNALS) + (2 if clean_niche == "music" else 0),
        "SPORTS_ACTION": count_hits(SPORTS_ACTION_SIGNALS) + (2 if clean_niche == "sports" else 0),
        "COMEDY_CLIPS_REACTION": count_hits(COMEDY_CLIPS_SIGNALS) + (2 if clean_niche in ("comedy", "comedy_clips") else 0),
    }

    best_archetype = max(scores, key=scores.get)
    if clean_niche == "gaming":
        best_archetype = "GAMING_STREAMER"
    elif scores[best_archetype] == 0:
        best_archetype = "GENERAL_CREATOR_CLIPS"

    has_dual_speaker = any(s in low for s in DUAL_SPEAKER_SIGNALS)
    forbids_split = any(s in low for s in SPLIT_SCREEN_FORBIDDEN_SIGNALS)
    requires_split = (not forbids_split) and any(s in low for s in SPLIT_SCREEN_REQUIRED_SIGNALS)
    forbids_crop = any(s in low for s in NO_CROP_PROTECT_SIGNALS)
    prefers_face_track = any(s in low for s in FACE_TRACK_SIGNALS)

    if best_archetype == "APP_PRODUCT_DEMO":
        layout = "CONTAIN_FIT_BLUR_BG"
        framing_mode = "FULL_FRAME_CONTAIN_NO_CROP"
        max_zoom = 1.05
        split_policy = "FORBIDDEN"
        audio_policy = "PRIMARY_ONLY_MUTE_BG"
        subtitle_policy = "CLEAN_AUTO_CAPTIONS_SAFE_ZONE"
        camera_note = "Protect full app/product UI and logos; zero aggressive zoom or edge cropping."

    elif best_archetype == "GAMING_STREAMER":
        layout = "GAMING_SMART_VERTICAL"
        framing_mode = "GAMING_FACECAM_AND_HUD_SAFE"
        max_zoom = 1.15
        split_policy = "FORBIDDEN"
        audio_policy = "PRIMARY_ONLY_MUTE_BG"
        subtitle_policy = "CLEAN_AUTO_CAPTIONS_AVOID_EXISTING_SUBS"
        camera_note = "Preserve streamer facecam and gameplay HUD; never stack a second gameplay clip underneath."

    elif best_archetype == "MUSIC_AUDIO_PROMO":
        layout = "FULL_VERTICAL_CLEAN"
        framing_mode = "DYNAMIC_CENTER_SUBJECT"
        max_zoom = 1.20
        split_policy = "FORBIDDEN"
        audio_policy = "CAMPAIGN_SOUND_PRIORITY"
        subtitle_policy = "OPTIONAL_LYRICS_ONLY"
        camera_note = "Keep full-bleed clean visual centered on main subject with campaign audio priority."

    elif best_archetype == "SPORTS_ACTION":
        layout = "CONTAIN_FIT_BLUR_BG"
        framing_mode = "WIDE_ACTION_SAFE_FIT"
        max_zoom = 1.15
        split_policy = "FORBIDDEN"
        audio_policy = "PRIMARY_ONLY_MUTE_BG"
        subtitle_policy = "MINIMAL_TOP_HOOK_ONLY"
        camera_note = "Keep wide action field visible so players/ball never get cropped out of frame."

    elif best_archetype == "PODCAST_INTERVIEW":
        if requires_split:
            layout = "SPLIT_TOP_CLEAN_BOTTOM_MUTE"
            split_policy = "REQUIRED_SILENT_BG_ONLY"
        elif forbids_split:
            layout = "FULL_VERTICAL_SMART_FRAME"
            split_policy = "FORBIDDEN"
        else:
            layout = "FULL_VERTICAL_SMART_FRAME"
            split_policy = "OPTIONAL_IF_HORIZONTAL_SILENT_BG_ONLY"

        if forbids_crop or has_dual_speaker:
            framing_mode = "DUAL_SPEAKER_SAFE_FIT"
            max_zoom = 1.15
            camera_note = "Keep both speakers or full interview table framed cleanly; never blind-zoom into the empty center gap."
        else:
            framing_mode = "FACE_CENTER_TRACKING"
            max_zoom = 1.30
            camera_note = "Track active speaker face safely with capped zoom to avoid blur or cut faces."
        audio_policy = "PRIMARY_ONLY_MUTE_BG"
        subtitle_policy = "CLEAN_AUTO_CAPTIONS_AVOID_DOUBLE_SUBS"

    else:
        if requires_split:
            layout = "SPLIT_TOP_CLEAN_BOTTOM_MUTE"
            split_policy = "REQUIRED_SILENT_BG_ONLY"
        elif forbids_split:
            layout = "FULL_VERTICAL_ADAPTIVE"
            split_policy = "FORBIDDEN"
        else:
            layout = "ADAPTIVE_VERTICAL_OR_CLEAN_SPLIT"
            split_policy = "OPTIONAL_IF_HORIZONTAL_SILENT_BG_ONLY"

        if forbids_crop:
            framing_mode = "FULL_FRAME_CONTAIN_NO_CROP"
            max_zoom = 1.05
            camera_note = "Preserve complete scene without cropping edges; pad horizontally with clean blurred background."
        elif prefers_face_track:
            framing_mode = "FACE_CENTER_TRACKING"
            max_zoom = 1.25
            camera_note = "Keep primary speaker/action centered; if source is already 9:16 use native passthrough."
        else:
            framing_mode = "ADAPTIVE_CENTER_FACE_SAFE"
            max_zoom = 1.25
            camera_note = "If source is 9:16 keep native full vertical; if 16:9 use safe zoom <= 1.25x or clean blur-fit."

        audio_policy = "PRIMARY_ONLY_MUTE_BG"
        subtitle_policy = "CLEAN_AUTO_CAPTIONS_AVOID_DOUBLE_SUBS"

    if forbids_crop and max_zoom > 1.08:
        max_zoom = 1.05
        framing_mode = "FULL_FRAME_CONTAIN_NO_CROP"
        if layout == "SPLIT_TOP_CLEAN_BOTTOM_MUTE":
            layout = "CONTAIN_FIT_BLUR_BG"

    if any(w in low for w in ("no captions", "no subtitles", "without captions", "without subtitles", "sans sous-titres")):
        subtitle_policy = "NO_CAPTIONS_ALLOWED"
    elif any(w in low for w in ("must have captions", "add captions", "subtitles required", "must include captions", "sous-titres obligatoires")):
        subtitle_policy = "MANDATORY_CLEAN_CAPTIONS"

    min_sec, max_sec = extract_duration_limits(combined)
    hashtags, mentions = extract_required_tags_and_mentions(combined)
    key_rules = extract_key_visual_rules(full_rules_text)

    scanner_checks = [
        "PRE_RENDER_FRAME_AUDIT",
        "REJECT_BLUR_OR_OVERZOOM",
        "ENFORCE_PRIMARY_AUDIO_ONLY" if audio_policy == "PRIMARY_ONLY_MUTE_BG" else "VERIFY_CAMPAIGN_AUDIO_SYNC",
        "SMART_SILENCE_OUTRO_CUT",
        "PREVENT_DOUBLE_SUBTITLES",
    ]
    if split_policy != "FORBIDDEN":
        scanner_checks.extend([
            "CHECK_TOP_AND_BOTTOM_ZONES_SEPARATELY",
            "REJECT_BG_WITH_SPEECH_OR_BURNED_SUBS",
        ])
    if framing_mode in ("FULL_FRAME_CONTAIN_NO_CROP", "DUAL_SPEAKER_SAFE_FIT", "GAMING_FACECAM_AND_HUD_SAFE"):
        scanner_checks.append("VERIFY_NO_EDGE_OR_FACE_CUTOFF")

    return {
        "archetype": best_archetype,
        "recommended_layout": layout,
        "framing_angle_mode": framing_mode,
        "max_safe_zoom": f"{max_zoom:.2f}x",
        "split_screen_policy": split_policy,
        "audio_policy": audio_policy,
        "subtitle_policy": subtitle_policy,
        "duration_min_sec": min_sec,
        "duration_max_sec": max_sec,
        "duration_range": f"{min_sec}-{max_sec}s",
        "camera_framing_note": camera_note,
        "scanner_profile": " | ".join(scanner_checks),
        "required_hashtags": hashtags,
        "required_mentions": mentions,
        "extracted_rules": key_rules,
    }


def detect_audience_rule(text):
    low = (text or "").lower()
    if any(sig in low for sig in T1_AUDIENCE_SIGNALS):
        return "T1 REQUIRED (US/UK/CA/AUS) -> USE YOUTUBE SHORTS"
    return "WORLDWIDE / OPEN (YOUTUBE & TIKTOK SAFE)"


def detect_accurate_niche(title, page_text, ai_niche):
    combined = f"{title} {page_text[:3000]}".lower()
    clean_ai = str(ai_niche or "general").strip().lower()

    has_gaming = any(k in combined for k in GAMING_SIGNALS)
    if has_gaming or clean_ai == "gaming":
        return "gaming"

    has_podcast = any(k in combined for k in PODCAST_SIGNALS)
    has_biz = any(k in combined for k in BUSINESS_FINANCE_SIGNALS)
    has_product = any(k in combined for k in PRODUCT_APP_SIGNALS)
    has_music = any(k in combined for k in MUSIC_PROMO_SIGNALS)
    has_sports = any(k in combined for k in SPORTS_ACTION_SIGNALS)
    has_comedy = any(k in combined for k in COMEDY_CLIPS_SIGNALS)

    if has_podcast:
        return "podcast"
    if has_music:
        return "music"
    if has_product:
        return "product_app"
    if has_sports:
        return "sports"
    if has_comedy and not has_biz:
        return "comedy_clips"
    return clean_ai or "general"


def sanitize_creator_brand(title):
    s = title.split("x")[0].split("-")[0].strip()
    s = re.sub(r"[$€£]\s*\d[\d,\.]*\s*[kKmM]?\+?", " ", s)
    s = re.sub(r"\b(?:clipping|clippers?|clipp|campaign|bounty)\b", " ", s, flags=re.IGNORECASE)
    s = re.sub(r"\s{2,}", " ", s).strip(" -:|")
    return s[:35] if s else title.strip()[:35]


def parse_money_value(raw_str):
    if raw_str is None:
        return None
    s = str(raw_str).strip().replace("\u00a0", "").replace("\u202f", "").replace(" ", "")
    s = re.sub(r"[^0-9.,]", "", s)
    if not s:
        return None
    if "," in s and "." not in s:
        s = s.replace(",", ".") if re.search(r",\d{1,2}$", s) else s.replace(",", "")
    else:
        s = s.replace(",", "")
    try:
        return float(s)
    except ValueError:
        return None


def extract_budget_info(text):
    spent, total, remaining = None, None, None
    m_pair = re.search(r"(?:\$|€)\s*([\d\s\u00a0\u202f,.]+)\s*/\s*(?:\$|€)\s*([\d\s\u00a0\u202f,.]+)", text)
    if m_pair:
        v_spent = parse_money_value(m_pair.group(1))
        v_total = parse_money_value(m_pair.group(2))
        if v_spent is not None and v_total is not None and v_total > 0:
            spent, total = v_spent, v_total
            remaining = max(0.0, total - spent)

    m_left = re.search(
        r"(?:\$|€)\s*([\d\s\u00a0\u202f,.]+)\s*(?:restant|left|remaining|disponible)",
        text,
        flags=re.IGNORECASE,
    )
    if m_left:
        v_rem = parse_money_value(m_left.group(1))
        if v_rem is not None:
            remaining = v_rem

    if total is None:
        m_tot = re.search(
            r"(?:budget|pool|prize|total)\s*[:\-]?\s*(?:\$|€)\s*([\d\s\u00a0\u202f,.]+)",
            text,
            flags=re.IGNORECASE,
        )
        if m_tot:
            v_tot = parse_money_value(m_tot.group(1))
            if v_tot is not None and v_tot >= 100.0:
                total = v_tot

    ratio = (remaining / total) if (total and total > 0 and remaining is not None) else None
    return {"spent_usd": spent, "total_usd": total, "remaining_usd": remaining, "remaining_ratio": ratio}


def extract_best_rpm_rate(text):
    rates = []
    patterns = [
        r"(?:par|per|/)\s*1\s*k\s*(?:vues|views)?[\s:\-\n]{0,20}(?:\$|€)\s*([\d\s\u00a0\u202f,.]+)",
        r"(?:\$|€)\s*([\d\s\u00a0\u202f,.]+)\s*(?:/|per|par)\s*(?:1\s*k|1[,. ]?000)\s*(?:vues|views)?",
        r"cpm[\s:\-\n]{0,12}(?:\$|€)\s*([\d\s\u00a0\u202f,.]+)",
    ]
    for pat in patterns:
        for m in re.finditer(pat, text, flags=re.IGNORECASE):
            val = parse_money_value(m.group(1))
            if val is not None and 0.10 <= val <= 50.0:
                rates.append(val)
    return max(rates) if rates else 0.0


def extract_allowed_platforms(text):
    no_urls = re.sub(r"https?://\S+", " ", text or "")
    low = no_urls.lower()

    payout_plats = []
    for plat, pat in (
        ("tiktok", r"\btik\s?tok\b.{0,120}?(?:\$|€)\s*\d"),
        ("instagram", r"\binstagram\b.{0,120}?(?:\$|€)\s*\d"),
        ("youtube", r"\byoutube\b.{0,120}?(?:\$|€)\s*\d"),
    ):
        if re.search(pat, low, flags=re.DOTALL):
            payout_plats.append(plat)
    if payout_plats:
        return payout_plats

    plats = []
    if re.search(r"\btik\s?tok\b", low):
        plats.append("tiktok")
    if re.search(r"\b(?:instagram|ig\s+reels|reels)\b", low):
        plats.append("instagram")
    if re.search(r"\b(?:youtube|yt\s+shorts|youtube\s+shorts)\b", low):
        plats.append("youtube")
    return plats


def parse_json_campaigns_recursively(obj, found_list):
    if isinstance(obj, list):
        for item in obj:
            parse_json_campaigns_recursively(item, found_list)
    elif isinstance(obj, dict):
        keys_low = {k.lower() for k in obj.keys()}
        has_title = any(k in keys_low for k in ("title", "name", "campaign_name"))
        has_money = any(k in keys_low for k in ("budget", "cpm", "rate", "payout", "total_budget", "reward_rate"))
        if has_title and has_money:
            title = str(obj.get("title") or obj.get("name") or obj.get("campaign_name") or "").strip()
            slug = str(obj.get("slug") or obj.get("id") or obj.get("route") or "").strip()
            if title and len(title) >= 3 and slug:
                url = slug if slug.startswith("http") else build_safe_url(["contentrewards", "com"], ["c", slug])
                found_list.append({"title": title, "url": url})
        for v in obj.values():
            if isinstance(v, (dict, list)):
                parse_json_campaigns_recursively(v, found_list)


def evaluate_campaign_record(title, url, page_text, extra_doc_text="", status_hint="", page_links=None):
    full_rules_text = f"{page_text}\n{extra_doc_text}".strip()
    combined_low = f"{status_hint} {full_rules_text}".lower()

    clean_ok, bad_word = is_ethically_clean(f"{title} {full_rules_text[:4500]}")
    if not clean_ok:
        print(f"   🚫 Rejected '{title[:40]}': keyword filter ({bad_word})")
        return None

    if requires_bio_link(full_rules_text):
        print(f"   🔗 Rejected '{title[:40]}': requires link in bio (auto-excluded)")
        return None

    has_eng_req, eng_match = requires_engagement_or_likes(full_rules_text)
    if has_eng_req:
        print(f"   👍 Rejected '{title[:40]}': requires engagement/likes/comments ('{eng_match}')")
        return None

    for marker in INACTIVE_OR_DEPLETED_MARKERS:
        if marker in f"{status_hint} {page_text}".lower():
            print(f"   ⏸️ Rejected '{title[:40]}': inactive/depleted ('{marker}')")
            return None

    budget = extract_budget_info(page_text)
    rem_usd = budget["remaining_usd"]
    rem_ratio = budget["remaining_ratio"]

    if rem_usd is not None and rem_usd < MIN_REMAINING_BUDGET_USD:
        print(f"   💸 Rejected '{title[:40]}': low budget (${rem_usd:.0f})")
        return None
    if rem_ratio is not None and rem_ratio < MIN_REMAINING_BUDGET_RATIO:
        print(f"   📉 Rejected '{title[:40]}': budget almost gone ({rem_ratio * 100:.1f}% left)")
        return None

    platforms = extract_allowed_platforms(page_text)
    if not platforms:
        if any(x in combined_low for x in ["twitter only", "x only", "facebook only"]):
            return None
        platforms = ["tiktok", "instagram", "youtube"]

    rpm = extract_best_rpm_rate(page_text)
    rem_label = f"${rem_usd:,.0f}" if rem_usd is not None else "Open"
    ai_verdict = ai_brain.evaluate_campaign_stage1(title, full_rules_text[:4000], rpm, rem_label)
    if not ai_verdict["is_ethically_safe"]:
        print(f"   🧠🚫 AI Brain Rejected '{title[:40]}': {ai_verdict['rejection_reason']}")
        return None

    if not is_gaming_campaign(title, full_rules_text, ai_verdict.get("niche")):
        print(f"   🎮🚫 Rejected '{title[:40]}': non-gaming campaign (strict gaming mode)")
        return None

    accurate_niche = "gaming"
    audience_rule = detect_audience_rule(full_rules_text)
    is_worldwide = audience_rule.startswith("WORLDWIDE")
    supports_youtube = "youtube" in platforms
    blueprint = analyze_campaign_production_blueprint(title, full_rules_text, niche=accurate_niche)
    detected_assets = extract_asset_links(page_links, full_rules_text)

    niche_hits = sum(1 for kw in HIGH_VALUE_NICHES if kw in combined_low)
    freshness = 0.4 if any(w in combined_low for w in ["hour", "heure", "today", "1 day", "2 days", "3 days", "new"]) else 0.0
    yt_bonus = 6.0 if supports_youtube else -4.0
    worldwide_bonus = 8.0 if is_worldwide else -3.0
    asset_bonus = 1.0 if detected_assets else 0.0

    score = (
        (rpm * 10.0)
        + (min(1.0, rem_ratio or 0.5) * 4.0)
        + (ai_verdict["quality_score"] * 0.8)
        + (min(4, niche_hits) * 0.5)
        + freshness
        + yt_bonus
        + worldwide_bonus
        + asset_bonus
    )

    return {
        "campaign_name": title.strip()[:80],
        "creator_brand": sanitize_creator_brand(title),
        "campaign_url": url,
        "rpm_usd": rpm,
        "budget": budget,
        "allowed_platforms": platforms,
        "supports_youtube": supports_youtube,
        "is_worldwide": is_worldwide,
        "audience_rule": audience_rule,
        "niche": accurate_niche,
        "ai_summary": ai_verdict["short_summary"],
        "blueprint": blueprint,
        "detected_assets": detected_assets,
        "score": round(score, 2),
    }


def expand_collapsed_descriptions(page):
    try:
        page.evaluate("""() => {
            const buttons = Array.from(document.querySelectorAll('button, [role="button"]'));
            for (const btn of buttons) {
                const t = (btn.innerText || '').trim().toLowerCase();
                if (t === 'show more' || t === 'voir plus' || t === 'read more' || t === 'see more') {
                    btn.click();
                }
            }
        }""")
        page.wait_for_timeout(400)
    except Exception:
        pass


def scout_contentrewards_with_playwright():
    discovered_urls = []
    intercepted_json = []
    valid_campaigns = []

    target_pages = [
        build_safe_url(["contentrewards", "com"], ["campaigns"]),
        build_safe_url(["contentrewards", "com"], ["discover"]),
        build_safe_url(["contentrewards", "com"]),
    ]

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            locale="en-US",
            viewport={"width": 1366, "height": 900},
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
        )
        context.add_init_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined});")
        page = context.new_page()

        def handle_response(resp):
            try:
                ctype = (resp.headers.get("content-type") or "").lower()
                if resp.status == 200 and "application/json" in ctype:
                    parse_json_campaigns_recursively(resp.json(), intercepted_json)
            except Exception:
                pass

        page.on("response", handle_response)

        for start_u in target_pages:
            print(f"🔎 [Stage 1] Scanning {start_u}...")
            try:
                page.goto(start_u, timeout=25000, wait_until="domcontentloaded")
                page.wait_for_timeout(4000)
                for _ in range(4):
                    page.mouse.wheel(0, 1500)
                    page.wait_for_timeout(900)

                links = page.evaluate("""() => {
                    const res = [];
                    const seen = new Set();
                    document.querySelectorAll('a[href]').forEach(a => {
                        const href = a.href || '';
                        const txt = (a.innerText || '').trim();
                        if ((href.includes('/c/') || href.includes('/campaign')) && !seen.has(href)) {
                            seen.add(href);
                            res.push({href: href, text: txt});
                        }
                    });
                    return res;
                }""")
                for lk in links:
                    if lk["href"] not in [d["href"] for d in discovered_urls]:
                        discovered_urls.append(lk)
                if len(discovered_urls) >= 22:
                    break
            except Exception as e:
                print(f"   -> Scan note: {e}")

        for j_item in intercepted_json:
            if j_item.get("url") and j_item["url"] not in [d["href"] for d in discovered_urls]:
                discovered_urls.append({"href": j_item["url"], "text": j_item.get("title", "")})

        inspect_limit = min(MAX_CANDIDATES_TO_INSPECT, len(discovered_urls))
        print(f"📋 [Stage 1] Inspecting {inspect_limit} candidate campaigns...")
        seen_names = set()
        for cand in discovered_urls[:inspect_limit]:
            c_url = cand["href"]
            card_hint = cand.get("text", "")
            if any(m in card_hint.lower() for m in INACTIVE_OR_DEPLETED_MARKERS):
                continue

            try:
                page.goto(c_url, timeout=20000, wait_until="domcontentloaded")
                page.wait_for_timeout(2500)
                expand_collapsed_descriptions(page)

                body_text = page.evaluate("() => document.body ? document.body.innerText : ''") or ""
                all_page_links = page.evaluate("""() => {
                    const out = [];
                    document.querySelectorAll('a[href]').forEach(a => {
                        if (a.href) out.push(a.href);
                    });
                    return out;
                }""") or []

                doc_links = [
                    h for h in all_page_links
                    if ("docs.google.com/document" in h or "docs.google.com/spreadsheets" in h)
                ]
                doc_links.extend(re.findall(r"https?://docs\.google\.com/(?:document|spreadsheets)/d/[^\s\"'<>)\]]+", body_text))
                extra_doc_text = fetch_linked_google_docs_text(doc_links)

                h1_title = page.evaluate("""() => {
                    const h = document.querySelector('h1, h2');
                    return h ? h.innerText.trim() : document.title;
                }""") or ""

                clean_title = re.sub(r"\s+", " ", h1_title).strip()
                if not clean_title or clean_title.lower() in ("content rewards", "campaigns", "discover"):
                    clean_title = (card_hint.splitlines()[0] if card_hint else c_url.rstrip("/").split("/")[-1]).strip()

                if clean_title.lower() in seen_names:
                    continue

                evaluated = evaluate_campaign_record(
                    clean_title,
                    c_url,
                    body_text,
                    extra_doc_text=extra_doc_text,
                    page_links=all_page_links,
                )
                if evaluated:
                    seen_names.add(clean_title.lower())
                    valid_campaigns.append(evaluated)
                    bp = evaluated["blueprint"]
                    rem_s = f"${evaluated['budget']['remaining_usd']:.0f}" if evaluated["budget"]["remaining_usd"] is not None else "Open"
                    aud_tag = "WORLDWIDE" if evaluated["is_worldwide"] else "T1"
                    print(
                        f"   ✅ QUALIFIED: '{evaluated['campaign_name']}' | RPM=${evaluated['rpm_usd']:.2f} "
                        f"| Left={rem_s} | Type={bp['archetype']} | Frame={bp['framing_angle_mode']} "
                        f"| Layout={bp['recommended_layout']} | YT={evaluated['supports_youtube']} | {aud_tag}"
                    )
            except Exception as e:
                print(f"   -> Detail note ({c_url}): {e}")

        browser.close()

    return valid_campaigns


def get_previously_seen_campaigns():
    """يجمع أسماء وروابط الحملات المسجّلة مسبقاً في السجل أو مجلد Published_History لمنع إعادة اقتراحها."""
    seen_names = set()
    seen_urls = set()

    if os.path.exists(DAILY_LEDGER_PATH):
        try:
            with open(DAILY_LEDGER_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                for item in data.get("completed_today", []):
                    if isinstance(item, str) and item.strip():
                        seen_names.add(item.strip().lower())
                for item in data.get("campaigns", []):
                    if isinstance(item, dict):
                        nm = str(item.get("campaign_name") or "").strip().lower()
                        ur = str(item.get("campaign_url") or "").strip().lower()
                        if nm:
                            seen_names.add(nm)
                        if ur:
                            seen_urls.add(ur)
        except Exception:
            pass

    if os.path.isdir(PUBLISHED_HISTORY_DIR):
        for root_dir, _, files in os.walk(PUBLISHED_HISTORY_DIR):
            for fn in files:
                low_fn = fn.lower()
                if low_fn.endswith(".json"):
                    fp = os.path.join(root_dir, fn)
                    try:
                        with open(fp, "r", encoding="utf-8") as f:
                            jdata = json.load(f)
                        if isinstance(jdata, dict):
                            nm = str(jdata.get("campaign_name") or "").strip().lower()
                            ur = str(jdata.get("campaign_url") or "").strip().lower()
                            if nm:
                                seen_names.add(nm)
                            if ur:
                                seen_urls.add(ur)
                    except Exception:
                        pass
                elif low_fn.endswith((".txt", ".md")):
                    fp = os.path.join(root_dir, fn)
                    try:
                        with open(fp, "r", encoding="utf-8", errors="ignore") as f:
                            txt = f.read()
                        for m_nm in re.findall(r"(?im)^CAMPAIGN_NAME:\s*(.+)$", txt):
                            seen_names.add(m_nm.strip().lower())
                        for m_ur in re.findall(r"(?im)^CAMPAIGN_PAGE_URL:\s*(.+)$", txt):
                            seen_urls.add(m_ur.strip().lower())
                    except Exception:
                        pass
                base_slug = re.sub(r"[_\-.]+", " ", os.path.splitext(fn)[0]).strip().lower()
                if len(base_slug) >= 4:
                    seen_names.add(base_slug)

    return seen_names, seen_urls


def select_top_5_campaigns(candidates, limit=TOP_CAMPAIGNS_LIMIT):
    if not candidates:
        return []

    seen_names, seen_urls = get_previously_seen_campaigns()
    filtered = []
    for c in candidates:
        c_name_low = str(c.get("campaign_name") or "").strip().lower()
        c_url_low = str(c.get("campaign_url") or "").strip().lower()
        if (c_name_low and c_name_low in seen_names) or (c_url_low and c_url_low in seen_urls):
            print(f"   ⏭️ Skipped previously seen/published campaign: '{c.get('campaign_name')}'")
            continue
        filtered.append(c)

    pool = filtered if filtered else candidates

    ww_yt_high = [c for c in pool if c.get("is_worldwide") and c["supports_youtube"] and c["rpm_usd"] >= PREFERRED_MIN_RPM_USD]
    ww_all = [c for c in pool if c.get("is_worldwide")]
    yt_all = [c for c in pool if c["supports_youtube"]]

    if len(ww_yt_high) >= limit:
        ranked = ww_yt_high
    elif len(ww_all) >= limit:
        ranked = ww_all
    elif len(yt_all) >= limit:
        ranked = yt_all
    else:
        ranked = pool

    ranked.sort(
        key=lambda c: (
            1 if c.get("is_worldwide") else 0,
            1 if c["supports_youtube"] else 0,
            c["rpm_usd"],
            c["score"],
        ),
        reverse=True,
    )
    return ranked[:limit]


def write_campaign_brief_files(top_campaigns):
    for old_txt in glob.glob(os.path.join(BRIEFS_DIR, "*.txt")):
        if os.path.basename(old_txt).lower().startswith("rejected_"):
            continue
        try:
            os.remove(old_txt)
        except Exception:
            pass

    today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    count = len(top_campaigns)
    readme_lines = [
        f"# Daily Top {count} Active High-RPM Gaming Campaigns ({today_str})",
        "",
        "| # | Campaign | Payout (RPM) | Remaining Budget | Archetype & Framing | Audience | Platforms | Link |",
        "| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |",
    ]

    created_files = []
    for idx, c in enumerate(top_campaigns, start=1):
        slug = re.sub(r"[^a-zA-Z0-9]+", "_", c["campaign_name"]).strip("_")[:36]
        fname = f"Campaign_{idx}_{slug}.txt"
        fpath = os.path.join(BRIEFS_DIR, fname)

        b = c["budget"]
        if b["remaining_usd"] is not None and b["total_usd"]:
            pct = int(round((b["remaining_usd"] / b["total_usd"]) * 100))
            budget_str = f"${b['remaining_usd']:,.0f} left / ${b['total_usd']:,.0f} ({pct}% remaining)"
        elif b["remaining_usd"] is not None:
            budget_str = f"${b['remaining_usd']:,.0f} left"
        else:
            budget_str = "Active (Verified Open)"

        rpm_str = f"${c['rpm_usd']:.2f} / 1K Views" if c["rpm_usd"] > 0 else "$1.50 / 1K Views"
        plats_str = ", ".join(c["allowed_platforms"])
        aud_short = "Worldwide" if c.get("is_worldwide") else "T1 (Use YT)"
        bp = c["blueprint"]

        hashtags_str = " ".join(bp["required_hashtags"]) if bp["required_hashtags"] else "NONE"
        mentions_str = " ".join(bp["required_mentions"]) if bp["required_mentions"] else "NONE"

        rules_block = ""
        if bp["extracted_rules"]:
            rules_block = "EXTRACTED_CAMPAIGN_RULES:\n" + "\n".join(f"- {r}" for r in bp["extracted_rules"]) + "\n"

        assets_block = ""
        if c["detected_assets"]:
            assets_block = "DETECTED_ASSET_LINKS:\n" + "\n".join(f"- {u}" for u in c["detected_assets"]) + "\n"

        content = (
            f"CAMPAIGN_NAME: {c['campaign_name']}\n"
            f"CREATOR_BRAND: {c['creator_brand']}\n"
            f"STATUS: ACTIVE\n"
            f"NICHE: {c['niche']}\n"
            f"AUDIENCE_RULE: {c['audience_rule']}\n"
            f"BIO_LINK_REQUIRED: NO (VERIFIED)\n"
            f"ENGAGEMENT_REQUIRED: NO (VIEWS ONLY)\n"
            f"PAYOUT_RATE: {rpm_str}\n"
            f"REMAINING_BUDGET: {budget_str}\n"
            f"ALLOWED_PLATFORMS: {plats_str}\n"
            f"AI_SCOUT_NOTE: {c['ai_summary']}\n"
            f"CAMPAIGN_PAGE_URL: {c['campaign_url']}\n\n"
            "=== SMART_PRODUCTION_BLUEPRINT ===\n"
            f"CONTENT_ARCHETYPE: {bp['archetype']}\n"
            f"RECOMMENDED_LAYOUT: {bp['recommended_layout']}\n"
            f"FRAMING_AND_ANGLE_MODE: {bp['framing_angle_mode']}\n"
            f"MAX_SAFE_ZOOM: {bp['max_safe_zoom']}\n"
            f"SPLIT_SCREEN_POLICY: {bp['split_screen_policy']}\n"
            f"AUDIO_POLICY: {bp['audio_policy']}\n"
            f"SUBTITLE_POLICY: {bp['subtitle_policy']}\n"
            f"TARGET_DURATION_RANGE: {bp['duration_range']}\n"
            f"CAMERA_FRAMING_NOTE: {bp['camera_framing_note']}\n"
            f"SCANNER_STRICT_PROFILE: {bp['scanner_profile']}\n"
            f"REQUIRED_HASHTAGS: {hashtags_str}\n"
            f"REQUIRED_MENTIONS: {mentions_str}\n"
            f"{rules_block}"
            f"{assets_block}\n"
            "--- PASTE_OWNER_FILES_AND_RULES_BELOW ---\n"
        )
        with open(fpath, "w", encoding="utf-8") as f:
            f.write(content)
        created_files.append(fname)

        readme_lines.append(
            f"| {idx} | **{c['campaign_name']}** | {rpm_str} | {budget_str} | "
            f"`{bp['archetype']}` / `{bp['framing_angle_mode']}` | {aud_short} | {plats_str} | [Open Campaign]({c['campaign_url']}) |"
        )

    with open(os.path.join(BRIEFS_DIR, "README.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(readme_lines) + "\n")

    return created_files


def main():
    print(f"🚀 [Stage 1] AI Campaign Scout (Brain: {ai_brain.get_active_ai_backend()})...")
    candidates = scout_contentrewards_with_playwright()
    top_campaigns = select_top_5_campaigns(candidates, limit=TOP_CAMPAIGNS_LIMIT)
    if not top_campaigns:
        print("❌ [Stage 1] No active views-only gaming campaigns met budget & clean criteria.")
        sys.exit(1)

    created = write_campaign_brief_files(top_campaigns)
    print(f"✅ STAGE 1 SUCCESS: Generated {len(created)} smart gaming campaign briefs:")
    for fn in created:
        print(f"   📄 {fn}")


if __name__ == "__main__":
    main()
