from datetime import datetime, timezone
import gc
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import time
import wave

import cv2
from faster_whisper import WhisperModel
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

import ai_brain
import qa_utils

try:
    import scout as scout_analyzer
except Exception:
    scout_analyzer = None

POOL_DIR = "Harvested_Pool"
OUTPUT_DIR = "Ready_To_Publish"
HISTORY_LOG = os.path.join("Published_History", "published_log.json")
WORK_DIR = "temp_stage3_studio"
TARGET_YOUTUBE_CHANNEL = "Clutch Chaos Daily"
TARGET_TIKTOK_CHANNEL = "clutch.chaos.clips"

os.makedirs(OUTPUT_DIR, exist_ok=True)
os.makedirs(WORK_DIR, exist_ok=True)

STRICT_BANNED_KEYWORDS = [
    "casino", "roulette", "gambling", "betting", "sportsbook", "poker", "blackjack",
    "slot machine", "slots", "stake.com", "roobet", "1xbet", "bet365", "parions",
    "pari sportif", "jeux d'argent", "porn", "porno", "xxx", "nsfw", "onlyfans",
    "only fans", "fanvue", "ai girl", "ai girlfriend", "creatorinseconds",
    "nudity", "nude", "naked", "strip", "sex", "erotic", "camgirl", "escort",
    "dating app", "tinder", "bumble", "hookup", "rencontre coquine",
]

STRICT_BANNED_CAMPAIGN_BRANDS = [
    "fanvue", "onlyfans", "only fans", "creatorinseconds", "ai girlfriend",
    "ai girl", "stake.com", "roobet", "1xbet", "bet365", "pornhub",
    "stripchat", "chaturbate", "tinder", "bumble",
]

CONTEXTUAL_FRENCH_CORRECTIONS = {
    "CAHIMENT": "CAÏMANS", "CAÏMAN": "CAÏMANS", "CAYMAN": "CAÏMANS",
    "SPACE X": "SPACEX", "STAR LINK": "STARLINK", "I P O": "IPO",
    "S P V": "SPV", "BLACK ROCK": "BLACKROCK", "BIT COIN": "BITCOIN",
}

ENGLISH_CONTRACTION_SUFFIXES = ("'S", "'T", "'RE", "'VE", "'LL", "'D", "'M", "N'T")

INCOMPLETE_LEADIN_PHRASES = (
    "show you", "look at this", "watch this", "check this out", "come see",
    "come look", "come here", "wait until", "wait till", "wait for it",
    "here is", "here's what", "let me", "i'll show", "gonna show",
    "going to show", "about to", "listen to this", "tell you what",
    "follow me", "open this", "open it", "guess what",
    "laisse-moi", "laisse moi", "regarde ça", "attends de voir", "je vais te montrer",
)

TRAILING_INCOMPLETE_WORDS = {
    "AND", "BUT", "SO", "BECAUSE", "THEN", "WHEN", "IF", "OR",
    "TO", "FOR", "WITH", "THAT", "WHICH", "WHO", "WHERE", "OF",
    "GUYS", "WAIT", "LOOK", "HEY", "NOW", "JUST", "LIKE",
    "ET", "MAIS", "DONC", "PARCE", "QUAND", "SI", "OU", "POUR", "AVEC", "DE",
}

LEADING_CONTINUATION_WORDS = {
    "AND", "BUT", "OR", "SO", "WHICH", "THAN", "THEN", "THAT", "WHILE", "BECAUSE",
    "OF", "WITH", "FROM", "INTO", "ONTO", "UPON", "TO", "FOR",
    "ET", "MAIS", "DONC", "OU", "ALORS", "DE", "DU", "DES", "AVEC", "POUR",
}

LEADING_FILLER_FRAGMENTS = {
    "MAYBE", "YES", "YEAH", "YEP", "NO", "NAH", "OKAY", "OK", "RIGHT",
    "WELL", "UM", "UH", "HMM", "HUH", "WAIT", "SURE", "EXACTLY", "TRUE",
    "ALRIGHT", "YUP", "MHM", "OUI", "OUAIS", "NON", "BON", "BEN", "OKÉ", "VOILÀ",
}

LEADING_FRAGMENT_STARTERS = (
    "of the ", "in the ", "on the ", "to the ", "for the ", "at the ",
    "with the ", "from the ", "by the ", "about the ",
    "the more ", "the less ", "the longer ", "the better ", "the worse ",
    "so that ", "which is ", "which was ", "that's why ", "in order to ",
    "while on ", "literally while ", "really while ", "and then ", "because ",
    "plus tu ", "moins tu ", "c'est pour ça ", "de la ", "du ",
)

GENERIC_PLACEHOLDER_HOOKS = {
    "WAIT UNTIL THE END", "WAIT FOR IT", "WATCH THIS", "WATCH TILL THE END",
    "BEST MOMENT", "CRAZY MOMENT", "YOU WON'T BELIEVE THIS", "CHECK THIS OUT",
    "ATTENDEZ LA FIN", "REGARDEZ ÇA", "INCROYABLE",
}

WEAK_GENERIC_COPY_PATTERNS = (
    "best moment",
    "crazy moment",
    "insane moment",
    "epic moment",
    "viral moment",
    "viral clip",
    "watch this clip",
    "wait until the end",
    "wait for it",
    "watch till the end",
    "check this out",
    "you won't believe this",
    "meilleur moment",
)

HOOK_HIGH_ENERGY_WORDS = (
    "bridge", "jump", "clutch", "insane", "crazy", "impossible", "million", "billion",
    "secret", "mistake", "never", "worst", "best", "destroyed", "escaped", "escape",
    "police", "cops", "win", "won", "lost", "fail", "survived", "record", "genius",
    "trap", "free", "truth", "hack", "shocked", "shocking", "wtf", "no way", "finally",
    "incroyable", "erreur", "secret", "million", "jamais", "piège", "vérité", "fou",
)

HOOK_STOP_WORDS = {
    "THE", "A", "AN", "AND", "OR", "BUT", "SO", "JUST", "REALLY", "VERY", "LIKE",
    "UM", "UH", "YEAH", "YES", "OKAY", "OK", "WELL", "GUYS", "BRO", "MAN", "DUDE",
    "LE", "LA", "LES", "UN", "UNE", "DES", "ET", "MAIS", "DONC", "ALORS", "BON",
}

PODCAST_SIGNAL_TERMS = (
    "podcast", "podcasts", "interview", "talk show", "episode", "guest",
    "discussion", "debate", "keynote", "speech", "ted talk", "documentary",
    "commentary", "social media justice",
)

GAMING_SIGNAL_TERMS = (
    "gameplay", "twitch", "kick stream", "livestream", "fortnite", "minecraft",
    "valorant", "call of duty", "warzone", "roblox", "league of legends",
    "counter-strike", "cs2", "apex legends", "gta", "esports", "facecam",
)

T1_AUDIENCE_SIGNALS = (
    "t1 audience", "tier 1", "tier-1", "us, uk", "us/uk", "usa, uk", "usa, canada",
    "united states", "us audience", "western audience", "40%+ t1",
    "50%+ t1", "50% tier 1", "60%+ t1", "us creators", "north america",
)

BIO_LINK_SIGNALS = (
    "link in bio", "links in bio", "link in your bio", "links in your bio",
    "lien dans la bio", "liens dans la bio", "ajouter le lien dans la bio",
    "put the link in bio", "bio link",
)


def clean_work_dir():
    """ينظف مجلد العمل المؤقت فقط دون مسح الفيديوهات المصفوفة في طابور Ready_To_Publish/."""
    if os.path.exists(WORK_DIR):
        for item in os.listdir(WORK_DIR):
            p = os.path.join(WORK_DIR, item)
            if os.path.isdir(p):
                shutil.rmtree(p, ignore_errors=True)
            else:
                try:
                    os.remove(p)
                except Exception:
                    pass


def prune_expired_queue_items(max_age_hours=72):
    """يحذف تلقائياً فقط الفيديوهات المنتهية الصلاحية (الأقدم من 72 ساعة) ويحافظ على طابور اليوم."""
    now_ts = time.time()
    max_age_sec = max_age_hours * 3600.0
    removed = 0
    for meta_fp in sorted(glob.glob(os.path.join(OUTPUT_DIR, "*_meta.json"))):
        try:
            age = now_ts - os.path.getmtime(meta_fp)
            if age > max_age_sec:
                with open(meta_fp, "r", encoding="utf-8") as f:
                    meta = json.load(f)
                for key in ("video_file", "promo_kit_file"):
                    fn = meta.get(key)
                    if fn:
                        fp = os.path.join(OUTPUT_DIR, fn)
                        if os.path.exists(fp):
                            os.remove(fp)
                os.remove(meta_fp)
                removed += 1
        except Exception:
            pass
    if removed:
        print(f"🧹 [Queue Manager] Pruned {removed} expired queued video(s) older than {max_age_hours}h.")


def is_content_ethically_clean(text):
    if not text:
        return True, ""
    low = text.lower()
    for bad_w in STRICT_BANNED_KEYWORDS:
        if re.search(r"\b" + re.escape(bad_w) + r"\b", low):
            return False, bad_w
    return True, ""


def is_campaign_ethically_clean(manifest):
    blob = " ".join(
        [
            str(manifest.get("campaign_name") or ""),
            str(manifest.get("creator_brand") or ""),
            str(manifest.get("full_instructions") or ""),
        ]
    ).lower()
    for bad_brand in STRICT_BANNED_CAMPAIGN_BRANDS:
        if re.search(r"\b" + re.escape(bad_brand) + r"\b", blob):
            return False, bad_brand
    return True, ""


def is_gaming_manifest(manifest):
    c_name = str(manifest.get("campaign_name") or "")
    full_inst = str(manifest.get("full_instructions") or "")
    niche = str(manifest.get("niche") or manifest.get("rules_schema", {}).get("niche") or "")
    if scout_analyzer and hasattr(scout_analyzer, "is_gaming_campaign"):
        return bool(scout_analyzer.is_gaming_campaign(c_name, full_inst, ai_niche=niche))
    low = f"{c_name}\n{full_inst}".lower()
    if any(b in low for b in ("no gaming", "no gameplay", "not a gaming", "non-gaming")):
        return False
    return any(re.search(r"\b" + re.escape(t) + r"\b", low) for t in GAMING_SIGNAL_TERMS)


def load_dedup_history():
    records = []
    if os.path.exists(HISTORY_LOG):
        try:
            with open(HISTORY_LOG, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, list):
                records.extend(data)
        except Exception:
            pass
    for meta_fp in glob.glob(os.path.join(OUTPUT_DIR, "*_meta.json")):
        try:
            with open(meta_fp, "r", encoding="utf-8") as f:
                m_data = json.load(f)
            if isinstance(m_data, dict):
                records.append(m_data)
        except Exception:
            pass
    return records


def detect_campaign_alerts(manifest):
    rules_schema = manifest.get("rules_schema", {})
    cflags = manifest.get("compliance_flags") or rules_schema.get("compliance_flags") or {}
    blob = " ".join(
        [
            str(manifest.get("campaign_name") or ""),
            str(manifest.get("full_instructions") or ""),
            str(rules_schema.get("owner_constraints") or ""),
        ]
    ).lower()

    is_t1 = bool(cflags.get("tier1_requirement")) or any(sig in blob for sig in T1_AUDIENCE_SIGNALS)
    has_bio_req = bool(cflags.get("requires_bio_link")) or any(sig in blob for sig in BIO_LINK_SIGNALS)

    audience_note = (
        f"T1 REQUIRED ({cflags.get('tier1_requirement') or 'US/UK/CA/EU'}) -> PRIORITIZE YOUTUBE SHORTS / US TIKTOK"
        if is_t1
        else "WORLDWIDE / OPEN (YOUTUBE & TIKTOK SAFE)"
    )
    bio_note = (
        "WARNING: OWNER ASKS FOR CREATOR LINK(S) IN BIO"
        if has_bio_req
        else "NONE (NO BIO LINK REQUIRED)"
    )
    return audience_note, bio_note


def run_cmd(cmd, check=False, timeout=240):
    try:
        return subprocess.run(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=check, timeout=timeout
        )
    except Exception as exc:
        return subprocess.CompletedProcess(cmd, returncode=1, stdout="", stderr=str(exc))


def get_duration(file_path):
    if not file_path or not os.path.exists(file_path) or os.path.getsize(file_path) < 8000:
        return 0.0
    try:
        res = run_cmd(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", file_path],
            timeout=15,
        )
        return float(res.stdout.strip())
    except Exception:
        return 0.0


def has_audio_stream(file_path):
    res = run_cmd(
        ["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=codec_type", "-of", "default=noprint_wrappers=1:nokey=1", file_path],
        timeout=15,
    )
    return "audio" in (res.stdout or "").lower()


def get_video_dimensions(file_path):
    try:
        res = run_cmd(
            ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height", "-of", "csv=s=x:p=0", file_path],
            timeout=15,
        )
        parts = res.stdout.strip().split("x")
        if len(parts) == 2:
            return int(parts[0]), int(parts[1])
    except Exception:
        pass
    return 1920, 1080


# ==============================================================================
# UNIVERSAL CAMPAIGN OVERLAY & AUDIO ASSET ENGINE (Banners, Logos, GIFs, Audio)
# ==============================================================================


def prepare_clean_overlay_png(src_path, out_name):
    """ينظف أي صورة بانر أو شعار ويقصّ الفراغات الشفافة الزائدة حولها لضمان ظهورها بحجم واضح ودقيق."""
    if not src_path or not os.path.exists(src_path):
        return None, 0, 0
    img = cv2.imread(src_path, cv2.IMREAD_UNCHANGED)
    if img is None or img.size == 0:
        return None, 0, 0

    if img.ndim == 2:
        img = cv2.cvtColor(img, cv2.COLOR_GRAY2BGRA)
    elif img.shape[2] == 3:
        img = cv2.cvtColor(img, cv2.COLOR_BGR2BGRA)
    elif img.shape[2] == 4:
        alpha = img[:, :, 3]
        ys, xs = np.where(alpha > 12)
        if len(xs) > 10 and len(ys) > 10:
            y0 = max(0, int(ys.min()) - 4)
            y1 = min(img.shape[0], int(ys.max()) + 5)
            x0 = max(0, int(xs.min()) - 4)
            x1 = min(img.shape[1], int(xs.max()) + 5)
            img = img[y0:y1, x0:x1]

    out_p = os.path.join(WORK_DIR, out_name)
    if cv2.imwrite(out_p, img):
        return out_p, int(img.shape[1]), int(img.shape[0])
    return None, 0, 0


def resolve_campaign_overlays(manifest):
    """يقرأ البانرات والشعارات والطبقات المتحركة وملف الصوت المحصودة في المرحلة الثانية لأي حملة."""
    out = {"banner": None, "logo": None, "animated": None, "campaign_audio": None}

    for entry in (manifest.get("banner_overlays") or []):
        fn = entry.get("file") if isinstance(entry, dict) else str(entry)
        p = os.path.join(POOL_DIR, fn) if fn else ""
        if p and os.path.exists(p):
            out["banner"] = {"path": p, "label": entry.get("label", fn) if isinstance(entry, dict) else fn}
            break
    if not out["banner"]:
        for cand in sorted(glob.glob(os.path.join(POOL_DIR, "banner_overlay_*"))):
            out["banner"] = {"path": cand, "label": os.path.basename(cand)}
            break

    for entry in (manifest.get("logo_overlays") or []):
        fn = entry.get("file") if isinstance(entry, dict) else str(entry)
        p = os.path.join(POOL_DIR, fn) if fn else ""
        if p and os.path.exists(p):
            out["logo"] = {"path": p, "label": entry.get("label", fn) if isinstance(entry, dict) else fn}
            break
    if not out["logo"]:
        for cand in sorted(glob.glob(os.path.join(POOL_DIR, "logo_overlay_*"))):
            out["logo"] = {"path": cand, "label": os.path.basename(cand)}
            break

    for entry in (manifest.get("animated_overlays") or []):
        fn = entry.get("file") if isinstance(entry, dict) else str(entry)
        p = os.path.join(POOL_DIR, fn) if fn else ""
        if p and os.path.exists(p):
            out["animated"] = {
                "path": p,
                "label": entry.get("label", fn) if isinstance(entry, dict) else fn,
                "bg_type": entry.get("bg_type", "alpha_video") if isinstance(entry, dict) else "alpha_video",
            }
            break
    if not out["animated"]:
        for cand in sorted(glob.glob(os.path.join(POOL_DIR, "anim_overlay_*"))):
            out["animated"] = {
                "path": cand,
                "label": os.path.basename(cand),
                "bg_type": "alpha_gif" if cand.lower().endswith(".gif") else "alpha_video",
            }
            break

    for entry in (manifest.get("campaign_audio") or []):
        fn = entry.get("file") if isinstance(entry, dict) else str(entry)
        p = os.path.join(POOL_DIR, fn) if fn else ""
        if p and os.path.exists(p):
            out["campaign_audio"] = {"path": p, "label": entry.get("label", fn) if isinstance(entry, dict) else fn}
            break
    if not out["campaign_audio"]:
        for cand in sorted(glob.glob(os.path.join(POOL_DIR, "campaign_audio_*"))):
            out["campaign_audio"] = {"path": cand, "label": os.path.basename(cand)}
            break

    return out


def compute_safe_banner_geometry(tw, th, layout_mode):
    """يحسب الأبعاد والموضع الآمن للبانر العريض حسب قالب الفيديو بدون تغطية الوجه أو الترجمة أو أزرار المنصات."""
    if layout_mode in ("contain_blur_bg", "hybrid_ui_fit"):
        max_w, max_h = 760, 175
    elif layout_mode == "split_screen":
        max_w, max_h = 620, 145
    elif layout_mode == "split_clean_bg":
        max_w, max_h = 640, 145
    else:
        max_w, max_h = 660, 155

    scale_f = min(max_w / float(max(1, tw)), max_h / float(max(1, th)))
    sw = max(2, round(tw * scale_f) // 2 * 2)
    sh = max(2, round(th * scale_f) // 2 * 2)
    ox = max(20, (1080 - sw) // 2)

    if layout_mode in ("contain_blur_bg", "hybrid_ui_fit"):
        oy = max(270, 622 - sh)
    elif layout_mode == "split_screen":
        oy = max(120, 680 - (sh // 2))
    elif layout_mode == "split_clean_bg":
        oy = 128
    else:
        oy = 180

    return sw, sh, ox, oy


def resolve_production_blueprint(manifest):
    bp = manifest.get("production_blueprint") or manifest.get("rules_schema", {}).get("production_blueprint")
    if isinstance(bp, dict) and bp.get("framing_angle_mode"):
        return bp

    c_name = str(manifest.get("campaign_name") or "")
    full_inst = str(manifest.get("full_instructions") or "")
    constraints = str(manifest.get("rules_schema", {}).get("owner_constraints") or "")
    combined = f"{full_inst}\n{constraints}".strip()

    if scout_analyzer and hasattr(scout_analyzer, "analyze_campaign_production_blueprint"):
        return scout_analyzer.analyze_campaign_production_blueprint(c_name, combined)

    return {
        "archetype": "GAMING_STREAMER",
        "recommended_layout": "GAMING_SMART_VERTICAL",
        "framing_angle_mode": "GAMING_FACECAM_AND_HUD_SAFE",
        "max_safe_zoom": "1.15x",
        "split_screen_policy": "FORBIDDEN",
        "audio_policy": "PRIMARY_ONLY_MUTE_BG",
        "subtitle_policy": "CLEAN_AUTO_CAPTIONS_AVOID_EXISTING_SUBS",
        "duration_min_sec": 18,
        "duration_max_sec": 52,
        "duration_range": "18-52s",
        "camera_framing_note": "Preserve streamer facecam and gameplay HUD; zero aggressive zoom.",
        "scanner_profile": "PRE_RENDER_FRAME_AUDIT | REJECT_BLUR_OR_OVERZOOM | ENFORCE_PRIMARY_AUDIO_ONLY | SMART_SILENCE_OUTRO_CUT | VERIFY_NO_EDGE_OR_FACE_CUTOFF",
    }


def _parse_max_zoom(val, default=1.25):
    try:
        z = float(str(val).lower().replace("x", "").strip())
        return max(1.0, min(2.0, z))
    except Exception:
        return default


def resolve_effective_content_mode(manifest, blueprint):
    rules_schema = manifest.get("rules_schema", {})
    raw_mode = rules_schema.get("content_mode", "gaming_visual")
    archetype = blueprint.get("archetype", "GAMING_STREAMER")

    text = " ".join(
        [
            str(manifest.get("campaign_name") or ""),
            str(manifest.get("creator_brand") or ""),
            str(manifest.get("full_instructions") or ""),
            str(rules_schema.get("owner_constraints") or ""),
        ]
    ).lower()

    has_podcast_signal = any(t in text for t in PODCAST_SIGNAL_TERMS)
    has_gaming_signal = any(t in text for t in GAMING_SIGNAL_TERMS)

    if archetype == "GAMING_STREAMER" or has_gaming_signal or raw_mode == "gaming_visual":
        return "gaming_visual", True
    if archetype == "PODCAST_INTERVIEW" and has_podcast_signal and not has_gaming_signal:
        return "podcast_speech", False

    return "gaming_visual", True


def resolve_adaptive_duration_bounds(manifest, blueprint):
    full_inst = (manifest.get("full_instructions") or "").lower()
    constraints = (manifest.get("rules_schema", {}).get("owner_constraints") or "").lower()
    text = f"{full_inst}\n{constraints}"

    explicit_min = None
    explicit_max = None

    m_range = re.search(
        r"\b(\d{1,2})\s*(?:-|–|to|à)\s*(\d{1,2})\s*(?:s|sec|secs|seconds?|secondes?)\b",
        text,
    )
    if m_range:
        v1, v2 = float(m_range.group(1)), float(m_range.group(2))
        if 5.0 <= v1 < v2 <= 59.0:
            explicit_min, explicit_max = v1, v2

    m_min = re.search(
        r"\b(?:min(?:imum)?|at least|over|more than|au moins)\s*(\d{1,2})\s*(?:s|sec|secs|seconds?|secondes?)\b",
        text,
    )
    if m_min:
        v_min = float(m_min.group(1))
        if 5.0 <= v_min <= 45.0:
            explicit_min = v_min

    m_max = re.search(
        r"\b(?:max(?:imum)?|under|less than|up to|no longer than|moins de)\s*(\d{1,2})\s*(?:s|sec|secs|seconds?|secondes?)\b",
        text,
    )
    if m_max:
        v_max = float(m_max.group(1))
        if 12.0 <= v_max <= 59.0:
            explicit_max = v_max

    bp_min = float(blueprint.get("duration_min_sec", 15))
    bp_max = float(blueprint.get("duration_max_sec", 55))

    min_dur = explicit_min if explicit_min is not None else max(12.0, min(35.0, bp_min))
    if explicit_max is not None:
        max_dur = max(min_dur + 5.0, min(58.0, explicit_max))
        is_explicit_max = True
    else:
        max_dur = max(min_dur + 8.0, min(56.5, bp_max))
        is_explicit_max = False

    print(
        f"⏱️ [Adaptive Duration] Bounds={min_dur:.0f}s..{max_dur:.1f}s "
        f"({'Owner Explicit Limit' if is_explicit_max else 'Shorts Safe Story Arc'})"
    )
    return min_dur, max_dur, is_explicit_max


# ==============================================================================
# SPLIT-ZONE PRE-RENDER AUDIT & FINAL QA SCANNER
# ==============================================================================


def _measure_zone_metrics(gray_roi):
    if gray_roi is None or gray_roi.size == 0:
        return 0.0, 0.0, 0.0
    rh, rw = gray_roi.shape[:2]
    target_w = 270
    target_h = max(40, round(rh * (target_w / float(max(1, rw)))))
    small = cv2.resize(gray_roi, (target_w, target_h))
    sharp = float(cv2.Laplacian(small, cv2.CV_64F).var())
    std_v = float(np.std(small))
    mean_v = float(np.mean(small))
    return sharp, std_v, mean_v


def audit_framed_video_zones(video_path, layout_mode, blueprint=None, check_audio=False, min_dur=8.0, max_dur=59.5):
    dur = get_duration(video_path)
    if dur < max(6.0, min_dur - 3.0) or dur > max(59.8, max_dur + 2.0):
        return False, f"duration_out_of_bounds ({dur:.1f}s)", {}

    w, h = get_video_dimensions(video_path)
    if w != 1080 or h != 1920:
        return False, f"invalid_dimensions ({w}x{h})", {}

    if check_audio and not has_audio_stream(video_path):
        return False, "missing_audio_stream", {}

    cap = cv2.VideoCapture(video_path)
    total_f = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    if total_f < 30:
        cap.release()
        return False, f"insufficient_frames ({total_f})", {}

    cascade_path = os.path.join(cv2.data.haarcascades, "haarcascade_frontalface_default.xml")
    haar_clf = cv2.CascadeClassifier(cascade_path) if os.path.exists(cascade_path) else None

    frames_full = []
    black_hits = 0
    top_sharps, top_stds = [], []
    bot_sharps, bot_stds = [], []
    center_sharps, center_stds = [], []
    top_face_hits = 0

    for ratio in (0.08, 0.24, 0.42, 0.60, 0.78, 0.92):
        cap.set(cv2.CAP_PROP_POS_FRAMES, min(total_f - 1, max(0, int(total_f * ratio))))
        ret, frm = cap.read()
        if not ret or frm is None:
            continue

        gray = cv2.cvtColor(frm, cv2.COLOR_BGR2GRAY)
        fh, fw = gray.shape[:2]
        gray_sm = cv2.resize(gray, (270, 480))
        frames_full.append(gray_sm)
        if float(np.mean(gray_sm)) < 11.0:
            black_hits += 1

        if layout_mode == "split_screen":
            split_y = int(fh * (680.0 / 1920.0))
            top_roi = gray[:split_y, :]
            bot_roi = gray[split_y:, :]
            ts, tstd, _ = _measure_zone_metrics(top_roi)
            bs, bstd, _ = _measure_zone_metrics(bot_roi)
            top_sharps.append(ts)
            top_stds.append(tstd)
            bot_sharps.append(bs)
            bot_stds.append(bstd)

            if haar_clf is not None:
                top_small = cv2.resize(top_roi, (360, max(120, int(360 * top_roi.shape[0] / max(1, fw)))))
                faces = haar_clf.detectMultiScale(top_small, scaleFactor=1.12, minNeighbors=4, minSize=(36, 36))
                if len(faces) > 0:
                    top_face_hits += 1

        elif layout_mode == "split_clean_bg":
            split_y = fh // 2
            ts, tstd, _ = _measure_zone_metrics(gray[:split_y, :])
            bs, bstd, _ = _measure_zone_metrics(gray[split_y:, :])
            top_sharps.append(ts)
            top_stds.append(tstd)
            bot_sharps.append(bs)
            bot_stds.append(bstd)

        elif layout_mode in ("contain_blur_bg", "hybrid_ui_fit"):
            c_roi = gray[int(fh * 0.28) : int(fh * 0.72), :]
            cs, cstd, _ = _measure_zone_metrics(c_roi)
            center_sharps.append(cs)
            center_stds.append(cstd)

        else:
            ts, tstd, _ = _measure_zone_metrics(gray[: int(fh * 0.40), :])
            cs, cstd, _ = _measure_zone_metrics(gray[int(fh * 0.20) : int(fh * 0.80), :])
            bs, bstd, _ = _measure_zone_metrics(gray[int(fh * 0.60) :, :])
            top_sharps.append(ts)
            top_stds.append(tstd)
            center_sharps.append(cs)
            center_stds.append(cstd)
            bot_sharps.append(bs)
            bot_stds.append(bstd)

    cap.release()

    if len(frames_full) < 3:
        return False, "unreadable_sampled_frames", {}

    if black_hits >= len(frames_full) - 1:
        return False, f"predominantly_black ({black_hits}/{len(frames_full)})", {}

    diffs = [float(np.mean(cv2.absdiff(frames_full[i], frames_full[i + 1]))) for i in range(len(frames_full) - 1)]
    if max(diffs) < 1.0 and float(np.mean(diffs)) < 0.6:
        return False, f"frozen_static_video (max_diff={max(diffs):.2f})", {}

    metrics = {
        "dur": round(dur, 2),
        "motion_max": round(max(diffs), 2),
    }

    if layout_mode == "split_screen":
        med_top_sh = float(np.median(top_sharps)) if top_sharps else 0.0
        med_top_std = float(np.median(top_stds)) if top_stds else 0.0
        med_bot_sh = float(np.median(bot_sharps)) if bot_sharps else 0.0
        metrics.update(
            {
                "top_sharp": round(med_top_sh, 1),
                "top_std": round(med_top_std, 1),
                "bot_sharp": round(med_bot_sh, 1),
                "top_face_hits": top_face_hits,
            }
        )
        if med_top_sh < 42.0 or med_top_std < 22.0:
            return False, f"split_top_cam_blurry_or_empty (top_sharp={med_top_sh:.1f}, top_std={med_top_std:.1f})", metrics
        if top_face_hits < 1 and med_top_sh < 85.0:
            return False, f"split_top_cam_no_verified_face (face_hits={top_face_hits}, top_sharp={med_top_sh:.1f})", metrics
        if med_bot_sh < 20.0:
            return False, f"split_bottom_blurry (bot_sharp={med_bot_sh:.1f})", metrics

    elif layout_mode == "split_clean_bg":
        med_top_sh = float(np.median(top_sharps)) if top_sharps else 0.0
        med_top_std = float(np.median(top_stds)) if top_stds else 0.0
        med_bot_sh = float(np.median(bot_sharps)) if bot_sharps else 0.0
        metrics.update({"top_sharp": round(med_top_sh, 1), "bot_sharp": round(med_bot_sh, 1)})
        if med_top_sh < 28.0 or med_top_std < 18.0:
            return False, f"split_primary_top_blurry (top_sharp={med_top_sh:.1f})", metrics
        if med_bot_sh < 18.0:
            return False, f"split_bg_bottom_blurry (bot_sharp={med_bot_sh:.1f})", metrics

    elif layout_mode in ("contain_blur_bg", "hybrid_ui_fit"):
        med_c_sh = float(np.median(center_sharps)) if center_sharps else 0.0
        med_c_std = float(np.median(center_stds)) if center_stds else 0.0
        metrics.update({"center_sharp": round(med_c_sh, 1), "center_std": round(med_c_std, 1)})
        if med_c_sh < 18.0 or med_c_std < 14.0:
            return False, f"center_content_blurry (center_sharp={med_c_sh:.1f})", metrics

    else:
        med_c_sh = float(np.median(center_sharps)) if center_sharps else 0.0
        med_top_sh = float(np.median(top_sharps)) if top_sharps else 0.0
        metrics.update({"center_sharp": round(med_c_sh, 1), "top_sharp": round(med_top_sh, 1)})
        if med_c_sh < 22.0:
            return False, f"fullscreen_overzoomed_or_blurry (center_sharp={med_c_sh:.1f})", metrics

    return True, "ok", metrics


def verify_video_qa_gate(video_path, layout_mode="full_screen", blueprint=None, min_dur=10.0, max_dur=59.5):
    ok, reason, metrics = audit_framed_video_zones(
        video_path,
        layout_mode=layout_mode,
        blueprint=blueprint,
        check_audio=True,
        min_dur=min_dur,
        max_dur=max_dur,
    )
    if not ok:
        print(f"❌ [Final QA Scanner] Rejected output ({layout_mode}): {reason} | {metrics}")
        return False

    print(f"✅ [Final QA Scanner Passed] {metrics.get('dur', 0):.1f}s | 1080x1920 HD | Layout={layout_mode} | {metrics}")
    return True


def load_wav_as_float32(wav_path):
    with wave.open(wav_path, "rb") as wf:
        frames = wf.readframes(wf.getnframes())
        return np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0


def opening_audio_has_speech(audio_np, window_sec=4.5, sr=16000):
    if audio_np is None or len(audio_np) < sr:
        return False
    seg = audio_np[: int(min(len(audio_np), window_sec * sr))]
    rms = float(np.sqrt(np.mean(seg * seg)))
    peak = float(np.max(np.abs(seg)))
    return rms >= 0.012 and peak >= 0.08


def find_quietest_cut_in_window(audio_np, start_t, end_t, sr=16000):
    if audio_np is None or len(audio_np) < sr or end_t <= start_t + 0.05:
        return end_t

    total_sec = len(audio_np) / float(sr)
    s_t = max(0.0, min(total_sec - 0.04, start_t))
    e_t = max(s_t + 0.04, min(total_sec - 0.02, end_t))
    win_n = max(160, int(sr * 0.03))
    step_n = max(80, int(sr * 0.015))

    s_idx = int(s_t * sr)
    e_idx = int(e_t * sr)
    best_rms = 999.0
    best_t = e_t

    for pos in range(s_idx, max(s_idx + 1, e_idx - win_n), step_n):
        seg = audio_np[pos : pos + win_n]
        if len(seg) < win_n // 2:
            continue
        rms = float(np.sqrt(np.mean(seg * seg)))
        if rms < best_rms:
            best_rms = rms
            best_t = (pos + win_n * 0.5) / float(sr)

    return float(np.clip(best_t, s_t, e_t))


def snap_end_to_audio_silence(audio_np, min_dur, target_end_t, max_dur, sr=16000):
    if audio_np is None or len(audio_np) < int(sr * 5):
        return min(target_end_t, max_dur)

    total_sec = len(audio_np) / float(sr)
    search_end = min(total_sec - 0.06, max_dur, target_end_t)
    search_start = max(min_dur - 0.5, search_end - 6.5)
    if search_end <= search_start + 0.5:
        return search_end

    win_sec = 0.04
    win_n = int(sr * win_sec)
    quiet_run = 0
    needed_quiet = 4

    idx_end = int(search_end / win_sec)
    idx_start = int(search_start / win_sec)

    for w_i in range(idx_end, idx_start, -1):
        s_pos = w_i * win_n
        e_pos = min(len(audio_np), s_pos + win_n)
        if e_pos - s_pos < win_n // 2:
            continue
        seg = audio_np[s_pos:e_pos]
        rms = float(np.sqrt(np.mean(seg * seg)))
        if rms < 0.016:
            quiet_run += 1
            if quiet_run >= needed_quiet:
                snapped_t = (w_i + needed_quiet * 0.5) * win_sec
                if snapped_t >= min_dur - 0.5:
                    print(f"🔇 [Smart Silence Cut] Snapped ending cleanly into natural speech pause at {snapped_t:.2f}s.")
                    return min(search_end, snapped_t)
        else:
            quiet_run = 0

    return search_end


def clean_text_tokens(text, lang_code="en"):
    if not text:
        return ""
    cleaned = re.sub(r"[\U0001F1E0-\U0001FAFF\u2600-\u27BF\uFE0F]", " ", str(text))
    cleaned = re.sub(r"[★☆✔✅❌🔥🚨💰⏰🟪⬛🟥📌📝🏷️🔗🌐🏆🔍⭐📋]", " ", cleaned)
    cleaned = cleaned.replace("’", "'").replace("‘", "'")
    if lang_code == "fr":
        cleaned = re.sub(r"\b([CDJLMNQRSTVcdjlmnqrstv]|QU|Qu|qu|JUSQU|Jusqu|PUISQU|Puisqu)\s*'\s*", r"\1'", cleaned)
        for wrong_w, right_w in CONTEXTUAL_FRENCH_CORRECTIONS.items():
            cleaned = re.sub(r"\b" + re.escape(wrong_w) + r"\b", right_w, cleaned, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", cleaned).strip()


def merge_words_cleanly(raw_words, lang_code="en"):
    merged = []
    for item in raw_words:
        orig_clean = clean_text_tokens(item["word"], lang_code)
        tok = orig_clean.upper()
        if not tok:
            continue
        attach_to_prev = False
        if merged:
            prev_w = merged[-1]["word"]
            if tok in (",", ".", "!", "?", ":", ";", "%") or tok.startswith((",", ".", "!", "?", ":", ";")):
                attach_to_prev = True
            elif lang_code == "en" and (tok in ENGLISH_CONTRACTION_SUFFIXES or tok.startswith("'")):
                attach_to_prev = True
            elif lang_code == "fr" and (tok.startswith("'") or prev_w.endswith("'")):
                attach_to_prev = True
            elif prev_w in ("$", "€", "#"):
                attach_to_prev = True

        if attach_to_prev:
            merged[-1]["word"] = merged[-1]["word"] + tok
            merged[-1]["orig"] = merged[-1]["orig"] + orig_clean
            merged[-1]["end"] = max(merged[-1]["end"], float(item["end"]))
        else:
            st = float(item["start"])
            en = max(st + 0.04, float(item["end"]))
            merged.append({"word": tok, "orig": orig_clean, "start": st, "end": en})
    return merged


def transcribe_audio_with_opening_guard(whisper_model, audio_np, lang_code, init_prompt):
    def _run(use_vad):
        kwargs = {
            "beam_size": 1,
            "best_of": 1,
            "word_timestamps": True,
            "vad_filter": use_vad,
            "condition_on_previous_text": False,
            "initial_prompt": init_prompt,
        }
        if use_vad:
            kwargs["vad_parameters"] = {"min_silence_duration_ms": 260, "threshold": 0.35}
        if lang_code != "en":
            kwargs["language"] = lang_code
        segments, _ = whisper_model.transcribe(audio_np, **kwargs)
        raw_words, txt_parts = [], []
        for seg in segments:
            if seg.text.strip():
                txt_parts.append(clean_text_tokens(seg.text.strip(), lang_code))
            if seg.words:
                for w in seg.words:
                    tok = clean_text_tokens(w.word, lang_code).replace("{", "").replace("}", "").replace("\\", "")
                    if tok:
                        raw_words.append({"word": tok, "start": w.start, "end": w.end})
        return merge_words_cleanly(raw_words, lang_code), clean_text_tokens(" ".join(txt_parts), lang_code)

    words_list, transcript = _run(use_vad=True)

    missing_opening_subs = (not words_list) or (words_list[0]["start"] > 2.0)
    if missing_opening_subs and opening_audio_has_speech(audio_np, window_sec=4.5):
        first_t = words_list[0]["start"] if words_list else -1.0
        print(f"🔍 [QA Subtitle Monitor] Opening speech detected while captions started at {first_t:.1f}s -> re-transcribing with VAD off...")
        retry_words, retry_transcript = _run(use_vad=False)
        if retry_words and (not words_list or retry_words[0]["start"] < words_list[0]["start"] - 0.6):
            print(f"   ✅ Recovered opening subtitles cleanly (first word now at {retry_words[0]['start']:.2f}s).")
            return retry_words, retry_transcript

    return words_list, transcript


def detect_first_scene_cut(video_path, start_t, end_t, step_sec=0.08):
    if end_t - start_t < 0.14:
        return None

    cap = cv2.VideoCapture(video_path)
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    total_f = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    if total_f < 15 or fps <= 0:
        cap.release()
        return None

    times = []
    t = max(0.0, start_t)
    while t <= end_t:
        times.append(t)
        t += step_sec
    if not times or (end_t - times[-1]) > 0.03:
        times.append(end_t)

    prev_g = None
    prev_h = None
    cut_t = None

    for st in times:
        f_idx = int(np.clip(st * fps, 0, total_f - 1))
        cap.set(cv2.CAP_PROP_POS_FRAMES, f_idx)
        ret, frm = cap.read()
        if not ret or frm is None:
            continue
        small = cv2.resize(frm, (160, 284))
        gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
        hsv = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
        hist = cv2.calcHist([hsv], [0, 1], None, [16, 16], [0, 180, 0, 256])
        cv2.normalize(hist, hist)

        if prev_g is not None and prev_h is not None:
            diff = float(np.mean(cv2.absdiff(prev_g, gray)))
            corr = float(cv2.compareHist(prev_h, hist, cv2.HISTCMP_CORREL))
            if corr < 0.72 or diff >= 22.0:
                cut_t = st
                break
        prev_g = gray
        prev_h = hist

    cap.release()
    return cut_t


def snap_end_to_scene_boundary(video_path, speech_end_t, target_end_t, max_allowed_dur, next_word_start_t=None):
    video_dur = get_duration(video_path)
    if video_dur < 5.0:
        return target_end_t

    hard_ceiling = min(video_dur - 0.04, max_allowed_dur)
    if next_word_start_t is not None and next_word_start_t > speech_end_t:
        hard_ceiling = min(hard_ceiling, max(speech_end_t + 0.04, next_word_start_t - 0.05))

    safe_target = min(hard_ceiling, max(speech_end_t + 0.06, target_end_t))
    scan_end = min(hard_ceiling, safe_target + 0.10)
    cut_t = detect_first_scene_cut(video_path, max(0.0, speech_end_t), scan_end, step_sec=0.08)

    if cut_t is None or cut_t > safe_target + 0.04:
        return safe_target

    rem_after_cut = video_dur - cut_t
    if next_word_start_t is None and 1.2 <= rem_after_cut <= 3.6 and (video_dur - 0.04) <= max_allowed_dur:
        next_cut = detect_first_scene_cut(video_path, cut_t + 0.28, video_dur - 0.12, step_sec=0.14)
        if next_cut is None:
            outro_end = min(max_allowed_dur, video_dur - 0.04)
            print(f"🎬 [Scene Snap] Detected clean brand outro at {cut_t:.2f}s ({rem_after_cut:.1f}s) -> letting outro finish at {outro_end:.2f}s.")
            return outro_end

    snapped = max(speech_end_t + 0.05, cut_t - 0.07)
    print(f"🎬 [Scene Snap] Snapped ending cleanly before scene cut at {cut_t:.2f}s -> {snapped:.2f}s.")
    return min(safe_target, snapped)


def detect_burned_in_subtitles(video_path, words_timed=None):
    cap = cv2.VideoCapture(video_path)
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    total_f = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
    h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
    if total_f < 30 or w <= 0 or h <= 0:
        cap.release()
        return False

    is_portrait = h > w
    frame_indices = []
    if words_timed and len(words_timed) >= 4:
        picks = np.linspace(0, len(words_timed) - 1, min(10, len(words_timed)), dtype=int)
        for p_idx in picks:
            mid_t = 0.5 * (words_timed[p_idx]["start"] + words_timed[p_idx]["end"])
            f_i = int(np.clip(mid_t * fps, 5, total_f - 5))
            if f_i not in frame_indices:
                frame_indices.append(f_i)
    else:
        for ratio in np.linspace(0.10, 0.88, 10):
            frame_indices.append(int(total_f * ratio))

    subtitle_hits = 0
    checked = 0
    edge_kernel = np.ones((3, 3), np.uint8)

    for f_i in frame_indices:
        cap.set(cv2.CAP_PROP_POS_FRAMES, f_i)
        ret, frame = cap.read()
        if not ret or frame is None:
            continue
        checked += 1

        rw = 540
        rh = max(300, round(h * (rw / float(w))))
        resized = cv2.resize(frame, (rw, rh))

        if is_portrait:
            roi = resized[int(rh * 0.48) : int(rh * 0.88), int(rw * 0.06) : int(rw * 0.94)]
        else:
            roi = resized[int(rh * 0.58) : int(rh * 0.94), int(rw * 0.10) : int(rw * 0.90)]

        gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
        hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)

        bright_white = (hsv[:, :, 2] > 205) & (hsv[:, :, 1] < 65)
        bright_color = (hsv[:, :, 2] > 180) & (hsv[:, :, 1] > 130)
        text_mask = (bright_white | bright_color).astype(np.uint8) * 255

        edges = cv2.Canny(gray, 60, 160)
        edge_band = cv2.dilate(edges, edge_kernel, iterations=1)

        n_labels, labels, stats, centroids = cv2.connectedComponentsWithStats(text_mask, connectivity=8)
        glyphs = []
        for lbl in range(1, n_labels):
            bw = int(stats[lbl, cv2.CC_STAT_WIDTH])
            bh = int(stats[lbl, cv2.CC_STAT_HEIGHT])
            area = int(stats[lbl, cv2.CC_STAT_AREA])
            if not (3 <= bw <= 42 and 8 <= bh <= 50 and 16 <= area <= 1300):
                continue
            ratio_wh = bw / float(bh)
            if not (0.12 <= ratio_wh <= 3.5):
                continue
            x0 = int(stats[lbl, cv2.CC_STAT_LEFT])
            y0 = int(stats[lbl, cv2.CC_STAT_TOP])
            comp_mask = labels[y0 : y0 + bh, x0 : x0 + bw] == lbl
            edge_patch = edge_band[y0 : y0 + bh, x0 : x0 + bw] > 0
            overlap = float(np.sum(comp_mask & edge_patch)) / float(max(1, area))
            if overlap >= 0.25:
                glyphs.append((float(centroids[lbl][0]), float(centroids[lbl][1]), bw, bh))

        found_text_line = False
        for _, cy, _, _ in glyphs:
            row = [g for g in glyphs if abs(g[1] - cy) <= 9.0]
            if len(row) >= 5:
                xs = [g[0] for g in row]
                med_h = float(np.median([g[3] for g in row]))
                if (max(xs) - min(xs)) >= 65.0 and 10.0 <= med_h <= 44.0:
                    found_text_line = True
                    break

        if found_text_line:
            subtitle_hits += 1

    cap.release()
    has_subs = subtitle_hits >= (3 if checked >= 5 else 2)
    print(f"📝 [Subtitle Guard] Burned-in caption scan: {subtitle_hits}/{checked} frames matched -> NativeSubs={has_subs}")
    return has_subs


def pick_clean_sentence_start(words_list, clip_start_offset, clip_len, min_dur, audio_np=None, prod_kws=None, archetype=""):
    if archetype == "MUSIC_AUDIO_PROMO" or len(words_list) < 6:
        return 0.0

    prod_kws = [p.lower() for p in (prod_kws or []) if p]
    first_w = words_list[0]
    first_orig = str(first_w.get("orig") or first_w["word"]).strip()
    first_alpha = re.sub(r"[^A-ZÉÈÊÀÙÇ]", "", first_w["word"].upper())
    opening_phrase = " ".join(str(w.get("orig") or w["word"]).lower() for w in words_list[:6])

    filler_opening_cut = None
    for i in range(min(3, len(words_list) - 2)):
        prefix_words = words_list[: i + 1]
        prefix_text = " ".join(w["word"] for w in prefix_words).lower()
        if any(pk in prefix_text for pk in prod_kws):
            break
        alphas = [re.sub(r"[^A-ZÉÈÊÀÙÇ]", "", w["word"].upper()) for w in prefix_words]
        all_filler = bool(alphas) and all(a in LEADING_FILLER_FRAGMENTS or a in LEADING_CONTINUATION_WORDS for a in alphas)
        ends_clause = prefix_words[-1]["word"].endswith((".", "!", "?"))
        gap_next = words_list[i + 1]["start"] - prefix_words[-1]["end"]
        if prefix_words[-1]["end"] <= 2.40 and all_filler and (ends_clause or gap_next >= 0.20):
            cand_st = max(prefix_words[-1]["end"] + 0.02, words_list[i + 1]["start"] - 0.08)
            if (clip_len - cand_st) >= (min_dur - 0.5):
                filler_opening_cut = (cand_st, " ".join(w.get("orig", w["word"]) for w in prefix_words), words_list[i + 1]["word"])

    if filler_opening_cut is not None:
        cand_st, skipped_txt, nxt_w = filler_opening_cut
        if audio_np is not None:
            cand_st = find_quietest_cut_in_window(audio_np, max(0.0, cand_st - 0.08), min(clip_len, cand_st + 0.06))
        print(f"✂️ [Clean Opening] Trimmed trailing filler fragment ('{skipped_txt}') -> clean entry at {cand_st:.2f}s ('{nxt_w}').")
        return cand_st

    forced_mid_cut = clip_start_offset > 0.5 and first_w["start"] < 1.60
    immediate_mid_word = first_w["start"] <= 0.14 and clip_len >= (min_dur + 8.0)
    obvious_fragment = (bool(first_orig) and first_orig[0].islower()) or first_orig.startswith(("...", "-", ","))
    starts_continuation = first_alpha in LEADING_CONTINUATION_WORDS
    starts_clause_fragment = any(opening_phrase.startswith(p) for p in LEADING_FRAGMENT_STARTERS)

    abrupt_short_fragment = False
    if first_w["start"] < 0.30:
        for i in range(min(4, len(words_list) - 1)):
            if words_list[i]["word"].endswith((".", "!", "?")) and words_list[i]["end"] <= 2.4:
                pref_txt = " ".join(w["word"] for w in words_list[: i + 1]).lower()
                if not any(pk in pref_txt for pk in prod_kws) and not words_list[i]["word"].endswith("?"):
                    abrupt_short_fragment = True
                    break

    if not (forced_mid_cut or immediate_mid_word or obvious_fragment or starts_continuation or starts_clause_fragment or abrupt_short_fragment):
        return 0.0

    max_scan_sec = 14.5 if (clip_start_offset > 0.5 or starts_clause_fragment or immediate_mid_word) else 8.5
    max_scan_words = min(60, len(words_list) - 2)

    preferred_punct_cand = None
    any_punct_cand = None
    long_pause_cand = None
    short_pause_cand = None

    for i in range(max_scan_words):
        cur_w = words_list[i]
        nxt_w = words_list[i + 1]
        if nxt_w["start"] > max_scan_sec:
            break

        gap = nxt_w["start"] - cur_w["end"]
        cand_start = max(cur_w["end"] + 0.02, nxt_w["start"] - 0.10)
        if (clip_len - cand_start) < (min_dur - 1.0):
            break

        nxt_orig = str(nxt_w.get("orig") or nxt_w["word"]).strip()
        nxt_alpha = re.sub(r"[^A-ZÉÈÊÀÙÇ]", "", nxt_w["word"].upper())
        nxt_is_clean = bool(nxt_orig) and not nxt_orig[0].islower() and nxt_alpha not in LEADING_CONTINUATION_WORDS

        if cur_w["word"].endswith((".", "!", "?")):
            if any_punct_cand is None:
                any_punct_cand = (cand_start, nxt_w["word"])
            if nxt_is_clean and preferred_punct_cand is None:
                preferred_punct_cand = (cand_start, nxt_w["word"])
                break
        elif gap >= 0.55 and nxt_is_clean and long_pause_cand is None:
            long_pause_cand = (cand_start, nxt_w["word"])
        elif gap >= 0.36 and nxt_is_clean and short_pause_cand is None:
            short_pause_cand = (cand_start, nxt_w["word"])
        elif starts_clause_fragment and cur_w["word"].endswith(",") and gap >= 0.24 and nxt_is_clean and short_pause_cand is None:
            short_pause_cand = (cand_start, nxt_w["word"])

    chosen = preferred_punct_cand or any_punct_cand or long_pause_cand or short_pause_cand
    if chosen:
        cand_start, nxt_word = chosen
        print(f"✂️ [Clean Start] Skipped mid-sentence opening ('{first_orig}...') -> clean sentence start at {cand_start:.2f}s ('{nxt_word}').")
        return cand_start

    return 0.0


def is_incomplete_leadin_ending(words_list, end_idx):
    if not words_list or end_idx < 0 or end_idx >= len(words_list):
        return False

    tail_slice = words_list[max(0, end_idx - 5) : end_idx + 1]
    tail_text = " ".join(w["word"] for w in tail_slice).lower()
    tail_clean = re.sub(r"[^a-z0-9éèêàùç'\s-]", " ", tail_text)
    tail_clean = re.sub(r"\s+", " ", tail_clean).strip()

    if any(phrase in tail_clean for phrase in INCOMPLETE_LEADIN_PHRASES):
        return True

    last_word = re.sub(r"[^A-ZÉÈÊÀÙÇ]", "", words_list[end_idx]["word"].upper())
    return last_word in TRAILING_INCOMPLETE_WORDS


def pick_natural_sentence_end(words_list, min_dur, max_dur, clip_len, archetype=""):
    if len(words_list) < 5:
        return None, None, None

    cap = min(max_dur, clip_len)
    desired_pad = 0.50 if archetype == "COMEDY_CLIPS_REACTION" else 0.34

    def _safe_tail_bounds(chosen_i):
        et = words_list[chosen_i]["end"]
        nxt_st = words_list[chosen_i + 1]["start"] if (chosen_i + 1) < len(words_list) else None
        if nxt_st is not None:
            gap = max(0.0, nxt_st - et)
            if gap <= 0.10:
                raw_end = min(clip_len, et + max(0.03, gap * 0.5))
            else:
                raw_end = min(clip_len, et + desired_pad, nxt_st - 0.06)
        else:
            raw_end = min(clip_len, et + desired_pad)
        raw_end = max(et + 0.04, min(cap, raw_end))
        return et, raw_end, nxt_st

    strong_ends = []
    fallback_punct_ends = []
    for i, w_item in enumerate(words_list):
        et = w_item["end"]
        if min_dur <= et <= cap and w_item["word"].endswith((".", "!", "?")):
            if not is_incomplete_leadin_ending(words_list, i):
                strong_ends.append((et, i))
            else:
                fallback_punct_ends.append((et, i))

    if strong_ends:
        _, chosen_i = strong_ends[-1]
        et, raw_end, nxt_st = _safe_tail_bounds(chosen_i)
        print(
            f"🎬 [Natural Ending] Completed story arc cleanly at {et:.2f}s ('...{words_list[chosen_i]['word']}') "
            f"-> safe cut={raw_end:.2f}s (nextWord={f'{nxt_st:.2f}s' if nxt_st else 'EOF'})."
        )
        return et, raw_end, nxt_st

    pause_ends = []
    for i in range(len(words_list) - 1):
        et = words_list[i]["end"]
        gap = words_list[i + 1]["start"] - et
        if min_dur <= et <= cap and gap >= 0.28 and not is_incomplete_leadin_ending(words_list, i):
            pause_ends.append((et, i))

    if pause_ends:
        _, chosen_i = pause_ends[-1]
        return _safe_tail_bounds(chosen_i)

    if fallback_punct_ends:
        _, chosen_i = fallback_punct_ends[-1]
        return _safe_tail_bounds(chosen_i)

    word_ends_in_cap = [(w["end"], i) for i, w in enumerate(words_list) if min_dur <= w["end"] <= cap - 0.12]
    if word_ends_in_cap:
        for _, idx_w in reversed(word_ends_in_cap):
            if not is_incomplete_leadin_ending(words_list, idx_w):
                return _safe_tail_bounds(idx_w)

    if clip_len <= max_dur:
        return _safe_tail_bounds(len(words_list) - 1)

    return None, None, None


def is_visual_broll_or_action(cap, fps, total_f, gap_start, gap_end):
    if total_f < 15 or fps <= 0:
        return True

    pre_t = max(0.0, gap_start - 0.15)
    sample_times = [pre_t]
    t = gap_start
    while t < gap_end:
        sample_times.append(t)
        t += 0.26
    sample_times.append(gap_end)

    grays = []
    hists = []
    for st in sample_times[:14]:
        f_idx = int(np.clip(st * fps, 0, total_f - 1))
        cap.set(cv2.CAP_PROP_POS_FRAMES, f_idx)
        ret, frm = cap.read()
        if ret and frm is not None:
            small = cv2.resize(frm, (160, 284))
            grays.append(cv2.cvtColor(small, cv2.COLOR_BGR2GRAY))
            hsv = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
            hist = cv2.calcHist([hsv], [0, 1], None, [16, 16], [0, 180, 0, 256])
            cv2.normalize(hist, hist)
            hists.append(hist)

    if len(grays) < 2:
        return True

    diffs = [float(np.mean(cv2.absdiff(grays[i], grays[i + 1]))) for i in range(len(grays) - 1)]
    corrs = [float(cv2.compareHist(hists[i], hists[i + 1], cv2.HISTCMP_CORREL)) for i in range(len(hists) - 1)]

    max_diff = max(diffs)
    avg_diff = float(np.mean(diffs))
    min_corr = min(corrs)

    return (min_corr < 0.80 or max_diff >= 16.0) or (avg_diff >= 6.5 or max_diff >= 12.0)


def apply_jump_cut_editing(clip_path, words_timed, min_dur, max_dur, archetype=""):
    if archetype == "MUSIC_AUDIO_PROMO":
        print("🎵 [Music Sync Guard] Skipped jump-cuts to preserve original music beat & timing.")
        return clip_path, words_timed

    if not words_timed or len(words_timed) < 6 or not has_audio_stream(clip_path):
        return clip_path, words_timed

    orig_dur = get_duration(clip_path)
    if orig_dur < 10.0:
        return clip_path, words_timed

    gap_threshold = 0.96 if archetype == "COMEDY_CLIPS_REACTION" else 0.78

    cap = cv2.VideoCapture(clip_path)
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    total_f = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)

    protected_broll_count = 0
    trimmed_dead_air_count = 0
    raw_intervals = []

    try:
        first_st = words_timed[0]["start"]
        if first_st > 0.65 and is_visual_broll_or_action(cap, fps, total_f, 0.0, first_st):
            seg_start = max(0.0, first_st - 1.50)
            protected_broll_count += 1
        else:
            seg_start = max(0.0, first_st - 0.16)

        for i in range(1, len(words_timed)):
            prev_end = words_timed[i - 1]["end"]
            next_start = words_timed[i]["start"]
            gap = next_start - prev_end

            if gap > gap_threshold:
                if is_visual_broll_or_action(cap, fps, total_f, prev_end, next_start):
                    protected_broll_count += 1
                    if gap <= 3.6:
                        continue
                    seg_end = min(orig_dur, prev_end + 2.60)
                    if (seg_end - seg_start) >= 0.30:
                        raw_intervals.append((seg_start, seg_end))
                    seg_start = max(seg_end, next_start - 0.14)
                else:
                    trimmed_dead_air_count += 1
                    seg_end = min(orig_dur, prev_end + 0.18)
                    if (seg_end - seg_start) >= 0.30:
                        raw_intervals.append((seg_start, seg_end))
                    seg_start = max(seg_end, next_start - 0.14)

        last_end = words_timed[-1]["end"]
        tail_rem = orig_dur - last_end
        if tail_rem > 0.60 and is_visual_broll_or_action(cap, fps, total_f, last_end, min(orig_dur, last_end + 1.20)):
            raw_final_end = min(orig_dur, last_end + 0.90)
            protected_broll_count += 1
        else:
            raw_final_end = min(orig_dur, last_end + 0.28)
    finally:
        cap.release()

    final_end = snap_end_to_scene_boundary(clip_path, last_end, raw_final_end, min(orig_dur, max_dur))
    if (final_end - seg_start) >= 0.30:
        raw_intervals.append((seg_start, final_end))

    if not raw_intervals or len(raw_intervals) > 22:
        return clip_path, words_timed

    kept_dur = sum(e - s for s, e in raw_intervals)
    removed_silence = orig_dur - kept_dur
    needs_tail_snap = final_end < (orig_dur - 0.10)

    if (removed_silence < 0.70 and not needs_tail_snap) or kept_dur < max(12.0, min_dur - 1.5):
        print(f"🛡️ [B-Roll Guard] Preserved {protected_broll_count} active visual/B-Roll moments (kept full {orig_dur:.1f}s intact).")
        return clip_path, words_timed

    filter_parts = []
    concat_inputs = []
    for idx, (s, e) in enumerate(raw_intervals):
        seg_d = max(0.08, e - s)
        fade_out_a = max(0.0, seg_d - 0.015)
        filter_parts.append(f"[0:v]trim=start={s:.3f}:end={e:.3f},setpts=PTS-STARTPTS[v{idx}]")
        filter_parts.append(
            f"[0:a]atrim=start={s:.3f}:end={e:.3f},asetpts=PTS-STARTPTS,"
            f"afade=t=in:st=0:d=0.015,afade=t=out:st={fade_out_a:.3f}:d=0.015[a{idx}]"
        )
        concat_inputs.append(f"[v{idx}][a{idx}]")

    filter_parts.append(f"{''.join(concat_inputs)}concat=n={len(raw_intervals)}:v=1:a=1[vout][aout]")
    out_jc = os.path.join(WORK_DIR, "jumpcut_edited.mp4")

    res = run_cmd(
        [
            "ffmpeg", "-y", "-i", clip_path,
            "-filter_complex", ";".join(filter_parts),
            "-map", "[vout]", "-map", "[aout]",
            "-c:v", "libx264", "-preset", "superfast", "-crf", "18", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k",
            out_jc,
        ],
        timeout=160,
    )

    new_dur = get_duration(out_jc)
    if res.returncode != 0 or new_dur < max(10.0, min_dur - 2.0):
        return clip_path, words_timed

    remapped_words = []
    cum_offset = 0.0
    for s, e in raw_intervals:
        for w in words_timed:
            if w["end"] > s and w["start"] < e:
                ns = max(0.0, w["start"] - s) + cum_offset
                ne = min(e - s, max(w["start"] - s + 0.06, w["end"] - s)) + cum_offset
                remapped_words.append({"word": w["word"], "orig": w.get("orig", w["word"]), "start": ns, "end": ne})
        cum_offset += e - s

    print(
        f"✂️ [Smart B-Roll Editor] Protected {protected_broll_count} B-Roll/action moments & "
        f"trimmed {removed_silence:.1f}s dead air ({trimmed_dead_air_count} cuts: {orig_dur:.1f}s -> {new_dur:.1f}s)."
    )
    return out_jc, remapped_words


def measure_teaser_sharpness(video_path, start_t, end_t):
    cap = cv2.VideoCapture(video_path)
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    total_f = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    if total_f < 15:
        cap.release()
        return 0.0, 0.0

    def _sharp_at(t_sec):
        f_idx = int(np.clip(t_sec * fps, 1, total_f - 2))
        cap.set(cv2.CAP_PROP_POS_FRAMES, f_idx)
        ret, frm = cap.read()
        if ret and frm is not None:
            gray = cv2.resize(cv2.cvtColor(frm, cv2.COLOR_BGR2GRAY), (360, 640))
            return float(cv2.Laplacian(gray, cv2.CV_64F).var())
        return 0.0

    seg_d = max(0.4, end_t - start_t)
    open_times = [start_t + 0.03, start_t + min(0.16, seg_d * 0.14), start_t + min(0.32, seg_d * 0.25)]
    body_times = [start_t + seg_d * 0.50, start_t + seg_d * 0.85]

    open_scores = [_sharp_at(t) for t in open_times]
    body_scores = [_sharp_at(t) for t in body_times]
    cap.release()

    open_sharp = float(min(open_scores)) if open_scores else 0.0
    body_sharp = float(np.median(body_scores)) if body_scores else 0.0
    return open_sharp, body_sharp


def prepend_visual_hook_teaser(clip_path, words_timed, max_allowed_dur, prod_kws=None, archetype=""):
    if archetype in ("MUSIC_AUDIO_PROMO", "APP_PRODUCT_DEMO"):
        return clip_path, words_timed

    orig_dur = get_duration(clip_path)
    if orig_dur < 18.0 or (orig_dur + 2.4) > max_allowed_dur or not has_audio_stream(clip_path):
        return clip_path, words_timed

    prod_kws = [p.lower() for p in (prod_kws or []) if p]
    min_t = max(12.0, orig_dur * 0.55)
    max_t = orig_dur * 0.99
    candidates = []

    if words_timed and len(words_timed) >= 8:
        sentences = []
        cur = []
        for idx_w, w in enumerate(words_timed):
            cur.append((idx_w, w))
            if w["word"].endswith(("!", "?", ".")):
                sentences.append(cur)
                cur = []
        if cur:
            sentences.append(cur)

        for sent in sentences:
            first_idx, first_w = sent[0]
            last_idx, last_w = sent[-1]
            s_st = first_w["start"]
            s_en = last_w["end"]
            s_dur = s_en - s_st

            if not (s_st >= min_t and s_en <= max_t and 1.1 <= s_dur <= 2.5):
                continue

            prev_end = words_timed[first_idx - 1]["end"] if first_idx > 0 else 0.0
            if first_idx > 0 and (s_st - prev_end) < 0.08:
                continue

            next_start = words_timed[last_idx + 1]["start"] if (last_idx + 1) < len(words_timed) else orig_dur
            ts = max(prev_end + 0.02, s_st - 0.12) if first_idx > 0 else max(0.0, s_st - 0.12)
            te = min(next_start - 0.04, s_en + 0.14) if (last_idx + 1) < len(words_timed) else min(orig_dur - 0.04, s_en + 0.14)

            t_cut = detect_first_scene_cut(clip_path, s_en + 0.02, te, step_sec=0.06)
            if t_cut is not None and t_cut > s_en + 0.04:
                te = min(te, t_cut - 0.05)

            if (te - ts) < 1.15:
                continue

            open_sh, body_sh = measure_teaser_sharpness(clip_path, ts, te)
            if open_sh < 65.0:
                continue

            sent_text = " ".join(w["word"] for _, w in sent).lower()
            punct_bonus = 3.8 if last_w["word"].endswith(("?", "!")) else 1.0
            climax_bonus = 5.0 if (s_st / orig_dur) >= 0.75 else ((s_st / orig_dur) * 3.0)
            prod_bonus = 3.0 if any(pk in sent_text for pk in prod_kws) else 0.0
            sharp_bonus = min(6.5, open_sh / 30.0) + min(3.0, body_sh / 50.0)
            candidates.append((punct_bonus + climax_bonus + prod_bonus + sharp_bonus, ts, te, open_sh))

    for offset_back in (2.40, 4.80):
        c_st = max(min_t, orig_dur - offset_back)
        c_en = min(orig_dur - 0.08, c_st + 2.05)
        if (c_en - c_st) < 1.3:
            continue
        cuts_mid_word = any(
            (w["start"] - 0.04 < c_st < w["end"] + 0.04) or (w["start"] - 0.04 < c_en < w["end"] + 0.04)
            for w in words_timed
        )
        if cuts_mid_word:
            continue
        open_sh, body_sh = measure_teaser_sharpness(clip_path, c_st, c_en)
        if open_sh >= 72.0:
            candidates.append((4.2 + min(6.0, open_sh / 30.0) + min(2.5, body_sh / 50.0), c_st, c_en, open_sh))

    if not candidates:
        print("🛡️ [Visual Hook Teaser] No blur-free, word-safe teaser candidate found -> starting cleanly at main story.")
        return clip_path, words_timed

    candidates.sort(key=lambda x: x[0], reverse=True)
    _, ts, te, best_open_sharp = candidates[0]
    td = te - ts
    if td < 1.15 or td > 2.8:
        return clip_path, words_timed

    out_hooked = os.path.join(WORK_DIR, "teaser_hooked.mp4")
    fade_out_t = max(0.05, td - 0.10)
    fc = (
        f"[0:v]setpts=PTS-STARTPTS,fade=t=out:st={fade_out_t:.3f}:d=0.10:color=white[tv];"
        f"[0:a]asetpts=PTS-STARTPTS,afade=t=in:st=0:d=0.04,afade=t=out:st={fade_out_t:.3f}:d=0.10[ta];"
        f"[1:v]setpts=PTS-STARTPTS,fade=t=in:st=0:d=0.10:color=white[mv];"
        f"[1:a]asetpts=PTS-STARTPTS,afade=t=in:st=0:d=0.05[ma];"
        f"[tv][ta][mv][ma]concat=n=2:v=1:a=1[vout][aout]"
    )

    res = run_cmd(
        [
            "ffmpeg", "-y",
            "-ss", f"{ts:.3f}", "-t", f"{td:.3f}", "-i", clip_path,
            "-i", clip_path,
            "-filter_complex", fc,
            "-map", "[vout]", "-map", "[aout]",
            "-c:v", "libx264", "-preset", "superfast", "-crf", "18", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k",
            out_hooked,
        ],
        timeout=160,
    )

    new_dur = get_duration(out_hooked)
    if res.returncode != 0 or new_dur < (orig_dur + 0.8):
        return clip_path, words_timed

    shifted_words = []
    for w in words_timed:
        if w["end"] > ts and w["start"] < te:
            shifted_words.append(
                {
                    "word": w["word"],
                    "orig": w.get("orig", w["word"]),
                    "start": max(0.0, w["start"] - ts),
                    "end": min(td, max(w["start"] - ts + 0.06, w["end"] - ts)),
                }
            )
    for w in words_timed:
        shifted_words.append(
            {
                "word": w["word"],
                "orig": w.get("orig", w["word"]),
                "start": w["start"] + td,
                "end": w["end"] + td,
            }
        )

    print(f"⚡ [Visual Hook Teaser] Prepended crisp word-safe {td:.1f}s climax teaser ({ts:.1f}s-{te:.1f}s, frame1Sharp={best_open_sharp:.0f}) -> total {new_dur:.1f}s.")
    return out_hooked, shifted_words


def _normalize_sec_scores(sec_dict, total_secs):
    arr = np.array([float(sec_dict.get(i, 0.0)) for i in range(max(1, total_secs))], dtype=np.float32)
    if arr.size == 0 or float(np.max(arr)) <= 1e-6:
        return {i: 0.0 for i in range(max(1, total_secs))}
    denom = float(np.percentile(arr, 95))
    if denom <= 1e-6:
        denom = float(np.max(arr))
    return {i: float(np.clip(arr[i] / denom, 0.0, 1.0)) for i in range(arr.size)}


def _extract_audio_action_signals(samples, sr=16000, n_secs=1):
    """Extract per-second onset strength, spectral flux, bass-drop energy, and VAD-like burst ratio."""
    sec_energy, sec_burst, sec_onset, sec_flux, sec_bass = {}, {}, {}, {}, {}
    hop = 512
    frame_len = max(1, int(sr * 0.05))
    rms_frames = []
    for i in range(0, max(1, len(samples) - frame_len + 1), frame_len):
        seg = samples[i : i + frame_len]
        rms_frames.append(float(np.sqrt(np.mean(seg * seg))))
    rms_arr = np.array(rms_frames, dtype=np.float32) if rms_frames else np.zeros(1, dtype=np.float32)
    vad_thresh = max(0.015, float(np.median(rms_arr) + 1.15 * np.std(rms_arr)))

    for s_i in range(n_secs):
        seg = samples[s_i * sr : (s_i + 1) * sr]
        if seg.size == 0:
            continue
        sec_energy[s_i] = float(np.sqrt(np.mean(seg * seg)))
        f0 = s_i * 20
        f1 = min(len(rms_arr), f0 + 20)
        if f1 > f0:
            sec_burst[s_i] = float(np.mean(rms_arr[f0:f1] > vad_thresh))

    try:
        import librosa

        y = np.asarray(samples, dtype=np.float32)
        if y.size >= sr:
            onset_env = librosa.onset.onset_strength(y=y, sr=sr, hop_length=hop)
            stft_mag = np.abs(librosa.stft(y, n_fft=1024, hop_length=hop))
            freqs = librosa.fft_frequencies(sr=sr, n_fft=1024)
            bass_mask = freqs <= 200.0
            bass_env = np.mean(stft_mag[bass_mask, :], axis=0) if np.any(bass_mask) else np.zeros(stft_mag.shape[1])
            spec_diff = np.diff(stft_mag, axis=1, prepend=stft_mag[:, :1])
            flux_env = np.mean(np.maximum(0.0, spec_diff), axis=0)

            fps_env = sr / float(hop)
            for s_i in range(n_secs):
                i0 = int(s_i * fps_env)
                i1 = max(i0 + 1, int((s_i + 1) * fps_env))
                if i0 < onset_env.size:
                    sec_onset[s_i] = float(np.percentile(onset_env[i0 : min(i1, onset_env.size)], 90))
                if i0 < flux_env.size:
                    sec_flux[s_i] = float(np.percentile(flux_env[i0 : min(i1, flux_env.size)], 90))
                if i0 < bass_env.size:
                    sec_bass[s_i] = float(np.percentile(bass_env[i0 : min(i1, bass_env.size)], 90))
    except Exception:
        # Lightweight pure-NumPy fallback when librosa is unavailable
        for s_i in range(n_secs):
            sec_onset[s_i] = sec_energy.get(s_i, 0.0)
            sec_flux[s_i] = sec_burst.get(s_i, 0.0)
            sec_bass[s_i] = sec_energy.get(s_i, 0.0)

    return sec_energy, sec_burst, sec_onset, sec_flux, sec_bass


def _detect_scene_cuts_per_second(video_path, n_secs):
    """Count rapid scene cuts per second via PySceneDetect (CPU-fast downscaled pass)."""
    sec_cuts = {}
    try:
        from scenedetect import ContentDetector, SceneManager, open_video

        video = open_video(video_path)
        scene_mgr = SceneManager()
        scene_mgr.auto_downscale = True
        scene_mgr.add_detector(ContentDetector(threshold=27.0, min_scene_len=12))
        scene_mgr.detect_scenes(video=video, frame_skip=2)
        scenes = scene_mgr.get_scene_list()
        for start_tc, _ in scenes[1:]:
            sec_idx = int(start_tc.get_seconds())
            if 0 <= sec_idx < n_secs:
                sec_cuts[sec_idx] = sec_cuts.get(sec_idx, 0.0) + 1.0
    except Exception:
        pass
    return sec_cuts


def detect_audio_action_peaks(video_path, max_dur, min_spacing_sec=4.5, max_peaks=6):
    """Return high-confidence gaming action peak timestamps (seconds) for subtle punch-in zooms."""
    dur = float(max(0.0, max_dur))
    if dur < 6.0:
        return []

    raw_peaks = []
    tmp_wav = os.path.join(WORK_DIR, f"peaks_{os.getpid()}_{os.path.basename(video_path)}.wav")
    if has_audio_stream(video_path):
        run_cmd(
            ["ffmpeg", "-y", "-i", video_path, "-t", f"{dur:.2f}", "-vn", "-acodec", "pcm_s16le", "-ar", "16000", "-ac", "1", tmp_wav],
            timeout=25,
        )
        if os.path.exists(tmp_wav) and os.path.getsize(tmp_wav) > 8000:
            try:
                samples = load_wav_as_float32(tmp_wav)
                sr = 16000
                try:
                    import librosa

                    hop = 512
                    onset = librosa.onset.onset_strength(y=samples, sr=sr, hop_length=hop)
                    if onset.size >= 8:
                        stft_mag = np.abs(librosa.stft(samples, n_fft=1024, hop_length=hop))
                        freqs = librosa.fft_frequencies(sr=sr, n_fft=1024)
                        bass_mask = freqs <= 200.0
                        bass = np.mean(stft_mag[bass_mask, :], axis=0) if np.any(bass_mask) else np.zeros_like(onset)
                        min_len = min(onset.size, bass.size)
                        onset_n = onset[:min_len] / (float(np.percentile(onset[:min_len], 95)) + 1e-6)
                        bass_n = bass[:min_len] / (float(np.percentile(bass[:min_len], 95)) + 1e-6)
                        combined = (0.62 * onset_n) + (0.38 * bass_n)
                        fps_env = sr / float(hop)
                        order = np.argsort(combined)[::-1]
                        thresh = max(0.55, float(np.percentile(combined, 80)))
                        for idx in order:
                            t_sec = idx / fps_env
                            if t_sec < 2.8 or t_sec > dur - 1.5:
                                continue
                            if float(combined[idx]) < thresh:
                                break
                            if all(abs(t_sec - p) >= min_spacing_sec for p in raw_peaks):
                                raw_peaks.append(round(float(t_sec), 2))
                                if len(raw_peaks) >= max_peaks:
                                    break
                except Exception:
                    # Pure-NumPy RMS spike fallback
                    win = int(sr * 0.25)
                    scores = []
                    for i in range(0, max(1, len(samples) - win + 1), win):
                        t_sec = i / float(sr)
                        if t_sec < 2.8 or t_sec > dur - 1.5:
                            continue
                        seg = samples[i : i + win]
                        scores.append((float(np.sqrt(np.mean(seg * seg))), t_sec))
                    scores.sort(reverse=True)
                    for _, t_sec in scores:
                        if all(abs(t_sec - p) >= min_spacing_sec for p in raw_peaks):
                            raw_peaks.append(round(float(t_sec), 2))
                            if len(raw_peaks) >= max_peaks:
                                break
            except Exception:
                pass
        if os.path.exists(tmp_wav):
            try:
                os.remove(tmp_wav)
            except Exception:
                pass

    # Fallback gentle rhythmic punch-ins every ~5s when audio is flat/silent
    if not raw_peaks and dur >= 8.0:
        t_cur = 3.5
        while t_cur <= dur - 1.8 and len(raw_peaks) < max_peaks:
            raw_peaks.append(round(t_cur, 2))
            t_cur += 5.2

    return sorted(raw_peaks)


def build_punch_in_zoompan_filter(peak_times, out_w, out_h, max_zoom=1.08, fps=30):
    """Build a smooth trapezoidal FFmpeg zoompan expression peaking at audio/action timestamps."""
    z_cap = float(min(1.08, max(1.0, max_zoom)))
    if z_cap <= 1.015 or not peak_times:
        return ""
    amp = z_cap - 1.0
    ramp_in = 0.18
    hold = 0.55
    ramp_out = 0.35
    t_expr = f"(on/{float(fps):.1f})"
    terms = []
    for p in peak_times[:6]:
        p0 = float(p)
        p1 = p0 + ramp_in
        p2 = p1 + hold
        p3 = p2 + ramp_out
        term = (
            f"if(between({t_expr},{p0:.2f},{p1:.2f}),{amp:.4f}*({t_expr}-{p0:.2f})/{ramp_in:.2f},"
            f"if(between({t_expr},{p1:.2f},{p2:.2f}),{amp:.4f},"
            f"if(between({t_expr},{p2:.2f},{p3:.2f}),{amp:.4f}*({p3:.2f}-{t_expr})/{ramp_out:.2f},0)))"
        )
        terms.append(term)
    z_expr = "min(" + f"{z_cap:.4f}," + "1+" + "+".join(terms) + ")"
    return (
        f"zoompan=z='{z_expr}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
        f"d=1:s={int(out_w)}x{int(out_h)}:fps={int(fps)}"
    )


def find_excitement_window(video_path, target_len=45.0):
    total_dur = get_duration(video_path)
    if total_dur <= target_len + 2.0:
        return 0.0, 5.0

    n_secs = max(1, int(np.ceil(total_dur)))
    sec_energy, sec_burst, sec_onset, sec_flux, sec_bass = {}, {}, {}, {}, {}
    tmp_wav = os.path.join(WORK_DIR, f"energy_{os.path.basename(video_path)}.wav")
    if has_audio_stream(video_path):
        run_cmd(["ffmpeg", "-y", "-i", video_path, "-vn", "-acodec", "pcm_s16le", "-ar", "16000", "-ac", "1", tmp_wav], timeout=25)
        if os.path.exists(tmp_wav) and os.path.getsize(tmp_wav) > 16000:
            try:
                samples = load_wav_as_float32(tmp_wav)
                sec_energy, sec_burst, sec_onset, sec_flux, sec_bass = _extract_audio_action_signals(
                    samples, sr=16000, n_secs=n_secs
                )
            except Exception:
                pass
        if os.path.exists(tmp_wav):
            try:
                os.remove(tmp_wav)
            except Exception:
                pass

    sec_cuts = _detect_scene_cuts_per_second(video_path, n_secs)

    sec_motion = {}
    cap = cv2.VideoCapture(video_path)
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    total_f = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    prev_g = None
    step = max(1, round(fps))
    for f_idx in range(0, total_f, step):
        cap.set(cv2.CAP_PROP_POS_FRAMES, f_idx)
        ret, frame = cap.read()
        if not ret or frame is None:
            continue
        g = cv2.resize(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), (160, 90))
        if prev_g is not None:
            sec_motion[int(f_idx / fps)] = float(np.mean(cv2.absdiff(prev_g, g)))
        prev_g = g
    cap.release()

    n_energy = _normalize_sec_scores(sec_energy, n_secs)
    n_burst = _normalize_sec_scores(sec_burst, n_secs)
    n_onset = _normalize_sec_scores(sec_onset, n_secs)
    n_flux = _normalize_sec_scores(sec_flux, n_secs)
    n_bass = _normalize_sec_scores(sec_bass, n_secs)
    n_motion = _normalize_sec_scores(sec_motion, n_secs)
    n_cuts = _normalize_sec_scores(sec_cuts, n_secs)

    sec_combined = {
        s_i: (
            0.24 * n_onset[s_i]
            + 0.16 * n_flux[s_i]
            + 0.18 * n_bass[s_i]
            + 0.12 * n_burst[s_i]
            + 0.10 * n_energy[s_i]
            + 0.12 * n_motion[s_i]
            + 0.08 * n_cuts[s_i]
        )
        for s_i in range(n_secs)
    }

    max_start = int(max(0.0, total_dur - target_len))
    win_len = max(1, int(target_len))
    best_start = 0.0
    best_score = -1.0
    for st in range(0, max_start + 1):
        hook_peak = max([sec_combined.get(st + k, 0.0) for k in range(0, min(6, win_len))] or [0.0])
        avg_action = float(np.mean([sec_combined.get(st + k, 0.0) for k in range(0, win_len)] or [0.0]))
        avg_cuts = float(np.mean([n_cuts.get(st + k, 0.0) for k in range(0, win_len)] or [0.0]))
        score = (hook_peak * 2.4 + avg_action * 1.6 + avg_cuts * 0.5) * 100.0
        if score > best_score:
            best_score = score
            best_start = float(st)

    return best_start, round(best_score, 2)


def _detect_faces_in_frame(frame, mp_detector=None, haar_clf=None):
    h, w = frame.shape[:2]
    if w <= 0 or h <= 0:
        return []
    found = []
    if mp_detector is not None:
        try:
            res = mp_detector.process(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
            if res.detections:
                for d in res.detections:
                    b = d.location_data.relative_bounding_box
                    if 0.025 <= b.width <= 0.72 and 0.04 <= b.height <= 0.85:
                        cx = float(np.clip(b.xmin + b.width * 0.5, 0.02, 0.98))
                        cy = float(np.clip(b.ymin + b.height * 0.5, 0.02, 0.98))
                        found.append((cx, cy, float(b.width), float(b.height)))
        except Exception:
            pass
    if not found and haar_clf is not None:
        try:
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            faces = haar_clf.detectMultiScale(gray, scaleFactor=1.12, minNeighbors=5, minSize=(40, 40))
            for (fx, fy, fw, fh) in faces:
                found.append(((fx + fw * 0.5) / w, (fy + fh * 0.5) / h, fw / w, fh / h))
        except Exception:
            pass
    return found


def _frame_looks_like_desktop_ui(frame):
    small = cv2.resize(frame, (320, 180))
    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
    hsv = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
    edges = cv2.Canny(gray, 55, 150)
    edge_density = float(np.mean(edges > 0))
    low_sat_ratio = float(np.mean(hsv[:, :, 1] < 45))
    bright_or_dark_bg = float(np.mean((gray > 220) | (gray < 38)))
    return (low_sat_ratio >= 0.52 and bright_or_dark_bg >= 0.35 and edge_density >= 0.025) or (edge_density >= 0.075 and low_sat_ratio >= 0.45)


def detect_facecam_box(video_path):
    cap = cv2.VideoCapture(video_path)
    total_f = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    if total_f <= 0:
        cap.release()
        return None

    step = max(1, total_f // 14)
    sampled_frames = []
    for f_idx in range(0, total_f, step):
        cap.set(cv2.CAP_PROP_POS_FRAMES, f_idx)
        ret, frame = cap.read()
        if ret and frame is not None:
            sampled_frames.append(frame)
    cap.release()

    cascade_path = os.path.join(cv2.data.haarcascades, "haarcascade_frontalface_default.xml")
    haar_clf = cv2.CascadeClassifier(cascade_path) if os.path.exists(cascade_path) else None

    detections = []
    try:
        import mediapipe as mp

        for model_sel in (0, 1):
            with mp.solutions.face_detection.FaceDetection(model_selection=model_sel, min_detection_confidence=0.60) as fd:
                for frm in sampled_frames:
                    detections.extend(_detect_faces_in_frame(frm, mp_detector=fd, haar_clf=None))
            if len(detections) >= 4:
                break
    except Exception:
        pass

    if len(detections) < 3 and haar_clf is not None:
        for frm in sampled_frames:
            detections.extend(_detect_faces_in_frame(frm, mp_detector=None, haar_clf=haar_clf))

    if len(detections) < 3:
        return None

    best_cluster = []
    for cand in detections:
        cluster = [d for d in detections if abs(d[0] - cand[0]) < 0.12 and abs(d[1] - cand[1]) < 0.14]
        if len(cluster) > len(best_cluster):
            best_cluster = cluster

    if len(best_cluster) < 3:
        return None

    cx = float(np.median([d[0] for d in best_cluster]))
    cy = float(np.median([d[1] for d in best_cluster]))
    bw = float(np.median([d[2] for d in best_cluster]))
    bh = float(np.median([d[3] for d in best_cluster]))
    min_top_y = float(min(max(0.0, d[1] - d[3] * 0.5) for d in detections))

    in_outer_corner = (cx <= 0.26 or cx >= 0.74) and (cy <= 0.30 or cy >= 0.70)
    is_real_webcam_size = (0.045 <= bw <= 0.18) and (0.08 <= bh <= 0.32)
    stability_ratio = float(len(best_cluster)) / float(max(1, len(detections)))
    coverage_ratio = float(len(best_cluster)) / float(max(1, len(sampled_frames)))
    is_true_corner_cam = (
        in_outer_corner
        and is_real_webcam_size
        and stability_ratio >= 0.72
        and coverage_ratio >= 0.45
    )

    print(
        f"👤 [Face Detector] Face at ({cx:.2f}, {cy:.2f}) size=({bw:.2f}x{bh:.2f}) | "
        f"Stability={stability_ratio:.2f} | Coverage={coverage_ratio:.2f} | TrueCornerCam={is_true_corner_cam}"
    )
    return {
        "cx": cx,
        "cy": cy,
        "bw": bw,
        "bh": bh,
        "min_top_y": min_top_y,
        "is_true_corner_cam": is_true_corner_cam,
    }


def plan_smart_horizontal_shots(video_path, safe_dur, scaled_w, fallback_x, protect_dual_speakers=True):
    if safe_dur < 3.0 or scaled_w <= 1080:
        return [[0.0, safe_dur, "face_crop", fallback_x]]

    cap = cv2.VideoCapture(video_path)
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    total_f = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    if total_f < 20 or fps <= 0:
        cap.release()
        return [[0.0, safe_dur, "face_crop", fallback_x]]

    step_sec = 0.35
    times = []
    t = 0.0
    while t < safe_dur - 0.12:
        times.append(t)
        t += step_sec

    shots = []
    cur_start = 0.0
    prev_g = None
    prev_h = None

    for st in times:
        f_idx = int(np.clip(st * fps, 0, total_f - 1))
        cap.set(cv2.CAP_PROP_POS_FRAMES, f_idx)
        ret, frm = cap.read()
        if not ret or frm is None:
            continue
        small = cv2.resize(frm, (160, 90))
        gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
        hsv = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
        hist = cv2.calcHist([hsv], [0, 1], None, [16, 16], [0, 180, 0, 256])
        cv2.normalize(hist, hist)

        if prev_g is not None and prev_h is not None:
            diff = float(np.mean(cv2.absdiff(prev_g, gray)))
            corr = float(cv2.compareHist(prev_h, hist, cv2.HISTCMP_CORREL))
            if (corr < 0.72 or diff >= 22.0) and (st - cur_start) >= 0.70:
                shots.append((cur_start, st))
                cur_start = st
        prev_g = gray
        prev_h = hist

    shots.append((cur_start, safe_dur))

    cascade_path = os.path.join(cv2.data.haarcascades, "haarcascade_frontalface_default.xml")
    haar_clf = cv2.CascadeClassifier(cascade_path) if os.path.exists(cascade_path) else None

    mp_ctx = None
    mp_fd = None
    try:
        import mediapipe as mp

        mp_ctx = mp.solutions.face_detection.FaceDetection(model_selection=1, min_detection_confidence=0.45)
        mp_fd = mp_ctx.__enter__()
    except Exception:
        mp_ctx = None
        mp_fd = None

    shot_plans = []
    try:
        for s_st, s_en in shots:
            s_dur = max(0.15, s_en - s_st)
            ratios = (0.15, 0.38, 0.62, 0.85) if s_dur >= 2.0 else (0.25, 0.50, 0.75)
            xs = []
            face_frames = 0
            dual_wide_hits = 0
            corner_bubble_hits = 0
            checked = 0

            for r in ratios:
                st = min(safe_dur - 0.04, s_st + s_dur * r)
                f_idx = int(np.clip(st * fps, 0, total_f - 1))
                cap.set(cv2.CAP_PROP_POS_FRAMES, f_idx)
                ret, frm = cap.read()
                if not ret or frm is None:
                    continue
                checked += 1
                is_ui_frm = _frame_looks_like_desktop_ui(frm)

                faces = _detect_faces_in_frame(frm, mp_detector=mp_fd, haar_clf=haar_clf)
                if faces:
                    face_frames += 1
                    largest = max(faces, key=lambda f: f[2] * f[3])
                    fx, fy, fw, fh = largest
                    if fw <= 0.14 and fh <= 0.25 and (fx <= 0.22 or fx >= 0.78) and is_ui_frm:
                        corner_bubble_hits += 1
                    if len(faces) == 1:
                        xs.append(fx)
                    else:
                        fxs = [f[0] for f in faces]
                        if protect_dual_speakers and (max(fxs) - min(fxs)) >= 0.24:
                            dual_wide_hits += 1
                        xs.append(0.5 * (min(fxs) + max(fxs)))

            is_dual_wide_shot = dual_wide_hits >= max(1, face_frames // 2)
            has_real_single_speaker = (
                checked > 0
                and (face_frames / float(checked)) >= 0.45
                and corner_bubble_hits < max(1, face_frames)
                and not is_dual_wide_shot
            )
            if has_real_single_speaker and xs:
                cx = float(np.median(xs))
                cx_px = round(max(0, min(scaled_w - 1080, (scaled_w * cx) - 540)))
                cx_px -= cx_px % 2
                shot_plans.append([s_st, s_en, "face_crop", cx_px])
            else:
                shot_plans.append([s_st, s_en, "ui_fit", fallback_x])
    finally:
        if mp_ctx is not None:
            try:
                mp_ctx.__exit__(None, None, None)
            except Exception:
                pass
        cap.release()

    if not shot_plans:
        return [[0.0, safe_dur, "ui_fit", fallback_x]]

    for i in range(1, len(shot_plans) - 1):
        prev_s, cur_s, next_s = shot_plans[i - 1], shot_plans[i], shot_plans[i + 1]
        if (cur_s[1] - cur_s[0]) < 1.35 and prev_s[2] == "face_crop" and next_s[2] == "face_crop" and cur_s[2] == "face_crop":
            if abs(prev_s[3] - next_s[3]) < 120:
                cur_s[3] = round(0.5 * (prev_s[3] + next_s[3]))
                cur_s[3] -= cur_s[3] % 2

    merged = [shot_plans[0]]
    for seg in shot_plans[1:]:
        prev = merged[-1]
        if seg[2] == prev[2] == "ui_fit":
            prev[1] = seg[1]
        elif seg[2] == prev[2] == "face_crop" and abs(seg[3] - prev[3]) < 100:
            d1 = prev[1] - prev[0]
            d2 = seg[1] - seg[0]
            avg_x = round((prev[3] * d1 + seg[3] * d2) / max(0.1, d1 + d2))
            avg_x = max(0, min(scaled_w - 1080, avg_x - (avg_x % 2)))
            prev[1] = seg[1]
            prev[3] = avg_x
        else:
            merged.append(seg)

    while len(merged) > 16:
        short_idx = min(range(len(merged)), key=lambda i: merged[i][1] - merged[i][0])
        if short_idx == 0:
            merged[1][0] = merged[0][0]
            merged.pop(0)
        else:
            merged[short_idx - 1][1] = merged[short_idx][1]
            merged.pop(short_idx)

    merged[0][0] = 0.0
    merged[-1][1] = safe_dur

    ui_count = sum(1 for m in merged if m[2] == "ui_fit")
    face_count = sum(1 for m in merged if m[2] == "face_crop")
    print(f"🎥 [Smart Framing Monitor] Planned {len(merged)} shot(s): FaceCrop={face_count} | FullWidth-SafeFit={ui_count}")
    return merged


def _render_contain_blur_bg(source_clip, safe_dur, out_v, subtle_grade=True, punch_zoom_peaks=None, max_punch_zoom=1.08):
    grade = ",eq=contrast=1.02:saturation=1.03" if subtle_grade else ""
    src_w, src_h = get_video_dimensions(source_clip)
    aspect = float(src_w) / float(max(1, src_h))
    fg_w = 1080
    fg_h = max(2, min(1920, round(fg_w / max(0.25, aspect)) // 2 * 2))
    zoom_filter = build_punch_in_zoompan_filter(punch_zoom_peaks or [], fg_w, fg_h, max_zoom=max_punch_zoom, fps=30)
    fg_chain = (
        f"[fg]scale={fg_w}:{fg_h}:flags=lanczos,{zoom_filter},setsar=1[fgo];"
        if zoom_filter
        else "[fg]scale=1080:1920:force_original_aspect_ratio=decrease:flags=lanczos,setsar=1[fgo];"
    )
    if zoom_filter:
        print(f"🔎 [Dynamic Punch-In] Foreground {fg_w}x{fg_h} zoom capped at {min(1.08, max_punch_zoom):.2f}x on peaks={punch_zoom_peaks}")
    fc = (
        "[0:v]fps=30,split=2[bg][fg];"
        "[bg]scale=1080:1920:force_original_aspect_ratio=increase:flags=lanczos,"
        "crop=1080:1920,gblur=sigma=24,eq=brightness=-0.14:saturation=0.82,setsar=1[bgo];"
        f"{fg_chain}"
        f"[bgo][fgo]overlay=(W-w)/2:(H-h)/2{grade},format=yuv420p[vout]"
    )
    run_cmd(
        [
            "ffmpeg", "-y", "-i", source_clip, "-t", f"{safe_dur:.2f}", "-an",
            "-filter_complex", fc, "-map", "[vout]",
            "-c:v", "libx264", "-preset", "superfast", "-crf", "18", "-pix_fmt", "yuv420p",
            out_v,
        ],
        check=True,
        timeout=180,
    )
    return out_v, min(safe_dur, get_duration(out_v) or safe_dur), "contain_blur_bg"


def _render_clean_split_with_silent_bg(source_clip, bg_clip_path, safe_dur, out_v):
    fc = (
        "[0:v]fps=30,split=2[tbg][tfg];"
        "[tbg]scale=1080:960:force_original_aspect_ratio=increase:flags=lanczos,"
        "crop=1080:960,gblur=sigma=18,eq=brightness=-0.14,setsar=1[tbgo];"
        "[tfg]scale=1080:960:force_original_aspect_ratio=decrease:flags=lanczos,setsar=1[tfgo];"
        "[tbgo][tfgo]overlay=(W-w)/2:(H-h)/2,setsar=1[top];"
        "[1:v]fps=30,scale=1080:960:force_original_aspect_ratio=increase:flags=lanczos,"
        "crop=1080:960:(iw-1080)/2:(ih-960)/2,setsar=1[bot];"
        "[top][bot]vstack=inputs=2,"
        "drawbox=x=0:y=958:w=1080:h=4:color=0x000000@0.9:t=fill,"
        "format=yuv420p[vout]"
    )
    run_cmd(
        [
            "ffmpeg", "-y", "-i", source_clip, "-stream_loop", "-1", "-i", bg_clip_path,
            "-t", f"{safe_dur:.2f}", "-an",
            "-filter_complex", fc, "-map", "[vout]",
            "-c:v", "libx264", "-preset", "superfast", "-crf", "18", "-pix_fmt", "yuv420p",
            out_v,
        ],
        check=True,
        timeout=200,
    )
    return out_v, min(safe_dur, get_duration(out_v) or safe_dur), "split_clean_bg"


def build_vertical_track_with_scanner(
    source_clip,
    target_duration,
    active_mode,
    blueprint,
    clip_profile=None,
    silent_bg_path="",
    require_creator_focus=False,
    must_edit_cut=False,
):
    src_w, src_h = get_video_dimensions(source_clip)
    safe_dur = min(target_duration, max(8.0, get_duration(source_clip) - 0.05))
    aspect = float(src_w) / float(max(1, src_h))
    out_v = os.path.join(WORK_DIR, "vertical_hd.mp4")

    framing_mode = blueprint.get("framing_angle_mode", "ADAPTIVE_CENTER_FACE_SAFE")
    split_policy = blueprint.get("split_screen_policy", "OPTIONAL_IF_HORIZONTAL_SILENT_BG_ONLY")
    bp_max_zoom = _parse_max_zoom(blueprint.get("max_safe_zoom", "1.25x"), default=1.25)

    clip_prof = clip_profile or {}
    clip_framing = clip_prof.get("recommended_clip_framing", "")
    clip_zoom = _parse_max_zoom(clip_prof.get("recommended_max_zoom", bp_max_zoom), default=bp_max_zoom)
    effective_max_zoom = min(bp_max_zoom, clip_zoom)
    punch_max_zoom = min(1.08, effective_max_zoom)
    punch_peaks = (
        detect_audio_action_peaks(source_clip, safe_dur, min_spacing_sec=4.5, max_peaks=6)
        if punch_max_zoom > 1.015 and active_mode == "gaming_visual"
        else []
    )

    print(
        f"📐 [Adaptive Framing Engine] Source={src_w}x{src_h} (AR={aspect:.2f}) | "
        f"Blueprint={framing_mode} | ClipHint={clip_framing or 'auto'} | "
        f"MaxZoom={effective_max_zoom:.2f}x | PunchZoom={punch_max_zoom:.2f}x ({len(punch_peaks)} peaks) | SplitPolicy={split_policy}"
    )

    layout_mode = "full_screen"
    final_dur = safe_dur

    if aspect <= 0.72:
        base_vf = "scale=1080:1920:force_original_aspect_ratio=increase:flags=lanczos,crop=1080:1920,fps=30"
        zp = build_punch_in_zoompan_filter(punch_peaks, 1080, 1920, max_zoom=punch_max_zoom, fps=30)
        parts = [base_vf]
        if zp:
            parts.append(zp)
        if must_edit_cut:
            parts.append("eq=contrast=1.02:saturation=1.03")
        parts.append("format=yuv420p")
        vf = ",".join(parts)
        run_cmd(
            ["ffmpeg", "-y", "-i", source_clip, "-t", f"{safe_dur:.2f}", "-an", "-vf", vf, "-c:v", "libx264", "-preset", "superfast", "-crf", "18", "-pix_fmt", "yuv420p", out_v],
            check=True,
            timeout=160,
        )
        layout_mode = "full_screen"

    elif (
        aspect >= 1.15
        and split_policy == "REQUIRED_SILENT_BG_ONLY"
        and silent_bg_path
        and os.path.exists(silent_bg_path)
    ):
        print(f"🧩 [Clean Split Layout] Primary clip on top + verified silent background '{os.path.basename(silent_bg_path)}' on bottom.")
        out_v, final_dur, layout_mode = _render_clean_split_with_silent_bg(source_clip, silent_bg_path, safe_dur, out_v)

    elif aspect >= 1.15 and (
        framing_mode in ("FULL_FRAME_CONTAIN_NO_CROP", "WIDE_ACTION_SAFE_FIT", "DUAL_SPEAKER_SAFE_FIT")
        or clip_framing in ("FULL_FRAME_CONTAIN_NO_CROP", "DUAL_SPEAKER_SAFE_FIT")
        or effective_max_zoom <= 1.12
        or min(src_w, src_h) < 640
    ):
        print(f"🖼️ [Full-Frame Protect] Applying zero-crop contain layout ({framing_mode}, maxZoom={effective_max_zoom:.2f}x).")
        out_v, final_dur, layout_mode = _render_contain_blur_bg(
            source_clip, safe_dur, out_v, punch_zoom_peaks=punch_peaks, max_punch_zoom=punch_max_zoom
        )

    elif aspect >= 1.15:
        face_info = detect_facecam_box(source_clip)

        can_try_gaming_cam_split = False
        cam_box = None
        if active_mode == "gaming_visual" and face_info is not None and bool(face_info.get("is_true_corner_cam", False)):
            fx_px = face_info["cx"] * src_w
            fy_px = face_info["cy"] * src_h
            fw_px = face_info["bw"] * src_w
            fh_px = face_info["bh"] * src_h
            top_slot_h = 680

            edge_bound_w = fx_px * 1.90 if face_info["cx"] <= 0.35 else (src_w - fx_px) * 1.90
            cam_w_raw = min(fw_px * 2.65, edge_bound_w)
            cam_w_raw = max(min(src_w * 0.22, edge_bound_w), min(src_w * 0.34, cam_w_raw))
            cam_w = round(max(128, min(src_w, cam_w_raw)))
            cam_w = max(128, cam_w - (cam_w % 2))

            cam_h = round(cam_w * float(top_slot_h) / 1080.0)
            if cam_h > src_h:
                cam_h = src_h - (src_h % 2)
                cam_w = round(cam_h * 1080.0 / float(top_slot_h))
                cam_w = max(128, min(src_w, cam_w - (cam_w % 2)))
            cam_h = max(96, cam_h - (cam_h % 2))

            if cam_w >= 380 and cam_h >= 220:
                x0 = round(max(0, min(src_w - cam_w, fx_px - (cam_w * 0.5))))
                y0 = round(max(0, min(src_h - cam_h, (fy_px + fh_px * 0.10) - (cam_h * 0.48))))
                x0 = max(0, min(src_w - cam_w, x0 - (x0 % 2)))
                y0 = max(0, min(src_h - cam_h, y0 - (y0 % 2)))
                can_try_gaming_cam_split = True
                cam_box = (cam_w, cam_h, x0, y0, top_slot_h)
            else:
                print(f"🛡️ [Zoom Guard] Corner webcam too small ({cam_w}x{cam_h}) -> blocked blurry upscale, using clean wide fit.")

        if can_try_gaming_cam_split and cam_box is not None:
            cam_w, cam_h, x0, y0, top_slot_h = cam_box
            bot_slot_h = 1920 - top_slot_h
            print(f"✂️ [Gaming Split-Cam] Verified HD webcam crop={cam_w}x{cam_h}@{x0},{y0} -> 1080x{top_slot_h} | Gameplay -> 1080x{bot_slot_h}")
            game_zp = build_punch_in_zoompan_filter(punch_peaks, 1080, bot_slot_h, max_zoom=punch_max_zoom, fps=30)
            game_chain = (
                f"[0:v]scale=1080:{bot_slot_h}:force_original_aspect_ratio=increase:flags=lanczos,"
                f"crop=1080:{bot_slot_h}:(iw-1080)/2:(ih-{bot_slot_h})/2,fps=30,"
                + (f"{game_zp}," if game_zp else "")
                + "setsar=1[game];"
            )
            fc = (
                f"[0:v]crop={cam_w}:{cam_h}:{x0}:{y0},"
                f"scale=1080:{top_slot_h}:flags=lanczos,"
                f"unsharp=5:5:0.65:3:3:0.20,eq=contrast=1.03:saturation=1.04,fps=30,setsar=1[cam];"
                f"{game_chain}"
                f"[cam][game]vstack=inputs=2,"
                f"drawbox=x=0:y={top_slot_h - 2}:w=1080:h=4:color=0x000000@0.9:t=fill,"
                f"fps=30,format=yuv420p[vout]"
            )
            run_cmd(
                ["ffmpeg", "-y", "-i", source_clip, "-t", f"{safe_dur:.2f}", "-an", "-filter_complex", fc, "-map", "[vout]", "-c:v", "libx264", "-preset", "superfast", "-crf", "18", "-pix_fmt", "yuv420p", out_v],
                check=True,
                timeout=160,
            )
            layout_mode = "split_screen"

        elif active_mode == "gaming_visual":
            print("🎮 [Gaming Safe-Frame] No high-res corner facecam -> preserving full gameplay HUD via clean blur-fit.")
            out_v, final_dur, layout_mode = _render_contain_blur_bg(
                source_clip, safe_dur, out_v, punch_zoom_peaks=punch_peaks, max_punch_zoom=punch_max_zoom
            )

        else:
            face_x = face_info["cx"] if face_info else float(clip_prof.get("face_center_x", 0.5))
            scaled_w = max(1080, round(1920 * aspect))
            scaled_w += scaled_w % 2
            fallback_x = round(max(0, min(scaled_w - 1080, (scaled_w * face_x) - 540)))
            fallback_x -= fallback_x % 2

            shot_plans = plan_smart_horizontal_shots(source_clip, safe_dur, scaled_w, fallback_x, protect_dual_speakers=True)
            has_ui_shots = any(s[2] == "ui_fit" for s in shot_plans)
            layout_mode = "hybrid_ui_fit" if has_ui_shots else "full_screen"

            if len(shot_plans) == 1:
                mode0, cx0 = shot_plans[0][2], shot_plans[0][3]
                if mode0 == "ui_fit":
                    out_v, final_dur, layout_mode = _render_contain_blur_bg(
                        source_clip, safe_dur, out_v, punch_zoom_peaks=punch_peaks, max_punch_zoom=punch_max_zoom
                    )
                    res = subprocess.CompletedProcess([], 0)
                else:
                    vf = f"scale={scaled_w}:1920:flags=lanczos,crop=1080:1920:{cx0}:0,eq=contrast=1.03:saturation=1.04,fps=30,format=yuv420p"
                    res = run_cmd(
                        ["ffmpeg", "-y", "-i", source_clip, "-t", f"{safe_dur:.2f}", "-an", "-vf", vf, "-c:v", "libx264", "-preset", "superfast", "-crf", "18", "-pix_fmt", "yuv420p", out_v],
                        timeout=180,
                    )
            else:
                valid_plans = [s for s in shot_plans if (s[1] - s[0]) >= 0.08]
                n_seg = len(valid_plans)
                split_labels = "".join(f"[s{i}]" for i in range(n_seg))
                fc_parts = [f"[0:v]fps=30,split={n_seg}{split_labels}"]
                concat_in = []
                for idx, (s_st, s_en, mode, cx_px) in enumerate(valid_plans):
                    if mode == "ui_fit":
                        fc_parts.append(
                            f"[s{idx}]trim=start={s_st:.3f}:end={s_en:.3f},setpts=PTS-STARTPTS,split=2[bg{idx}][fg{idx}]"
                        )
                        fc_parts.append(
                            f"[bg{idx}]scale=1080:1920:force_original_aspect_ratio=increase:flags=lanczos,"
                            f"crop=1080:1920,gblur=sigma=24,eq=brightness=-0.14:saturation=0.82,setsar=1[bgo{idx}]"
                        )
                        fc_parts.append(f"[fg{idx}]scale=1080:1920:force_original_aspect_ratio=decrease:flags=lanczos,setsar=1[fgo{idx}]")
                        fc_parts.append(f"[bgo{idx}][fgo{idx}]overlay=(W-w)/2:(H-h)/2,setsar=1[v{idx}]")
                    else:
                        fc_parts.append(
                            f"[s{idx}]trim=start={s_st:.3f}:end={s_en:.3f},setpts=PTS-STARTPTS,"
                            f"scale={scaled_w}:1920:flags=lanczos,crop=1080:1920:{cx_px}:0,setsar=1[v{idx}]"
                        )
                    concat_in.append(f"[v{idx}]")
                fc_parts.append(f"{''.join(concat_in)}concat=n={n_seg}:v=1:a=0,eq=contrast=1.03:saturation=1.04,fps=30,format=yuv420p[vout]")
                res = run_cmd(
                    ["ffmpeg", "-y", "-i", source_clip, "-t", f"{safe_dur:.2f}", "-an", "-filter_complex", ";".join(fc_parts), "-map", "[vout]", "-c:v", "libx264", "-preset", "superfast", "-crf", "18", "-pix_fmt", "yuv420p", out_v],
                    timeout=200,
                )

            if res.returncode != 0 or get_duration(out_v) < 5.0:
                print("⚠️ [Framing Fallback] Complex shot filter note -> switching to clean full-width contain layout.")
                out_v, final_dur, layout_mode = _render_contain_blur_bg(
                    source_clip, safe_dur, out_v, punch_zoom_peaks=punch_peaks, max_punch_zoom=punch_max_zoom
                )

    else:
        if framing_mode == "FULL_FRAME_CONTAIN_NO_CROP":
            out_v, final_dur, layout_mode = _render_contain_blur_bg(
                source_clip, safe_dur, out_v, punch_zoom_peaks=punch_peaks, max_punch_zoom=punch_max_zoom
            )
        else:
            face_info = detect_facecam_box(source_clip)
            face_x = face_info["cx"] if face_info else float(clip_prof.get("face_center_x", 0.5))
            scaled_w = max(1080, round(1920 * aspect))
            scaled_w += scaled_w % 2
            crop_x = round(max(0, min(scaled_w - 1080, (scaled_w * face_x) - 540)))
            crop_x -= crop_x % 2
            vf = f"scale={scaled_w}:1920:flags=lanczos,crop=1080:1920:{crop_x}:0,eq=contrast=1.03:saturation=1.04,fps=30,format=yuv420p"
            run_cmd(
                ["ffmpeg", "-y", "-i", source_clip, "-t", f"{safe_dur:.2f}", "-an", "-vf", vf, "-c:v", "libx264", "-preset", "superfast", "-crf", "18", "-pix_fmt", "yuv420p", out_v],
                check=True,
                timeout=160,
            )
            layout_mode = "full_screen"

    auto_corrected = False
    ok, reason, metrics = audit_framed_video_zones(
        out_v, layout_mode=layout_mode, blueprint=blueprint, check_audio=False, min_dur=6.0, max_dur=59.5
    )
    if not ok:
        print(f"🔧 [Pre-Render Auto-Corrector] Caught framing defect in '{layout_mode}': {reason} | {metrics}")
        if layout_mode != "contain_blur_bg":
            print("   🔁 Auto-correcting framing to zero-crop high-clarity 'contain_blur_bg' and re-auditing...")
            out_v, final_dur, layout_mode = _render_contain_blur_bg(
                source_clip, safe_dur, out_v, punch_zoom_peaks=punch_peaks, max_punch_zoom=punch_max_zoom
            )
            auto_corrected = True
            ok2, reason2, metrics2 = audit_framed_video_zones(
                out_v, layout_mode=layout_mode, blueprint=blueprint, check_audio=False, min_dur=6.0, max_dur=59.5
            )
            if ok2:
                print(f"   ✅ [Auto-Corrector Verified] Clean frame recovered: {metrics2}")
            else:
                print(f"   ❌ [Auto-Corrector Failed] Source remains unusable after correction: {reason2}")
                return None, 0.0, layout_mode, auto_corrected
        else:
            print(f"   ❌ [Pre-Render Scanner] Even safe contain layout failed visual check: {reason}")
            return None, 0.0, layout_mode, auto_corrected
    else:
        print(f"🔍 [Pre-Render Scanner Passed] Layout='{layout_mode}' verified clean: {metrics}")

    final_dur = min(safe_dur, get_duration(out_v) or safe_dur)
    return out_v, final_dur, layout_mode, auto_corrected


def detect_opening_head_top_px(video_path, window_sec=3.0):
    cap = cv2.VideoCapture(video_path)
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    total_f = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 1920)
    if total_f < 10:
        cap.release()
        return None

    max_f = min(total_f - 1, int(window_sec * fps))
    sample_indices = np.linspace(2, max(3, max_f), 10, dtype=int)
    frames = []
    for f_i in sample_indices:
        cap.set(cv2.CAP_PROP_POS_FRAMES, int(f_i))
        ret, frm = cap.read()
        if ret and frm is not None:
            frames.append(frm)
    cap.release()

    head_tops = []
    try:
        import mediapipe as mp

        with mp.solutions.face_detection.FaceDetection(model_selection=1, min_detection_confidence=0.45) as fd:
            for frm in frames:
                res = fd.process(cv2.cvtColor(frm, cv2.COLOR_BGR2RGB))
                if res.detections:
                    for d in res.detections:
                        b = d.location_data.relative_bounding_box
                        head_top_ratio = max(0.0, b.ymin - (b.height * 0.45))
                        head_tops.append(round(head_top_ratio * h))
    except Exception:
        pass

    if not head_tops:
        try:
            cascade_path = os.path.join(cv2.data.haarcascades, "haarcascade_frontalface_default.xml")
            if os.path.exists(cascade_path):
                clf = cv2.CascadeClassifier(cascade_path)
                for frm in frames:
                    gray = cv2.cvtColor(frm, cv2.COLOR_BGR2GRAY)
                    faces = clf.detectMultiScale(gray, scaleFactor=1.12, minNeighbors=5, minSize=(60, 60))
                    for (_, y, _, fh) in faces:
                        head_tops.append(max(0, int(y - fh * 0.45)))
        except Exception:
            pass

    return min(head_tops) if head_tops else None


def resolve_title_overlay_policy(manifest, layout_mode, active_mode, framed_v_path, blueprint=None, has_top_banner=False):
    rules_schema = manifest.get("rules_schema", {})
    full_inst = (manifest.get("full_instructions") or "").lower()
    constraints = (rules_schema.get("owner_constraints") or "").lower()
    combined = f"{full_inst}\n{constraints}"
    archetype = (blueprint or {}).get("archetype", "")

    explicit_forbid = any(
        p in combined
        for p in (
            "no text on screen", "no on-screen text", "no text overlay",
            "no overlays", "no added text", "no title overlay",
            "clean video only", "do not add text",
        )
    )
    explicit_require = any(
        p in combined
        for p in (
            "must include hook", "hook on screen", "title on screen",
            "add a title", "text hook", "text overlay required",
            "include a hook text", "on-screen title",
        )
    )

    if explicit_forbid and not explicit_require:
        print("🧹 [Title Policy] Disabled per explicit campaign owner rule.")
        return False, 165

    if archetype == "MUSIC_AUDIO_PROMO" and not explicit_require:
        print("🧹 [Title Policy] Disabled for clean Music Promo aesthetic.")
        return False, 165

    if has_top_banner and layout_mode in ("full_screen", "split_clean_bg") and not explicit_require:
        print("🧹 [Title Policy] Disabled in top-banner mode to prevent any text/banner collision.")
        return False, 165

    if layout_mode in ("split_screen", "split_clean_bg") and not explicit_require:
        print("🧹 [Title Policy] Disabled in Split-Screen mode to keep top slot clear.")
        return False, 165

    if bool(rules_schema.get("no_third_party_branding", False)) and active_mode in ("gaming_visual", "product_demo") and not explicit_require:
        print("🧹 [Title Policy] Disabled per gaming/product no-branding constraint.")
        return False, 165

    if layout_mode == "contain_blur_bg":
        print("✨ [Title Policy] Safe top blur zone available -> sleek 2.8s intro title at y=165px.")
        return True, 165

    min_head_top_px = detect_opening_head_top_px(framed_v_path, window_sec=3.0)
    if min_head_top_px is None:
        print("✨ [Title Policy] Opening 3s clear of faces -> sleek 2.8s intro title at y=170px.")
        return True, 170

    if min_head_top_px >= 275:
        print(f"✨ [Title Policy] Head/hat starts at y={min_head_top_px}px -> sleek 2.8s intro title at y=165px.")
        return True, 165

    if min_head_top_px >= 215:
        safe_y = max(122, min_head_top_px - 92)
        print(f"✨ [Title Policy] Positioned 2.8s title strictly above head/hat (y={safe_y}px).")
        return True, safe_y

    if explicit_require:
        print("✨ [Title Policy] Owner required title -> placing slim 2.8s title at top margin y=118px.")
        return True, 118

    print(f"🧹 [Title Policy] Head/hat fills top margin in opening 3s (y={min_head_top_px}px) -> skipped to keep frame clean.")
    return False, 165


def evaluate_pool_ranked_candidates(video_paths, manifest, whisper_model, min_dur, max_dur, effective_mode, blueprint):
    rules_schema = manifest.get("rules_schema", {})
    clip_profiles = manifest.get("clip_profiles", {})
    lang_code = rules_schema.get("language", "en")
    topic_kws = rules_schema.get("topic_keywords", [])
    prod_kws = rules_schema.get("product_keywords", [])
    archetype = blueprint.get("archetype", "GENERAL_CREATOR_CLIPS")

    creator_hint = manifest.get("creator_brand") or manifest.get("campaign_name", "")
    init_prompt = f"{creator_hint}. Clear natural speech." if lang_code == "en" else f"{creator_hint}. Français naturel."

    speech_candidates = []
    visual_candidates = []

    for idx, vp in enumerate(video_paths, start=1):
        base_fn = os.path.basename(vp)
        c_prof = clip_profiles.get(base_fn, {})
        total_dur = get_duration(vp)
        if total_dur < 8.0:
            continue

        if total_dur <= 65.0:
            _, excitement_score = find_excitement_window(vp, target_len=min(max_dur, total_dur))
            clip_start = 0.0
            clip_len = min(max_dur + 4.0, max(min(min_dur, total_dur - 0.05), total_dur - 0.05))
        else:
            eval_win = min(max_dur, max(35.0, min(52.0, total_dur)))
            clip_start, excitement_score = find_excitement_window(vp, target_len=eval_win)
            rem_avail = max(min(min_dur, total_dur - 0.05), total_dur - clip_start - 0.05)
            clip_len = min(rem_avail, max_dur + 12.0)

        sub_mp4 = os.path.join(WORK_DIR, f"eval_{idx:02d}.mp4")
        wav_16k = os.path.join(WORK_DIR, f"eval_{idx:02d}.wav")

        run_cmd(
            ["ffmpeg", "-y", "-ss", f"{clip_start:.2f}", "-i", vp, "-t", f"{clip_len:.2f}", "-c:v", "libx264", "-preset", "superfast", "-crf", "18", "-c:a", "aac", sub_mp4],
            timeout=95,
        )

        words_list = []
        transcript = ""
        audio_np = None

        if has_audio_stream(sub_mp4):
            run_cmd(["ffmpeg", "-y", "-i", sub_mp4, "-vn", "-acodec", "pcm_s16le", "-ar", "16000", "-ac", "1", wav_16k], timeout=35)
            if os.path.exists(wav_16k) and os.path.getsize(wav_16k) > 8000:
                try:
                    audio_np = load_wav_as_float32(wav_16k)
                    words_list, transcript = transcribe_audio_with_opening_guard(
                        whisper_model, audio_np, lang_code, init_prompt
                    )
                except Exception as exc:
                    print(f"   -> Whisper note on clip #{idx}: {exc}")

        clean_ok, bad_w = is_content_ethically_clean(transcript)
        if not clean_ok:
            print(f"   🚫 Clip #{idx} rejected by ethical speech filter ('{bad_w}').")
            continue

        trim_start = pick_clean_sentence_start(
            words_list, clip_start, clip_len, min_dur,
            audio_np=audio_np, prod_kws=prod_kws, archetype=archetype,
        )
        shifted_words = []
        for w in words_list:
            if w["end"] > trim_start + 0.05:
                shifted_words.append(
                    {
                        "word": w["word"],
                        "orig": w.get("orig", w["word"]),
                        "start": max(0.0, w["start"] - trim_start),
                        "end": max(0.06, w["end"] - trim_start),
                    }
                )
        rem_len = max(8.0, clip_len - trim_start)
        shifted_audio = audio_np[int(trim_start * 16000) :] if audio_np is not None else None

        speech_end_rel, raw_end_rel, next_word_rel = pick_natural_sentence_end(
            shifted_words, min_dur, max_dur, rem_len, archetype=archetype
        )
        if speech_end_rel is not None and raw_end_rel is not None:
            refined_end_rel = raw_end_rel
            if shifted_audio is not None and raw_end_rel > speech_end_rel + 0.06:
                refined_end_rel = find_quietest_cut_in_window(
                    shifted_audio, speech_end_rel + 0.04, raw_end_rel
                )
            next_word_abs = (trim_start + next_word_rel) if next_word_rel is not None else None
            snapped_abs = snap_end_to_scene_boundary(
                sub_mp4,
                trim_start + speech_end_rel,
                trim_start + refined_end_rel,
                min(clip_len, trim_start + max_dur),
                next_word_start_t=next_word_abs,
            )
            trim_dur = max(min_dur - 1.5, snapped_abs - trim_start)
        else:
            if shifted_audio is not None:
                trim_dur = snap_end_to_audio_silence(shifted_audio, min_dur, min(rem_len, max_dur), max_dur)
            else:
                trim_dur = min(rem_len, max_dur)

        final_sub, final_words = sub_mp4, shifted_words
        if trim_start > 0.05 or trim_dur < (rem_len - 0.15):
            trimmed = os.path.join(WORK_DIR, f"eval_trim_{idx:02d}.mp4")
            run_cmd(
                [
                    "ffmpeg", "-y", "-ss", f"{trim_start:.2f}", "-i", sub_mp4, "-t", f"{trim_dur:.2f}",
                    "-c:v", "libx264", "-preset", "superfast", "-crf", "18", "-c:a", "aac", trimmed,
                ],
                timeout=85,
            )
            if get_duration(trimmed) >= (min_dur - 2.0):
                final_sub = trimmed
                final_words = [w for w in shifted_words if w["end"] <= trim_dur + 0.04 and w["start"] < trim_dur - 0.04]
                transcript = " ".join(w.get("orig", w["word"]) for w in final_words)

        sub_dur = get_duration(final_sub)
        prod_bonus = sum(15 for pk in prod_kws if pk in transcript.lower())
        dur_bonus = min(14.0, max(0.0, sub_dur - 18.0) * 0.45) if sub_dur >= 20.0 else -10.0
        sharp_bonus = min(10.0, float(c_prof.get("sharpness_score", 40.0)) / 15.0)
        print(
            f"   🎬 Clip #{idx} ({base_fn}, start={clip_start + trim_start:.1f}s): "
            f"dur={sub_dur:.1f}s | words={len(final_words)} | excitement={excitement_score:.1f} | brandBonus={prod_bonus}"
        )

        vis_score = excitement_score + (min(45, len(final_words)) * 0.5) + prod_bonus + dur_bonus + sharp_bonus
        visual_candidates.append(
            {
                "score": vis_score,
                "clip": final_sub,
                "source_filename": base_fn,
                "clip_profile": c_prof,
                "words": final_words if len(final_words) >= 4 else [],
                "transcript": transcript,
                "mode": effective_mode if effective_mode in ("gaming_visual", "product_demo", "sports_action", "music_promo") else "gaming_visual",
            }
        )

        if len(final_words) >= 8:
            kw_hits = sum(4 for kw in topic_kws if kw in transcript.lower())
            sp_score = len(final_words) + kw_hits + (excitement_score * 0.8) + prod_bonus + dur_bonus + sharp_bonus
            speech_candidates.append(
                {
                    "score": sp_score,
                    "clip": final_sub,
                    "source_filename": base_fn,
                    "clip_profile": c_prof,
                    "words": final_words,
                    "transcript": transcript,
                    "mode": "podcast_speech" if effective_mode == "podcast_speech" else effective_mode,
                }
            )

    visual_candidates.sort(key=lambda x: x["score"], reverse=True)
    speech_candidates.sort(key=lambda x: x["score"], reverse=True)

    if effective_mode in ("gaming_visual", "sports_action", "music_promo") and visual_candidates:
        print(f"🎮 [Stage 3 Mode] {effective_mode.upper()} MODE selected.")
        return visual_candidates
    if speech_candidates:
        print(f"🎙️ [Stage 3 Mode] {effective_mode.upper()} / SPEECH MODE selected.")
        return speech_candidates
    if visual_candidates:
        print("🎮 [Stage 3 Mode] Auto-switched to VISUAL ACTION MODE.")
        return visual_candidates
    return []


def _is_campaign_title_echo(hook, campaign_name, creator):
    h_norm = re.sub(r"[^a-z0-9\s]", " ", (hook or "").lower()).strip()
    if not h_norm:
        return True
    if " x " in f" {h_norm} ":
        return True
    ref_words = set(re.findall(r"[a-z0-9]{2,}", f"{campaign_name} {creator}".lower()))
    h_words = [w for w in re.findall(r"[a-z0-9]{2,}", h_norm) if w not in ("the", "of", "for", "and", "to", "a")]
    if not h_words:
        return True
    overlap = sum(1 for w in h_words if w in ref_words) / float(len(h_words))
    return overlap >= 0.80


def is_weak_generic_copy(text, campaign_name="", creator=""):
    """يرفض العناوين والكابشنات الاحتياطية العامة مثل 'best moment' لإجبار النظام على عنوان حقيقي من المقطع."""
    s = re.sub(r"[#@]\S+", " ", str(text or "")).strip()
    s = re.sub(r"\s+", " ", s)
    low = s.lower()
    if len(low) < 8:
        return True
    if any(pat in low for pat in WEAK_GENERIC_COPY_PATTERNS):
        return True
    if campaign_name and _is_campaign_title_echo(s, campaign_name, creator):
        return True
    return False


def _extract_transcript_hook(transcript_text, archetype, prod_kws, lang="en"):
    if not transcript_text or len(transcript_text.strip()) < 15:
        return ""

    raw_clauses = re.split(r"(?<=[.!?])\s+|\n+", transcript_text.strip())
    clauses = []
    for cl in raw_clauses:
        cl_c = clean_text_tokens(cl, lang)
        if cl_c and len(cl_c.split()) >= 3:
            clauses.append(cl_c)

    if not clauses:
        return ""

    prod_kws = [p.lower() for p in (prod_kws or []) if p]
    best_cand = ""
    best_score = -1.0

    for idx_c, cl in enumerate(clauses):
        sub_parts = [p.strip(" ,;:-") for p in re.split(r",|—|--| - ", cl) if len(p.strip().split()) >= 3]
        if not sub_parts:
            sub_parts = [cl]

        for sub in sub_parts:
            toks = [t for t in sub.split() if t]
            if len(toks) > 6:
                best_win = toks[:5]
                for i_t in range(len(toks)):
                    tl = re.sub(r"[^a-z0-9éèêàùç]", "", toks[i_t].lower())
                    if any(hw in tl for hw in HOOK_HIGH_ENERGY_WORDS) or re.search(r"\d", tl):
                        st_i = max(0, i_t - 2)
                        en_i = min(len(toks), st_i + 5)
                        st_i = max(0, en_i - 5)
                        best_win = toks[st_i:en_i]
                        break
                toks = best_win

            while len(toks) > 3 and re.sub(r"[^A-ZÉÈÊÀÙÇ]", "", toks[0].upper()) in HOOK_STOP_WORDS:
                toks.pop(0)
            while len(toks) > 3 and re.sub(r"[^A-ZÉÈÊÀÙÇ]", "", toks[-1].upper()) in TRAILING_INCOMPLETE_WORDS:
                toks.pop()

            if not (3 <= len(toks) <= 6):
                continue

            cand_str = " ".join(toks).strip(" ,;:-").upper()
            if len(cand_str) < 10 or len(cand_str) > 42:
                continue
            if cand_str in GENERIC_PLACEHOLDER_HOOKS:
                continue

            cand_low = cand_str.lower()
            sc = 0.0
            if "?" in cand_str:
                sc += 4.5 if archetype in ("PODCAST_INTERVIEW", "APP_PRODUCT_DEMO") else 3.0
            if "!" in cand_str:
                sc += 3.5 if archetype in ("GAMING_STREAMER", "SPORTS_ACTION", "COMEDY_CLIPS_REACTION") else 2.0
            if re.search(r"\d", cand_str):
                sc += 4.0
            sc += sum(3.2 for hw in HOOK_HIGH_ENERGY_WORDS if hw in cand_low)
            sc += sum(3.5 for pk in prod_kws if pk in cand_low)
            pos_ratio = idx_c / float(max(1, len(clauses) - 1))
            if archetype in ("GAMING_STREAMER", "SPORTS_ACTION", "COMEDY_CLIPS_REACTION"):
                sc += pos_ratio * 2.2
            else:
                sc += (1.0 - abs(pos_ratio - 0.35)) * 1.8

            if sc > best_score:
                best_score = sc
                best_cand = cand_str

    return best_cand if best_score >= 2.0 else ""


def build_adaptive_hook_headline(ai_hook, manifest, blueprint, transcript_text, active_mode, lang):
    c_name = manifest.get("campaign_name", "")
    raw_creator = manifest.get("creator_brand") or c_name
    prod_kws = manifest.get("rules_schema", {}).get("product_keywords", [])
    archetype = (blueprint or {}).get("archetype", "GENERAL_CREATOR_CLIPS")

    hook = clean_text_tokens(ai_hook or "", lang).strip(' "\'').upper()
    if ":" in hook:
        after_colon = hook.split(":", 1)[1].strip()
        if len(after_colon.split()) >= 2:
            hook = after_colon

    bad_endings = (" DANS LE", " DANS LA", " DE LA", " DU", " DES", " THE", " OF", " IN", " TO", " FOR", " AND", " BUT")
    invalid_ai_hook = (
        (not hook)
        or ai_brain.is_meta_placeholder(hook)
        or hook in GENERIC_PLACEHOLDER_HOOKS
        or is_weak_generic_copy(hook, c_name, raw_creator)
        or len(hook.split()) > 7
        or len(hook.split()) < 2
        or any(hook.endswith(be) for be in bad_endings)
    )
    if not invalid_ai_hook:
        return hook

    extracted = _extract_transcript_hook(transcript_text, archetype, prod_kws, lang=lang)
    if extracted:
        print(f"🎯 [Adaptive Hook] Extracted content-driven hook from clip: '{extracted}'")
        return extracted

    low_tr = (transcript_text or "").lower()
    if lang == "fr":
        archetype_defaults_fr = {
            "GAMING_STREAMER": "CE MOVE EST COMPLÈTEMENT FOU",
            "PODCAST_INTERVIEW": "LA VÉRITÉ QUE PERSONNE NE DIT",
            "APP_PRODUCT_DEMO": "L'ASTUCE QUI CHANGE TOUT",
            "SPORTS_ACTION": "L'ACTION LA PLUS FOLLE",
            "COMEDY_CLIPS_REACTION": "LA RÉACTION EST IMBATTABLE",
            "MUSIC_AUDIO_PROMO": "ÉCOUTEZ CE PASSAGE",
        }
        if any(k in low_tr for k in ("cadeau", "surprise", "offrir")):
            return "ATTENDEZ DE VOIR LA RÉACTION"
        return archetype_defaults_fr.get(archetype, "LE MOMENT QUI CHANGE TOUT")

    if any(k in low_tr for k in ("bridge", "jump", "ramp", "fly")):
        return "NO WAY HE MADE THAT JUMP"
    if any(k in low_tr for k in ("police", "cops", "chase", "escape")):
        return "HOW DID HE ESCAPE THAT?"
    if any(k in low_tr for k in ("gift", "surprise", "saint nic", "holiday", "box", "christmas")):
        return "WAIT FOR HER REACTION"

    archetype_defaults_en = {
        "GAMING_STREAMER": "HOW DID THAT ACTUALLY WORK?",
        "PODCAST_INTERVIEW": "THE PART NOBODY TALKS ABOUT",
        "APP_PRODUCT_DEMO": "WATCH HOW FAST THIS WORKS",
        "SPORTS_ACTION": "THE MOST INSANE PLAY TODAY",
        "COMEDY_CLIPS_REACTION": "HIS REACTION SAYS IT ALL",
        "MUSIC_AUDIO_PROMO": "THIS PART HITS DIFFERENT",
    }
    return archetype_defaults_en.get(archetype, "YOU DIDN'T EXPECT THIS MOMENT")


def _sanitize_public_brand_name(raw_name):
    s = str(raw_name or "").strip()
    s = re.sub(r"[$€£]\s*\d[\d,\.]*\s*[kKmM]?\+?", " ", s)
    s = re.sub(
        r"\b(?:clipping|clippers?|clipp|campaign|bounty|content\s+rewards|whop|cpm|payout|budget)\b",
        " ",
        s,
        flags=re.IGNORECASE,
    )
    s = re.sub(r"^[|\-–—:\s]+|[|\-–—:\s]+$", "", s)
    return re.sub(r"\s{2,}", " ", s).strip()


def _sanitize_public_copy(text):
    s = str(text or "").strip()
    s = re.sub(r"[$€£]\s*\d[\d,\.]*\s*[kKmM]?\+?", " ", s)
    s = re.sub(r"\b(?:clipping\s+campaign|clipp|bounty\s+campaign)\b", " ", s, flags=re.IGNORECASE)
    s = re.sub(r"\s*[-–—:]\s*[-–—:]\s*", " — ", s)
    s = re.sub(r"^[|\-–—:\s]+", "", s)
    return re.sub(r"\s{2,}", " ", s).strip()


def _trim_at_word_boundary(text, max_len):
    text = re.sub(r"\s+", " ", (text or "").strip())
    if len(text) <= max_len:
        return text
    cut = text[: max_len + 1].rsplit(" ", 1)[0].strip()
    cut = re.sub(r"[\-–—,:;]+$", "", cut).strip()
    return cut if cut else text[:max_len].strip()


def extract_verbatim_caption_requirements(manifest):
    raw_text = str(manifest.get("full_instructions") or "") + "\n" + str(manifest.get("rules_schema", {}).get("owner_constraints") or "")
    norm_text = raw_text.replace("“", '"').replace("”", '"').replace("«", '"').replace("»", '"')

    required_tags = []
    required_exact_phrases = []
    one_of_groups = []
    verbatim_caption_block = ""

    lines = norm_text.splitlines()
    for idx, line in enumerate(lines):
        st = line.strip()
        low = st.lower()
        if not st:
            continue

        if re.search(r"(?:caption|description)\s+must\s+(?:include|contain|have)\b", low):
            for tg in re.findall(r"#[a-zA-Z0-9_éèêàùç]{2,30}", st):
                if tg.lower() not in {t.lower() for t in required_tags}:
                    required_tags.append(tg)
            for q in re.findall(r'"([^"]{2,220})"', st):
                q_clean = q.strip()
                if q_clean and q_clean not in required_exact_phrases:
                    required_exact_phrases.append(q_clean)

        if re.search(r"(?:caption|description)\s+must\s+(?:say|include)\s+one\s+of\b", low):
            block_slice = st
            if idx + 1 < len(lines) and '"' in lines[idx + 1] and "caption must" not in lines[idx + 1].lower():
                block_slice += " " + lines[idx + 1].strip()
            opts = [q.strip() for q in re.findall(r'"([^"]{4,220})"', block_slice) if q.strip()]
            if opts:
                one_of_groups.append(opts)
        elif re.search(r"(?:caption|description)\s+must\s+say\b", low):
            for q in re.findall(r'"([^"]{2,220})"', st):
                q_clean = q.strip()
                if q_clean and q_clean not in required_exact_phrases:
                    required_exact_phrases.append(q_clean)

        if any(k in low for k in ("utiliser une légende", "use caption", "required caption", "exact caption")):
            joined_next = " ".join(ln.strip() for ln in lines[idx : min(len(lines), idx + 8)])
            m_q = re.search(r'"([^"]{15,700})"', joined_next)
            if m_q:
                cand_blk = re.sub(r"\s+", " ", m_q.group(1)).strip()
                if len(cand_blk) > len(verbatim_caption_block):
                    verbatim_caption_block = cand_blk

    if required_tags or required_exact_phrases or one_of_groups or verbatim_caption_block:
        print(
            f"🛡️ [Compliance Monitor] Locked verbatim rules: "
            f"Tags={required_tags} | Exact={required_exact_phrases} | "
            f"OneOf={len(one_of_groups)} | Block={bool(verbatim_caption_block)}"
        )

    return {
        "required_tags": required_tags,
        "required_exact_phrases": required_exact_phrases,
        "one_of_groups": one_of_groups,
        "verbatim_caption_block": verbatim_caption_block,
    }


def _build_safe_youtube_title(raw_title, hook, clean_creator, campaign_name, required_hashtags, max_len=92):
    cleaned_raw = _sanitize_public_copy(raw_title)
    if (
        (not cleaned_raw)
        or ai_brain.is_meta_placeholder(cleaned_raw)
        or is_weak_generic_copy(cleaned_raw, campaign_name, clean_creator)
    ):
        hook_tc = hook.title()
        cleaned_raw = f"{clean_creator} — {hook_tc}" if clean_creator else hook_tc

    body_tokens = [tok for tok in cleaned_raw.split() if not tok.startswith(("#", "@"))]

    generic_tags = {"#viral", "#fyp", "#clips", "#reels", "#shorts", "#foryou"}
    priority_tags = [t for t in (required_hashtags or []) if t.startswith("#") and t.lower() not in generic_tags]
    final_tags = []
    for t in priority_tags + ["#shorts"]:
        tl = t.lower()
        if tl not in {x.lower() for x in final_tags}:
            final_tags.append(t)

    body = _sanitize_public_copy(" ".join(body_tokens))
    if not body or is_weak_generic_copy(body, campaign_name, clean_creator):
        hook_tc = hook.title()
        body = f"{clean_creator} — {hook_tc}" if clean_creator else hook_tc

    kept_tags = []
    for tag in final_tags:
        candidate_tail = " ".join(kept_tags + [tag])
        if len(candidate_tail) + 18 <= max_len:
            kept_tags.append(tag)

    tail = " ".join(kept_tags)
    avail_for_body = max_len - (len(tail) + 1 if tail else 0)
    safe_body = _trim_at_word_boundary(body, max(16, avail_for_body))
    return f"{safe_body} {tail}".strip() if tail else safe_body


def build_packaging(manifest, transcript_text, active_mode, blueprint=None):
    c_name = manifest["campaign_name"]
    raw_creator = manifest["creator_brand"] or c_name
    clean_creator = _sanitize_public_brand_name(raw_creator) or _sanitize_public_brand_name(c_name)
    rules = manifest.get("rules_schema", {})
    lang = rules.get("language", "en")
    target_platforms = rules.get("target_platforms", ["tiktok", "instagram", "youtube"])
    plat_mentions = rules.get("platform_mentions", {})
    default_mentions = rules.get("required_mentions", [])

    verbatim_req = extract_verbatim_caption_requirements(manifest)
    hashtags_list = list(
        dict.fromkeys(
            verbatim_req["required_tags"] + list(rules.get("required_hashtags", ["#viral", "#shorts"]))
        )
    )
    hashtags_str = " ".join(hashtags_list)

    tt_mentions = plat_mentions.get("tiktok") or default_mentions
    ig_mentions = plat_mentions.get("instagram") or default_mentions
    yt_mentions = plat_mentions.get("youtube") or default_mentions

    ai_plan = ai_brain.generate_packaging_stage3(manifest, transcript_text, active_mode) or {}
    hook = build_adaptive_hook_headline(
        ai_plan.get("hook_headline", ""),
        manifest=manifest,
        blueprint=blueprint,
        transcript_text=transcript_text,
        active_mode=active_mode,
        lang=lang,
    )

    if lang == "fr":
        default_comment = "Vous en pensez quoi ? Donnez votre avis en commentaire ! 👇"
    else:
        default_comment = "What do you think about this? Drop your take below! 👇"

    def format_platform_caption(raw_cap, specific_mentions, extra_tag):
        base = _sanitize_public_copy(raw_cap or "")
        if not base or ai_brain.is_meta_placeholder(base) or is_weak_generic_copy(base, c_name, clean_creator):
            lead = f"{clean_creator}: {hook.title()}" if clean_creator else hook.title()
            base = lead

        v_block = verbatim_req["verbatim_caption_block"]
        if v_block and v_block.lower() not in base.lower():
            base = f"{v_block}\n\n{base}".strip()

        for grp in verbatim_req["one_of_groups"]:
            if not any(opt.lower() in base.lower() for opt in grp):
                base = f"{grp[0]} {base}".strip()

        for req_p in verbatim_req["required_exact_phrases"]:
            if req_p.lower() not in base.lower():
                base = f"{base} {req_p}".strip()

        all_known_m = set(tt_mentions + ig_mentions + yt_mentions)
        for m_other in all_known_m:
            if m_other not in specific_mentions:
                base = re.sub(r"(?<!\w)" + re.escape(m_other) + r"(?!\w)", "", base, flags=re.IGNORECASE)
        for m_req in specific_mentions:
            if m_req.lower() not in base.lower():
                base += f" {m_req}"

        for tag in list(verbatim_req["required_tags"]) + list(hashtags_list) + [extra_tag]:
            if tag and tag.lower() not in base.lower():
                base += f" {tag}"

        seen_tags = set()
        out_lines = []
        for ln in base.splitlines():
            dedup_tokens = []
            for tok in ln.split():
                if tok.startswith("#"):
                    tl = tok.lower()
                    if tl in seen_tags:
                        continue
                    seen_tags.add(tl)
                dedup_tokens.append(tok)
            if dedup_tokens:
                out_lines.append(" ".join(dedup_tokens))
        return "\n".join(out_lines).strip()

    yt_title = _build_safe_youtube_title(
        ai_plan.get("youtube_title") or "",
        hook=hook,
        clean_creator=clean_creator,
        campaign_name=c_name,
        required_hashtags=hashtags_list,
        max_len=92,
    )

    pinned = _sanitize_public_copy(ai_plan.get("pinned_comment_bait") or "")
    if not pinned or ai_brain.is_meta_placeholder(pinned) or qa_utils.contains_placeholder_text(pinned):
        pinned = default_comment

    rules_blob = "\n".join(
        [
            str(rules.get("owner_constraints") or ""),
            str(manifest.get("full_instructions") or "")[:4000],
        ]
    )
    directives = qa_utils.extract_caption_rule_directives(rules_blob, campaign_name=c_name, creator_brand=clean_creator)
    fallback_body = f"{clean_creator}: {hook.title()}" if clean_creator else hook.title()

    tt_cap_raw = format_platform_caption(ai_plan.get("tiktok_caption"), tt_mentions, "#fyp")
    ig_cap_raw = format_platform_caption(ai_plan.get("instagram_caption"), ig_mentions, "#reels")
    yt_desc_raw = format_platform_caption(ai_plan.get("youtube_description"), yt_mentions, "#shorts")

    yt_title, rep_yt_t = qa_utils.verify_and_fix_platform_copy(
        yt_title, "youtube_title", directives, yt_mentions, hashtags_list + ["#shorts"], fallback_body=fallback_body, max_len=95
    )
    tt_cap, rep_tt = qa_utils.verify_and_fix_platform_copy(
        tt_cap_raw, "tiktok", directives, tt_mentions, hashtags_list + ["#fyp"], fallback_body=fallback_body, max_len=148
    )
    ig_cap, rep_ig = qa_utils.verify_and_fix_platform_copy(
        ig_cap_raw, "instagram", directives, ig_mentions, hashtags_list + ["#reels"], fallback_body=fallback_body
    )
    yt_desc, rep_yt_d = qa_utils.verify_and_fix_platform_copy(
        yt_desc_raw, "youtube", directives, yt_mentions, hashtags_list + ["#shorts"], fallback_body=fallback_body
    )

    qa_report = {
        "forbid_all_mentions": directives["forbid_all_mentions"],
        "require_mention_first_line": directives["require_mention_first_line"],
        "youtube_title": rep_yt_t,
        "tiktok_caption": rep_tt,
        "instagram_caption": rep_ig,
        "youtube_description": rep_yt_d,
        "all_passed": all(r["passed"] for r in (rep_yt_t, rep_tt, rep_ig, rep_yt_d)),
    }
    print(
        f"🛡️ [Caption QA Verifier] Passed={qa_report['all_passed']} | "
        f"NoTags={directives['forbid_all_mentions']} | FirstLineTag={directives['require_mention_first_line']} | "
        f"StrippedTT={rep_tt['stripped_mentions']}"
    )

    effective_mentions_summary = (
        "NONE (forbidden by campaign rule)"
        if directives["forbid_all_mentions"]
        else f"TikTok: {' '.join(tt_mentions)} | IG/YT: {' '.join(ig_mentions)}"
    )

    return {
        "hook_headline": hook,
        "target_platforms": target_platforms,
        "pinned_comment_bait": pinned,
        "youtube_title": yt_title,
        "tiktok_caption": tt_cap,
        "instagram_caption": ig_cap,
        "youtube_description": yt_desc,
        "mentions_summary": effective_mentions_summary,
        "hashtags_list": hashtags_list,
        "hashtags_str": hashtags_str,
        "qa_verification": qa_report,
    }


def _load_bold_overlay_font(size_px):
    font_candidates = (
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/freefont/FreeSansBold.ttf",
        "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
    )
    for fp in font_candidates:
        if os.path.exists(fp):
            try:
                return ImageFont.truetype(fp, size=int(size_px))
            except Exception:
                continue
    return ImageFont.load_default()


def _wrap_headline_for_width(draw, text, font, max_width_px, stroke_w=4):
    words = [w for w in str(text or "").strip().split() if w]
    if not words:
        return []
    lines = []
    cur = words[0]
    for w in words[1:]:
        cand = f"{cur} {w}"
        bbox = draw.textbbox((0, 0), cand, font=font, stroke_width=stroke_w)
        if (bbox[2] - bbox[0]) <= max_width_px:
            cur = cand
        else:
            lines.append(cur)
            cur = w
    lines.append(cur)
    return lines


def render_hook_overlay(hook_headline, top_px=165):
    """Render a crisp 1080x1920 transparent gaming hook overlay PNG via Pillow (no Chromium)."""
    overlay_png = os.path.join(WORK_DIR, "overlay.png")
    os.makedirs(WORK_DIR, exist_ok=True)
    canvas = Image.new("RGBA", (1080, 1920), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)

    clean_text = re.sub(r"\s+", " ", str(hook_headline or "").strip())
    if not clean_text:
        canvas.save(overlay_png, "PNG")
        return overlay_png

    max_text_w = 840
    stroke_w = 4
    chosen_font = _load_bold_overlay_font(46)
    lines = _wrap_headline_for_width(draw, clean_text, chosen_font, max_text_w, stroke_w=stroke_w)
    for fsize in (42, 38, 34):
        if len(lines) <= 2:
            break
        chosen_font = _load_bold_overlay_font(fsize)
        lines = _wrap_headline_for_width(draw, clean_text, chosen_font, max_text_w, stroke_w=stroke_w)
    lines = lines[:3]

    line_metrics = []
    max_line_w = 0
    total_text_h = 0
    line_gap = 10
    for ln in lines:
        bbox = draw.textbbox((0, 0), ln, font=chosen_font, stroke_width=stroke_w)
        lw = max(1, bbox[2] - bbox[0])
        lh = max(1, bbox[3] - bbox[1])
        line_metrics.append((ln, lw, lh, bbox[1]))
        max_line_w = max(max_line_w, lw)
        total_text_h += lh
    total_text_h += line_gap * max(0, len(lines) - 1)

    pad_x, pad_y = 34, 20
    box_w = min(960, max_line_w + pad_x * 2)
    box_h = total_text_h + pad_y * 2
    x0 = (1080 - box_w) // 2
    y0 = max(24, min(1920 - box_h - 24, int(top_px)))
    x1 = x0 + box_w
    y1 = y0 + box_h

    # Soft blurred drop shadow layer
    shadow_layer = Image.new("RGBA", (1080, 1920), (0, 0, 0, 0))
    sh_draw = ImageDraw.Draw(shadow_layer)
    sh_draw.rounded_rectangle([x0 + 4, y0 + 8, x1 + 4, y1 + 8], radius=20, fill=(0, 0, 0, 175))
    shadow_layer = shadow_layer.filter(ImageFilter.GaussianBlur(radius=10))
    canvas = Image.alpha_composite(canvas, shadow_layer)

    # Dark gaming pill with subtle cyan border
    card_layer = Image.new("RGBA", (1080, 1920), (0, 0, 0, 0))
    c_draw = ImageDraw.Draw(card_layer)
    c_draw.rounded_rectangle(
        [x0, y0, x1, y1],
        radius=20,
        fill=(10, 14, 22, 192),
        outline=(0, 229, 255, 210),
        width=3,
    )
    canvas = Image.alpha_composite(canvas, card_layer)

    # Text shadow + bold white text with dark outline stroke
    t_shadow = Image.new("RGBA", (1080, 1920), (0, 0, 0, 0))
    ts_draw = ImageDraw.Draw(t_shadow)
    t_draw = ImageDraw.Draw(canvas)
    cur_y = y0 + pad_y
    for ln, lw, lh, top_off in line_metrics:
        tx = (1080 - lw) // 2
        ty = cur_y - top_off
        ts_draw.text((tx + 2, ty + 4), ln, font=chosen_font, fill=(0, 0, 0, 220), stroke_width=stroke_w + 1, stroke_fill=(0, 0, 0, 220))
        cur_y += lh + line_gap
    t_shadow = t_shadow.filter(ImageFilter.GaussianBlur(radius=3))
    canvas = Image.alpha_composite(canvas, t_shadow)

    t_draw = ImageDraw.Draw(canvas)
    cur_y = y0 + pad_y
    for ln, lw, lh, top_off in line_metrics:
        tx = (1080 - lw) // 2
        ty = cur_y - top_off
        t_draw.text((tx, ty), ln, font=chosen_font, fill=(255, 255, 255, 255), stroke_width=stroke_w, stroke_fill=(0, 0, 0, 245))
        cur_y += lh + line_gap

    canvas.save(overlay_png, "PNG")
    return overlay_png


def format_ass_cs(total_cs):
    total_cs = max(0, int(total_cs))
    h = total_cs // 360000
    m = (total_cs % 360000) // 6000
    s = (total_cs % 6000) // 100
    cs = total_cs % 100
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def build_active_word_ass(words, ass_path, layout_mode="full_screen", max_dur=None):
    if not words:
        return None

    clean_words = []
    for w in sorted(words, key=lambda x: (float(x["start"]), float(x["end"]))):
        tok = str(w.get("word") or "").strip()
        if not tok:
            continue
        st = max(0.0, float(w["start"]))
        en = max(st + 0.04, float(w["end"]))
        if max_dur is not None:
            if st >= max_dur - 0.05:
                continue
            en = min(en, max_dur - 0.02)
        if clean_words and st < clean_words[-1]["start"]:
            st = clean_words[-1]["start"]
            en = max(st + 0.04, en)
        clean_words.append({"word": tok, "start": st, "end": en})

    if not clean_words:
        return None

    active_col = "&H0000FFFF&"
    if layout_mode == "split_screen":
        margin_v, font_size = 1000, 62
    elif layout_mode == "split_clean_bg":
        margin_v, font_size = 900, 62
    elif layout_mode == "contain_blur_bg":
        margin_v, font_size = 380, 66
    else:
        margin_v, font_size = 440, 68

    header = [
        "[Script Info]", "ScriptType: v4.00+", "PlayResX: 1080", "PlayResY: 1920", "WrapStyle: 2", "ScaledBorderAndShadow: yes", "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        f"Style: OpusPop,Liberation Sans,{font_size},&H00FFFFFF,&H0000FFFF,&H00000000,&H90000000,-1,0,0,0,100,100,1,0,1,8,4,2,65,65,{margin_v},1", "",
        "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]

    chunks, cur_chunk, cur_chars = [], [], 0
    for w in clean_words:
        w_len = len(w["word"])
        silence_gap = (w["start"] - cur_chunk[-1]["end"]) if cur_chunk else 0.0
        prev_ended_sent = bool(cur_chunk) and cur_chunk[-1]["word"].endswith((".", "!", "?"))
        if cur_chunk and (prev_ended_sent or silence_gap > 0.42 or cur_chars + 1 + w_len > 16 or len(cur_chunk) >= 3):
            chunks.append(cur_chunk)
            cur_chunk, cur_chars = [w], w_len
        else:
            cur_chunk.append(w)
            cur_chars += w_len + (1 if cur_chars > 0 else 0)
    if cur_chunk:
        chunks.append(cur_chunk)

    raw_events = []
    for c_idx, chunk in enumerate(chunks):
        next_chunk_start = chunks[c_idx + 1][0]["start"] if (c_idx + 1) < len(chunks) else None
        for active_idx, active_w in enumerate(chunk):
            st_sec = active_w["start"]
            if active_idx + 1 < len(chunk):
                et_sec = chunk[active_idx + 1]["start"]
            else:
                et_sec = active_w["end"] + 0.14
                if next_chunk_start is not None:
                    et_sec = min(et_sec, next_chunk_start)
                if max_dur is not None:
                    et_sec = min(et_sec, max_dur - 0.02)

            st_cs = round(st_sec * 100)
            et_cs = round(et_sec * 100)
            parts = [
                f"{{\\c{active_col}}}{w_item['word']}{{\\c&H00FFFFFF&}}" if i == active_idx else w_item["word"]
                for i, w_item in enumerate(chunk)
            ]
            raw_events.append([st_cs, et_cs, " ".join(parts)])

    events = []
    last_end_cs = 0
    for i, (st_cs, et_cs, line_txt) in enumerate(raw_events):
        st_cs = max(st_cs, last_end_cs)
        if i + 1 < len(raw_events):
            et_cs = min(et_cs, raw_events[i + 1][0])
        if et_cs - st_cs < 3:
            continue
        last_end_cs = et_cs
        st_str = format_ass_cs(st_cs)
        et_str = format_ass_cs(et_cs)
        events.append(
            f"Dialogue: 1,{st_str},{et_str},OpusPop,,0,0,0,,{{\\fscx105\\fscy105\\t(0,65,\\fscx100\\fscy100)}}{line_txt}"
        )

    if not events:
        return None

    with open(ass_path, "w", encoding="utf-8") as f:
        f.write("\n".join(header + events) + "\n")
    return ass_path


def write_promo_kit(
    promo_txt,
    manifest,
    ai_plan,
    final_dur,
    transcript_str,
    active_mode,
    layout_mode,
    native_subs,
    use_hook,
    blueprint,
    auto_corrected,
    applied_overlays=None,
    campaign_audio_used="",
):
    c_name = manifest["campaign_name"]
    creator = manifest["creator_brand"] or c_name
    payout = manifest.get("payout_rate", "$2.00 / 1K Views")
    plats = [p.upper() for p in ai_plan["target_platforms"]]
    constraints = manifest.get("rules_schema", {}).get("owner_constraints", "")
    cflags = manifest.get("compliance_flags") or manifest.get("rules_schema", {}).get("compliance_flags") or {}
    audience_note, bio_note = detect_campaign_alerts(manifest)
    sub_note = "NATIVE SOURCE CAPTIONS KEPT (NO OVERLAP)" if native_subs else "GENERATED ACTIVE CAPTIONS (ZERO-OVERLAP)"
    hook_note = "SLEEK 2.8s INTRO TITLE (AUTO-FADE)" if use_hook else "CLEAN FRAME (NO OVERLAY)"
    corr_note = "YES (AUTO-FIXED BLUR/CROP BEFORE EXPORT)" if auto_corrected else "PASSED FIRST TRY"
    ov_note = ", ".join(applied_overlays) if applied_overlays else "NONE (CLEAN VIDEO)"
    join_links = cflags.get("requires_community_join") or []

    sections = [
        "================================================================================",
        f"💰 READY-TO-PUBLISH CAMPAIGN KIT — {c_name}",
        "================================================================================",
        f"💵 PAYOUT RATE        : {payout}",
        f"🌍 AUDIENCE RULE      : {audience_note}",
        f"🔗 BIO LINK CHECK     : {bio_note}",
        f"🏷️ BRAND OVERLAYS     : {ov_note}",
        f"🎵 CAMPAIGN AUDIO     : {campaign_audio_used or 'ORIGINAL CLIP AUDIO'}",
        f"👤 CREATOR / BRAND    : {creator}",
        f"🧠 ARCHETYPE / ANGLE  : {blueprint.get('archetype')} / {blueprint.get('framing_angle_mode')}",
        f"🎬 MODE / LAYOUT      : {active_mode.upper()} ({layout_mode.upper()})",
        f"🔍 PRE-RENDER SCANNER : {corr_note}",
        f"📝 SUBTITLES          : {sub_note}",
        f"✨ INTRO TITLE        : {hook_note}",
        f"📱 ALLOWED PLATFORMS  : {', '.join(plats)}",
        f"⏱️ DURATION           : {final_dur:.1f}s (1080x1920 9:16 HD)",
        f"🎯 HOOK / ANGLE       : {ai_plan['hook_headline']}",
        f"🏷️ PLATFORM MENTIONS  : {ai_plan['mentions_summary']} | {ai_plan['hashtags_str']}",
        f"⚠️ OWNER RULES        : {constraints or 'Standard compliance'}",
    ]
    if join_links:
        sections.append(f"🚪 COMMUNITY JOIN REQ : {', '.join(join_links)}")
    if cflags.get("requires_analytics_proof"):
        sections.append("📊 PAYOUT PROOF       : Screen recording of video analytics required at min views.")
    sections.extend(
        [
            "================================================================================",
            "",
            "💬 FIRST INTERACTIVE COMMENT (BOOSTS RETENTION & REPLIES):",
            ai_plan["pinned_comment_bait"],
            "",
        ]
    )
    if "tiktok" in ai_plan["target_platforms"]:
        sections.extend(["--- 🎵 TIKTOK CAPTION ---", ai_plan["tiktok_caption"], ""])
    if "instagram" in ai_plan["target_platforms"]:
        sections.extend(["--- 📸 INSTAGRAM REELS CAPTION ---", ai_plan["instagram_caption"], ""])
    if "youtube" in ai_plan["target_platforms"]:
        sections.extend(
            [
                "--- ▶️ YOUTUBE SHORTS TITLE ---",
                ai_plan["youtube_title"],
                "",
                "--- ▶️ YOUTUBE SHORTS DESCRIPTION ---",
                ai_plan["youtube_description"],
                "",
            ]
        )
    sections.extend(["=== 📝 VERIFIED TRANSCRIPT ===", transcript_str or "[Visual/Action Clip]"])
    with open(promo_txt, "w", encoding="utf-8") as f:
        f.write("\n".join(sections) + "\n")


def write_stage4_metadata(
    meta_path,
    final_mp4,
    promo_txt,
    manifest,
    ai_plan,
    final_dur,
    active_mode,
    layout_mode,
    blueprint,
    auto_corrected,
    transcript_str="",
    applied_overlays=None,
    campaign_audio_used="",
    clip_phash_sig=None,
    transcript_fp="",
):
    rules_schema = manifest.get("rules_schema", {})
    payload = {
        "video_file": os.path.basename(final_mp4),
        "promo_kit_file": os.path.basename(promo_txt),
        "campaign_name": manifest.get("campaign_name", ""),
        "creator_brand": manifest.get("creator_brand", ""),
        "payout_rate": manifest.get("payout_rate", ""),
        "campaign_page_url": manifest.get("campaign_page_url", ""),
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "target_youtube_channel": TARGET_YOUTUBE_CHANNEL,
        "target_tiktok_channel": TARGET_TIKTOK_CHANNEL,
        "archetype": blueprint.get("archetype", ""),
        "framing_angle_mode": blueprint.get("framing_angle_mode", ""),
        "active_mode": active_mode,
        "layout_mode": layout_mode,
        "auto_corrected_pre_render": bool(auto_corrected),
        "duration_sec": round(float(final_dur), 2),
        "target_platforms": ai_plan["target_platforms"],
        "youtube_title": ai_plan["youtube_title"],
        "youtube_description": ai_plan["youtube_description"],
        "tiktok_caption": ai_plan["tiktok_caption"],
        "instagram_caption": ai_plan["instagram_caption"],
        "pinned_comment_bait": ai_plan["pinned_comment_bait"],
        "required_hashtags": ai_plan["hashtags_list"],
        "applied_overlays": list(applied_overlays or []),
        "campaign_audio_used": campaign_audio_used,
        "clip_phash_signature": list(clip_phash_sig or []),
        "transcript_fingerprint": transcript_fp or qa_utils.normalize_transcript_fingerprint(transcript_str),
        "caption_qa": ai_plan.get("qa_verification") or {},
        "compliance_flags": manifest.get("compliance_flags") or rules_schema.get("compliance_flags") or {},
        "owner_rules": str(rules_schema.get("owner_constraints") or "")[:500],
        "transcript_summary": str(transcript_str or "")[:400],
        "qa_passed": True,
    }
    with open(meta_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)


def master_audio_loudnorm(input_wav, output_wav, dur, fade_out_d=0.16, target_i=-14.0, target_tp=-1.5, target_lra=11.0):
    """Apply two-pass EBU R128 loudness normalization (-14 LUFS, -1.5 dBTP), falling back to single-pass."""
    fade_st = max(0.0, float(dur) - float(fade_out_d))
    fades = f"afade=t=in:st=0:d=0.025,afade=t=out:st={fade_st:.2f}:d={float(fade_out_d):.2f}"
    pass1_filter = f"loudnorm=I={target_i:.1f}:TP={target_tp:.1f}:LRA={target_lra:.1f}:print_format=json"

    stats = None
    try:
        res1 = run_cmd(
            ["ffmpeg", "-y", "-i", input_wav, "-t", f"{dur:.2f}", "-af", pass1_filter, "-f", "null", "-"],
            check=False,
            timeout=60,
        )
        stderr_txt = (res1.stderr or "") + "\n" + (res1.stdout or "")
        m_json = re.search(r"\{\s*\"input_i\".*?\}", stderr_txt, flags=re.DOTALL)
        if m_json:
            cand = json.loads(m_json.group(0))
            in_i = str(cand.get("input_i", "")).strip().lower()
            if in_i and "inf" not in in_i and "nan" not in in_i:
                stats = cand
    except Exception:
        stats = None

    if stats:
        pass2_ln = (
            f"loudnorm=I={target_i:.1f}:TP={target_tp:.1f}:LRA={target_lra:.1f}:"
            f"measured_I={stats['input_i']}:measured_TP={stats['input_tp']}:"
            f"measured_LRA={stats['input_lra']}:measured_thresh={stats['input_thresh']}:"
            f"offset={stats['target_offset']}:linear=true:print_format=summary"
        )
        mode_lbl = "two-pass linear"
    else:
        pass2_ln = f"loudnorm=I={target_i:.1f}:TP={target_tp:.1f}:LRA={target_lra:.1f}"
        mode_lbl = "single-pass fallback"

    print(f"🔊 [Audio Mastering] EBU R128 loudnorm ({mode_lbl}) -> {target_i:.1f} LUFS / {target_tp:.1f} dBTP.")
    run_cmd(
        [
            "ffmpeg", "-y", "-i", input_wav, "-t", f"{dur:.2f}",
            "-af", f"{pass2_ln},{fades}",
            "-ar", "44100", "-ac", "2", output_wav,
        ],
        check=True,
        timeout=75,
    )
    return mode_lbl


def render_candidate_clip(
    cand,
    manifest,
    blueprint,
    silent_bg_path,
    min_d,
    eval_max_d,
    hard_max_ceiling,
    require_focus,
    must_edit_cut,
    prod_kws,
    base_out,
):
    best_clip = cand["clip"]
    clip_prof = cand.get("clip_profile", {})
    words_timed = list(cand["words"])
    transcript_str = cand["transcript"]
    active_mode = cand["mode"]
    rules_schema = manifest.get("rules_schema", {})
    archetype = blueprint.get("archetype", "GENERAL_CREATOR_CLIPS")

    if must_edit_cut:
        best_clip, words_timed = apply_jump_cut_editing(best_clip, words_timed, min_d, eval_max_d, archetype=archetype)
        best_clip, words_timed = prepend_visual_hook_teaser(
            best_clip, words_timed, hard_max_ceiling, prod_kws=prod_kws, archetype=archetype
        )

    ai_plan = build_packaging(manifest, transcript_str, active_mode, blueprint=blueprint)
    clip_dur = get_duration(best_clip)
    dur = min(hard_max_ceiling, max(min(min_d, clip_dur - 0.04), clip_dur - 0.04))

    overlays = resolve_campaign_overlays(manifest)
    camp_audio_info = overlays.get("campaign_audio")
    campaign_audio_used = ""

    pre_master_wav = os.path.join(WORK_DIR, "pre_master.wav")
    master_wav = os.path.join(WORK_DIR, "master.wav")
    fade_out_d = 0.25 if archetype == "MUSIC_AUDIO_PROMO" else 0.16
    clip_has_audio = has_audio_stream(best_clip)

    if camp_audio_info and os.path.exists(camp_audio_info["path"]):
        ca_path = camp_audio_info["path"]
        campaign_audio_used = camp_audio_info["label"]
        if clip_has_audio:
            v_clip, v_track = ("0.22", "0.95") if archetype == "MUSIC_AUDIO_PROMO" else ("1.00", "0.12")
            fc_a = (
                f"[0:a]volume={v_clip}[a0];"
                f"[1:a]volume={v_track}[a1];"
                f"[a0][a1]amix=inputs=2:duration=first:dropout_transition=2[aout]"
            )
            print(f"🎵 [Audio Mixer] Blending campaign audio '{campaign_audio_used}' (clip={v_clip}, track={v_track}).")
            run_cmd(
                [
                    "ffmpeg", "-y", "-i", best_clip, "-stream_loop", "-1", "-i", ca_path,
                    "-t", f"{dur:.2f}", "-filter_complex", fc_a, "-map", "[aout]",
                    "-ar", "48000", "-ac", "2", pre_master_wav,
                ],
                check=True,
                timeout=75,
            )
        else:
            print(f"🎵 [Audio Track] Using campaign audio '{campaign_audio_used}' for silent primary clip.")
            run_cmd(
                [
                    "ffmpeg", "-y", "-stream_loop", "-1", "-i", ca_path,
                    "-vn", "-t", f"{dur:.2f}", "-ar", "48000", "-ac", "2", pre_master_wav,
                ],
                check=True,
                timeout=65,
            )
        master_audio_loudnorm(pre_master_wav, master_wav, dur, fade_out_d=fade_out_d)
    elif clip_has_audio:
        run_cmd(
            ["ffmpeg", "-y", "-i", best_clip, "-vn", "-t", f"{dur:.2f}", "-ar", "48000", "-ac", "2", pre_master_wav],
            check=True,
            timeout=65,
        )
        master_audio_loudnorm(pre_master_wav, master_wav, dur, fade_out_d=fade_out_d)
    else:
        run_cmd(["ffmpeg", "-y", "-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=44100", "-t", f"{dur:.2f}", master_wav], check=True, timeout=30)

    framed_v, final_dur, layout_mode, auto_corrected = build_vertical_track_with_scanner(
        best_clip,
        dur,
        active_mode,
        blueprint=blueprint,
        clip_profile=clip_prof,
        silent_bg_path=silent_bg_path,
        require_creator_focus=require_focus,
        must_edit_cut=must_edit_cut,
    )
    if not framed_v:
        return None

    sub_policy = blueprint.get("subtitle_policy", "CLEAN_AUTO_CAPTIONS_AVOID_DOUBLE_SUBS")
    has_native_subs = bool(clip_prof.get("has_burned_subtitles", False)) or detect_burned_in_subtitles(best_clip, words_timed)

    if sub_policy == "NO_CAPTIONS_ALLOWED":
        print("🛡️ [Subtitle Policy] Disabled per explicit campaign rule (NO_CAPTIONS_ALLOWED).")
        ass_p = None
    elif archetype == "MUSIC_AUDIO_PROMO" and sub_policy != "MANDATORY_CLEAN_CAPTIONS":
        print("🎵 [Subtitle Policy] Skipped auto speech captions for Music Promo campaign.")
        ass_p = None
    elif has_native_subs and sub_policy != "MANDATORY_CLEAN_CAPTIONS":
        print("🛡️ [Subtitle Guard] Skipping duplicate ASS subtitles because native captions already exist.")
        ass_p = None
    else:
        ass_p = (
            build_active_word_ass(words_timed, os.path.join(WORK_DIR, "subs.ass"), layout_mode=layout_mode, max_dur=final_dur)
            if words_timed
            else None
        )

    banner_png, ban_w, ban_h = (None, 0, 0)
    if overlays["banner"]:
        banner_png, ban_w, ban_h = prepare_clean_overlay_png(overlays["banner"]["path"], "clean_banner.png")

    logo_png, logo_w, logo_h = (None, 0, 0)
    if overlays["logo"]:
        logo_png, logo_w, logo_h = prepare_clean_overlay_png(overlays["logo"]["path"], "clean_logo.png")

    anim_ov = overlays["animated"] if (not banner_png and overlays["animated"]) else None
    has_top_banner = bool(banner_png or anim_ov)

    use_hook, hook_top_px = resolve_title_overlay_policy(
        manifest, layout_mode, active_mode, framed_v, blueprint=blueprint, has_top_banner=has_top_banner
    )
    ov_png = render_hook_overlay(ai_plan["hook_headline"], top_px=hook_top_px) if use_hook else None

    cta_rel = manifest.get("cta_overlay", "")
    cta_path = os.path.join(POOL_DIR, cta_rel) if cta_rel else ""
    has_cta = bool(cta_path and os.path.exists(cta_path))

    final_mp4 = os.path.join(OUTPUT_DIR, f"{base_out}.mp4")
    promo_txt = os.path.join(OUTPUT_DIR, f"{base_out}_Promo_Kit.txt")
    meta_json = os.path.join(OUTPUT_DIR, f"{base_out}_meta.json")

    cmd = ["ffmpeg", "-y", "-i", framed_v]
    cur_idx = 1
    filter_parts = []
    cur_label = "[0:v]"
    applied_overlays = []

    if ov_png and os.path.exists(ov_png):
        cmd.extend(["-loop", "1", "-t", "2.85", "-r", "30", "-i", ov_png])
        filter_parts.append(
            f"[{cur_idx}:v]format=rgba,"
            f"fade=t=in:st=0:d=0.18:alpha=1,"
            f"fade=t=out:st=2.45:d=0.35:alpha=1[ov_f];"
            f"{cur_label}[ov_f]overlay=0:0:eof_action=pass[v_hook]"
        )
        cur_label = "[v_hook]"
        cur_idx += 1

    # دمج البانر الشفاف العريض كإطار ثابت واحد متكرر (سريع جداً بدون إعادة تحجيم لكل إطار)
    if banner_png and ban_w > 0 and ban_h > 0:
        sw, sh, ox, oy = compute_safe_banner_geometry(ban_w, ban_h, layout_mode)
        print(f"🏷️ [Banner Engine] Compositing '{overlays['banner']['label']}' at ({ox},{oy}) size={sw}x{sh} (layout={layout_mode}).")
        cmd.extend(["-i", banner_png])
        filter_parts.append(
            f"[{cur_idx}:v]format=rgba,scale={sw}:{sh}:flags=lanczos[ban_s];"
            f"{cur_label}[ban_s]overlay={ox}:{oy}:eof_action=repeat[v_ban]"
        )
        cur_label = "[v_ban]"
        cur_idx += 1
        applied_overlays.append(f"BANNER:{overlays['banner']['label']}")

    elif anim_ov and os.path.exists(anim_ov["path"]):
        aw, ah = get_video_dimensions(anim_ov["path"])
        sw, sh, ox, oy = compute_safe_banner_geometry(aw or 640, ah or 160, layout_mode)
        bg_type = anim_ov.get("bg_type", "alpha_video")
        print(f"✨ [Animated Overlay] Compositing '{anim_ov['label']}' ({bg_type}) at ({ox},{oy}) size={sw}x{sh}.")
        if anim_ov["path"].lower().endswith(".gif"):
            cmd.extend(["-ignore_loop", "0", "-i", anim_ov["path"]])
        else:
            cmd.extend(["-stream_loop", "-1", "-i", anim_ov["path"]])
        if bg_type == "green_screen":
            filter_parts.append(
                f"[{cur_idx}:v]scale={sw}:{sh}:flags=lanczos,colorkey=0x00FF00:0.28:0.12[anim_s];"
                f"{cur_label}[anim_s]overlay={ox}:{oy}:shortest=1[v_anim]"
            )
        else:
            filter_parts.append(
                f"[{cur_idx}:v]format=rgba,scale={sw}:{sh}:flags=lanczos[anim_s];"
                f"{cur_label}[anim_s]overlay={ox}:{oy}:shortest=1[v_anim]"
            )
        cur_label = "[v_anim]"
        cur_idx += 1
        applied_overlays.append(f"ANIMATED:{anim_ov['label']}")

    if logo_png and logo_w > 0 and logo_h > 0:
        l_scale = min(160.0 / float(logo_w), 160.0 / float(logo_h))
        lw = max(2, round(logo_w * l_scale) // 2 * 2)
        lh = max(2, round(logo_h * l_scale) // 2 * 2)
        lox = 48
        loy = 265 if (use_hook and layout_mode == "full_screen") else 138
        print(f"🔖 [Logo Engine] Compositing '{overlays['logo']['label']}' at ({lox},{loy}) size={lw}x{lh}.")
        cmd.extend(["-i", logo_png])
        filter_parts.append(
            f"[{cur_idx}:v]format=rgba,scale={lw}:{lh}:flags=lanczos[logo_s];"
            f"{cur_label}[logo_s]overlay={lox}:{loy}:eof_action=repeat[v_logo]"
        )
        cur_label = "[v_logo]"
        cur_idx += 1
        applied_overlays.append(f"LOGO:{overlays['logo']['label']}")

    if has_cta:
        cmd.extend(["-stream_loop", "-1", "-i", cta_path])
        filter_parts.append(
            f"[{cur_idx}:v]scale=1080:1920:force_original_aspect_ratio=decrease,"
            f"pad=1080:1920:(ow-iw)/2:(oh-ih)/2:black,colorkey=0x000000:0.12:0.08[cta_k];"
            f"{cur_label}[cta_k]overlay=0:0:shortest=1[v_cta]"
        )
        cur_label = "[v_cta]"
        cur_idx += 1
        applied_overlays.append("CTA:cta_overlay.mp4")

    audio_idx = cur_idx
    cmd.extend(["-i", master_wav])

    tail_ops = []
    if ass_p and os.path.exists(ass_p):
        tail_ops.append(f"ass={ass_p}")
    if not bool(rules_schema.get("no_third_party_branding", False)):
        tail_ops.append(f"drawbox=x=0:y=0:w='iw*(t/{final_dur:.2f})':h=5:color=0x00E5FF@0.75:t=fill")

    if tail_ops:
        filter_parts.append(f"{cur_label}{','.join(tail_ops)}[v_out]")
        final_v_map = "[v_out]"
    else:
        final_v_map = cur_label if filter_parts else "0:v"

    if filter_parts:
        cmd.extend(["-filter_complex", ";".join(filter_parts)])

    cmd.extend(
        [
            "-map", final_v_map, "-map", f"{audio_idx}:a:0",
            "-t", f"{final_dur:.2f}",
            "-c:v", "libx264", "-preset", "superfast", "-crf", "18",
            "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart",
            final_mp4,
        ]
    )
    run_cmd(cmd, check=True, timeout=240)

    if not verify_video_qa_gate(
        final_mp4,
        layout_mode=layout_mode,
        blueprint=blueprint,
        min_dur=min_d,
        max_dur=hard_max_ceiling,
    ):
        if os.path.exists(final_mp4):
            os.remove(final_mp4)
        return None

    clip_phash_sig = qa_utils.compute_video_phash_signature(final_mp4)
    transcript_fp = qa_utils.normalize_transcript_fingerprint(transcript_str)
    is_dup, dup_reason = qa_utils.find_duplicate_in_history(clip_phash_sig, transcript_fp, load_dedup_history())
    if is_dup:
        print(f"♻️ [Dedup Guard] Blocked duplicate clip ({dup_reason}) -> removing rendered output.")
        if os.path.exists(final_mp4):
            os.remove(final_mp4)
        return None

    write_promo_kit(
        promo_txt, manifest, ai_plan, final_dur, transcript_str,
        active_mode, layout_mode, has_native_subs, use_hook, blueprint, auto_corrected,
        applied_overlays=applied_overlays, campaign_audio_used=campaign_audio_used,
    )
    write_stage4_metadata(
        meta_json, final_mp4, promo_txt, manifest, ai_plan,
        final_dur, active_mode, layout_mode, blueprint, auto_corrected,
        transcript_str=transcript_str, applied_overlays=applied_overlays, campaign_audio_used=campaign_audio_used,
        clip_phash_sig=clip_phash_sig, transcript_fp=transcript_fp,
    )
    return {
        "mp4": final_mp4,
        "promo": promo_txt,
        "meta": meta_json,
        "active_mode": active_mode,
        "layout_mode": layout_mode,
        "native_subs": has_native_subs,
        "use_hook": use_hook,
        "auto_corrected": auto_corrected,
        "applied_overlays": applied_overlays,
        "dur": final_dur,
    }


def main():
    print(f"🚀 [Stage 3] Gaming-Only AI Video Studio + Universal Overlay Engine (Brain: {ai_brain.get_active_ai_backend()})...")
    manifest_path = os.path.join(POOL_DIR, "manifest.json")
    if not os.path.exists(manifest_path):
        print("❌ No manifest.json found in Harvested_Pool/. Run Stage 2 first.")
        sys.exit(1)

    clean_work_dir()
    prune_expired_queue_items(max_age_hours=72)

    with open(manifest_path, "r", encoding="utf-8") as f:
        manifest = json.load(f)

    camp_clean, bad_brand = is_campaign_ethically_clean(manifest)
    if not camp_clean:
        print(f"🚫 [Ethical Guard] Campaign blocked due to prohibited platform/theme ('{bad_brand}').")
        sys.exit(1)

    if not is_gaming_manifest(manifest):
        print(f"🎮🚫 [Gaming-Only Guard] Blocked non-gaming manifest '{manifest.get('campaign_name', '')}' (channel protected).")
        sys.exit(0)

    manifest_primary = manifest.get("pool_videos") or []
    pool_videos = [
        os.path.join(POOL_DIR, fn) for fn in manifest_primary
        if os.path.exists(os.path.join(POOL_DIR, fn))
    ]
    if not pool_videos:
        pool_videos = sorted(
            p for p in glob.glob(os.path.join(POOL_DIR, "*.mp4"))
            if os.path.basename(p) != "cta_overlay.mp4"
            and not os.path.basename(p).startswith(("bg_silent_", "anim_overlay_"))
        )
    if not pool_videos:
        print("❌ No primary pool videos found in Harvested_Pool/.")
        sys.exit(1)

    bg_list = manifest.get("background_videos") or []
    silent_bg_path = ""
    for bfn in bg_list:
        cand_bg = os.path.join(POOL_DIR, bfn)
        if os.path.exists(cand_bg):
            silent_bg_path = cand_bg
            break

    c_name = manifest["campaign_name"]
    rules_schema = manifest.get("rules_schema", {})
    blueprint = resolve_production_blueprint(manifest)
    lang_code = rules_schema.get("language", "en")
    prod_kws = rules_schema.get("product_keywords", [])
    must_edit_cut = bool(rules_schema.get("must_edit_cut", False))

    print(
        f"🧠 [Campaign Blueprint Loaded] Archetype={blueprint.get('archetype')} | "
        f"Framing={blueprint.get('framing_angle_mode')} | MaxZoom={blueprint.get('max_safe_zoom')} | "
        f"SplitPolicy={blueprint.get('split_screen_policy')} | SilentBG={bool(silent_bg_path)} | "
        f"Banners={len(manifest.get('banner_overlays') or [])} | Logos={len(manifest.get('logo_overlays') or [])}"
    )

    effective_mode, require_focus = resolve_effective_content_mode(manifest, blueprint)
    min_d, max_d, is_explicit_max = resolve_adaptive_duration_bounds(manifest, blueprint)
    hard_max_ceiling = max_d if is_explicit_max else 57.5
    eval_max_d = max(min_d + 6.0, max_d - 2.6) if (must_edit_cut and max_d >= 26.0) else max_d

    whisper_size = "small.en" if lang_code == "en" else "small"
    print(f"🎙️ [Whisper] Loading '{whisper_size}' model for language='{lang_code}'...")
    whisper_model = WhisperModel(whisper_size, device="cpu", compute_type="int8")

    ranked_candidates = evaluate_pool_ranked_candidates(
        pool_videos, manifest, whisper_model, min_dur=min_d, max_dur=eval_max_d,
        effective_mode=effective_mode, blueprint=blueprint,
    )
    del whisper_model
    gc.collect()

    if not ranked_candidates:
        print("❌ No usable clip found after evaluating pool.")
        sys.exit(1)

    slug = re.sub(r"[^a-zA-Z0-9]+", "_", c_name).strip("_").lower()[:28]
    base_out = f"Ready_{slug}_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M')}"

    result = None
    max_attempts = min(3, len(ranked_candidates))
    for attempt_idx, cand in enumerate(ranked_candidates[:max_attempts], start=1):
        print(f"🎬 [Render Attempt #{attempt_idx}/{max_attempts}] Building video from '{cand.get('source_filename', 'clip')}'...")
        try:
            result = render_candidate_clip(
                cand, manifest, blueprint, silent_bg_path,
                min_d, eval_max_d, hard_max_ceiling, require_focus, must_edit_cut, prod_kws, base_out,
            )
        except Exception as exc:
            print(f"⚠️ [QA Monitor] Candidate #{attempt_idx} failed during render ({exc}).")
            result = None
        if result:
            break
        if attempt_idx < max_attempts:
            print(f"🔁 [QA Auto-Fallback] Switching automatically to backup clip #{attempt_idx + 1} from Harvested_Pool...")

    shutil.rmtree(WORK_DIR, ignore_errors=True)
    if not result:
        print("❌ STAGE 3 ABORTED: No candidate passed final Split-Zone QA quality gate (channel protected).")
        sys.exit(1)

    queued_count = len(glob.glob(os.path.join(OUTPUT_DIR, "*_meta.json")))
    print(
        f"✅ STAGE 3 COMPLETE ({result['active_mode']} / {result['layout_mode']} / "
        f"Overlays={result['applied_overlays']} / AutoCorrected={result['auto_corrected']} / "
        f"NativeSubs={result['native_subs']} / IntroTitle={result['use_hook']} / "
        f"Dur={result['dur']:.1f}s | Queue={queued_count}): {result['mp4']}"
    )
    sys.exit(0)


if __name__ == "__main__":
    main()
