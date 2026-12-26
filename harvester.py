import base64
from datetime import datetime, timedelta, timezone
import glob
import html as html_lib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from urllib.parse import parse_qs, unquote, urlencode, urljoin, urlparse, urlunparse
import zipfile
import zlib

import cv2
import gdown
import numpy as np
from playwright.sync_api import sync_playwright
import requests

import ai_brain

try:
    import scout as scout_analyzer
except Exception:
    scout_analyzer = None

BRIEFS_DIR = "Daily_Briefs"
REJECTED_BRIEFS_DIR = BRIEFS_DIR
POOL_DIR = "Harvested_Pool"
TEMP_DL = "temp_stage2_dl"
LEDGER_FILE = os.path.join(POOL_DIR, "daily_campaigns_ledger.json")
BLACKLIST_FILE = os.path.join(POOL_DIR, "source_blacklist.json")

os.makedirs(POOL_DIR, exist_ok=True)
os.makedirs(TEMP_DL, exist_ok=True)

MIN_ACCEPTABLE_WIDTH = 420
MIN_ACCEPTABLE_HEIGHT = 360
MIN_ACCEPTABLE_SHARPNESS = 16.0
MAX_GENERIC_PAGES = 12

YT_VIDEO_FORMAT_SELECTOR = (
    "bv*[vcodec!=none][height<=1080][ext=mp4]+ba[ext=m4a]/"
    "bv*[vcodec!=none][height<=1080]+ba/"
    "b[vcodec!=none][height<=1080][ext=mp4]/"
    "b[vcodec!=none][height<=1080]/"
    "b[vcodec!=none]"
)

BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
)

STRICT_BANNED_KEYWORDS = [
    "casino", "roulette", "gambling", "betting", "sportsbook", "poker", "blackjack",
    "slot machine", "slots", "stake.com", "roobet", "1xbet", "bet365", "parions",
    "pari sportif", "jeux d'argent", "porn", "porno", "xxx", "nsfw", "onlyfans",
    "only fans", "fanvue", "ai girl", "ai girlfriend", "creatorinseconds",
    "nudity", "nude", "naked", "strip", "sex", "erotic", "camgirl", "escort",
    "dating app", "tinder", "bumble", "hookup", "rencontre coquine",
]

US_ONLY_OR_STRICT_T1_PATTERNS = [
    r"\b(?:us|u\.s\.|usa|united\s+states)\s+only\b",
    r"\bonly\s+(?:us|u\.s\.|usa|united\s+states)\b",
    r"\b(?:us|usa|united\s+states)\s+(?:traffic|audience|viewers)\s+only\b",
    r"\b(?:uniquement|seulement)\s+(?:les\s+)?(?:états-unis|etats-unis|usa)\b",
    r"\b(?:at\s+least|min(?:imum)?)\s*(?:30|40|50|60|70|75|80)\s*%?\s*(?:of\s+(?:your\s+|the\s+)?audience\s+)?(?:must\s+be\s+|in\s+)?tier\s*1\b",
    r"\b(?:40|50|60|70|80)\s*%?\+?\s*tier[\s-]?1\b",
]

NON_ASSET_HOSTS = {
    "whop.com", "www.whop.com",
    "contentrewards.com", "www.contentrewards.com",
    "t.me", "telegram.me", "www.telegram.me",
    "discord.gg", "discord.com", "www.discord.com",
}

TECH_SKIP_DOMAINS = (
    "fonts.googleapis.com",
    "fonts.gstatic.com",
    "gstatic.com",
    "accounts.google.com",
    "support.google.com",
    "policies.google.com",
    "schemas.openxmlformats.org",
    "w3.org",
    "schema.org",
    "gravatar.com",
    "googletagmanager.com",
    "google-analytics.com",
    "doubleclick.net",
    "facebook.net",
    "connect.facebook.net",
    "apple.com",
    "play.google.com",
    "apps.apple.com",
)

TECH_SKIP_PATH_FRAGMENTS = (
    "/privacy",
    "/terms",
    "/tos",
    "/login",
    "/signin",
    "/sign-in",
    "/signup",
    "/sign-up",
    "/register",
    "/cookie",
    "/legal",
    "/help-center",
)

STATIC_WEB_ASSET_EXT_RE = re.compile(
    r"\.(?:css|js|mjs|cjs|ico|woff|woff2|ttf|eot|otf|map|webmanifest)\b",
    flags=re.IGNORECASE,
)

SOCIAL_PROFILE_OR_POST_HOSTS = {
    "twitter.com", "www.twitter.com", "mobile.twitter.com",
    "x.com", "www.x.com", "mobile.x.com",
    "tiktok.com", "www.tiktok.com", "vt.tiktok.com", "vm.tiktok.com", "m.tiktok.com",
    "instagram.com", "www.instagram.com",
    "facebook.com", "www.facebook.com", "fb.watch",
    "reddit.com", "www.reddit.com", "v.redd.it",
}

KNOWN_DOC_OR_STORAGE_DOMAINS = (
    "docs.google.com",
    "drive.google.com",
    "dropbox.com",
    "dropboxusercontent.com",
    "notion.so",
    "notion.site",
    "notion.com",
    "onedrive.live.com",
    "1drv.ms",
    "sharepoint.com",
    "mediafire.com",
    "gofile.io",
    "pixeldrain.com",
    "box.com",
    "mega.nz",
)

KNOWN_LINK_HUB_DOMAINS = (
    "linktr.ee",
    "beacons.ai",
    "carrd.co",
    "bio.site",
    "bento.me",
    "campsite.bio",
    "koji.to",
)

KNOWN_VIDEO_PLATFORM_DOMAINS = (
    "youtube.com",
    "youtu.be",
    "vimeo.com",
    "twitch.tv",
    "kick.com",
    "rumble.com",
    "loom.com",
    "frame.io",
    "streamable.com",
    "dailymotion.com",
    "medal.tv",
    "soundcloud.com",
)

BACKGROUND_ROLE_HINTS = (
    "subway surfers", "subway_surfers", "satisfying", "parkour", "slime",
    "soap cutting", "kinetic sand", "b-roll", "broll", "b_roll", "background",
    "bg_clip", "bg_video", "bottom_clip", "split_bg", "no_copyright_gameplay",
    "gta_ramp", "mega_ramp", "minecraft_parkour", "temple_run",
)

OVERLAY_NAME_HINTS = (
    "banner", "logo", "watermark", "overlay", "sticker", "badge",
    "greenscreen", "green_screen", "chroma", "cta", "twitch-style",
    "twitch_style", "lower_third", "lowerthird", "bug", "promo_bar",
)

EXAMPLE_SECTION_RE = re.compile(
    r"^\s*(?:#+\s*)?(?:current\s+clips?(?:\s*/\s*ideas?)?|examples?|example\s+clips?|"
    r"clip\s+examples?|ideas?|inspiration|sample\s+clips?|reference\s+(?:clips?|videos?))\s*:?\s*$",
    flags=re.IGNORECASE,
)

MAJOR_SECTION_RE = re.compile(
    r"^\s*(?:#+\s*)?(?:campaign\s+rules|requirements?|assets?|platform\s+requirements|"
    r"in-video\s+requirement|payouts?|links?|resources?|sources?|downloads?)\s*:?\s*$",
    flags=re.IGNORECASE,
)

VIDEO_EXT_RE = re.compile(r"\.(?:mp4|mov|mkv|webm|m4v|avi)\b", flags=re.IGNORECASE)
DOC_EXT_RE = re.compile(r"\.(?:txt|md|pdf|docx|doc|xlsx|xls|csv)\b", flags=re.IGNORECASE)
IMAGE_EXT_RE = re.compile(r"\.(?:png|webp|jpg|jpeg|gif|svg)\b", flags=re.IGNORECASE)
AUDIO_EXT_RE = re.compile(r"\.(?:mp3|wav|m4a|aac|ogg|flac)\b", flags=re.IGNORECASE)
ARCHIVE_EXT_RE = re.compile(r"\.zip\b", flags=re.IGNORECASE)


def detect_us_only_or_strict_tier1(text):
    """يفحص إذا كانت الشروط تشترط أمريكا وحدها أو نسبة Tier 1 صارمة."""
    low = (text or "").lower()
    sanitized = re.sub(
        r"\b(?:no|not|without|worldwide|global|any\s+country|all\s+countries)\b[^\n.]{0,40}\b(?:us|usa|tier\s*1)\b",
        " ",
        low,
    )
    for pat in US_ONLY_OR_STRICT_T1_PATTERNS:
        m = re.search(pat, sanitized, flags=re.IGNORECASE)
        if m:
            start = max(0, m.start() - 45)
            end = min(len(sanitized), m.end() + 55)
            snippet = re.sub(r"\s+", " ", sanitized[start:end]).strip()
            return True, snippet
    return False, ""


def write_early_rejection_file(
    campaign_name,
    campaign_url,
    reason_detail,
    brief_filepath,
    reason_title="Audience restriction detected (US-only or strict Tier 1 requirement)",
):
    """يكتب ملف رفض واضح ومستقل لتوضيح سبب الإيقاف المبكر وتوفير دقائق التشغيل."""
    os.makedirs(REJECTED_BRIEFS_DIR, exist_ok=True)
    slug = re.sub(r"[^a-zA-Z0-9]+", "_", campaign_name or "campaign").strip("_")[:40]
    rej_path = os.path.join(REJECTED_BRIEFS_DIR, f"REJECTED_{slug}.txt")
    now_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    report = (
        "STATUS: REJECTED_EARLY (STOPPED BEFORE HEAVY DOWNLOADS)\n"
        f"CHECKED_AT_UTC: {now_utc}\n"
        f"CAMPAIGN_NAME: {campaign_name}\n"
        f"CAMPAIGN_PAGE_URL: {campaign_url or 'N/A'}\n"
        f"SOURCE_BRIEF_FILE: {brief_filepath}\n"
        f"REJECTION_REASON: {reason_title}\n"
        f"MATCHED_RULE_SNIPPET: {reason_detail}\n"
    )
    with open(rej_path, "w", encoding="utf-8") as f:
        f.write(report)
    print(f"🛑 [Early Stop] Rejected '{campaign_name}' early -> wrote '{rej_path}' ({reason_detail})")
    return rej_path


def _load_face_cascade():
    try:
        cascade_path = os.path.join(cv2.data.haarcascades, "haarcascade_frontalface_default.xml")
        if os.path.exists(cascade_path):
            cc = cv2.CascadeClassifier(cascade_path)
            if not cc.empty():
                return cc
    except Exception:
        pass
    return None


FACE_CASCADE = _load_face_cascade()


def _init_optional_yt_cookies():
    raw_cookies = os.environ.get("YT_COOKIES_TXT", "").strip()
    if not raw_cookies:
        return ""
    cookie_path = os.path.join(TEMP_DL, "yt_cookies.txt")
    try:
        with open(cookie_path, "w", encoding="utf-8") as f:
            f.write(raw_cookies + "\n")
        if os.path.getsize(cookie_path) > 40:
            print("🍪 [YouTube Auth] Loaded YT_COOKIES_TXT from environment secret.")
            return cookie_path
    except Exception:
        pass
    return ""


YT_COOKIES_FILE = _init_optional_yt_cookies()


def build_safe_url(host_parts, path_parts=None):
    base = "https://" + ".".join(host_parts)
    if path_parts:
        base += "/" + "/".join(p.strip("/") for p in path_parts if p)
    return base


def clean_and_normalize_url(raw_url):
    u = html_lib.unescape(str(raw_url)).strip().replace("[", "").replace("]", "")
    if "](" in u:
        u = u.split("](")[-1]
    m = re.search(r"https?://[^\s\"'<>)\]]+", u, flags=re.IGNORECASE)
    if m:
        u = m.group(0)
    u = u.rstrip(".,;)]>'\"")
    u = re.sub(r"^https://", "https://", u, flags=re.IGNORECASE)
    u = re.sub(r"^http://", "http://", u, flags=re.IGNORECASE)
    return u


def normalize_video_platform_url(url):
    clean_u = clean_and_normalize_url(url)
    try:
        parsed = urlparse(clean_u)
        host = (parsed.netloc or "").lower().split(":")[0]
        path = (parsed.path or "").strip("/")
        segs = [s for s in path.split("/") if s]

        if host in ("twitch.tv", "www.twitch.tv", "m.twitch.tv", "mobile.twitch.tv"):
            reserved = {"videos", "directory", "downloads", "settings", "subscriptions", "inventory", "wallet", "search", "p"}
            if segs and segs[0].lower() not in reserved:
                channel = segs[0]
                if len(segs) == 1 or (len(segs) == 2 and segs[1].lower() in ("home", "about", "schedule", "chat")):
                    norm = f"https://www.twitch.tv/{channel}/videos"
                    if norm != clean_u:
                        print(f"🔧 [URL Normalizer] Twitch link normalized: {clean_u} -> {norm}")
                    return norm
                if host != "www.twitch.tv":
                    return f"https://www.twitch.tv/{'/'.join(segs)}"

        if host in ("kick.com", "www.kick.com", "m.kick.com"):
            reserved_k = {"categories", "browse", "video", "clip", "search"}
            if len(segs) == 1 and segs[0].lower() not in reserved_k:
                return f"https://kick.com/{segs[0]}/videos"
            if len(segs) == 2 and segs[1].lower() in ("home", "about"):
                return f"https://kick.com/{segs[0]}/videos"
    except Exception:
        pass
    return clean_u


def unwrap_google_redirect(url):
    clean_u = clean_and_normalize_url(url)
    try:
        parsed = urlparse(clean_u)
        if "google.com" in (parsed.netloc or "").lower() and parsed.path.startswith("/url"):
            qs = parse_qs(parsed.query)
            target = qs.get("q") or qs.get("url")
            if target and target[0]:
                return normalize_video_platform_url(unquote(target[0]))
    except Exception:
        pass
    return normalize_video_platform_url(clean_u)


def extract_all_clean_urls(text):
    if not text:
        return []
    out = []
    for rm in re.findall(r"https?://[^\s\"'<>)\]]+", str(text), flags=re.IGNORECASE):
        cu = unwrap_google_redirect(rm)
        if cu and len(cu) > 12 and cu not in out:
            out.append(cu)
    return out


def extract_source_vs_example_urls(text):
    source_urls = []
    example_urls = []
    in_examples = False

    for line in str(text or "").splitlines():
        st = line.strip()
        if EXAMPLE_SECTION_RE.match(st):
            in_examples = True
            continue
        if MAJOR_SECTION_RE.match(st):
            in_examples = False
            continue

        line_urls = extract_all_clean_urls(st)
        for u in line_urls:
            is_always_asset = _host_matches(urlparse(u).netloc, KNOWN_DOC_OR_STORAGE_DOMAINS) or any(
                k in st.lower() for k in ("assets", "banner", "logo", "requirement", "rules", "drive", "brief", "sound")
            )
            if in_examples and not is_always_asset:
                if u not in example_urls:
                    example_urls.append(u)
            else:
                if u not in source_urls:
                    source_urls.append(u)

    return source_urls, example_urls


def _host_matches(host, domain_tuple):
    h = (host or "").lower().split(":")[0]
    return any(h == d or h.endswith("." + d) for d in domain_tuple)


def is_notion_url(u):
    try:
        host = (urlparse(u.strip()).netloc or "").lower().split(":")[0]
    except Exception:
        return False
    return _host_matches(host, ("notion.so", "notion.site", "notion.com"))


def is_link_hub_url(u):
    try:
        host = (urlparse(u.strip()).netloc or "").lower().split(":")[0]
    except Exception:
        return False
    return _host_matches(host, KNOWN_LINK_HUB_DOMAINS)


def is_direct_downloadable_file_url(u):
    try:
        path = (urlparse(u.strip()).path or "").lower()
    except Exception:
        return False
    return bool(
        VIDEO_EXT_RE.search(path)
        or DOC_EXT_RE.search(path)
        or IMAGE_EXT_RE.search(path)
        or AUDIO_EXT_RE.search(path)
        or ARCHIVE_EXT_RE.search(path)
    )


def is_social_direct_media_post(u):
    try:
        parsed = urlparse(u.strip())
        host = (parsed.netloc or "").lower().split(":")[0]
        path = (parsed.path or "").lower()
    except Exception:
        return False
    if host not in SOCIAL_PROFILE_OR_POST_HOSTS:
        return False
    if "tiktok.com" in host and ("/video/" in path or host in ("vt.tiktok.com", "vm.tiktok.com")):
        return True
    if "instagram.com" in host and ("/reel/" in path or "/p/" in path):
        return True
    if ("x.com" in host or "twitter.com" in host) and "/status/" in path:
        return True
    if ("reddit.com" in host and "/comments/" in path) or host == "v.redd.it":
        return True
    if host == "fb.watch" or ("facebook.com" in host and ("/reel/" in path or "/videos/" in path)):
        return True
    return False


def is_real_asset_url(u):
    """
    قاعدة القائمة السوداء (Inspect First, Filter Later):
    تقبل أي رابط http/https عام يضعه صاحب الحملة وتستبعد فقط الروابط التقنية الفارغة وروابط المجتمعات/السوشيال غير المباشرة.
    """
    try:
        parsed = urlparse(u.strip())
        scheme = (parsed.scheme or "").lower()
        host = (parsed.netloc or "").lower().split(":")[0]
        path = (parsed.path or "").lower()
    except Exception:
        return False
    if scheme not in ("http", "https") or not host or "." not in host:
        return False
    if host in NON_ASSET_HOSTS:
        return False
    if _host_matches(host, TECH_SKIP_DOMAINS):
        return False
    if STATIC_WEB_ASSET_EXT_RE.search(path):
        return False
    if any(frag in path for frag in TECH_SKIP_PATH_FRAGMENTS):
        return False
    if "/shorts/" in path and _host_matches(host, ("youtube.com", "youtu.be")):
        return False
    if host in SOCIAL_PROFILE_OR_POST_HOSTS:
        return is_social_direct_media_post(u)
    return True


def is_known_video_or_social_media_url(u):
    try:
        host = (urlparse(u.strip()).netloc or "").lower().split(":")[0]
    except Exception:
        return False
    return _host_matches(host, KNOWN_VIDEO_PLATFORM_DOMAINS) or is_social_direct_media_post(u)


def is_content_ethically_clean(text):
    if not text:
        return True, ""
    low = text.lower()
    sanitized = re.sub(
        r"\b(?:no|avoid|without|ban|banned|prohibited|not\s+allowed|interdit)\s+"
        r"(?:casino|gambling|betting|nsfw|porn|nudity|adult|dating|sex|erotic)\b",
        " ",
        low,
    )
    for bad_w in STRICT_BANNED_KEYWORDS:
        if re.search(r"\b" + re.escape(bad_w) + r"\b", sanitized):
            return False, bad_w
    return True, ""


def load_source_blacklist():
    if os.path.exists(BLACKLIST_FILE):
        try:
            with open(BLACKLIST_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    return {}


def save_source_blacklist(bl_dict):
    try:
        with open(BLACKLIST_FILE, "w", encoding="utf-8") as f:
            json.dump(bl_dict, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def blacklist_source(bl_dict, source_key, reason):
    if not source_key:
        return
    bl_dict[str(source_key)] = {
        "reason": str(reason)[:200],
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    save_source_blacklist(bl_dict)


def run_cmd(cmd, check=False, timeout=180):
    try:
        return subprocess.run(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=check, timeout=timeout
        )
    except subprocess.TimeoutExpired:
        print(f"⏱️ [Timeout] Command exceeded {timeout}s: {' '.join(cmd[:4])}")
        return subprocess.CompletedProcess(cmd, returncode=124, stdout="", stderr="Timeout")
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


def get_video_dimensions(file_path):
    try:
        res = run_cmd(
            ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height", "-of", "csv=s=x:p=0", file_path],
            timeout=15,
        )
        raw = res.stdout.strip()
        if "x" in raw:
            w_s, h_s = raw.split("x", 1)
            return int(w_s), int(h_s)
    except Exception:
        pass
    return 0, 0


def get_video_resolution(file_path):
    w, h = get_video_dimensions(file_path)
    return f"{w}x{h}" if (w > 0 and h > 0) else "unknown"


def probe_audio_profile(file_path):
    info = {"has_audio_stream": False, "mean_volume_db": -91.0, "max_volume_db": -91.0, "has_audible_sound": False}
    try:
        res_s = run_cmd(
            ["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=codec_type", "-of", "csv=p=0", file_path],
            timeout=12,
        )
        if "audio" not in (res_s.stdout or "").lower():
            return info
        info["has_audio_stream"] = True

        res_v = run_cmd(
            ["ffmpeg", "-v", "info", "-i", file_path, "-t", "14", "-vn", "-af", "volumedetect", "-f", "null", "-"],
            timeout=25,
        )
        stderr_txt = res_v.stderr or ""
        m_mean = re.search(r"mean_volume:\s*(-?\d+(?:\.\d+)?)\s*dB", stderr_txt)
        m_max = re.search(r"max_volume:\s*(-?\d+(?:\.\d+)?)\s*dB", stderr_txt)
        if m_mean:
            info["mean_volume_db"] = float(m_mean.group(1))
        if m_max:
            info["max_volume_db"] = float(m_max.group(1))
        info["has_audible_sound"] = (info["mean_volume_db"] > -48.0) and (info["max_volume_db"] > -30.0)
    except Exception:
        pass
    return info


def check_warp_proxy_alive():
    trace_u = build_safe_url(["www", "cloudflare", "com"], ["cdn-cgi", "trace"])
    for _ in range(2):
        try:
            r = requests.get(
                trace_u,
                proxies={"http": "socks5h://127.0.0.1:40000", "https": "socks5h://127.0.0.1:40000"},
                timeout=4,
            )
            if r.status_code == 200 and "warp=on" in r.text:
                print("🛡️ [Cloudflare WARP] Active on socks5://127.0.0.1:40000")
                return "socks5://127.0.0.1:40000"
        except Exception:
            time.sleep(1)
    return ""


WARP_PROXY_URL = check_warp_proxy_alive()
HAS_PROXYCHAINS = bool(WARP_PROXY_URL and shutil.which("proxychains4"))
JS_RUNTIME_ARGS = ["--js-runtimes", "node"] if shutil.which("node") else []
if HAS_PROXYCHAINS:
    print("🔗 [ProxyChains4] Routing yt-dlp and ffmpeg through WARP.")


def detect_local_file_kind(file_path, label=""):
    if not file_path or not os.path.exists(file_path) or os.path.getsize(file_path) < 20:
        return "unknown", ""

    head = b""
    try:
        with open(file_path, "rb") as f:
            head = f.read(64)
    except Exception:
        return "unknown", ""

    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image", ".png"
    if head.startswith(b"\xff\xd8\xff"):
        return "image", ".jpg"
    if head.startswith((b"GIF87a", b"GIF89a")):
        return "image", ".gif"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image", ".webp"
    if head.startswith(b"%PDF-"):
        return "doc_file", ".pdf"
    if head.startswith(b"PK\x03\x04"):
        low_l = f"{file_path} {label}".lower()
        if ".docx" in low_l:
            return "doc_file", ".docx"
        if ".xlsx" in low_l:
            return "doc_file", ".xlsx"
        try:
            with zipfile.ZipFile(file_path, "r") as zf:
                names = set(zf.namelist())
                if "word/document.xml" in names:
                    return "doc_file", ".docx"
                if "xl/workbook.xml" in names:
                    return "doc_file", ".xlsx"
        except Exception:
            pass
        return "archive", ".zip"
    if b"<svg" in head.lower():
        return "image", ".svg"
    if head.startswith((b"ID3", b"\xff\xfb", b"\xff\xf3", b"\xff\xf2", b"OggS", b"fLaC")) or (
        head[:4] == b"RIFF" and head[8:12] == b"WAVE"
    ):
        ext_m = AUDIO_EXT_RE.search(label or file_path)
        return "audio", (ext_m.group(0).lower() if ext_m else ".mp3")

    try:
        res_v = run_cmd(
            ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=codec_type", "-of", "csv=p=0", file_path],
            timeout=10,
        )
        if "video" in (res_v.stdout or "").lower():
            return "video", ".mp4"
        res_a = run_cmd(
            ["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=codec_type", "-of", "csv=p=0", file_path],
            timeout=10,
        )
        if "audio" in (res_a.stdout or "").lower():
            return "audio", ".m4a"
    except Exception:
        pass

    if DOC_EXT_RE.search(label or file_path):
        return "doc_file", os.path.splitext(label or file_path)[1].lower() or ".txt"
    return "unknown", ""


def ensure_file_extension(file_path, ext):
    if not ext or file_path.lower().endswith(ext.lower()):
        return file_path
    new_p = file_path + ext
    try:
        os.rename(file_path, new_p)
        return new_p
    except Exception:
        return file_path


def classify_image_asset(img_path, label, asset_bundle):
    if not img_path or not os.path.exists(img_path):
        return False

    low_lbl = f"{label} {os.path.basename(img_path)}".lower()
    ext = os.path.splitext(img_path)[1].lower()

    if ext == ".gif":
        w, h = get_video_dimensions(img_path)
        dur = get_duration(img_path)
        print(f"   ✨ [Animated GIF Overlay] '{label}' ({w}x{h}, {dur:.1f}s)")
        asset_bundle["animated_overlays"].append(
            {"path": img_path, "label": label, "width": w, "height": h, "duration_sec": round(dur, 2), "bg_type": "alpha_gif"}
        )
        return True

    if ext == ".svg":
        out_png = img_path + ".png"
        if shutil.which("rsvg-convert"):
            run_cmd(["rsvg-convert", "-o", out_png, img_path], timeout=20)
        if os.path.exists(out_png) and os.path.getsize(out_png) > 200:
            img_path = out_png
            ext = ".png"
        else:
            return False

    img = cv2.imread(img_path, cv2.IMREAD_UNCHANGED)
    if img is None or img.size == 0:
        return False

    h, w = img.shape[:2]
    if w < 48 or h < 32:
        return False

    channels = img.shape[2] if img.ndim == 3 else 1
    has_real_alpha = False
    if channels == 4:
        alpha = img[:, :, 3]
        transparent_ratio = float(np.mean(alpha < 245))
        has_real_alpha = transparent_ratio >= 0.03

    aspect = round(w / max(1, h), 3)
    name_is_banner = any(k in low_lbl for k in ("banner", "twitch-style", "twitch_style", "bar", "strip", "lower_third", "watermark"))
    name_is_logo = any(k in low_lbl for k in ("logo", "icon", "badge", "emblem", "brandmark"))
    name_is_overlay = name_is_banner or name_is_logo or any(k in low_lbl for k in OVERLAY_NAME_HINTS)

    rec = {
        "path": img_path,
        "label": label,
        "width": w,
        "height": h,
        "aspect_ratio": aspect,
        "has_alpha": has_real_alpha,
        "ext": ext or ".png",
    }

    if (has_real_alpha and aspect >= 1.85) or (name_is_banner and aspect >= 1.6):
        rec["kind"] = "banner_overlay"
        print(f"   🏷️ [Banner Overlay Detected] '{label}' ({w}x{h} | ratio={aspect} | alpha={has_real_alpha})")
        asset_bundle["banner_overlays"].append(rec)
        return True

    if (has_real_alpha and 0.45 <= aspect < 1.85) or (name_is_logo and (has_real_alpha or max(w, h) <= 1200)):
        rec["kind"] = "logo_overlay"
        print(f"   🔖 [Logo Overlay Detected] '{label}' ({w}x{h} | ratio={aspect} | alpha={has_real_alpha})")
        asset_bundle["logo_overlays"].append(rec)
        return True

    if has_real_alpha and name_is_overlay:
        rec["kind"] = "banner_overlay" if aspect >= 1.5 else "logo_overlay"
        bucket = "banner_overlays" if aspect >= 1.5 else "logo_overlays"
        print(f"   🏷️ [Transparent Overlay Detected] '{label}' -> {bucket} ({w}x{h})")
        asset_bundle[bucket].append(rec)
        return True

    rec["kind"] = "broll_image"
    print(f"   🖼️ [Campaign Image / B-Roll] '{label}' ({w}x{h} | alpha={has_real_alpha})")
    asset_bundle["broll_images"].append(rec)
    return True


def classify_audio_asset(audio_path, label, asset_bundle):
    dur = get_duration(audio_path)
    if dur < 2.0:
        return False
    print(f"   🎵 [Campaign Audio Asset] '{label}' ({dur:.1f}s)")
    asset_bundle["campaign_audio"].append({"path": audio_path, "label": label, "duration_sec": round(dur, 2)})
    return True


def detect_overlay_video_type(video_path, label=""):
    dur = get_duration(video_path)
    if dur <= 0:
        return ""

    try:
        res_pix = run_cmd(
            ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=pix_fmt", "-of", "csv=p=0", video_path],
            timeout=10,
        )
        pix = (res_pix.stdout or "").strip().lower()
        if any(a in pix for a in ("yuva", "rgba", "argb", "bgra", "gbrap")):
            return "alpha_video"
    except Exception:
        pass

    cap = cv2.VideoCapture(video_path)
    w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
    h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
    total_f = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    if w <= 0 or h <= 0 or total_f < 10:
        cap.release()
        return ""

    black_top_hits = 0
    green_hits = 0
    for ratio in (0.2, 0.4, 0.6, 0.8):
        cap.set(cv2.CAP_PROP_POS_FRAMES, min(total_f - 1, int(total_f * ratio)))
        ret, frame = cap.read()
        if not ret or frame is None:
            continue
        top_gray = cv2.cvtColor(frame[: int(h * 0.65), :], cv2.COLOR_BGR2GRAY)
        if float(np.mean(top_gray < 18)) > 0.85 and float(np.mean(top_gray)) < 12.0:
            black_top_hits += 1
        hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
        green_mask = (hsv[:, :, 0] >= 35) & (hsv[:, :, 0] <= 85) & (hsv[:, :, 1] >= 90) & (hsv[:, :, 2] >= 60)
        if float(np.mean(green_mask)) > 0.45:
            green_hits += 1
    cap.release()

    if green_hits >= 3:
        return "green_screen"
    if black_top_hits >= 3:
        return "black_screen_cta"
    if dur <= 22.0 and any(k in str(label).lower() for k in ("greenscreen", "green_screen", "chroma", "banner_anim", "overlay")):
        return "short_overlay"
    return ""


def is_black_screen_cta_overlay(video_path):
    return detect_overlay_video_type(video_path) == "black_screen_cta"


def _detect_burned_subtitles_in_frame(frame, is_portrait):
    h, w = frame.shape[:2]
    if is_portrait:
        roi = frame[int(h * 0.45) : int(h * 0.84), int(w * 0.08) : int(w * 0.92)]
    else:
        roi = frame[int(h * 0.62) : int(h * 0.94), int(w * 0.12) : int(w * 0.88)]

    if roi.size == 0:
        return False

    hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)
    bright_colored = (hsv[:, :, 1] > 155) & (hsv[:, :, 2] > 165)
    bright_white = (hsv[:, :, 1] < 38) & (hsv[:, :, 2] > 232)
    gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
    edges = cv2.Canny(gray, 110, 220)

    colored_ratio = float(np.mean(bright_colored))
    white_edge_ratio = float(np.mean(bright_white & (edges > 0)))
    return colored_ratio > 0.038 or white_edge_ratio > 0.018


def _detect_face_layout_in_frame(gray_frame):
    if FACE_CASCADE is None:
        return []
    h, w = gray_frame.shape[:2]
    scale = 480.0 / max(w, h, 1)
    small = cv2.resize(gray_frame, (max(64, int(w * scale)), max(64, int(h * scale)))) if scale < 1.0 else gray_frame
    sh, sw = small.shape[:2]
    min_sz = max(24, int(min(sw, sh) * 0.08))
    faces = FACE_CASCADE.detectMultiScale(small, scaleFactor=1.12, minNeighbors=5, minSize=(min_sz, min_sz))
    norm_boxes = []
    for (fx, fy, fw, fh) in faces:
        cx = (fx + fw * 0.5) / max(1, sw)
        cy = (fy + fh * 0.5) / max(1, sh)
        area = (fw * fh) / max(1.0, float(sw * sh))
        norm_boxes.append({"cx": round(cx, 3), "cy": round(cy, 3), "area": round(area, 4)})
    return norm_boxes


def is_background_role_candidate(label, url="", rules=None):
    combo = f"{label or ''} {url or ''}".lower()
    if any(h in combo for h in BACKGROUND_ROLE_HINTS):
        bp = (rules or {}).get("production_blueprint", {})
        if bp.get("archetype") == "GAMING_STREAMER" and not any(
            x in combo for x in ("b-roll", "broll", "b_roll", "background", "bg_clip", "split_bg")
        ):
            return False
        return True
    return False


def inspect_video_geometry_and_quality(video_path, label, rules):
    dur = get_duration(video_path)
    w, h = get_video_dimensions(video_path)
    cap = cv2.VideoCapture(video_path)
    total_f = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0)

    if w <= 0 or h <= 0:
        w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
        h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)

    profile = {
        "label": label,
        "duration_sec": round(dur, 2),
        "width": w,
        "height": h,
        "fps": round(fps, 2),
        "aspect_ratio": round(w / max(1, h), 3),
        "orientation": "portrait_9_16" if h > w * 1.15 else ("landscape_16_9" if w > h * 1.15 else "square_1_1"),
        "sharpness_score": 0.0,
        "top_zone_sharpness": 0.0,
        "center_zone_sharpness": 0.0,
        "black_frame_ratio": 1.0,
        "motion_score": 0.0,
        "has_burned_subtitles": False,
        "face_layout": "unknown",
        "face_center_x": 0.5,
        "face_center_y": 0.42,
        "audio": probe_audio_profile(video_path),
        "recommended_clip_framing": "ADAPTIVE_CENTER_FACE_SAFE",
        "recommended_max_zoom": 1.20,
        "reject_reason": "",
    }

    if dur < 7.0 or w < MIN_ACCEPTABLE_WIDTH or h < MIN_ACCEPTABLE_HEIGHT or total_f < 15:
        cap.release()
        profile["reject_reason"] = f"too_short_or_low_res ({dur:.1f}s, {w}x{h})"
        return profile

    is_portrait = h > w * 1.15
    sharp_all, sharp_top, sharp_center = [], [], []
    black_hits = 0
    sub_hits = 0
    prev_small = None
    motion_vals = []
    all_faces = []
    dual_face_frames = 0
    corner_face_frames = 0

    for ratio in (0.15, 0.30, 0.48, 0.65, 0.82):
        cap.set(cv2.CAP_PROP_POS_FRAMES, min(total_f - 1, max(0, int(total_f * ratio))))
        ret, frame = cap.read()
        if not ret or frame is None:
            continue

        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        fh, fw = gray.shape[:2]
        if float(np.mean(gray < 16)) > 0.88:
            black_hits += 1

        norm_gray = cv2.resize(gray, (480, max(120, int(480 * fh / max(1, fw))))) if fw > 480 else gray
        nh, nw = norm_gray.shape[:2]
        sharp_all.append(float(cv2.Laplacian(norm_gray, cv2.CV_64F).var()))
        sharp_top.append(float(cv2.Laplacian(norm_gray[: max(10, int(nh * 0.45)), :], cv2.CV_64F).var()))
        sharp_center.append(float(cv2.Laplacian(norm_gray[int(nh * 0.2) : int(nh * 0.8), int(nw * 0.15) : int(nw * 0.85)], cv2.CV_64F).var()))

        tiny = cv2.resize(norm_gray, (120, 120))
        if prev_small is not None:
            motion_vals.append(float(np.mean(cv2.absdiff(tiny, prev_small))))
        prev_small = tiny

        if _detect_burned_subtitles_in_frame(frame, is_portrait):
            sub_hits += 1

        faces = _detect_face_layout_in_frame(gray)
        if faces:
            all_faces.extend(faces)
            if len(faces) >= 2:
                xs = sorted(f["cx"] for f in faces)
                if xs[-1] - xs[0] >= 0.28:
                    dual_face_frames += 1
            elif len(faces) == 1:
                f0 = faces[0]
                if f0["area"] < 0.045 and (f0["cx"] < 0.28 or f0["cx"] > 0.72) and (f0["cy"] < 0.35 or f0["cy"] > 0.68):
                    corner_face_frames += 1

    cap.release()

    if not sharp_all:
        profile["reject_reason"] = "unreadable_video_frames"
        return profile

    avg_sharp = float(np.mean(sharp_all))
    avg_top_sharp = float(np.mean(sharp_top))
    avg_center_sharp = float(np.mean(sharp_center))
    avg_motion = float(np.mean(motion_vals)) if motion_vals else 0.0
    black_ratio = black_hits / 5.0

    profile["sharpness_score"] = round(avg_sharp, 2)
    profile["top_zone_sharpness"] = round(avg_top_sharp, 2)
    profile["center_zone_sharpness"] = round(avg_center_sharp, 2)
    profile["motion_score"] = round(avg_motion, 2)
    profile["black_frame_ratio"] = round(black_ratio, 2)
    profile["has_burned_subtitles"] = sub_hits >= 2

    if black_ratio >= 0.6:
        profile["reject_reason"] = "mostly_black_screen"
        return profile
    if avg_sharp < MIN_ACCEPTABLE_SHARPNESS and avg_center_sharp < MIN_ACCEPTABLE_SHARPNESS:
        profile["reject_reason"] = f"too_blurry (sharpness={avg_sharp:.1f})"
        return profile
    if avg_motion < 0.35:
        profile["reject_reason"] = f"static_frozen_image (motion={avg_motion:.2f})"
        return profile

    if dual_face_frames >= 2:
        profile["face_layout"] = "dual_wide"
        profile["face_center_x"] = 0.5
        profile["face_center_y"] = round(float(np.mean([f["cy"] for f in all_faces])), 3)
    elif corner_face_frames >= 2:
        profile["face_layout"] = "corner_facecam"
        profile["face_center_x"] = round(float(np.mean([f["cx"] for f in all_faces])), 3)
        profile["face_center_y"] = round(float(np.mean([f["cy"] for f in all_faces])), 3)
    elif all_faces:
        profile["face_layout"] = "single_focus"
        profile["face_center_x"] = round(float(np.mean([f["cx"] for f in all_faces])), 3)
        profile["face_center_y"] = round(float(np.mean([f["cy"] for f in all_faces])), 3)
    else:
        profile["face_layout"] = "no_face_scene"

    bp = (rules or {}).get("production_blueprint", {})
    bp_frame = bp.get("framing_angle_mode", "ADAPTIVE_CENTER_FACE_SAFE")
    try:
        bp_zoom = float(str(bp.get("max_safe_zoom", "1.20")).replace("x", "").strip())
    except Exception:
        bp_zoom = 1.20

    if profile["orientation"] == "portrait_9_16":
        profile["recommended_clip_framing"] = "NATIVE_VERTICAL_PASSTHROUGH"
        profile["recommended_max_zoom"] = 1.05
    elif bp_frame == "FULL_FRAME_CONTAIN_NO_CROP":
        profile["recommended_clip_framing"] = "FULL_FRAME_CONTAIN_NO_CROP"
        profile["recommended_max_zoom"] = 1.05
    elif profile["face_layout"] == "dual_wide" or bp_frame == "DUAL_SPEAKER_SAFE_FIT":
        profile["recommended_clip_framing"] = "DUAL_SPEAKER_SAFE_FIT"
        profile["recommended_max_zoom"] = min(1.15, bp_zoom)
    elif profile["face_layout"] == "corner_facecam" or bp_frame == "GAMING_FACECAM_AND_HUD_SAFE":
        profile["recommended_clip_framing"] = "GAMING_FACECAM_AND_HUD_SAFE"
        profile["recommended_max_zoom"] = min(1.15, bp_zoom)
    elif profile["face_layout"] == "single_focus":
        profile["recommended_clip_framing"] = "FACE_CENTER_TRACKING"
        profile["recommended_max_zoom"] = min(1.25, bp_zoom)
    else:
        profile["recommended_clip_framing"] = "CONTAIN_FIT_BLUR_BG"
        profile["recommended_max_zoom"] = min(1.15, bp_zoom)

    if min(w, h) < 700:
        profile["recommended_max_zoom"] = min(profile["recommended_max_zoom"], 1.08)

    return profile


def classify_video_candidate(
    video_path,
    label,
    clean_list,
    fallback_list,
    overlay_list,
    bg_clean_list,
    asset_bundle,
    rules,
    source_key="",
    source_url="",
    blacklist=None,
):
    ov_type = detect_overlay_video_type(video_path, label)
    if ov_type == "black_screen_cta":
        print(f"   🏷️ CTA Overlay Banner detected: '{label}'")
        overlay_list.append(video_path)
        return True
    if ov_type in ("green_screen", "alpha_video", "short_overlay"):
        w, h = get_video_dimensions(video_path)
        dur = get_duration(video_path)
        print(f"   ✨ Animated Video Overlay detected ({ov_type}): '{label}' ({w}x{h}, {dur:.1f}s)")
        asset_bundle["animated_overlays"].append(
            {"path": video_path, "label": label, "width": w, "height": h, "duration_sec": round(dur, 2), "bg_type": ov_type}
        )
        return True

    dur = get_duration(video_path)
    if dur < 7.0:
        return False

    prof = inspect_video_geometry_and_quality(video_path, label, rules)
    if prof["reject_reason"]:
        print(f"   🚫 [Pre-Harvest Scanner] Rejected '{label}': {prof['reject_reason']}")
        if blacklist is not None and source_key:
            blacklist_source(blacklist, source_key, prof["reject_reason"])
        return False

    role_is_bg = is_background_role_candidate(label, source_url, rules)
    if role_is_bg:
        if prof["has_burned_subtitles"]:
            print(f"   🚫 [BG Guard] Rejected background '{label}': contains burned-in subtitles.")
            if blacklist is not None and source_key:
                blacklist_source(blacklist, source_key, "bg_has_burned_subtitles")
            return False
        if prof["audio"]["has_audible_sound"] and prof["audio"]["mean_volume_db"] > -24.0:
            print(f"   🚫 [BG Guard] Rejected background '{label}': loud commentary ({prof['audio']['mean_volume_db']:.1f} dB).")
            if blacklist is not None and source_key:
                blacklist_source(blacklist, source_key, "bg_has_loud_commentary")
            return False
        print(f"   🎮 Clean Silent Background: '{label}' ({prof['duration_sec']}s | {prof['width']}x{prof['height']})")
        bg_clean_list.append({"path": video_path, "profile": prof})
        return True

    bp = (rules or {}).get("production_blueprint", {})
    needs_primary_audio = bp.get("audio_policy", "PRIMARY_ONLY_MUTE_BG") == "PRIMARY_ONLY_MUTE_BG" and bp.get("archetype") in (
        "PODCAST_INTERVIEW", "COMEDY_CLIPS_REACTION", "GENERAL_CREATOR_CLIPS",
    )

    if not prof["has_burned_subtitles"] and (not needs_primary_audio or prof["audio"]["has_audible_sound"]):
        print(
            f"   ✅ Clean Primary Video: '{label}' ({prof['duration_sec']}s | {prof['width']}x{prof['height']} "
            f"| {prof['orientation']} | faces={prof['face_layout']} | frame={prof['recommended_clip_framing']} "
            f"| maxZoom={prof['recommended_max_zoom']}x | sharp={prof['sharpness_score']})"
        )
        clean_list.append({"path": video_path, "profile": prof})
        return True

    reason_tag = "burned_subtitles" if prof["has_burned_subtitles"] else "silent_or_low_audio"
    print(f"   ℹ️ Kept '{label}' ({prof['duration_sec']}s | {prof['width']}x{prof['height']}) in fallback pool ({reason_tag}).")
    fallback_list.append({"path": video_path, "profile": prof})
    return True


def parse_numeric_payout(payout_str, body_text=""):
    combined = f"{payout_str} {body_text[:600]}"
    matches = re.findall(
        r"(?:\$|€|USD|EUR)?\s*(\d+(?:[.,]\d{1,2})?)\s*(?:\$|€)?\s*(?:/|\bper\b|\bpour\b)?\s*(?:1k|1000|1,000|k)\b",
        combined,
        flags=re.IGNORECASE,
    )
    if matches:
        try:
            return float(matches[0].replace(",", "."))
        except Exception:
            pass
    m_s = re.search(r"(\d+(?:\.\d+)?)", str(payout_str))
    return float(m_s.group(1)) if m_s else 1.0


def get_git_commit_timestamp(filepath):
    res = run_cmd(["git", "log", "-1", "--format=%ct", "--", filepath], timeout=10)
    try:
        return int(res.stdout.strip())
    except Exception:
        return int(os.path.getmtime(filepath)) if os.path.exists(filepath) else 0


def parse_brief_file(filepath):
    with open(filepath, "r", encoding="utf-8", errors="ignore") as f:
        raw = f.read()
    meta = {
        "filepath": filepath,
        "campaign_name": os.path.splitext(os.path.basename(filepath))[0],
        "creator_brand": "",
        "niche": "",
        "payout_rate": "$2.00 / 1K Views",
        "payout_numeric": 2.0,
        "allowed_platforms": [],
        "all_user_urls": [],
        "asset_urls": [],
        "example_urls": [],
        "user_pasted_content": "",
        "full_brief_raw": raw,
        "commit_ts": get_git_commit_timestamp(filepath),
    }
    for line in raw.splitlines():
        if line.startswith("CAMPAIGN_NAME:"):
            val = line.split(":", 1)[1].strip()
            if val:
                meta["campaign_name"] = val
        elif line.startswith("CREATOR_BRAND:"):
            meta["creator_brand"] = line.split(":", 1)[1].strip()
        elif line.startswith("NICHE:"):
            meta["niche"] = line.split(":", 1)[1].strip()
        elif line.startswith("PAYOUT_RATE:"):
            meta["payout_rate"] = line.split(":", 1)[1].strip()
        elif line.startswith("ALLOWED_PLATFORMS:"):
            plats = [p.strip().lower() for p in line.split(":", 1)[1].split(",") if p.strip()]
            if plats:
                meta["allowed_platforms"] = plats

    marker = "--- PASTE_OWNER_FILES_AND_RULES_BELOW ---"
    pasted = raw.split(marker, 1)[1].strip() if marker in raw else raw.strip()
    meta["user_pasted_content"] = pasted if pasted else raw.strip()
    meta["payout_numeric"] = parse_numeric_payout(meta["payout_rate"], raw)

    pasted_src, pasted_ex = extract_source_vs_example_urls(pasted)
    header_src, _ = extract_source_vs_example_urls(raw.split(marker, 1)[0]) if marker in raw else ([], [])
    ordered_urls = list(dict.fromkeys(pasted_src + header_src))

    meta["all_user_urls"] = ordered_urls
    meta["example_urls"] = list(dict.fromkeys(pasted_ex))
    meta["asset_urls"] = [u for u in ordered_urls if is_real_asset_url(u)]
    return meta


def is_strict_gaming_campaign(title, rules_text, niche_hint=""):
    if scout_analyzer and hasattr(scout_analyzer, "is_gaming_campaign"):
        return bool(scout_analyzer.is_gaming_campaign(title, rules_text, ai_niche=niche_hint))
    low = f"{title or ''}\n{rules_text or ''}".lower()
    if any(bad in low for bad in ("no gaming", "no gameplay", "not a gaming", "non-gaming")):
        return False
    gaming_hits = sum(
        1 for kw in ("gaming", "gameplay", "gta", "fortnite", "minecraft", "valorant", "warzone", "roblox", "twitch", "kick", "streamer", "esports", "ps5", "xbox", "nintendo", "steam", "clutch", "league of legends", "cs2", "apex legends")
        if re.search(r"\b" + re.escape(kw) + r"\b", low)
    )
    return gaming_hits >= 1


def select_target_briefs():
    target_fp = os.environ.get("TARGET_BRIEF_FILE", "").strip()
    if target_fp and os.path.exists(target_fp):
        print(f"🎯 [Direct Target] Processing edited brief: {target_fp}")
        b_meta = parse_brief_file(target_fp)
        if not b_meta["asset_urls"] and len(b_meta["user_pasted_content"].strip()) < 20:
            print(f"❌ No downloadable source links or pasted rules found in '{target_fp}'.")
            return []
        clean_ok, bad_w = is_content_ethically_clean(f"{b_meta['campaign_name']} {b_meta['user_pasted_content']}")
        if not clean_ok:
            print(f"🚫 Rejected '{b_meta['campaign_name']}' by ethical filter ({bad_w}).")
            return []
        if not is_strict_gaming_campaign(b_meta["campaign_name"], f"{b_meta.get('full_brief_raw', '')}\n{b_meta['user_pasted_content']}", b_meta.get("niche", "")):
            print(f"🎮🚫 Rejected '{b_meta['campaign_name']}': non-gaming campaign (strict gaming-only pipeline).")
            return []
        return [b_meta]

    files = sorted(glob.glob(os.path.join(BRIEFS_DIR, "*.txt")))
    print(f"📂 [Scanner] Found {len(files)} brief files in {BRIEFS_DIR}/.")
    ready = []
    for fp in files:
        bn = os.path.basename(fp).lower()
        if bn == "readme.txt" or bn.startswith("rejected_"):
            continue
        b_meta = parse_brief_file(fp)
        if not b_meta["asset_urls"] and len(b_meta["user_pasted_content"].strip()) < 20:
            print(f"   ⏭️ Skipping '{os.path.basename(fp)}' (no user source links or rules pasted yet).")
            continue
        clean_ok, bad_w = is_content_ethically_clean(f"{b_meta['campaign_name']} {b_meta['user_pasted_content']}")
        if not clean_ok:
            print(f"   🚫 Rejected '{b_meta['campaign_name']}' ({bad_w}).")
            continue
        if not is_strict_gaming_campaign(b_meta["campaign_name"], f"{b_meta.get('full_brief_raw', '')}\n{b_meta['user_pasted_content']}", b_meta.get("niche", "")):
            print(f"   🎮🚫 Skipped '{b_meta['campaign_name']}': non-gaming campaign (strict gaming-only pipeline).")
            continue
        ready.append(b_meta)

    if not ready:
        return []
    ready.sort(key=lambda x: (x["commit_ts"], x["payout_numeric"]), reverse=True)
    return ready


def mark_campaign_completed_today(campaign_name):
    today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    ledger = {"date": today_str, "completed_today": []}
    if os.path.exists(LEDGER_FILE):
        try:
            with open(LEDGER_FILE, "r", encoding="utf-8") as f:
                saved = json.load(f)
            if saved.get("date") == today_str:
                ledger = saved
        except Exception:
            pass
    if campaign_name not in ledger["completed_today"]:
        ledger["completed_today"].append(campaign_name)
    with open(LEDGER_FILE, "w", encoding="utf-8") as f:
        json.dump(ledger, f, ensure_ascii=False, indent=2)


def fetch_google_doc_by_id(doc_id):
    txt_out = ""
    hidden_links = []
    example_links = []

    export_txt = build_safe_url(["docs", "google", "com"], ["document", "d", doc_id, "export"]) + "?format=txt"
    try:
        r = requests.get(export_txt, headers={"User-Agent": BROWSER_UA}, timeout=15)
        if r.status_code == 200 and "text/html" not in (r.headers.get("content-type") or "").lower() and len(r.text.strip()) > 20:
            txt_out = r.text
            src_u, ex_u = extract_source_vs_example_urls(txt_out)
            example_links.extend(ex_u)
            for su in src_u:
                if is_real_asset_url(su) and su not in hidden_links:
                    hidden_links.append(su)
    except Exception:
        pass

    export_html = build_safe_url(["docs", "google", "com"], ["document", "d", doc_id, "export"]) + "?format=html"
    try:
        rh = requests.get(export_html, headers={"User-Agent": BROWSER_UA}, timeout=15)
        if rh.status_code == 200 and rh.text and "<html" in rh.text.lower():
            ex_set = set(example_links)
            for raw_href in re.findall(r'href=["\'](https?://[^"\']+)["\']', rh.text, flags=re.IGNORECASE):
                unwrapped = unwrap_google_redirect(raw_href)
                if not unwrapped or doc_id in unwrapped or unwrapped in ex_set:
                    continue
                if is_real_asset_url(unwrapped) and unwrapped not in hidden_links:
                    hidden_links.append(unwrapped)
    except Exception:
        pass

    if txt_out or hidden_links:
        print(f"✅ [Google Docs] Extracted {len(txt_out)} chars, {len(hidden_links)} asset link(s) & ignored {len(example_links)} example link(s).")
    return txt_out, hidden_links, example_links


def fetch_google_doc_text_and_links(doc_url):
    m = re.search(r"/document/d/([a-zA-Z0-9_-]+)", doc_url)
    if not m:
        return "", [], []
    return fetch_google_doc_by_id(m.group(1))


def fetch_google_sheet_by_id(sheet_id):
    export_u = build_safe_url(["docs", "google", "com"], ["spreadsheets", "d", sheet_id, "export"]) + "?format=csv"
    try:
        r = requests.get(export_u, headers={"User-Agent": BROWSER_UA}, timeout=15)
        if r.status_code == 200 and "text/html" not in (r.headers.get("content-type") or "").lower() and len(r.text.strip()) > 10:
            print(f"✅ [Google Sheets] Extracted {len(r.text)} chars.")
            return r.text
    except Exception:
        pass
    return ""


def fetch_google_sheet_text(sheet_url):
    m = re.search(r"/spreadsheets/d/([a-zA-Z0-9_-]+)", sheet_url)
    if not m:
        return ""
    return fetch_google_sheet_by_id(m.group(1))


def fetch_link_hub_text_and_links(hub_url):
    clean_u = clean_and_normalize_url(hub_url)
    print(f"🔗 [Link Hub Reader] Scanning: {clean_u}")
    links = []
    txt = ""
    try:
        r = requests.get(clean_u, headers={"User-Agent": BROWSER_UA}, timeout=20)
        if r.status_code == 200 and r.text:
            for raw_href in re.findall(r'href=["\'](https?://[^"\']+)["\']', r.text, flags=re.IGNORECASE):
                cu = unwrap_google_redirect(raw_href)
                if cu and cu != clean_u and is_real_asset_url(cu) and cu not in links:
                    links.append(cu)
            txt = re.sub(r"<[^>]+>", " ", r.text)
            txt = re.sub(r"\s+", " ", html_lib.unescape(txt)).strip()[:3000]
    except Exception:
        pass

    if not links:
        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                page = browser.new_page(user_agent=BROWSER_UA)
                page.goto(clean_u, timeout=25000, wait_until="domcontentloaded")
                page.wait_for_timeout(3000)
                data = page.evaluate("""() => {
                    const urls = [];
                    document.querySelectorAll('a[href]').forEach(a => {
                        if (a.href && a.href.startsWith('http')) urls.push(a.href);
                    });
                    return {text: document.body ? document.body.innerText : '', urls};
                }""")
                browser.close()
                txt = (data.get("text") or "").strip()[:3000]
                for ru in data.get("urls") or []:
                    cu = unwrap_google_redirect(ru)
                    if cu and cu != clean_u and is_real_asset_url(cu) and cu not in links:
                        links.append(cu)
        except Exception as exc:
            print(f"   -> Link Hub render note: {exc}")

    if links:
        print(f"   ✅ Link Hub yielded {len(links)} asset/rule link(s).")
    return txt, links


def fetch_notion_page_text_and_links(notion_url):
    clean_u = clean_and_normalize_url(notion_url)
    print(f"📘 [Notion Reader] Rendering Notion page: {clean_u}")
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            context = browser.new_context(
                locale="en-US",
                viewport={"width": 1366, "height": 900},
                user_agent=BROWSER_UA,
            )
            page = context.new_page()
            page.goto(clean_u, timeout=30000, wait_until="domcontentloaded")

            for _ in range(18):
                page.wait_for_timeout(500)
                cur_len = page.evaluate("() => document.body ? document.body.innerText.trim().length : 0")
                if cur_len and cur_len > 120:
                    break

            try:
                page.evaluate("""() => {
                    document.querySelectorAll('[role="button"][aria-expanded="false"]').forEach(el => {
                        try { el.click(); } catch (e) {}
                    });
                }""")
            except Exception:
                pass

            for _ in range(4):
                page.mouse.wheel(0, 1600)
                page.wait_for_timeout(600)

            data = page.evaluate("""() => {
                const txt = document.body ? document.body.innerText : '';
                const urls = [];
                document.querySelectorAll('a[href]').forEach(a => {
                    if (a.href && a.href.startsWith('http')) urls.push(a.href);
                });
                return {text: txt, urls: urls};
            }""")
            browser.close()

            txt = (data.get("text") or "").strip()
            src_u, ex_u = extract_source_vs_example_urls(txt)
            ex_set = set(ex_u)
            raw_links = list(data.get("urls", [])) + src_u
            links = []
            for raw_u in raw_links:
                cu = unwrap_google_redirect(raw_u)
                if cu and cu != clean_u and cu not in ex_set and is_real_asset_url(cu) and cu not in links:
                    links.append(cu)
            if txt or links:
                print(f"   ✅ Extracted {len(txt)} chars and {len(links)} link(s) from Notion.")
            return txt[:9000], links, ex_u
    except Exception as exc:
        print(f"   -> Notion read note: {exc}")
    return "", [], []


def _is_high_signal_discovered_link(u, origin_host):
    try:
        parsed = urlparse(u)
        h = (parsed.netloc or "").lower().split(":")[0]
        p = (parsed.path or "").lower()
    except Exception:
        return False
    if not is_real_asset_url(u):
        return False
    if _host_matches(h, KNOWN_DOC_OR_STORAGE_DOMAINS) or _host_matches(h, KNOWN_LINK_HUB_DOMAINS) or _host_matches(h, KNOWN_VIDEO_PLATFORM_DOMAINS):
        return True
    if is_direct_downloadable_file_url(u) or is_social_direct_media_post(u):
        return True
    if h == origin_host and any(k in p for k in ("brief", "asset", "download", "clip", "sound", "audio", "media", "pack", "kit", "file")):
        return True
    return False


def fetch_generic_campaign_page(page_url, work_dir, asset_bundle, local_video_queue):
    clean_u = clean_and_normalize_url(page_url)
    parsed_u = urlparse(clean_u)
    origin_host = (parsed_u.netloc or "").lower().split(":")[0]
    print(f"🌐 [Universal Link Inspector] Inspecting: {clean_u[:95]}...")

    docs_texts = []
    discovered_urls = []
    example_urls = []
    direct_media_urls = []
    html_text = ""
    plain_text = ""

    try:
        with requests.get(clean_u, headers={"User-Agent": BROWSER_UA}, stream=True, allow_redirects=True, timeout=22) as r:
            ctype = (r.headers.get("content-type") or "").lower()
            is_binary_or_file = (
                r.status_code == 200
                and "text/html" not in ctype
                and any(
                    t in ctype
                    for t in (
                        "video/", "audio/", "image/", "application/pdf", "application/zip",
                        "application/octet-stream", "application/vnd.openxmlformats", "text/csv", "text/plain",
                    )
                )
            )
            if is_binary_or_file:
                fn = unquote(os.path.basename(urlparse(r.url).path)) or f"web_asset_{int(time.time())}"
                safe_fn = re.sub(r"[^a-zA-Z0-9._-]", "_", fn)
                out_p = os.path.join(work_dir, f"gen_{safe_fn}")
                total = 0
                cap_bytes = 350 * 1024 * 1024
                with open(out_p, "wb") as f:
                    for chunk in r.iter_content(chunk_size=1048576):
                        if chunk:
                            f.write(chunk)
                            total += len(chunk)
                            if total > cap_bytes:
                                break
                if os.path.exists(out_p) and os.path.getsize(out_p) > 25:
                    kind = _route_local_asset_file(
                        out_p, fn, docs_texts, discovered_urls, local_video_queue, asset_bundle, work_dir, source_tag="WebDirect"
                    )
                    print(f"   ✅ Direct file harvested from URL ({kind}): '{fn}'")
                    return docs_texts, list(dict.fromkeys(discovered_urls)), example_urls, f"downloaded_{kind}"

            if r.status_code == 200 and "text/html" in ctype:
                raw_chunks = []
                read_len = 0
                for chunk in r.iter_content(chunk_size=65536):
                    if chunk:
                        raw_chunks.append(chunk)
                        read_len += len(chunk)
                        if read_len >= 1024 * 1024:
                            break
                html_text = b"".join(raw_chunks).decode(r.encoding or "utf-8", errors="ignore")
    except Exception as exc:
        print(f"   -> HTTP inspect note ({origin_host}): {exc}")

    if html_text:
        for raw_attr in re.findall(r'(?:href|src)=["\']([^"\']+)["\']', html_text, flags=re.IGNORECASE):
            abs_u = unwrap_google_redirect(urljoin(clean_u, raw_attr.strip()))
            if not abs_u or abs_u == clean_u:
                continue
            p_abs = (urlparse(abs_u).path or "").lower()
            if AUDIO_EXT_RE.search(p_abs) or VIDEO_EXT_RE.search(p_abs):
                if abs_u not in direct_media_urls:
                    direct_media_urls.append(abs_u)
            elif _is_high_signal_discovered_link(abs_u, origin_host) and abs_u not in discovered_urls:
                discovered_urls.append(abs_u)

        cleaned_html = re.sub(r"<(?:script|style|noscript)[^>]*>.*?</(?:script|style|noscript)>", " ", html_text, flags=re.IGNORECASE | re.DOTALL)
        plain_text = re.sub(r"<[^>]+>", "\n", cleaned_html)
        plain_text = re.sub(r"[ \t]+", " ", html_lib.unescape(plain_text))
        plain_text = re.sub(r"\n{3,}", "\n\n", plain_text).strip()

    needs_browser = (len(plain_text) < 450) or (not discovered_urls and not direct_media_urls)
    if needs_browser:
        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                context = browser.new_context(
                    locale="en-US",
                    viewport={"width": 1366, "height": 900},
                    user_agent=BROWSER_UA,
                )
                page = context.new_page()

                def _on_media_resp(resp):
                    try:
                        ru = clean_and_normalize_url(resp.url)
                        ct = (resp.headers.get("content-type") or "").lower()
                        rp = (urlparse(ru).path or "").lower()
                        if resp.status in (200, 206) and (
                            any(ct.startswith(pref) for pref in ("audio/", "video/"))
                            or AUDIO_EXT_RE.search(rp)
                            or VIDEO_EXT_RE.search(rp)
                        ):
                            if ru not in direct_media_urls:
                                direct_media_urls.append(ru)
                    except Exception:
                        pass

                page.on("response", _on_media_resp)
                page.goto(clean_u, timeout=28000, wait_until="domcontentloaded")

                for _ in range(12):
                    page.wait_for_timeout(450)
                    cur_len = page.evaluate("() => document.body ? document.body.innerText.trim().length : 0")
                    if cur_len and cur_len > 200:
                        break

                for _ in range(3):
                    page.mouse.wheel(0, 1500)
                    page.wait_for_timeout(450)

                data = page.evaluate("""() => {
                    const txt = document.body ? document.body.innerText : '';
                    const hrefs = [];
                    const media = [];
                    document.querySelectorAll('a[href]').forEach(a => {
                        if (a.href && a.href.startsWith('http')) hrefs.push(a.href);
                    });
                    document.querySelectorAll('video[src], audio[src], source[src], iframe[src]').forEach(el => {
                        const s = el.src || el.getAttribute('src') || '';
                        if (s && s.startsWith('http')) media.push(s);
                    });
                    return {text: txt, hrefs: hrefs, media: media};
                }""")
                browser.close()

                pw_txt = (data.get("text") or "").strip()
                if len(pw_txt) > len(plain_text):
                    plain_text = pw_txt

                for mu in data.get("media") or []:
                    cu = unwrap_google_redirect(mu)
                    if cu and cu != clean_u:
                        mp = (urlparse(cu).path or "").lower()
                        if AUDIO_EXT_RE.search(mp) or VIDEO_EXT_RE.search(mp):
                            if cu not in direct_media_urls:
                                direct_media_urls.append(cu)
                        elif _is_high_signal_discovered_link(cu, origin_host) and cu not in discovered_urls:
                            discovered_urls.append(cu)

                for ru in data.get("hrefs") or []:
                    cu = unwrap_google_redirect(ru)
                    if cu and cu != clean_u:
                        rp = (urlparse(cu).path or "").lower()
                        if AUDIO_EXT_RE.search(rp) or VIDEO_EXT_RE.search(rp):
                            if cu not in direct_media_urls:
                                direct_media_urls.append(cu)
                        elif _is_high_signal_discovered_link(cu, origin_host) and cu not in discovered_urls:
                            discovered_urls.append(cu)
        except Exception as exc:
            print(f"   -> Browser inspect note ({origin_host}): {exc}")

    if plain_text:
        src_u, ex_u = extract_source_vs_example_urls(plain_text)
        example_urls.extend(ex_u)
        for su in src_u:
            if su != clean_u and _is_high_signal_discovered_link(su, origin_host) and su not in discovered_urls:
                discovered_urls.append(su)
        docs_texts.append(f"[Web Brief Page: {clean_u}]\n{plain_text[:9000]}")

    for m_idx, mu in enumerate(direct_media_urls[:4]):
        mp = (urlparse(mu).path or "").lower()
        fn = unquote(os.path.basename(mp)) or f"embedded_media_{m_idx}"
        if AUDIO_EXT_RE.search(mp):
            out_a = os.path.join(work_dir, f"web_audio_{m_idx}_{re.sub(r'[^a-zA-Z0-9._-]', '_', fn)}")
            p_dl = _download_http_stream_file(mu, out_a, max_mb=80)
            if p_dl:
                _route_local_asset_file(p_dl, fn, docs_texts, discovered_urls, local_video_queue, asset_bundle, work_dir, source_tag="WebAudio")
        elif VIDEO_EXT_RE.search(mp):
            if mu not in discovered_urls:
                discovered_urls.append(mu)

    status = "parsed_page" if (plain_text or discovered_urls or direct_media_urls) else "empty_or_blocked"
    print(
        f"   ✅ [Universal Inspector] {origin_host}: {len(plain_text)} chars | "
        f"{len(discovered_urls)} discovered link(s) | {len(direct_media_urls)} embedded media URL(s)"
    )
    return docs_texts, list(dict.fromkeys(discovered_urls)), list(dict.fromkeys(example_urls)), status


def parse_xlsx_links(xlsx_path):
    chunks, urls = [], []
    if xlsx_path.lower().endswith(".csv"):
        try:
            with open(xlsx_path, "r", encoding="utf-8", errors="ignore") as f:
                txt = f.read()[:8000]
            return txt, [u for u in extract_all_clean_urls(txt) if is_real_asset_url(u)]
        except Exception:
            return "", []

    try:
        import openpyxl

        wb = openpyxl.load_workbook(xlsx_path, data_only=True)
        for sheet in wb.sheetnames:
            ws = wb[sheet]
            for row in ws.iter_rows(values_only=False):
                vals = []
                for cell in row:
                    if cell.value is not None:
                        sv = str(cell.value).strip()
                        vals.append(sv)
                        urls.extend(extract_all_clean_urls(sv))
                    if cell.hyperlink and cell.hyperlink.target:
                        tu = unwrap_google_redirect(cell.hyperlink.target)
                        if tu.startswith("http"):
                            urls.append(tu)
                if vals:
                    chunks.append(" | ".join(vals))
    except Exception:
        pass
    try:
        with zipfile.ZipFile(xlsx_path, "r") as zf:
            for name in zf.namelist():
                if name.endswith((".xml", ".rels")):
                    urls.extend(extract_all_clean_urls(zf.read(name).decode("utf-8", errors="ignore")))
    except Exception:
        pass
    clean_urls = [u for u in dict.fromkeys(urls) if is_real_asset_url(u)]
    return "\n".join(chunks[:300]), clean_urls


def extract_docx_text_and_links(docx_path):
    text_out = ""
    urls = []
    try:
        with zipfile.ZipFile(docx_path, "r") as zf:
            if "word/document.xml" in zf.namelist():
                xml_str = zf.read("word/document.xml").decode("utf-8", errors="ignore")
                xml_str = re.sub(r"</w:p>", "\n", xml_str)
                xml_str = re.sub(r"<w:tab/>", " ", xml_str)
                plain = html_lib.unescape(re.sub(r"<[^>]+>", "", xml_str))
                text_out = re.sub(r"[ \t]+", " ", plain)
                text_out = re.sub(r"\n{3,}", "\n\n", text_out).strip()
                src_u, _ = extract_source_vs_example_urls(text_out)
                urls.extend(src_u)
            for name in zf.namelist():
                if name.endswith(".rels"):
                    rel_xml = zf.read(name).decode("utf-8", errors="ignore")
                    for target in re.findall(r'Target="(https?://[^"]+)"', rel_xml):
                        u = unwrap_google_redirect(target)
                        if u.startswith("http"):
                            urls.append(u)
    except Exception:
        pass
    clean_urls = [u for u in dict.fromkeys(urls) if is_real_asset_url(u)]
    return text_out[:9000], clean_urls


def extract_pdf_text_and_links(pdf_path):
    text_parts = []
    urls = []

    if shutil.which("pdftotext"):
        res = run_cmd(["pdftotext", pdf_path, "-"], timeout=25)
        if res.returncode == 0 and res.stdout.strip():
            text_parts.append(res.stdout.strip())

    if not text_parts:
        for mod_name in ("pypdf", "PyPDF2"):
            try:
                mod = __import__(mod_name)
                reader = mod.PdfReader(pdf_path)
                for pg in reader.pages[:25]:
                    pt = (pg.extract_text() or "").strip()
                    if pt:
                        text_parts.append(pt)
                break
            except Exception:
                pass

    try:
        with open(pdf_path, "rb") as f:
            raw_bytes = f.read(15 * 1024 * 1024)
        for m_uri in re.findall(rb"/URI\s*\(([^)]{6,400})\)", raw_bytes):
            try:
                u = unwrap_google_redirect(m_uri.decode("utf-8", errors="ignore"))
                if u.startswith("http"):
                    urls.append(u)
            except Exception:
                pass

        if not text_parts:
            chunks = []
            for stream_m in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", raw_bytes, flags=re.DOTALL):
                chunk = stream_m.group(1)
                try:
                    data = zlib.decompress(chunk)
                except Exception:
                    data = chunk
                if b"Tj" not in data and b"TJ" not in data:
                    continue
                for lit in re.findall(rb"\(([^()\\]{2,200})\)", data):
                    s = lit.decode("latin-1", errors="ignore").strip()
                    if s and sum(c.isprintable() for c in s) / max(1, len(s)) > 0.85:
                        chunks.append(s)
            if chunks:
                text_parts.append(" ".join(chunks[:800]))
    except Exception:
        pass

    full_txt = "\n".join(text_parts).strip()
    src_u, _ = extract_source_vs_example_urls(full_txt)
    urls.extend(src_u)
    clean_urls = [u for u in dict.fromkeys(urls) if is_real_asset_url(u)]
    return full_txt[:9000], clean_urls


def extract_text_and_links_from_local_file(fp):
    low = fp.lower()
    if low.endswith((".xlsx", ".xls", ".csv")):
        return parse_xlsx_links(fp)
    if low.endswith(".docx"):
        return extract_docx_text_and_links(fp)
    if low.endswith(".pdf"):
        return extract_pdf_text_and_links(fp)
    if low.endswith((".txt", ".md")):
        try:
            with open(fp, "r", encoding="utf-8", errors="ignore") as f:
                txt = f.read()[:9000]
            src_u, _ = extract_source_vs_example_urls(txt)
            return txt, [u for u in src_u if is_real_asset_url(u)]
        except Exception:
            return "", []
    return "", []


def _route_local_asset_file(fp, label, docs_texts, discovered_urls, local_video_queue, asset_bundle, work_dir, source_tag="Asset"):
    kind, ext = detect_local_file_kind(fp, label)
    if ext:
        fp = ensure_file_extension(fp, ext)

    if kind == "doc_file":
        dt, du = extract_text_and_links_from_local_file(fp)
        if dt:
            docs_texts.append(f"[{source_tag} Doc: {label}]\n{dt}")
        discovered_urls.extend(du)
        return kind

    if kind == "image":
        classify_image_asset(fp, label, asset_bundle)
        return kind

    if kind == "audio":
        classify_audio_asset(fp, label, asset_bundle)
        return kind

    if kind == "archive" and zipfile.is_zipfile(fp):
        ex_dir = os.path.join(work_dir, f"unzip_{int(time.time())}_{abs(hash(label)) % 9999}")
        os.makedirs(ex_dir, exist_ok=True)
        try:
            with zipfile.ZipFile(fp, "r") as zf:
                zf.extractall(ex_dir)
            _scan_extracted_dir_for_media(ex_dir, docs_texts, discovered_urls, local_video_queue, asset_bundle, source_tag=source_tag)
        except Exception as exc:
            print(f"   ⚠️ ZIP extraction note ({label}): {exc}")
        return kind

    if kind == "video":
        if get_duration(fp) >= 1.5:
            local_video_queue.append({"source": "local", "path": fp, "label": label})
        return kind

    return "unknown"


def _scan_extracted_dir_for_media(extract_dir, docs_texts, discovered_urls, local_video_paths, asset_bundle, source_tag="Archive"):
    for root_d, _, files in os.walk(extract_dir):
        for fn in sorted(files):
            if fn.startswith(".") or "__MACOSX" in root_d:
                continue
            fp = os.path.join(root_d, fn)
            _route_local_asset_file(fp, fn, docs_texts, discovered_urls, local_video_paths, asset_bundle, extract_dir, source_tag=source_tag)


def _classify_drive_item(label, hint=""):
    combo = f"{label} {hint}".lower()
    if VIDEO_EXT_RE.search(combo):
        return "video"
    if IMAGE_EXT_RE.search(combo):
        return "image"
    if AUDIO_EXT_RE.search(combo):
        return "audio"
    if ARCHIVE_EXT_RE.search(combo):
        return "archive"
    if DOC_EXT_RE.search(combo):
        return "doc_file"
    if any(k in combo for k in ("google docs", "google document", "type: document")):
        return "gdoc"
    if any(k in combo for k in ("google sheets", "spreadsheet", "feuille de calcul")):
        return "gsheet"
    if any(k in combo for k in ("image", "png", "jpeg", "webp", "gif", "banner", "logo", "watermark", "thumbnail", "twitch-style", "graphic")):
        return "image"
    if any(k in combo for k in ("audio", "sound", "music", "track", "mp3", "wav")):
        return "audio"
    if any(k in combo for k in ("zip", "archive", "compressed")):
        return "archive"
    if any(k in combo for k in ("video", "vidéo", "quicktime", "mpeg", "movie")):
        return "video"
    if any(k in combo for k in ("pdf", "word", "document", "readme", "rules", "guide", "brief", "instruction", "caption", "script")):
        return "doc_file"
    return "unknown"


def download_gdrive_file(file_id, file_name, target_dir, expected_kind="unknown"):
    safe_name = re.sub(r"[^a-zA-Z0-9._-]", "_", file_name).strip("_") or f"{file_id}"
    has_known_ext = bool(
        DOC_EXT_RE.search(safe_name)
        or VIDEO_EXT_RE.search(safe_name)
        or IMAGE_EXT_RE.search(safe_name)
        or AUDIO_EXT_RE.search(safe_name)
        or ARCHIVE_EXT_RE.search(safe_name)
    )
    if expected_kind == "video" and not has_known_ext:
        safe_name += ".mp4"
    out_path = os.path.join(target_dir, f"{file_id[:8]}_{safe_name}")

    def _valid_file(p):
        if not p or not os.path.exists(p) or os.path.getsize(p) < 25:
            return False
        if expected_kind == "video":
            return get_duration(p) >= 2.0
        return True

    try:
        res = gdown.download(id=file_id, output=out_path, quiet=True)
        if _valid_file(res):
            return res
    except Exception as exc:
        print(f"   -> gdown note ({file_id}): {exc}")

    dl_u = build_safe_url(["drive", "usercontent", "google", "com"], ["download"]) + f"?id={file_id}&export=download&confirm=t"
    try:
        with requests.get(dl_u, headers={"User-Agent": BROWSER_UA}, stream=True, timeout=180) as r:
            ctype = (r.headers.get("content-type") or "").lower()
            if r.status_code == 200 and "text/html" not in ctype:
                with open(out_path, "wb") as f:
                    for chunk in r.iter_content(chunk_size=1048576):
                        if chunk:
                            f.write(chunk)
                if _valid_file(out_path):
                    return out_path
    except Exception:
        pass
    return None


def _list_gdrive_folder_via_gdown(folder_url):
    items = []
    try:
        res = gdown.download_folder(
            url=clean_and_normalize_url(folder_url),
            quiet=True,
            remaining_ok=True,
            skip_download=True,
        )
        if isinstance(res, list):
            for ent in res:
                fid = getattr(ent, "id", None)
                rel_p = getattr(ent, "path", None) or getattr(ent, "local_path", None) or ""
                if not fid and isinstance(ent, (list, tuple)) and len(ent) >= 2:
                    fid, rel_p = ent[0], ent[1]
                if fid:
                    name = os.path.basename(str(rel_p).rstrip("/\\")) or f"drive_{str(fid)[:8]}"
                    items.append({"id": str(fid), "label": name, "hint": str(rel_p), "is_folder": False})
    except Exception as exc:
        print(f"   -> gdown folder index note: {exc}")
    return items


def _list_gdrive_folder_via_playwright(folder_url):
    m_fid = re.search(r"/folders/([a-zA-Z0-9_-]+)", folder_url)
    parent_id = m_fid.group(1) if m_fid else ""
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            context = browser.new_context(locale="en-US", viewport={"width": 1366, "height": 900}, user_agent=BROWSER_UA)
            page = context.new_page()
            page.goto(clean_and_normalize_url(folder_url), timeout=25000, wait_until="domcontentloaded")
            page.wait_for_timeout(3500)
            for _ in range(4):
                page.mouse.wheel(0, 1800)
                page.wait_for_timeout(700)

            items = page.evaluate("""(parentId) => {
                const out = [];
                const seen = new Set();
                document.querySelectorAll('[data-id]').forEach(el => {
                    const id = el.getAttribute('data-id');
                    if (!id || id.length < 18 || id === parentId || seen.has(id)) return;
                    seen.add(id);

                    const candidates = [];
                    const addCand = (s) => { if (s && s.trim()) candidates.push(s.trim()); };
                    addCand(el.getAttribute('data-tooltip'));
                    addCand(el.getAttribute('aria-label'));
                    el.querySelectorAll('[data-tooltip], [aria-label], [title]').forEach(ch => {
                        addCand(ch.getAttribute('data-tooltip'));
                        addCand(ch.getAttribute('aria-label'));
                        addCand(ch.getAttribute('title'));
                    });
                    const innerLines = (el.innerText || '').split('\\n').map(x => x.trim()).filter(Boolean);
                    if (innerLines.length) addCand(innerLines[0]);

                    const hint = candidates.join(' | ') + ' | ' + innerLines.slice(0, 3).join(' ');
                    const htmlLow = (el.innerHTML || '').toLowerCase();
                    const hintLow = hint.toLowerCase();

                    const extRe = /\\.(mp4|mov|mkv|webm|m4v|avi|png|jpg|jpeg|webp|gif|svg|mp3|wav|m4a|ogg|zip|pdf|docx|doc|txt|md|xlsx|xls|csv)\\b/i;
                    let bestLabel = candidates.find(c => extRe.test(c) && !c.endsWith('...'))
                        || candidates.find(c => !c.endsWith('...') && c.length >= 3)
                        || (innerLines[0] || '');

                    const hasFileExt = extRe.test(hint);
                    const looksMediaOrDoc = hasFileExt || /\\b(video|vidéo|quicktime|image|png|jpeg|webp|gif|banner|logo|audio|mp3|wav|zip|google docs|google sheets|document|spreadsheet|pdf)\\b/i.test(hintLow);
                    const isFolder = !looksMediaOrDoc && (
                        htmlLow.includes('folder') ||
                        /\\b(folder|dossier)\\b/i.test(hintLow) ||
                        htmlLow.includes('shared_folder')
                    );
                    out.push({id: id, label: bestLabel.slice(0, 180), hint: hint.slice(0, 320), is_folder: isFolder});
                });
                return out;
            }""", parent_id)
            browser.close()
            return items or []
    except Exception as exc:
        print(f"   -> Drive Playwright scan note: {exc}")
        return []


def inventory_gdrive_folder(folder_url, work_dir, asset_bundle, local_video_queue, depth=0, visited_folders=None):
    if visited_folders is None:
        visited_folders = set()
    m_fid = re.search(r"/folders/([a-zA-Z0-9_-]+)", folder_url)
    fid_key = m_fid.group(1) if m_fid else folder_url
    if depth > 2 or fid_key in visited_folders:
        return [], [], [], []
    visited_folders.add(fid_key)

    print(f"📂 [Drive Inventory] Scanning folder (depth={depth}): {folder_url}")
    gdown_items = _list_gdrive_folder_via_gdown(folder_url)
    if gdown_items:
        print(f"   ✅ gdown indexed {len(gdown_items)} file(s) with exact names.")

    pw_items = []
    if not gdown_items or len(gdown_items) < 2:
        pw_items = _list_gdrive_folder_via_playwright(folder_url)
        if pw_items:
            print(f"   🔎 Browser view indexed {len(pw_items)} Drive item(s).")

    merged_by_id = {}
    for it in pw_items:
        merged_by_id[it["id"]] = dict(it)
    for it in gdown_items:
        if it["id"] in merged_by_id:
            merged_by_id[it["id"]]["label"] = it["label"]
            merged_by_id[it["id"]]["hint"] = f"{it['hint']} | {merged_by_id[it['id']].get('hint', '')}"
            merged_by_id[it["id"]]["is_folder"] = False
        else:
            merged_by_id[it["id"]] = dict(it)

    docs_texts, discovered_urls, example_urls, video_candidates, subfolders = [], [], [], [], []

    for item in merged_by_id.values():
        fid = item["id"]
        label = item.get("label") or f"item_{fid[:8]}"
        hint = item.get("hint") or ""

        if item.get("is_folder"):
            subfolders.append(build_safe_url(["drive", "google", "com"], ["drive", "folders", fid]))
            continue

        kind = _classify_drive_item(label, hint)
        if kind == "gdoc":
            txt, links, ex_u = fetch_google_doc_by_id(fid)
            if txt:
                docs_texts.append(f"[Drive Google Doc: {label}]\n{txt}")
            discovered_urls.extend(links)
            example_urls.extend(ex_u)
        elif kind == "gsheet":
            sh = fetch_google_sheet_by_id(fid)
            if sh:
                docs_texts.append(f"[Drive Google Sheet: {label}]\n{sh[:5000]}")
                discovered_urls.extend([u for u in extract_all_clean_urls(sh) if is_real_asset_url(u)])
        elif kind in ("doc_file", "image", "audio", "archive"):
            print(f"   📥 Harvesting Drive {kind}: '{label}'...")
            p_dl = download_gdrive_file(fid, label, work_dir, expected_kind=kind)
            if p_dl:
                _route_local_asset_file(p_dl, label, docs_texts, discovered_urls, local_video_queue, asset_bundle, work_dir, source_tag="Drive")
            elif kind == "doc_file":
                txt, links, ex_u = fetch_google_doc_by_id(fid)
                if txt:
                    docs_texts.append(f"[Drive Google Doc: {label}]\n{txt}")
                discovered_urls.extend(links)
                example_urls.extend(ex_u)
        elif kind == "video":
            video_candidates.append({"source": "gdrive", "id": fid, "label": label, "hint": hint})
        else:
            txt, links, ex_u = fetch_google_doc_by_id(fid)
            if txt or links:
                if txt:
                    docs_texts.append(f"[Drive Doc: {label}]\n{txt}")
                discovered_urls.extend(links)
                example_urls.extend(ex_u)
            else:
                p_probe = download_gdrive_file(fid, label, work_dir, expected_kind="unknown")
                if p_probe:
                    det_k, _ = detect_local_file_kind(p_probe, label)
                    if det_k in ("image", "audio", "doc_file", "archive"):
                        _route_local_asset_file(p_probe, label, docs_texts, discovered_urls, local_video_queue, asset_bundle, work_dir, source_tag="Drive")
                    elif det_k == "video":
                        local_video_queue.append({"source": "local", "path": p_probe, "label": label})
                    else:
                        video_candidates.append({"source": "gdrive", "id": fid, "label": label, "hint": hint})
                else:
                    video_candidates.append({"source": "gdrive", "id": fid, "label": label, "hint": hint})

    if depth < 2 and subfolders:
        for sf in list(dict.fromkeys(subfolders))[:5]:
            sd, su, sex, sv = inventory_gdrive_folder(sf, work_dir, asset_bundle, local_video_queue, depth=depth + 1, visited_folders=visited_folders)
            docs_texts.extend(sd)
            discovered_urls.extend(su)
            example_urls.extend(sex)
            video_candidates.extend(sv)

    return docs_texts, list(dict.fromkeys(discovered_urls)), list(dict.fromkeys(example_urls)), video_candidates


def _to_dropbox_direct_dl_url(raw_url):
    clean_u = clean_and_normalize_url(raw_url)
    parsed = urlparse(clean_u)
    qs = parse_qs(parsed.query, keep_blank_values=True)
    qs.pop("e", None)
    qs["dl"] = ["1"]
    new_query = urlencode(qs, doseq=True)
    return urlunparse((parsed.scheme, parsed.netloc, parsed.path, parsed.params, new_query, ""))


def _extract_dropbox_entries_from_json(obj, out_files, out_dirs):
    if isinstance(obj, list):
        for item in obj:
            _extract_dropbox_entries_from_json(item, out_files, out_dirs)
    elif isinstance(obj, dict):
        href = obj.get("href") or obj.get("url") or obj.get("link") or ""
        fname = obj.get("filename") or obj.get("name") or obj.get("file_name") or ""
        is_dir = bool(obj.get("is_dir") or obj.get("isDir") or obj.get("is_folder"))
        size_bytes = obj.get("bytes") or obj.get("size") or 0
        if isinstance(href, str) and "dropbox.com/" in href and isinstance(fname, str) and fname.strip():
            clean_h = clean_and_normalize_url(href)
            rec = {
                "href": clean_h,
                "filename": fname.strip(),
                "bytes": int(size_bytes) if isinstance(size_bytes, (int, float)) else 0,
            }
            if is_dir or "/scl/fo/" in clean_h:
                if clean_h not in [d["href"] for d in out_dirs]:
                    out_dirs.append(rec)
            else:
                if clean_h not in [f["href"] for f in out_files]:
                    out_files.append(rec)
        for v in obj.values():
            if isinstance(v, (dict, list)):
                _extract_dropbox_entries_from_json(v, out_files, out_dirs)


def _download_http_stream_file(url, out_path, max_mb=950, headers=None):
    hdrs = {"User-Agent": BROWSER_UA}
    if headers:
        hdrs.update(headers)
    try:
        with requests.get(url, headers=hdrs, stream=True, allow_redirects=True, timeout=150) as r:
            ctype = (r.headers.get("content-type") or "").lower()
            if r.status_code != 200 or "text/html" in ctype:
                return None
            total = 0
            cap_bytes = max_mb * 1024 * 1024
            with open(out_path, "wb") as f:
                for chunk in r.iter_content(chunk_size=1048576):
                    if chunk:
                        f.write(chunk)
                        total += len(chunk)
                        if total > cap_bytes:
                            return None
            if os.path.exists(out_path) and os.path.getsize(out_path) > 25:
                return out_path
    except Exception as exc:
        print(f"   -> HTTP download note: {exc}")
    return None


def _download_dropbox_single_file(file_url, out_path, max_mb=950):
    return _download_http_stream_file(_to_dropbox_direct_dl_url(file_url), out_path, max_mb=max_mb)


def inventory_dropbox_url(dbx_url, work_dir, asset_bundle, local_video_queue, depth=0, visited_dbx=None):
    if visited_dbx is None:
        visited_dbx = set()
    clean_u = clean_and_normalize_url(dbx_url)
    if depth > 1 or clean_u in visited_dbx:
        return [], [], []
    visited_dbx.add(clean_u)

    docs_texts, discovered_urls, video_candidates = [], [], []
    is_folder_link = "/scl/fo/" in clean_u or "/sh/" in clean_u

    if not is_folder_link:
        print(f"📦 [Dropbox File] Inspecting single Dropbox link: {clean_u[:85]}...")
        base_name = unquote(os.path.basename(urlparse(clean_u).path)) or f"dbx_{int(time.time())}"
        if DOC_EXT_RE.search(base_name) or IMAGE_EXT_RE.search(base_name) or AUDIO_EXT_RE.search(base_name) or ARCHIVE_EXT_RE.search(base_name):
            out_f = os.path.join(work_dir, re.sub(r"[^a-zA-Z0-9._-]", "_", base_name))
            p_dl = _download_dropbox_single_file(clean_u, out_f, max_mb=150)
            if p_dl:
                _route_local_asset_file(p_dl, base_name, docs_texts, discovered_urls, local_video_queue, asset_bundle, work_dir, source_tag="Dropbox")
        else:
            video_candidates.append({"source": "dropbox_file", "url": clean_u, "label": base_name, "bytes": 0})
        return docs_texts, list(dict.fromkeys(discovered_urls)), video_candidates

    print(f"📦 [Dropbox Inventory] Inspecting folder individually: {clean_u[:85]}...")
    found_files, found_dirs = [], []

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            context = browser.new_context(locale="en-US", viewport={"width": 1366, "height": 900}, user_agent=BROWSER_UA)
            page = context.new_page()

            def _on_resp(resp):
                try:
                    ctype = (resp.headers.get("content-type") or "").lower()
                    if resp.status == 200 and ("json" in ctype or "list_shared_link" in resp.url):
                        _extract_dropbox_entries_from_json(resp.json(), found_files, found_dirs)
                except Exception:
                    pass

            page.on("response", _on_resp)
            page.goto(clean_u, timeout=30000, wait_until="domcontentloaded")
            page.wait_for_timeout(5000)
            try:
                page.keyboard.press("Escape")
            except Exception:
                pass
            for _ in range(4):
                page.mouse.wheel(0, 1600)
                page.wait_for_timeout(850)

            dom_links = page.evaluate("""() => {
                const res = [];
                const seen = new Set();
                document.querySelectorAll('a[href]').forEach(a => {
                    const h = a.href || '';
                    const txt = (a.innerText || a.getAttribute('aria-label') || '').trim();
                    if ((h.includes('/scl/fi/') || h.includes('/s/') || h.includes('preview=')) && !seen.has(h)) {
                        seen.add(h);
                        res.push({href: h, filename: txt || h.split('/').pop()});
                    }
                });
                return res;
            }""") or []

            page_html = page.content() or ""
            browser.close()

        for dlk in dom_links:
            ch = clean_and_normalize_url(dlk.get("href", ""))
            if ch and ch not in [f["href"] for f in found_files]:
                found_files.append({"href": ch, "filename": dlk.get("filename", "dropbox_item"), "bytes": 0})

        unescaped_html = page_html.replace("\\/", "/").replace("\\u0026", "&")
        for m_fi in re.findall(r"https://www\.dropbox\.com/scl/fi/[a-zA-Z0-9_-]+/[^\"'\s<>\\]+", unescaped_html):
            ch = clean_and_normalize_url(m_fi)
            if ch and ch not in [f["href"] for f in found_files]:
                fn = unquote(os.path.basename(urlparse(ch).path)) or "dropbox_file"
                found_files.append({"href": ch, "filename": fn, "bytes": 0})
    except Exception as exc:
        print(f"   -> Dropbox inspection note: {exc}")

    print(f"   -> Dropbox discovered {len(found_files)} file(s) & {len(found_dirs)} subfolder(s).")

    for f_ent in found_files:
        fn = f_ent["filename"]
        fh = f_ent["href"]
        if DOC_EXT_RE.search(fn) or IMAGE_EXT_RE.search(fn) or AUDIO_EXT_RE.search(fn) or ARCHIVE_EXT_RE.search(fn):
            print(f"   📥 Harvesting Dropbox asset: '{fn}'...")
            safe_fn = re.sub(r"[^a-zA-Z0-9._-]", "_", fn)
            p_dl = _download_dropbox_single_file(fh, os.path.join(work_dir, f"dbx_{safe_fn}"), max_mb=150)
            if p_dl:
                _route_local_asset_file(p_dl, fn, docs_texts, discovered_urls, local_video_queue, asset_bundle, work_dir, source_tag="Dropbox")
        elif VIDEO_EXT_RE.search(fn) or "/scl/fi/" in fh:
            video_candidates.append({"source": "dropbox_file", "url": fh, "label": fn, "bytes": f_ent.get("bytes", 0)})

    if not found_files and not found_dirs:
        dl_zip_u = _to_dropbox_direct_dl_url(clean_u)
        tmp_zip = os.path.join(work_dir, f"dbx_small_{int(time.time())}.bin")
        p_zip = _download_http_stream_file(dl_zip_u, tmp_zip, max_mb=550)
        if p_zip:
            _route_local_asset_file(p_zip, "dropbox_bundle", docs_texts, discovered_urls, local_video_queue, asset_bundle, work_dir, source_tag="Dropbox")

    if depth < 1 and found_dirs:
        for d_ent in found_dirs[:3]:
            sd, su, sv = inventory_dropbox_url(d_ent["href"], work_dir, asset_bundle, local_video_queue, depth=depth + 1, visited_dbx=visited_dbx)
            docs_texts.extend(sd)
            discovered_urls.extend(su)
            video_candidates.extend(sv)

    return docs_texts, list(dict.fromkeys(discovered_urls)), video_candidates


def inventory_other_cloud_or_direct_url(url, work_dir, asset_bundle, local_video_queue):
    clean_u = clean_and_normalize_url(url)
    parsed = urlparse(clean_u)
    host = (parsed.netloc or "").lower().split(":")[0]
    docs_texts, discovered_urls = [], []

    if _host_matches(host, ("gofile.io",)):
        m_gf = re.search(r"/d/([a-zA-Z0-9_-]+)", parsed.path)
        if m_gf:
            content_id = m_gf.group(1)
            print(f"📦 [GoFile Inventory] Reading GoFile folder: {content_id}")
            try:
                acc = requests.post("https://api.gofile.io/accounts", headers={"User-Agent": BROWSER_UA}, timeout=20).json()
                token = (acc.get("data") or {}).get("token", "")
                if token:
                    res = requests.get(
                        f"https://api.gofile.io/contents/{content_id}?wt=4fd6sg89d7s6",
                        headers={"Authorization": f"Bearer {token}", "User-Agent": BROWSER_UA},
                        timeout=25,
                    ).json()
                    children = ((res.get("data") or {}).get("children") or {}).values()
                    for ch in list(children)[:15]:
                        if ch.get("type") == "file" and ch.get("link"):
                            fn = ch.get("name") or f"gofile_{ch.get('id', 'item')}"
                            out_p = os.path.join(work_dir, re.sub(r"[^a-zA-Z0-9._-]", "_", fn))
                            p_dl = _download_http_stream_file(
                                ch["link"], out_p, max_mb=400, headers={"Cookie": f"accountToken={token}"}
                            )
                            if p_dl:
                                _route_local_asset_file(p_dl, fn, docs_texts, discovered_urls, local_video_queue, asset_bundle, work_dir, source_tag="GoFile")
            except Exception as exc:
                print(f"   -> GoFile note: {exc}")
        return docs_texts, discovered_urls

    if _host_matches(host, ("pixeldrain.com",)):
        m_pd = re.search(r"/(?:u|api/file)/([a-zA-Z0-9_-]+)", parsed.path)
        if m_pd:
            fid = m_pd.group(1)
            dl_u = f"https://pixeldrain.com/api/file/{fid}"
            out_p = os.path.join(work_dir, f"pixeldrain_{fid}")
            p_dl = _download_http_stream_file(dl_u, out_p, max_mb=450)
            if p_dl:
                _route_local_asset_file(p_dl, f"pixeldrain_{fid}", docs_texts, discovered_urls, local_video_queue, asset_bundle, work_dir, source_tag="Pixeldrain")
        return docs_texts, discovered_urls

    if _host_matches(host, ("mediafire.com",)):
        print(f"📦 [MediaFire] Resolving download link: {clean_u[:80]}...")
        try:
            r = requests.get(clean_u, headers={"User-Agent": BROWSER_UA}, timeout=20)
            m_dl = re.search(r'href=["\'](https?://download\d+\.mediafire\.com/[^"\']+)["\']', r.text, flags=re.IGNORECASE)
            if m_dl:
                dl_u = html_lib.unescape(m_dl.group(1))
                fn = unquote(os.path.basename(urlparse(dl_u).path)) or f"mediafire_{int(time.time())}"
                out_p = os.path.join(work_dir, re.sub(r"[^a-zA-Z0-9._-]", "_", fn))
                p_dl = _download_http_stream_file(dl_u, out_p, max_mb=450)
                if p_dl:
                    _route_local_asset_file(p_dl, fn, docs_texts, discovered_urls, local_video_queue, asset_bundle, work_dir, source_tag="MediaFire")
        except Exception as exc:
            print(f"   -> MediaFire note: {exc}")
        return docs_texts, discovered_urls

    if _host_matches(host, ("onedrive.live.com", "1drv.ms", "sharepoint.com")):
        print(f"📦 [OneDrive] Attempting direct asset fetch: {clean_u[:80]}...")
        try:
            b64 = base64.urlsafe_b64encode(clean_u.encode("utf-8")).decode("ascii").rstrip("=")
            api_dl = f"https://api.onedrive.com/v1.0/shares/u!{b64}/root/content"
            out_p = os.path.join(work_dir, f"onedrive_{int(time.time())}")
            p_dl = _download_http_stream_file(api_dl, out_p, max_mb=450)
            if not p_dl:
                sep = "&" if "?" in clean_u else "?"
                p_dl = _download_http_stream_file(f"{clean_u}{sep}download=1", out_p, max_mb=450)
            if p_dl:
                _route_local_asset_file(p_dl, "onedrive_asset", docs_texts, discovered_urls, local_video_queue, asset_bundle, work_dir, source_tag="OneDrive")
        except Exception as exc:
            print(f"   -> OneDrive note: {exc}")
        return docs_texts, discovered_urls

    if is_direct_downloadable_file_url(clean_u) and not VIDEO_EXT_RE.search(parsed.path or ""):
        fn = unquote(os.path.basename(parsed.path)) or f"direct_{int(time.time())}"
        print(f"📥 [Direct File] Downloading '{fn}'...")
        out_p = os.path.join(work_dir, re.sub(r"[^a-zA-Z0-9._-]", "_", fn))
        p_dl = _download_http_stream_file(clean_u, out_p, max_mb=200)
        if p_dl:
            _route_local_asset_file(p_dl, fn, docs_texts, discovered_urls, local_video_queue, asset_bundle, work_dir, source_tag="Direct")
        return docs_texts, discovered_urls

    return docs_texts, discovered_urls


MONTH_MAP = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}


def extract_min_upload_date_yyyymmdd(full_text):
    txt = str(full_text or "")
    low = txt.lower()

    m_iso = re.search(r"\b(?:from|after|since|starting)\s+(20\d{2})[-/](\d{1,2})[-/](\d{1,2})\b", low)
    if m_iso:
        y, mo, d = int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3))
        if 1 <= mo <= 12 and 1 <= d <= 31:
            return f"{y:04d}{mo:02d}{d:02d}"

    m_slash = re.search(r"\b(?:from|after|since|starting)\s+(\d{1,2})[/-](\d{1,2})[/-](\d{2,4})\b", low)
    if m_slash:
        a, b, y_raw = int(m_slash.group(1)), int(m_slash.group(2)), int(m_slash.group(3))
        y = (2000 + y_raw) if y_raw < 100 else y_raw
        if a > 12 and 1 <= b <= 12:
            d, mo = a, b
        else:
            mo, d = a, b
        if 2020 <= y <= 2035 and 1 <= mo <= 12 and 1 <= d <= 31:
            return f"{y:04d}{mo:02d}{d:02d}"

    m_mon = re.search(
        r"\b(?:from|after|since|starting)\s+(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+(\d{1,2})(?:st|nd|rd|th)?(?:,?\s*(20\d{2}|\d{2}))?\b",
        low,
    )
    if m_mon:
        mo = MONTH_MAP[m_mon.group(1)]
        d = int(m_mon.group(2))
        y_raw = int(m_mon.group(3)) if m_mon.group(3) else datetime.now(timezone.utc).year
        y = (2000 + y_raw) if y_raw < 100 else y_raw
        if 1 <= d <= 31:
            return f"{y:04d}{mo:02d}{d:02d}"

    if any(k in low for k in ("no clipping old streams", "only clip newer streams", "recent streams only", "from recent streams only", "no old streams")):
        return (datetime.now(timezone.utc) - timedelta(days=35)).strftime("%Y%m%d")

    return ""


def extract_compliance_flags(full_text, asset_bundle):
    low = str(full_text or "").lower()
    has_visual_overlay = bool(
        asset_bundle.get("banner_overlays")
        or asset_bundle.get("logo_overlays")
        or asset_bundle.get("animated_overlays")
    )

    requires_banner = has_visual_overlay or any(
        k in low for k in ("use the provided banner", "banner should be visible", "include the banner", "use our logo", "add the logo", "watermark must")
    )
    requires_face = any(
        k in low for k in ("show brett's face", "face must be visible", "show face", "show his face", "show her face", "show the creator's face")
    )
    requires_bio = any(
        k in low for k in ("links in bio", "link in bio", "in your bio", "put in bio", "fanpage for @")
    )
    requires_analytics = any(
        k in low for k in ("video analytics", "screen recording", "send analytics", "analytics proof")
    )
    no_competing_ui = any(
        k in low for k in ("competing platform branding", "do not include the youtube, instagram, tiktok", "no tiktok watermark", "no platform logos")
    )

    community_links = []
    for ln in str(full_text or "").splitlines():
        if any(k in ln.lower() for k in ("must be in here", "join", "discord", "community", "approved")):
            for u in extract_all_clean_urls(ln):
                if any(h in u.lower() for h in ("whop.com/", "discord.gg/", "discord.com/", "t.me/")):
                    if u not in community_links:
                        community_links.append(u)
    lines = str(full_text or "").splitlines()
    for i, ln in enumerate(lines):
        if "must be in here" in ln.lower() and i + 1 < len(lines):
            for u in extract_all_clean_urls(lines[i + 1]):
                if u not in community_links:
                    community_links.append(u)

    t1_match = re.search(r"([^\n]*(?:tier\s*1|t1\s+audience|usa,\s*canada)[^\n]*)", str(full_text or ""), flags=re.IGNORECASE)
    min_date = extract_min_upload_date_yyyymmdd(full_text)

    return {
        "requires_banner_overlay": requires_banner,
        "requires_face_visible": requires_face,
        "requires_bio_link": requires_bio,
        "requires_community_join": community_links[:4],
        "requires_analytics_proof": requires_analytics,
        "no_competing_platform_logos": no_competing_ui,
        "min_upload_date": min_date,
        "tier1_requirement": t1_match.group(1).strip()[:160] if t1_match else "",
    }


def _entry_passes_date_cutoff(entry_dict, min_upload_date):
    if not min_upload_date or not isinstance(entry_dict, dict):
        return True
    up_date = str(entry_dict.get("upload_date") or "").strip()
    if not up_date and entry_dict.get("timestamp"):
        try:
            up_date = datetime.fromtimestamp(int(entry_dict["timestamp"]), tz=timezone.utc).strftime("%Y%m%d")
        except Exception:
            up_date = ""
    if len(up_date) == 8 and up_date.isdigit():
        return up_date >= min_upload_date
    return True


def is_youtube_channel_or_tab_url(url):
    low = url.lower()
    if "youtube.com" not in low:
        return False
    if any(k in low for k in ("watch?v=", "/shorts/", "/embed/")):
        return False
    return any(k in low for k in ("/@", "/channel/", "/c/", "/user/", "/live", "/streams", "/videos", "/playlist"))


def _wrap_net_cmd(base_cmd, use_warp=True):
    if use_warp and HAS_PROXYCHAINS:
        return ["proxychains4", "-q"] + base_cmd
    return base_cmd


def _yt_cookie_args():
    return ["--cookies", YT_COOKIES_FILE] if YT_COOKIES_FILE and os.path.exists(YT_COOKIES_FILE) else []


def _short_err(stderr_text):
    lines = [ln.strip() for ln in (stderr_text or "").splitlines() if ln.strip() and ("ERROR" in ln or "403" in ln or "HTTP" in ln or "Sign in" in ln)]
    if lines:
        return " | ".join(lines[-2:])[:220]
    tail = [ln.strip() for ln in (stderr_text or "").splitlines() if ln.strip()]
    return tail[-1][:220] if tail else "unknown error"


def _find_downloaded_file(prefix_base, require_video_stream=True):
    for cand in sorted(glob.glob(f"{prefix_base}.*")):
        if cand.endswith((".part", ".ytdl", ".tmp")):
            continue
        if get_duration(cand) < 8.0:
            continue
        if require_video_stream:
            w, h = get_video_dimensions(cand)
            if w < 320 or h < 240:
                print(f"   ⚠️ Rejecting audio-only or corrupted download '{os.path.basename(cand)}' ({w}x{h}).")
                try:
                    os.remove(cand)
                except Exception:
                    pass
                continue
        return cand
    return None


def search_youtube_candidates(query, max_results=6, min_upload_date=""):
    """يبحث في يوتيوب عن بيانات أول N نتائج فقط (دون تحميل) لاختيار الفيديو الرسمي الصحيح."""
    clean_q = re.sub(r"\s+", " ", str(query or "")).strip()
    if not clean_q:
        return []
    print(f"🔎 [Smart YT Search] Querying YouTube: '{clean_q}'...")
    candidates = []
    for use_warp in ([True, False] if HAS_PROXYCHAINS else [False]):
        cmd = _wrap_net_cmd(
            [
                "yt-dlp",
                "--flat-playlist",
                "--dump-single-json",
                "--no-warnings",
                "--default-search",
                "ytsearch",
            ]
            + _yt_cookie_args()
            + [f"ytsearch{max_results}:{clean_q}"],
            use_warp=use_warp,
        )
        res = run_cmd(cmd, timeout=35)
        if res.returncode == 0 and res.stdout.strip().startswith("{"):
            try:
                data = json.loads(res.stdout)
                for ent in data.get("entries") or []:
                    if not isinstance(ent, dict):
                        continue
                    vid = str(ent.get("id") or "").strip()
                    if not vid or len(vid) != 11:
                        continue
                    if not _entry_passes_date_cutoff(ent, min_upload_date):
                        continue
                    watch_u = build_safe_url(["www", "youtube", "com"], ["watch"]) + f"?v={vid}"
                    candidates.append(
                        {
                            "id": vid,
                            "url": watch_u,
                            "title": str(ent.get("title") or "").strip(),
                            "channel": str(ent.get("channel") or ent.get("uploader") or "").strip(),
                            "uploader": str(ent.get("uploader") or "").strip(),
                            "duration": float(ent.get("duration") or 0.0),
                            "view_count": int(ent.get("view_count") or 0),
                            "upload_date": str(ent.get("upload_date") or "").strip(),
                        }
                    )
            except Exception:
                pass
        if candidates:
            break
    return candidates


def auto_discover_official_youtube_videos(c_name, combined_rules_text, rules, min_upload_date="", max_candidates=5):
    """
    يستشير العقل (ai_brain) عندما لا يضع المعلن رابط فيديو:
    - إذا كانت الحملة تتطلب خامات خاصة/تصوير شخصي -> يرجع PRIVATE_REQUIRED.
    - إذا كانت الخامات عامة على يوتيوب -> يرجع قائمة مرتّبة بأفضل 5 فيديوهات رسمية لتجربتها بالتتابع.
    """
    print("🧠 [AI Auto-Discovery] No direct video links provided. Consulting AI Brain on full campaign context...")
    plan = ai_brain.plan_missing_source_video_search(
        c_name,
        combined_rules_text,
        required_mentions=rules.get("required_mentions", []),
    )
    print(
        f"🧠 [AI Discovery Plan] Type={plan.get('source_type')} | Subject='{plan.get('visual_subject')}' "
        f"| CanSearchYT={plan.get('can_search_youtube')} | Queries={plan.get('search_queries')} "
        f"| PrefChannels={plan.get('preferred_channels')} | Reason='{plan.get('reason')}'"
    )

    if not plan.get("can_search_youtube"):
        return "PRIVATE_REQUIRED", plan.get("reason") or "Private or original user-recorded footage required."

    all_cands = []
    seen_ids = set()
    for q in (plan.get("search_queries") or [])[:3]:
        for cand in search_youtube_candidates(q, max_results=6, min_upload_date=min_upload_date):
            if cand["id"] not in seen_ids:
                seen_ids.add(cand["id"])
                all_cands.append(cand)
        if len(all_cands) >= 12:
            break

    if not all_cands:
        return "NOT_FOUND", "YouTube search returned no candidate videos."

    if hasattr(ai_brain, "rank_youtube_candidates"):
        ranked = ai_brain.rank_youtube_candidates(c_name, all_cands, plan, max_items=max_candidates)
    else:
        one = ai_brain.select_best_youtube_candidate(c_name, all_cands, plan)
        ranked = [one] if one else []

    if not ranked:
        return "NOT_FOUND", "No YouTube search result passed official-source confidence checks."

    print(f"🎯 [AI Verified Official Candidates] Found {len(ranked)} ranked visual video(s):")
    for idx_r, cand in enumerate(ranked, start=1):
        print(
            f"   #{idx_r} '{cand['title'][:60]}' | Channel='{cand['channel']}' "
            f"| Score={cand.get('confidence_score')} | URL={cand['url']}"
        )
    return "FOUND", ranked


def resolve_youtube_channel_to_videos(channel_url, min_upload_date=""):
    clean_u = clean_and_normalize_url(channel_url)
    parsed = urlparse(clean_u)
    path = parsed.path.rstrip("/")
    if "/playlist" in path.lower():
        tabs = [clean_u]
    else:
        wants_live_first = path.lower().endswith(("/live", "/streams"))
        base_path = path
        for suf in ("/live", "/streams", "/videos", "/shorts", "/featured"):
            if base_path.lower().endswith(suf):
                base_path = base_path[: -len(suf)]
        base_url = urlunparse((parsed.scheme, parsed.netloc, base_path, "", "", ""))
        tabs = (
            [base_url + "/streams", base_url + "/live", base_url + "/videos"]
            if wants_live_first
            else [base_url + "/videos", base_url + "/streams"]
        )

    found_videos = []
    for tab_u in tabs:
        print(f"🔎 [YouTube Resolver] Inspecting: {tab_u}")
        for use_warp in ([True, False] if HAS_PROXYCHAINS else [False]):
            cmd = _wrap_net_cmd(
                ["yt-dlp", "--flat-playlist", "--dump-single-json", "--playlist-end", "8", "--no-warnings"]
                + _yt_cookie_args()
                + [tab_u],
                use_warp=use_warp,
            )
            res = run_cmd(cmd, timeout=35)
            if res.returncode == 0 and res.stdout.strip().startswith("{"):
                try:
                    data = json.loads(res.stdout)
                    entries = data.get("entries")
                    if isinstance(entries, list) and entries:
                        for ent in entries:
                            if not isinstance(ent, dict):
                                continue
                            vid = ent.get("id", "")
                            if str(ent.get("live_status") or "").lower() == "is_upcoming":
                                continue
                            if not _entry_passes_date_cutoff(ent, min_upload_date):
                                print(f"   ⏭️ Skipping older YouTube video {vid} (before cutoff {min_upload_date}).")
                                continue
                            if vid and len(vid) == 11:
                                watch_u = build_safe_url(["www", "youtube", "com"], ["watch"]) + f"?v={vid}"
                                if watch_u not in found_videos:
                                    found_videos.append(watch_u)
                    elif data.get("id") and len(str(data["id"])) == 11:
                        watch_u = build_safe_url(["www", "youtube", "com"], ["watch"]) + f"?v={data['id']}"
                        if watch_u not in found_videos:
                            found_videos.append(watch_u)
                except Exception:
                    pass
            if found_videos:
                break
        if len(found_videos) >= 4:
            break

    print(f"   ✅ Resolved {len(found_videos)} YouTube videos/VODs.")
    return found_videos[:5]


def get_youtube_metadata(canonical_url):
    for use_warp in ([True, False] if HAS_PROXYCHAINS else [False]):
        cmd = _wrap_net_cmd(
            ["yt-dlp", "--dump-single-json", "--no-playlist", "--no-warnings"]
            + JS_RUNTIME_ARGS
            + _yt_cookie_args()
            + [canonical_url],
            use_warp=use_warp,
        )
        res = run_cmd(cmd, timeout=35)
        if res.returncode == 0 and res.stdout.strip().startswith("{"):
            try:
                data = json.loads(res.stdout)
                return {
                    "duration": float(data.get("duration") or 0),
                    "live_status": str(data.get("live_status") or "").lower(),
                    "title": str(data.get("title") or ""),
                    "upload_date": str(data.get("upload_date") or ""),
                    "heatmap": data.get("heatmap") or [],
                }
            except Exception:
                pass
    return {"duration": 0.0, "live_status": "", "title": "", "upload_date": "", "heatmap": []}


def select_viral_start_points(dur, heatmap, max_slices=3):
    if isinstance(heatmap, list) and len(heatmap) >= 5 and dur >= 120:
        valid_bins = []
        for entry in heatmap:
            if not isinstance(entry, dict):
                continue
            st = float(entry.get("start_time") or 0.0)
            val = float(entry.get("value") or 0.0)
            if 35.0 <= st <= max(36.0, dur - 65.0) and val > 0.25:
                valid_bins.append((val, st))
        valid_bins.sort(key=lambda x: x[0], reverse=True)

        picked = []
        for _, st in valid_bins:
            if all(abs(st - p) >= 120.0 for p in picked):
                picked.append(max(0.0, st - 4.0))
                if len(picked) >= max_slices:
                    break
        if picked:
            print(f"   🔥 [Most-Replayed Heatmap] Locked onto top viewer replay peaks: {[int(p) for p in picked]}s")
            return picked

    if dur <= 0:
        return [90.0, 300.0]
    if dur < 95:
        return [0.0]
    if dur <= 480:
        return [max(15.0, dur * 0.20), dur * 0.50, dur * 0.76][:max_slices]
    return [dur * 0.16, dur * 0.44, dur * 0.72][:max_slices]


def download_youtube_smart_slices(video_url, dl_dir, max_slices=3, min_upload_date=""):
    m = re.search(r"(?:v=|youtu\.be/|/embed/|/live/)([a-zA-Z0-9_-]{11})", video_url)
    if not m:
        return []
    vid_id = m.group(1)
    canonical_url = build_safe_url(["www", "youtube", "com"], ["watch"]) + f"?v={vid_id}"

    meta = get_youtube_metadata(canonical_url)
    if min_upload_date and meta.get("upload_date") and meta["upload_date"] < min_upload_date:
        print(f"   ⏭️ Skipping YouTube {vid_id} (upload_date={meta['upload_date']} < cutoff {min_upload_date}).")
        return []

    dur = meta["duration"]
    live_st = meta["live_status"]
    heatmap = meta.get("heatmap", [])
    print(f"🎬 [YouTube Slicer] Video={vid_id} | Title='{meta['title'][:45]}' | Dur={dur:.0f}s | Date={meta.get('upload_date') or '?'}")

    profiles = []
    if HAS_PROXYCHAINS:
        profiles.append(("warp+default", True, []))
        profiles.append(("warp+mweb_tv", True, ["--extractor-args", "youtube:player_client=mweb,tv,web_safari"]))
    profiles.append(("direct+default", False, []))
    profiles.append(("direct+tv_mweb", False, ["--extractor-args", "youtube:player_client=tv,mweb,web_safari"]))

    if live_st == "is_live":
        print("   ⏭️ Skipping active live stream to prioritize recorded VODs.")
        return []

    start_points = select_viral_start_points(dur, heatmap, max_slices=max_slices)
    harvested = []

    for idx, st in enumerate(start_points[:max_slices], start=1):
        st_i = int(max(0, st))
        end_i = int(st_i + 58)
        section_arg = f"*{st_i}-{end_i}"
        out_base = os.path.join(dl_dir, f"yt_{vid_id}_s{idx}")

        slice_ok = False
        for pname, use_warp, extra_args in profiles:
            for old_f in glob.glob(f"{out_base}.*"):
                try:
                    os.remove(old_f)
                except Exception:
                    pass
            base_cmd = (
                [
                    "yt-dlp", "--no-playlist", "--no-check-certificates", "--force-ipv4",
                    "--socket-timeout", "20", "--retries", "2",
                    "--download-sections", section_arg,
                    "-f", YT_VIDEO_FORMAT_SELECTOR,
                    "--merge-output-format", "mp4",
                    "-o", f"{out_base}.%(ext)s",
                ]
                + JS_RUNTIME_ARGS
                + _yt_cookie_args()
                + extra_args
                + [canonical_url]
            )
            res = run_cmd(_wrap_net_cmd(base_cmd, use_warp=use_warp), timeout=150)
            dl_file = _find_downloaded_file(out_base, require_video_stream=True)
            if dl_file:
                if not is_black_screen_cta_overlay(dl_file):
                    print(f"   ✅ Sliced clip #{idx} via {pname} ({section_arg}, {get_duration(dl_file):.1f}s | {get_video_resolution(dl_file)})!")
                    harvested.append((dl_file, meta["title"] or os.path.basename(dl_file)))
                    slice_ok = True
                    break
                slice_ok = True
                break
            print(f"   ⚠️ Slice #{idx} failed ({pname}): {_short_err(res.stderr)}")
        if not slice_ok and idx == 1:
            break

    return harvested


def download_universal_video_smart(url, dl_dir, idx_tag=0, max_slices=3, min_upload_date=""):
    clean_u = normalize_video_platform_url(url)
    parsed = urlparse(clean_u)
    host = (parsed.netloc or "").lower().split(":")[0]

    if VIDEO_EXT_RE.search(parsed.path or ""):
        out_mp4 = os.path.join(dl_dir, f"direct_vid_{idx_tag}.mp4")
        p_dl = _download_http_stream_file(clean_u, out_mp4, max_mb=450)
        if p_dl and get_duration(p_dl) >= 8.0:
            print(f"   ✅ Downloaded direct video ({get_duration(p_dl):.1f}s)")
            return [(p_dl, os.path.basename(parsed.path) or "direct_video.mp4")]
        return []

    print(f"🌐 [Universal Harvester] Inspecting: {clean_u[:90]}...")
    target_entries = []
    res_meta = run_cmd(
        ["yt-dlp", "--flat-playlist", "--dump-single-json", "--playlist-end", "6", "--no-warnings", clean_u],
        timeout=45,
    )
    if res_meta.returncode == 0 and res_meta.stdout.strip().startswith("{"):
        try:
            data = json.loads(res_meta.stdout)
            entries = data.get("entries")
            if isinstance(entries, list) and entries:
                for ent in entries:
                    if not isinstance(ent, dict):
                        continue
                    if str(ent.get("live_status") or "").lower() in ("is_live", "is_upcoming"):
                        continue
                    if not _entry_passes_date_cutoff(ent, min_upload_date):
                        print(f"   ⏭️ Skipping older VOD '{str(ent.get('title') or '')[:35]}' (before cutoff {min_upload_date}).")
                        continue
                    eu = ent.get("webpage_url") or ent.get("url")
                    if eu and str(eu).startswith("http"):
                        target_entries.append(
                            {
                                "url": str(eu),
                                "title": str(ent.get("title") or f"vod_{idx_tag}"),
                                "duration": float(ent.get("duration") or 0),
                            }
                        )
            else:
                if _entry_passes_date_cutoff(data, min_upload_date):
                    target_entries.append(
                        {
                            "url": clean_u,
                            "title": str(data.get("title") or f"clip_{idx_tag}"),
                            "duration": float(data.get("duration") or 0),
                        }
                    )
                else:
                    print(f"   ⏭️ Skipping older media (upload_date={data.get('upload_date')} < cutoff {min_upload_date}).")
                    return []
        except Exception:
            pass

    if not target_entries:
        target_entries = [{"url": clean_u, "title": f"univ_{idx_tag}", "duration": 0.0}]

    harvested = []
    for v_i, ent in enumerate(target_entries[:3]):
        if len(harvested) >= max_slices:
            break
        vu = ent["url"]
        vtitle = ent["title"]
        vdur = ent["duration"]

        if vdur <= 0 and any(h in host for h in ("twitch.tv", "kick.com")):
            r_one = run_cmd(["yt-dlp", "--dump-single-json", "--no-playlist", "--no-warnings", vu], timeout=35)
            if r_one.returncode == 0 and r_one.stdout.strip().startswith("{"):
                try:
                    d1 = json.loads(r_one.stdout)
                    if not _entry_passes_date_cutoff(d1, min_upload_date):
                        print(f"   ⏭️ Skipping older stream '{str(d1.get('title') or '')[:35]}' (before {min_upload_date}).")
                        continue
                    vdur = float(d1.get("duration") or 0)
                    vtitle = str(d1.get("title") or vtitle)
                except Exception:
                    pass

        need_slice = vdur > 110.0
        starts = select_viral_start_points(vdur, [], max_slices=max_slices - len(harvested)) if need_slice else [0.0]

        for s_i, st in enumerate(starts, start=1):
            if len(harvested) >= max_slices:
                break
            out_base = os.path.join(dl_dir, f"univ_{idx_tag}_{v_i}_s{s_i}")
            section_args = ["--download-sections", f"*{int(st)}-{int(st + 58)}"] if need_slice else []

            got_file = None
            for use_warp in ([False, True] if HAS_PROXYCHAINS else [False]):
                for old_f in glob.glob(f"{out_base}.*"):
                    try:
                        os.remove(old_f)
                    except Exception:
                        pass
                cmd = _wrap_net_cmd(
                    [
                        "yt-dlp", "--no-playlist", "--no-check-certificates",
                        "--socket-timeout", "25", "--retries", "2",
                    ]
                    + section_args
                    + [
                        "-f", YT_VIDEO_FORMAT_SELECTOR,
                        "--merge-output-format", "mp4",
                        "-o", f"{out_base}.%(ext)s",
                        vu,
                    ],
                    use_warp=use_warp,
                )
                run_cmd(cmd, timeout=160)
                dl_f = _find_downloaded_file(out_base, require_video_stream=True)
                if dl_f:
                    got_file = dl_f
                    break

            if not got_file and need_slice:
                r_g = run_cmd(["yt-dlp", "--no-playlist", "-f", "b[vcodec!=none][height<=1080]/b[vcodec!=none]", "-g", vu], timeout=35)
                stream_u = (r_g.stdout or "").strip().splitlines()[0].strip() if (r_g.stdout or "").strip() else ""
                if stream_u.startswith("http"):
                    out_ff = f"{out_base}.mp4"
                    run_cmd(
                        ["ffmpeg", "-y", "-ss", str(int(st)), "-i", stream_u, "-t", "58", "-c", "copy", out_ff],
                        timeout=120,
                    )
                    if get_duration(out_ff) >= 10.0 and get_video_dimensions(out_ff)[0] >= 320:
                        got_file = out_ff

            if got_file:
                print(f"   ✅ Harvested stream/video clip: '{vtitle[:42]}' ({get_duration(got_file):.1f}s | {get_video_resolution(got_file)})")
                harvested.append((got_file, vtitle))

    return harvested


def extract_platform_specific_mentions(full_text, ai_platform_mentions):
    explicit_map = {"tiktok": [], "instagram": [], "youtube": []}

    for line in full_text.splitlines():
        st = line.strip()
        low_l = st.lower()
        if not st:
            continue

        handles_in_line = re.findall(r"@[a-zA-Z0-9_.-]{2,30}", st)
        mentions_tiktok = bool(re.search(r"\b(?:tiktok|tik\s?tok|tt)\b", low_l))
        mentions_ig = bool(re.search(r"\b(?:instagram|insta|reels|ig)\b", low_l))
        mentions_yt = bool(re.search(r"\b(?:youtube|shorts|yt)\b", low_l))

        if not handles_in_line and (mentions_tiktok or mentions_ig or mentions_yt):
            m_bare = re.search(
                r"\b(?:tiktok|tik\s?tok|tt|instagram|insta|ig|youtube|yt)\s*[:\-]\s*@?([a-zA-Z0-9_.-]{3,30})\b",
                st,
                flags=re.IGNORECASE,
            )
            if m_bare:
                cand = m_bare.group(1).strip()
                if cand.lower() not in ("http", "https", "www", "shorts", "reels", "videos", "channel", "home", "live"):
                    handles_in_line.append("@" + cand.lstrip("@"))

        if handles_in_line and (mentions_tiktok or mentions_ig or mentions_yt):
            for h in handles_in_line:
                if mentions_tiktok and h not in explicit_map["tiktok"]:
                    explicit_map["tiktok"].append(h)
                if mentions_ig and h not in explicit_map["instagram"]:
                    explicit_map["instagram"].append(h)
                if mentions_yt and h not in explicit_map["youtube"]:
                    explicit_map["youtube"].append(h)

    plat_map = {
        "tiktok": list(explicit_map["tiktok"]),
        "instagram": list(explicit_map["instagram"]),
        "youtube": list(explicit_map["youtube"]),
    }

    if isinstance(ai_platform_mentions, dict):
        for p_key in ("tiktok", "instagram", "youtube"):
            if plat_map[p_key]:
                continue
            vals = ai_platform_mentions.get(p_key, [])
            if isinstance(vals, list):
                for v in vals:
                    if isinstance(v, str) and len(v.strip()) >= 3:
                        vh = v.strip() if v.strip().startswith("@") else ("@" + v.strip())
                        if vh not in plat_map[p_key]:
                            plat_map[p_key].append(vh)

    return plat_map


def extract_mandatory_caption_notes(full_text):
    notes = []
    priority_tags = []
    for line in full_text.splitlines():
        st = line.strip()
        low = st.lower()
        if not st or len(st) < 6:
            continue
        if any(
            k in low
            for k in (
                "caption must",
                "must include #",
                "must say",
                "utiliser une légende",
                "use caption",
                "must tag",
                "tag ",
                "first line of caption",
                "banner should be visible",
            )
        ):
            notes.append(st[:220])
            for tg in re.findall(r"#[a-zA-Z0-9_éèêàùç]{2,30}", st):
                if tg not in priority_tags:
                    priority_tags.append(tg)
    return " | ".join(list(dict.fromkeys(notes))[:5]), priority_tags


def _fallback_blueprint(campaign_name, full_text):
    low = f"{campaign_name} {full_text}".lower()
    is_gaming = any(k in low for k in ("gameplay", "fortnite", "minecraft", "valorant", "gta", "twitch", "streamer", "facecam"))
    return {
        "archetype": "GAMING_STREAMER" if is_gaming else "GENERAL_CREATOR_CLIPS",
        "recommended_layout": "GAMING_SMART_VERTICAL" if is_gaming else "ADAPTIVE_VERTICAL_OR_CLEAN_SPLIT",
        "framing_angle_mode": "GAMING_FACECAM_AND_HUD_SAFE" if is_gaming else "ADAPTIVE_CENTER_FACE_SAFE",
        "max_safe_zoom": "1.15x" if is_gaming else "1.25x",
        "split_screen_policy": "FORBIDDEN" if is_gaming else "OPTIONAL_IF_HORIZONTAL_SILENT_BG_ONLY",
        "audio_policy": "PRIMARY_ONLY_MUTE_BG",
        "subtitle_policy": "CLEAN_AUTO_CAPTIONS_AVOID_DOUBLE_SUBS",
        "duration_min_sec": 18,
        "duration_max_sec": 52,
        "duration_range": "18-52s",
        "camera_framing_note": "Keep main subject centered without blur or edge cutoff.",
        "scanner_profile": "PRE_RENDER_FRAME_AUDIT | REJECT_BLUR_OR_OVERZOOM | ENFORCE_PRIMARY_AUDIO_ONLY | SMART_SILENCE_OUTRO_CUT | PREVENT_DOUBLE_SUBTITLES",
        "required_hashtags": [],
        "required_mentions": [],
        "extracted_rules": [],
    }


def build_rules_schema_with_ai(full_text, campaign_name, creator_brand, explicit_platforms, all_user_urls, compliance_flags, niche_hint=""):
    ai_res = ai_brain.analyze_brief_stage2(campaign_name, full_text, all_user_urls) or {}
    low = f"{campaign_name} {full_text}".lower()
    urls_low = " ".join(all_user_urls).lower()

    if scout_analyzer and hasattr(scout_analyzer, "analyze_campaign_production_blueprint"):
        blueprint = scout_analyzer.analyze_campaign_production_blueprint(
            campaign_name,
            f"{full_text}\n{' '.join(all_user_urls)}",
            niche=niche_hint,
        )
    else:
        blueprint = _fallback_blueprint(campaign_name, full_text)

    ai_lang = str(ai_res.get("language", "")).lower()
    if ai_lang in ("fr", "en"):
        language = ai_lang
    else:
        is_fr = any(w in low for w in ["français", "french", "martingale", "investissement", "épisode"])
        language = "fr" if is_fr else "en"
    if "must be in english" in low or "english captions" in low or "subtitles must be in english" in low:
        language = "en"

    archetype = blueprint.get("archetype", "GENERAL_CREATOR_CLIPS")
    ai_mode = str(ai_res.get("content_mode", "")).lower()
    if archetype == "GAMING_STREAMER" or any(sig in urls_low for sig in ("/live", "/streams", "twitch.tv", "kick.com")):
        content_mode = "gaming_visual"
    elif ai_mode == "gaming_visual":
        content_mode = "gaming_visual"
    else:
        content_mode = "gaming_visual"

    ai_plats = [str(p).lower().strip() for p in ai_res.get("target_platforms", []) if str(p).lower().strip() in ("tiktok", "instagram", "youtube")]
    det_plats = []
    if any(k in low for k in ("tiktok", "tik tok")):
        det_plats.append("tiktok")
    if any(k in low for k in ("instagram", "reels")):
        det_plats.append("instagram")
    if any(k in low for k in ("youtube", "shorts")):
        det_plats.append("youtube")
    final_platforms = ai_plats or det_plats or explicit_platforms or ["tiktok", "instagram", "youtube"]

    min_dur = float(blueprint.get("duration_min_sec", 18))
    max_dur = float(blueprint.get("duration_max_sec", 48))
    try:
        a_min, a_max = float(ai_res.get("min_duration_sec", 0)), float(ai_res.get("max_duration_sec", 0))
        if 10.0 <= a_min < a_max <= 55.0:
            min_dur, max_dur = a_min, min(52.0, a_max)
    except Exception:
        pass
    min_dur = max(10.0, min(min_dur, 40.0))
    max_dur = min(54.0, max(min_dur + 8.0, max_dur))

    plat_mentions = extract_platform_specific_mentions(full_text, ai_res.get("platform_mentions", {}))
    all_mentions = list(
        dict.fromkeys(
            plat_mentions["tiktok"]
            + plat_mentions["instagram"]
            + plat_mentions["youtube"]
            + blueprint.get("required_mentions", [])
            + [m for m in ai_res.get("required_mentions", []) if isinstance(m, str) and m.startswith("@")]
            + re.findall(r"@[a-zA-Z0-9_.-]{2,30}", full_text)
        )
    )
    explicit_all = set(plat_mentions["tiktok"] + plat_mentions["instagram"] + plat_mentions["youtube"])
    all_mentions = [
        m for m in all_mentions
        if (m in explicit_all) or (f"youtube.com/{m}".lower() not in urls_low)
    ]
    for p_k in ("tiktok", "instagram", "youtube"):
        if not plat_mentions[p_k]:
            plat_mentions[p_k] = all_mentions[:4]

    mandatory_notes, priority_tags = extract_mandatory_caption_notes(full_text)
    hashtags = list(
        dict.fromkeys(
            priority_tags
            + blueprint.get("required_hashtags", [])
            + [h for h in ai_res.get("required_hashtags", []) if isinstance(h, str) and h.startswith("#")]
            + re.findall(r"#[a-zA-Z0-9_éèêàùç]{2,30}", full_text)
        )
    )
    if not hashtags:
        hashtags = ["#gaming", "#clips", "#viral", "#shorts"] if content_mode == "gaming_visual" else ["#clips", "#viral", "#fyp", "#shorts"]

    no_branding = any(k in low for k in ("no added watermarks", "third-party branding", "no watermark"))
    must_edit_cut = bool(ai_res.get("must_edit_cut", False)) or any(k in low for k in ("no raw clips", "must be edited", "edited + cut", "edited and cut", "not basic clips"))
    require_creator_focus = (
        bool(compliance_flags.get("requires_face_visible"))
        or content_mode in ("gaming_visual", "product_demo")
        or any(k in low for k in ("main focus", "must appear", "streamer"))
    )
    allow_hook = False if (content_mode in ("gaming_visual", "product_demo") or no_branding) else bool(ai_res.get("allow_top_hook_overlay", True))

    ai_constraints = str(ai_res.get("owner_constraints", "")).strip()
    bp_rules_str = " | ".join(blueprint.get("extracted_rules", [])[:3])
    constraints_parts = [p for p in (mandatory_notes, bp_rules_str, ai_constraints) if p]
    constraints = " | ".join(dict.fromkeys(constraints_parts))[:700]

    prod_kws = [str(k).lower().strip() for k in ai_res.get("product_keywords", []) if isinstance(k, str) and len(k.strip()) >= 3]
    ai_source_urls = [normalize_video_platform_url(u) for u in ai_res.get("source_video_urls", []) if isinstance(u, str) and is_real_asset_url(u)]
    ai_doc_urls = [clean_and_normalize_url(u) for u in ai_res.get("rule_doc_urls", []) if isinstance(u, str)]
    ai_ignore = {normalize_video_platform_url(u) for u in (ai_res.get("example_urls", []) + ai_res.get("ignore_urls", [])) if isinstance(u, str)}

    print(
        f"🧠 [Stage 2 Smart Blueprint] Archetype={archetype} | Mode={content_mode} | Layout={blueprint['recommended_layout']} "
        f"| Frame={blueprint['framing_angle_mode']} | Lang={language.upper()} | Dur={min_dur:.0f}-{max_dur:.0f}s "
        f"| Mentions={all_mentions[:4]} | Cutoff={compliance_flags.get('min_upload_date') or 'none'}"
    )

    return {
        "language": language,
        "content_mode": content_mode,
        "production_blueprint": blueprint,
        "require_creator_focus": require_creator_focus,
        "must_edit_cut": must_edit_cut,
        "product_keywords": prod_kws,
        "target_platforms": final_platforms,
        "min_duration_sec": min_dur,
        "max_duration_sec": max_dur,
        "platform_mentions": plat_mentions,
        "required_mentions": all_mentions[:5],
        "required_hashtags": hashtags[:8],
        "no_third_party_branding": no_branding,
        "allow_top_hook_overlay": allow_hook,
        "owner_constraints": constraints,
        "compliance_flags": compliance_flags,
        "topic_keywords": [str(k).lower() for k in ai_res.get("topic_keywords", []) if isinstance(k, str)][:25],
        "ai_source_urls": ai_source_urls,
        "ai_doc_urls": ai_doc_urls,
        "ai_ignore_urls": list(ai_ignore),
    }


def normalize_to_pool_clip(raw_path, dest_path, max_len=56.0, mute_audio=False):
    dur = get_duration(raw_path)
    if dur < 7.0:
        return False
    w, h = get_video_dimensions(raw_path)
    if h > w and w > 0:
        vf_scale = "scale='min(1080,iw)':-2:flags=lanczos"
    else:
        vf_scale = "scale=-2:'min(1080,ih)':flags=lanczos"

    clip_d = min(max_len, max(7.0, dur - 0.1))
    cmd = [
        "ffmpeg", "-y", "-i", raw_path, "-t", f"{clip_d:.2f}",
        "-vf", vf_scale, "-r", "30",
        "-c:v", "libx264", "-preset", "superfast", "-crf", "18",
        "-maxrate", "14M", "-bufsize", "28M", "-pix_fmt", "yuv420p",
    ]
    if mute_audio:
        cmd.append("-an")
    else:
        cmd.extend(["-c:a", "aac", "-b:a", "192k"])
    cmd.append(dest_path)

    run_cmd(cmd, timeout=180)
    return get_duration(dest_path) >= 7.0


def write_compliance_step_summary(c_name, compliance_flags, saved_banners, saved_logos, saved_anim, saved_audio, saved_vids, link_audit=None):
    step_summary = os.environ.get("GITHUB_STEP_SUMMARY", "").strip()
    lines = [
        f"## 🎯 Stage 2 Harvest Summary — {c_name}",
        f"- **Primary Videos:** `{len(saved_vids)}` | **Banners:** `{len(saved_banners)}` | **Logos:** `{len(saved_logos)}` | **Animated Overlays:** `{len(saved_anim)}` | **Campaign Audio:** `{len(saved_audio)}`",
    ]
    if link_audit:
        lines.append(f"- 🔗 **Inspected Campaign Links:** `{len(link_audit)}`")
    if compliance_flags.get("min_upload_date"):
        lines.append(f"- 📅 **Freshness Cutoff Enforced:** `{compliance_flags['min_upload_date']}`+")
    if compliance_flags.get("requires_banner_overlay"):
        status = "✅ Banner/Logo harvested & ready for Stage 3" if (saved_banners or saved_logos or saved_anim) else "⚠️ Banner required by doc, verify Assets folder!"
        lines.append(f"- 🏷️ **Banner Requirement:** {status}")
    if compliance_flags.get("requires_bio_link"):
        lines.append("- ⚠️ **MANUAL ACCOUNT CHECK:** Campaign doc mentions putting creator link(s) in account Bio.")
    if compliance_flags.get("requires_community_join"):
        lines.append(f"- ⚠️ **MANUAL JOIN REQUIRED:** {', '.join(compliance_flags['requires_community_join'])}")
    if compliance_flags.get("requires_analytics_proof"):
        lines.append("- 📊 **Payout Verification:** Screen recording of video analytics required at min views.")
    if compliance_flags.get("tier1_requirement"):
        lines.append(f"- 🌍 **Audience Target:** {compliance_flags['tier1_requirement']}")

    print("\n📋 [Campaign Compliance Audit]")
    for ln in lines[1:]:
        print("  ", ln)

    if step_summary:
        try:
            with open(step_summary, "a", encoding="utf-8") as sf:
                sf.write("\n".join(lines) + "\n\n")
        except Exception:
            pass


def harvest_single_brief(b_meta):
    c_name = b_meta["campaign_name"]
    print(f"\n🎯 [Stage 2] Processing '{c_name}' ({b_meta['payout_rate']})")
    print(f"🔗 [Valid Asset/Rule URLs in Brief] {b_meta['asset_urls']}")

    blacklist = load_source_blacklist()
    all_docs = [b_meta["full_brief_raw"]]
    expanded_urls = list(b_meta["asset_urls"])
    collected_example_urls = list(b_meta.get("example_urls") or [])
    link_audit = {}

    visited_docs = set()
    visited_gdrive_folders = set()
    visited_dropbox = set()
    generic_pages_inspected = 0

    gdrive_video_queue = []
    dropbox_video_queue = []
    local_video_queue = []

    asset_bundle = {
        "banner_overlays": [],
        "logo_overlays": [],
        "animated_overlays": [],
        "broll_images": [],
        "campaign_audio": [],
    }

    print("📚 [Phase 1] Inspecting ALL campaign URLs (Docs, Sheets, Notion, Cloud, & Universal Web Pages)...")
    idx_u = 0
    while idx_u < len(expanded_urls) and idx_u < 45:
        u = expanded_urls[idx_u]
        idx_u += 1
        if u in visited_docs:
            continue
        ul = u.lower()
        parsed_u = urlparse(u)
        host = (parsed_u.netloc or "").lower().split(":")[0]
        path_low = (parsed_u.path or "").lower()

        if "docs.google.com/document" in ul:
            visited_docs.add(u)
            txt, hidden_links, ex_links = fetch_google_doc_text_and_links(u)
            link_audit[u] = "google_doc"
            collected_example_urls.extend(ex_links)
            if txt:
                all_docs.append(txt)
            for hu in hidden_links:
                if is_real_asset_url(hu) and hu not in expanded_urls:
                    expanded_urls.append(hu)
        elif "docs.google.com/spreadsheets" in ul:
            visited_docs.add(u)
            sh = fetch_google_sheet_text(u)
            link_audit[u] = "google_sheet"
            if sh:
                all_docs.append(sh[:5000])
                for cu in extract_all_clean_urls(sh):
                    if is_real_asset_url(cu) and cu not in expanded_urls:
                        expanded_urls.append(cu)
        elif is_notion_url(u):
            visited_docs.add(u)
            nt_txt, nt_links, ex_links = fetch_notion_page_text_and_links(u)
            link_audit[u] = "notion_page"
            collected_example_urls.extend(ex_links)
            if nt_txt:
                all_docs.append(f"[Notion Rules]\n{nt_txt}")
            for cu in nt_links:
                if is_real_asset_url(cu) and cu not in expanded_urls:
                    expanded_urls.append(cu)
        elif is_link_hub_url(u):
            visited_docs.add(u)
            hub_txt, hub_links = fetch_link_hub_text_and_links(u)
            link_audit[u] = "link_hub"
            if hub_txt:
                all_docs.append(f"[Link Hub]\n{hub_txt}")
            for cu in hub_links:
                if is_real_asset_url(cu) and cu not in expanded_urls:
                    expanded_urls.append(cu)
        elif "drive.google.com" in ul and ("/folders/" in ul or "drive/u/" in ul):
            visited_docs.add(u)
            d_docs, d_urls, d_ex, d_vids = inventory_gdrive_folder(
                u, TEMP_DL, asset_bundle, local_video_queue, depth=0, visited_folders=visited_gdrive_folders
            )
            link_audit[u] = f"gdrive_folder({len(d_vids)}_vids)"
            all_docs.extend(d_docs)
            collected_example_urls.extend(d_ex)
            for du in d_urls:
                if is_real_asset_url(du) and du not in expanded_urls:
                    expanded_urls.append(du)
            for vc in d_vids:
                if vc["id"] not in [x["id"] for x in gdrive_video_queue]:
                    gdrive_video_queue.append(vc)
        elif "dropbox.com" in ul:
            visited_docs.add(u)
            x_docs, x_urls, x_vids = inventory_dropbox_url(
                u, TEMP_DL, asset_bundle, local_video_queue, depth=0, visited_dbx=visited_dropbox
            )
            link_audit[u] = f"dropbox({len(x_vids)}_vids)"
            all_docs.extend(x_docs)
            for xu in x_urls:
                if is_real_asset_url(xu) and xu not in expanded_urls:
                    expanded_urls.append(xu)
            for vc in x_vids:
                if vc["source"] == "local":
                    local_video_queue.append(vc)
                elif vc["url"] not in [x["url"] for x in dropbox_video_queue]:
                    dropbox_video_queue.append(vc)
        elif _host_matches(host, ("onedrive.live.com", "1drv.ms", "sharepoint.com", "mediafire.com", "gofile.io", "pixeldrain.com")) or (
            is_direct_downloadable_file_url(u) and not VIDEO_EXT_RE.search(path_low)
        ):
            visited_docs.add(u)
            o_docs, o_urls = inventory_other_cloud_or_direct_url(u, TEMP_DL, asset_bundle, local_video_queue)
            link_audit[u] = "cloud_or_direct_file"
            all_docs.extend(o_docs)
            for ou in o_urls:
                if is_real_asset_url(ou) and ou not in expanded_urls:
                    expanded_urls.append(ou)
        elif (
            "drive.google.com/file/d/" in ul
            or "drive.google.com/open?id=" in ul
            or is_known_video_or_social_media_url(u)
            or VIDEO_EXT_RE.search(path_low)
        ):
            link_audit[u] = "queued_media_phase2"
            continue
        elif generic_pages_inspected < MAX_GENERIC_PAGES:
            visited_docs.add(u)
            generic_pages_inspected += 1
            g_docs, g_urls, g_ex, g_status = fetch_generic_campaign_page(
                u, TEMP_DL, asset_bundle, local_video_queue
            )
            link_audit[u] = f"generic_web:{g_status}"
            all_docs.extend(g_docs)
            collected_example_urls.extend(g_ex)
            for gu in g_urls:
                if is_real_asset_url(gu) and gu not in expanded_urls:
                    expanded_urls.append(gu)
        else:
            link_audit[u] = "skipped_generic_page_limit"

    combined_rules_text = "\n\n".join(doc for doc in all_docs if doc and doc.strip())
    compliance_flags = extract_compliance_flags(combined_rules_text, asset_bundle)
    min_upload_date = compliance_flags.get("min_upload_date", "")

    print(
        f"🧠 [Phase 1 Complete] Context={len(combined_rules_text)} chars | InspectedLinks={len(link_audit)} | "
        f"DriveVids={len(gdrive_video_queue)} | DropboxVids={len(dropbox_video_queue)} | "
        f"Banners={len(asset_bundle['banner_overlays'])} | Logos={len(asset_bundle['logo_overlays'])} | "
        f"Audio={len(asset_bundle['campaign_audio'])}"
    )

    m_url = re.search(r"https?://[^\s]+", b_meta.get("full_brief_raw", ""))
    camp_u = m_url.group(0) if m_url else ""

    is_restricted, rule_snippet = detect_us_only_or_strict_tier1(combined_rules_text)
    if is_restricted:
        write_early_rejection_file(
            campaign_name=c_name,
            campaign_url=camp_u,
            reason_detail=rule_snippet,
            brief_filepath=b_meta["filepath"],
        )
        return "EARLY_REJECTED"

    if not is_strict_gaming_campaign(c_name, combined_rules_text, b_meta.get("niche", "")):
        write_early_rejection_file(
            campaign_name=c_name,
            campaign_url=camp_u,
            reason_detail="Full linked rules confirmed non-gaming campaign (strict gaming-only pipeline).",
            brief_filepath=b_meta["filepath"],
            reason_title="Non-gaming campaign excluded",
        )
        return "EARLY_REJECTED"

    rules = build_rules_schema_with_ai(
        combined_rules_text,
        c_name,
        b_meta["creator_brand"],
        b_meta["allowed_platforms"],
        expanded_urls,
        compliance_flags=compliance_flags,
        niche_hint=b_meta.get("niche", ""),
    )

    ignore_set = set(rules["ai_ignore_urls"]) | set(collected_example_urls)
    remaining_urls = [
        u for u in list(dict.fromkeys(expanded_urls + rules["ai_source_urls"]))
        if u not in ignore_set and u not in visited_docs and is_real_asset_url(u)
    ]

    real_raw_videos = []
    fallback_videos = []
    clean_bg_videos = []
    cta_overlays = []

    for l_item in local_video_queue:
        if len(real_raw_videos) >= 3 and len(clean_bg_videos) >= 2:
            break
        classify_video_candidate(
            l_item["path"], l_item["label"], real_raw_videos, fallback_videos,
            cta_overlays, clean_bg_videos, asset_bundle, rules, blacklist=blacklist,
        )

    for u in list(remaining_urls):
        ul = u.lower()
        if "drive.google.com/file/d/" in ul or "drive.google.com/open?id=" in ul:
            m_fid = re.search(r"(?:/file/d/|id=)([a-zA-Z0-9_-]{20,})", u)
            if m_fid:
                fid = m_fid.group(1)
                p_single = download_gdrive_file(fid, f"drive_{fid[:8]}", TEMP_DL, expected_kind="unknown")
                if p_single:
                    det_k, _ = detect_local_file_kind(p_single, f"drive_{fid[:8]}")
                    if det_k in ("image", "audio", "doc_file", "archive"):
                        _route_local_asset_file(p_single, f"drive_{fid[:8]}", all_docs, remaining_urls, local_video_queue, asset_bundle, TEMP_DL, source_tag="Drive")
                    elif det_k == "video":
                        classify_video_candidate(
                            p_single, f"drive_{fid[:8]}.mp4", real_raw_videos, fallback_videos,
                            cta_overlays, clean_bg_videos, asset_bundle, rules, source_key=f"gdrive:{fid}", blacklist=blacklist,
                        )
            remaining_urls.remove(u)

    if gdrive_video_queue and len(real_raw_videos) < 3:
        print("⬇️ [Phase 2 - Google Drive] Inspecting Drive video candidates...")
        for g_item in gdrive_video_queue[:12]:
            if len(real_raw_videos) >= 3:
                break
            src_key = f"gdrive:{g_item['id']}"
            if src_key in blacklist:
                print(f"   ⏭️ Skipping blacklisted Drive video '{g_item['label']}'")
                continue
            print(f"   ⬇️ Downloading Drive video: '{g_item['label']}'...")
            pv = download_gdrive_file(g_item["id"], g_item["label"], TEMP_DL, expected_kind="video")
            if pv:
                classify_video_candidate(
                    pv, g_item["label"], real_raw_videos, fallback_videos,
                    cta_overlays, clean_bg_videos, asset_bundle, rules, source_key=src_key, blacklist=blacklist,
                )

    if dropbox_video_queue and len(real_raw_videos) < 3:
        sorted_dbx = sorted(dropbox_video_queue, key=lambda x: (x.get("bytes") or 0) if (x.get("bytes") or 0) > 50000 else 10**12)
        print(f"⬇️ [Phase 2 - Dropbox] Inspecting from {len(sorted_dbx)} Dropbox video(s)...")
        for idx_dbx, d_item in enumerate(sorted_dbx[:10]):
            if len(real_raw_videos) >= 3:
                break
            src_key = f"dropbox:{d_item['url']}"
            if src_key in blacklist:
                continue
            safe_l = re.sub(r"[^a-zA-Z0-9._-]", "_", d_item["label"])
            if not VIDEO_EXT_RE.search(safe_l):
                safe_l += ".mp4"
            out_p = os.path.join(TEMP_DL, f"dbx_{idx_dbx:02d}_{safe_l}")
            pv = _download_dropbox_single_file(d_item["url"], out_p, max_mb=950)
            if pv:
                classify_video_candidate(
                    pv, d_item["label"], real_raw_videos, fallback_videos,
                    cta_overlays, clean_bg_videos, asset_bundle, rules, source_key=src_key, source_url=d_item["url"], blacklist=blacklist,
                )

    stream_and_other_urls = []
    yt_source_urls = []
    for u in remaining_urls:
        ul = u.lower()
        if "youtube.com" in ul or "youtu.be" in ul:
            yt_source_urls.append(u)
        elif "soundcloud.com" in ul:
            out_a = os.path.join(TEMP_DL, f"sc_audio_{len(asset_bundle['campaign_audio'])}.mp3")
            run_cmd(["yt-dlp", "-x", "--audio-format", "mp3", "-o", out_a, u], timeout=90)
            if os.path.exists(out_a):
                classify_audio_asset(out_a, "soundcloud_track.mp3", asset_bundle)
        else:
            stream_and_other_urls.append(u)

    for idx_o, oth_u in enumerate(list(dict.fromkeys(stream_and_other_urls))):
        if len(real_raw_videos) >= 3:
            break
        src_key = f"univ:{oth_u}"
        if src_key in blacklist:
            continue
        needed = 3 - len(real_raw_videos)
        clips = download_universal_video_smart(oth_u, TEMP_DL, idx_tag=idx_o, max_slices=needed, min_upload_date=min_upload_date)
        for cp, cp_label in clips:
            classify_video_candidate(
                cp, cp_label, real_raw_videos, fallback_videos,
                cta_overlays, clean_bg_videos, asset_bundle, rules, source_key=src_key, source_url=oth_u, blacklist=blacklist,
            )

    if len(real_raw_videos) < 3 and yt_source_urls:
        yt_video_queue = []
        for u in yt_source_urls:
            ul = u.lower()
            if is_youtube_channel_or_tab_url(u):
                yt_video_queue.extend(resolve_youtube_channel_to_videos(u, min_upload_date=min_upload_date))
            elif "youtube.com/watch?v=" in ul or "youtu.be/" in ul:
                yt_video_queue.append(u)

        for yt_u in list(dict.fromkeys(yt_video_queue)):
            if len(real_raw_videos) >= 3:
                break
            src_key = f"yt:{yt_u}"
            if src_key in blacklist:
                continue
            needed = 3 - len(real_raw_videos)
            clips = download_youtube_smart_slices(yt_u, TEMP_DL, max_slices=needed, min_upload_date=min_upload_date)
            for cp, cp_label in clips:
                classify_video_candidate(
                    cp, cp_label, real_raw_videos, fallback_videos,
                    cta_overlays, clean_bg_videos, asset_bundle, rules, source_key=src_key, source_url=yt_u, blacklist=blacklist,
                )

    if not real_raw_videos and not fallback_videos:
        disc_status, disc_payload = auto_discover_official_youtube_videos(
            c_name, combined_rules_text, rules, min_upload_date=min_upload_date, max_candidates=5
        )
        if disc_status == "PRIVATE_REQUIRED":
            write_early_rejection_file(
                campaign_name=c_name,
                campaign_url=camp_u,
                reason_detail=str(disc_payload),
                brief_filepath=b_meta["filepath"],
                reason_title="Private or original user-recorded footage required (no public YouTube source)",
            )
            return "EARLY_REJECTED"
        if disc_status == "FOUND" and isinstance(disc_payload, list):
            for cand in disc_payload:
                if len(real_raw_videos) >= 3:
                    break
                auto_u = cand.get("url") or ""
                if not auto_u:
                    continue
                src_key = f"yt_auto:{auto_u}"
                if src_key in blacklist:
                    continue
                needed = max(1, 3 - len(real_raw_videos))
                clips = download_youtube_smart_slices(auto_u, TEMP_DL, max_slices=needed, min_upload_date=min_upload_date)
                for cp, cp_label in clips:
                    classify_video_candidate(
                        cp, cp_label, real_raw_videos, fallback_videos,
                        cta_overlays, clean_bg_videos, asset_bundle, rules, source_key=src_key, source_url=auto_u, blacklist=blacklist,
                    )

    real_raw_videos.sort(key=lambda x: (x["profile"]["sharpness_score"], x["profile"]["width"]), reverse=True)
    fallback_videos.sort(key=lambda x: (x["profile"]["sharpness_score"], x["profile"]["width"]), reverse=True)

    final_video_pool = list(real_raw_videos)
    if len(final_video_pool) < 3 and fallback_videos:
        needed = 3 - len(final_video_pool)
        print(f"ℹ️ [Fallback Pool] Adding {min(needed, len(fallback_videos))} campaign clip(s) (Stage 3 Guard active).")
        final_video_pool.extend(fallback_videos[:needed])

    if not final_video_pool:
        if cta_overlays or asset_bundle["banner_overlays"] or asset_bundle["logo_overlays"]:
            print("❌ [Assets-Only Warning] Harvested overlays/banners, but NO quality-verified raw video clips could be downloaded.")
        else:
            print("❌ [Harvest Failed] Could not download any quality-verified primary video clips from the provided links.")
        return False

    for item in os.listdir(POOL_DIR):
        if item in ("daily_campaigns_ledger.json", "source_blacklist.json"):
            continue
        if item == "manifest.json" or item.lower().endswith((".mp4", ".mov", ".webm", ".png", ".jpg", ".jpeg", ".webp", ".gif", ".mp3", ".wav", ".m4a")):
            try:
                os.remove(os.path.join(POOL_DIR, item))
            except Exception:
                pass

    saved_files = []
    clip_profiles = {}
    for idx, item in enumerate(final_video_pool[:3], start=1):
        rv = item["path"]
        prof = item["profile"]
        dest = os.path.join(POOL_DIR, f"source_clip_{idx:02d}.mp4")
        if normalize_to_pool_clip(rv, dest, max_len=56.0, mute_audio=False):
            fname = os.path.basename(dest)
            size_mb = os.path.getsize(dest) / (1024 * 1024)
            w_out, h_out = get_video_dimensions(dest)
            prof["normalized_width"] = w_out
            prof["normalized_height"] = h_out
            prof["normalized_duration_sec"] = round(get_duration(dest), 2)
            saved_files.append(fname)
            clip_profiles[fname] = prof
            print(
                f"📦 Saved PRIMARY clip #{idx}: {dest} ({prof['normalized_duration_sec']}s | {w_out}x{h_out} | "
                f"{size_mb:.1f} MB | Frame={prof['recommended_clip_framing']} | MaxZoom={prof['recommended_max_zoom']}x)"
            )

    if not saved_files:
        return False

    saved_bg_files = []
    bg_profiles = {}
    for idx_bg, bg_item in enumerate(clean_bg_videos[:2], start=1):
        dest_bg = os.path.join(POOL_DIR, f"bg_silent_{idx_bg:02d}.mp4")
        if normalize_to_pool_clip(bg_item["path"], dest_bg, max_len=56.0, mute_audio=True):
            bg_name = os.path.basename(dest_bg)
            saved_bg_files.append(bg_name)
            bg_profiles[bg_name] = bg_item["profile"]
            print(f"🎮 Saved SILENT BACKGROUND #{idx_bg}: {dest_bg} (Audio Muted 100%)")

    saved_banners = []
    for i, b_it in enumerate(asset_bundle["banner_overlays"][:3], start=1):
        ext = b_it.get("ext") or ".png"
        fn = f"banner_overlay_{i:02d}{ext}"
        shutil.copy2(b_it["path"], os.path.join(POOL_DIR, fn))
        saved_banners.append({k: b_it[k] for k in ("label", "width", "height", "aspect_ratio", "has_alpha", "kind")} | {"file": fn})
        print(f"🏷️ Saved BANNER OVERLAY #{i}: {fn} ({b_it['width']}x{b_it['height']})")

    saved_logos = []
    for i, l_it in enumerate(asset_bundle["logo_overlays"][:3], start=1):
        ext = l_it.get("ext") or ".png"
        fn = f"logo_overlay_{i:02d}{ext}"
        shutil.copy2(l_it["path"], os.path.join(POOL_DIR, fn))
        saved_logos.append({k: l_it[k] for k in ("label", "width", "height", "aspect_ratio", "has_alpha", "kind")} | {"file": fn})
        print(f"🔖 Saved LOGO OVERLAY #{i}: {fn} ({l_it['width']}x{l_it['height']})")

    saved_anim = []
    for i, a_it in enumerate(asset_bundle["animated_overlays"][:2], start=1):
        ext = os.path.splitext(a_it["path"])[1].lower() or ".mp4"
        fn = f"anim_overlay_{i:02d}{ext}"
        shutil.copy2(a_it["path"], os.path.join(POOL_DIR, fn))
        saved_anim.append({"file": fn, "label": a_it["label"], "width": a_it["width"], "height": a_it["height"], "duration_sec": a_it["duration_sec"], "bg_type": a_it["bg_type"]})
        print(f"✨ Saved ANIMATED OVERLAY #{i}: {fn} ({a_it['bg_type']})")

    saved_broll_imgs = []
    for i, im_it in enumerate(asset_bundle["broll_images"][:5], start=1):
        ext = im_it.get("ext") or ".jpg"
        fn = f"broll_img_{i:02d}{ext}"
        shutil.copy2(im_it["path"], os.path.join(POOL_DIR, fn))
        saved_broll_imgs.append({"file": fn, "label": im_it["label"], "width": im_it["width"], "height": im_it["height"]})

    saved_audio = []
    for i, au_it in enumerate(asset_bundle["campaign_audio"][:2], start=1):
        ext = os.path.splitext(au_it["path"])[1].lower() or ".mp3"
        fn = f"campaign_audio_{i:02d}{ext}"
        shutil.copy2(au_it["path"], os.path.join(POOL_DIR, fn))
        saved_audio.append({"file": fn, "label": au_it["label"], "duration_sec": au_it["duration_sec"]})
        print(f"🎵 Saved CAMPAIGN AUDIO #{i}: {fn} ({au_it['duration_sec']}s)")

    saved_overlay = ""
    if cta_overlays:
        ov_dest = os.path.join(POOL_DIR, "cta_overlay.mp4")
        shutil.copy2(cta_overlays[0], ov_dest)
        saved_overlay = "cta_overlay.mp4"
        print(f"🏷️ Saved campaign CTA overlay banner: {ov_dest}")

    manifest = {
        "campaign_name": c_name,
        "creator_brand": b_meta["creator_brand"] or c_name,
        "payout_rate": b_meta["payout_rate"],
        "payout_numeric": b_meta["payout_numeric"],
        "allowed_platforms": rules["target_platforms"],
        "pool_videos": saved_files,
        "background_videos": saved_bg_files,
        "clip_profiles": clip_profiles,
        "background_profiles": bg_profiles,
        "cta_overlay": saved_overlay,
        "banner_overlays": saved_banners,
        "logo_overlays": saved_logos,
        "animated_overlays": saved_anim,
        "broll_images": saved_broll_imgs,
        "campaign_audio": saved_audio,
        "compliance_flags": compliance_flags,
        "link_audit": link_audit,
        "production_blueprint": rules["production_blueprint"],
        "rules_schema": rules,
        "full_instructions": combined_rules_text[:18000],
    }
    with open(os.path.join(POOL_DIR, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)

    write_compliance_step_summary(c_name, compliance_flags, saved_banners, saved_logos, saved_anim, saved_audio, saved_files, link_audit=link_audit)
    mark_campaign_completed_today(c_name)
    return True


def main():
    print(f"🚀 [Stage 2] Universal AI Harvester + Asset Classifier + Pre-Harvest Scanner (Brain: {ai_brain.get_active_ai_backend()})...")
    briefs = select_target_briefs()
    if not briefs:
        if os.environ.get("TARGET_BRIEF_FILE"):
            sys.exit(1)
        print("⏸️ [Idle] No campaign briefs with user links or rules found in Daily_Briefs/.")
        sys.exit(0)

    for b_meta in briefs:
        outcome = harvest_single_brief(b_meta)
        if outcome == "EARLY_REJECTED":
            shutil.rmtree(TEMP_DL, ignore_errors=True)
            print("🛑 [Early Stop] Halted remaining stages early to save GitHub Actions minutes.")
            sys.exit(0)
        if outcome is True:
            shutil.rmtree(TEMP_DL, ignore_errors=True)
            print(f"✅ STAGE 2 SUCCESS: Quality-Verified Pool & Assets Ready for Stage 3 -> '{b_meta['campaign_name']}'")
            sys.exit(0)

    print("❌ STAGE 2 FAILED: No quality-verified footage could be harvested.")
    sys.exit(1)


if __name__ == "__main__":
    main()
