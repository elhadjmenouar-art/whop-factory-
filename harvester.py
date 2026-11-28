from datetime import datetime, timezone
import glob
import html as html_lib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from urllib.parse import parse_qs, unquote, urlencode, urlparse, urlunparse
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
POOL_DIR = "Harvested_Pool"
TEMP_DL = "temp_stage2_dl"
LEDGER_FILE = os.path.join(POOL_DIR, "daily_campaigns_ledger.json")
BLACKLIST_FILE = os.path.join(POOL_DIR, "source_blacklist.json")

os.makedirs(POOL_DIR, exist_ok=True)
os.makedirs(TEMP_DL, exist_ok=True)

MIN_ACCEPTABLE_WIDTH = 420
MIN_ACCEPTABLE_HEIGHT = 360
MIN_ACCEPTABLE_SHARPNESS = 16.0

STRICT_BANNED_KEYWORDS = [
    "casino", "roulette", "gambling", "betting", "sportsbook", "poker", "blackjack",
    "slot machine", "slots", "stake.com", "roobet", "1xbet", "bet365", "parions",
    "pari sportif", "jeux d'argent", "porn", "porno", "xxx", "nsfw", "onlyfans",
    "only fans", "fanvue", "ai girl", "ai girlfriend", "creatorinseconds",
    "nudity", "nude", "naked", "strip", "sex", "erotic", "camgirl", "escort",
    "dating app", "tinder", "bumble", "hookup", "rencontre coquine",
]

NON_ASSET_HOSTS = {
    "whop.com", "www.whop.com",
    "contentrewards.com", "www.contentrewards.com",
    "t.me", "telegram.me", "www.telegram.me",
    "discord.gg", "discord.com", "www.discord.com",
    "twitter.com", "www.twitter.com", "mobile.twitter.com",
    "x.com", "www.x.com", "mobile.x.com",
    "tiktok.com", "www.tiktok.com", "vt.tiktok.com", "vm.tiktok.com", "m.tiktok.com",
    "instagram.com", "www.instagram.com",
    "facebook.com", "www.facebook.com", "fb.watch",
}

KNOWN_DOC_OR_STORAGE_DOMAINS = (
    "docs.google.com",
    "drive.google.com",
    "dropbox.com",
    "dropboxusercontent.com",
    "notion.so",
    "notion.site",
    "notion.com",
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
)

BACKGROUND_ROLE_HINTS = (
    "subway surfers", "subway_surfers", "satisfying", "parkour", "slime",
    "soap cutting", "kinetic sand", "b-roll", "broll", "b_roll", "background",
    "bg_clip", "bg_video", "bottom_clip", "split_bg", "no_copyright_gameplay",
    "gta_ramp", "mega_ramp", "minecraft_parkour", "temple_run",
)

VIDEO_EXT_RE = re.compile(r"\.(?:mp4|mov|mkv|webm|m4v|avi)\b", flags=re.IGNORECASE)
DOC_EXT_RE = re.compile(r"\.(?:txt|md|pdf|docx|doc|xlsx|xls|csv)\b", flags=re.IGNORECASE)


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


def build_safe_url(host_parts, path_parts=None):
    base = "https://" + ".".join(host_parts)
    if path_parts:
        base += "/" + "/".join(p.strip("/") for p in path_parts if p)
    return base


def clean_and_normalize_url(raw_url):
    u = html_lib.unescape(str(raw_url)).strip().replace("[", "").replace("]", "")
    if "](" in u:
        u = u.split("](")[-1]
    m = re.search(r"https?://[^\s\"'<>)\]]+", u)
    if m:
        u = m.group(0)
    u = u.rstrip(".,;)]>'\"")
    u = re.sub(r"^Https://", "https://", u)
    u = re.sub(r"^Http://", "http://", u)
    return u


def unwrap_google_redirect(url):
    clean_u = clean_and_normalize_url(url)
    try:
        parsed = urlparse(clean_u)
        if "google.com" in (parsed.netloc or "").lower() and parsed.path.startswith("/url"):
            qs = parse_qs(parsed.query)
            target = qs.get("q") or qs.get("url")
            if target and target[0]:
                return clean_and_normalize_url(unquote(target[0]))
    except Exception:
        pass
    return clean_u


def extract_all_clean_urls(text):
    if not text:
        return []
    norm = re.sub(r"\bHttps://", "https://", str(text))
    norm = re.sub(r"\bHttp://", "http://", norm)
    out = []
    for rm in re.findall(r"https?://[^\s\"'<>)\]]+", norm):
        cu = unwrap_google_redirect(rm)
        if cu and len(cu) > 12 and cu not in out:
            out.append(cu)
    return out


def _host_matches(host, domain_tuple):
    h = (host or "").lower().split(":")[0]
    return any(h == d or h.endswith("." + d) for d in domain_tuple)


def is_notion_url(u):
    try:
        host = (urlparse(u.strip()).netloc or "").lower().split(":")[0]
    except Exception:
        return False
    return _host_matches(host, ("notion.so", "notion.site", "notion.com"))


def is_direct_media_or_doc_file_url(u):
    try:
        path = (urlparse(u.strip()).path or "").lower()
    except Exception:
        return False
    return bool(VIDEO_EXT_RE.search(path) or DOC_EXT_RE.search(path))


def is_real_asset_url(u):
    """يقبل روابط المستندات والتخزين ومنصات الفيديو والملفات المباشرة فقط، ويتجاهل الروابط الترويجية."""
    try:
        parsed = urlparse(u.strip())
        host = (parsed.netloc or "").lower().split(":")[0]
        path = (parsed.path or "").lower()
    except Exception:
        return False
    if not host or host in NON_ASSET_HOSTS:
        return False
    if "/shorts/" in path and _host_matches(host, ("youtube.com", "youtu.be")):
        return False
    if _host_matches(host, KNOWN_DOC_OR_STORAGE_DOMAINS):
        return True
    if _host_matches(host, KNOWN_VIDEO_PLATFORM_DOMAINS):
        return True
    return is_direct_media_or_doc_file_url(u)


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
    if not file_path or not os.path.exists(file_path) or os.path.getsize(file_path) < 15000:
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
    """يفحص وجود مسار صوتي حقيقي ومستوى شدة الصوت (dB) خلال أول 14 ثانية."""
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


# ==============================================================================
# PRE-HARVEST VISUAL, GEOMETRY & ROLE SCANNER (Prevents Blurry/Swapped Footage)
# ==============================================================================


def is_black_screen_cta_overlay(video_path):
    cap = cv2.VideoCapture(video_path)
    w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
    h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
    total_f = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    if w <= 0 or h <= 0 or total_f < 15:
        cap.release()
        return False

    black_top_hits = 0
    for ratio in (0.2, 0.4, 0.6, 0.8):
        cap.set(cv2.CAP_PROP_POS_FRAMES, int(total_f * ratio))
        ret, frame = cap.read()
        if ret and frame is not None:
            top_gray = cv2.cvtColor(frame[: int(h * 0.65), :], cv2.COLOR_BGR2GRAY)
            if float(np.mean(top_gray < 18)) > 0.85 and float(np.mean(top_gray)) < 12.0:
                black_top_hits += 1
    cap.release()
    return black_top_hits >= 3


def _detect_burned_subtitles_in_frame(frame, is_portrait):
    """يكشف الترجمة الصفراء/البيضاء المدمجة على الفيديوهات العمودية والأفقية معاً."""
    h, w = frame.shape[:2]
    if is_portrait:
        roi = frame[int(h * 0.45) : int(h * 0.84), int(w * 0.08) : int(w * 0.92)]
    else:
        roi = frame[int(h * 0.62) : int(h * 0.94), int(w * 0.12) : int(w * 0.88)]

    if roi.size == 0:
        return False

    hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)
    # نصوص صفراء/زاهية مشبعة أو نصوص بيضاء عالية التباين بحواف سوداء
    bright_colored = (hsv[:, :, 1] > 155) & (hsv[:, :, 2] > 165)
    bright_white = (hsv[:, :, 1] < 38) & (hsv[:, :, 2] > 232)
    gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
    edges = cv2.Canny(gray, 110, 220)

    colored_ratio = float(np.mean(bright_colored))
    white_edge_ratio = float(np.mean(bright_white & (edges > 0)))
    return colored_ratio > 0.038 or white_edge_ratio > 0.018


def _detect_face_layout_in_frame(gray_frame):
    """يرصد عدد الوجوه ومواقعها لضبط زاوية التصوير (شخص واحد / شخصان / كاميرا ستريمر زاوية)."""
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
    """يميز المقاطع المخصصة للخلفية (gameplay / satisfying / b-roll) حتى لا تختلط بالمحتوى الرئيسي."""
    combo = f"{label or ''} {url or ''}".lower()
    if any(h in combo for h in BACKGROUND_ROLE_HINTS):
        # في حملات الألعاب، فيديو الستريمر هو المحتوى الأساسي وليس خلفية ثانوية
        bp = (rules or {}).get("production_blueprint", {})
        if bp.get("archetype") == "GAMING_STREAMER" and not any(
            x in combo for x in ("b-roll", "broll", "b_roll", "background", "bg_clip", "split_bg")
        ):
            return False
        return True
    return False


def inspect_video_geometry_and_quality(video_path, label, rules):
    """
    سكانر جودة وهندسة شامل لكل مقطع خام قبل حفظه في Pool:
    يفحص الأبعاد، الحدة، التجمّد، الترجمة المدمجة، مواقع الوجوه، الصوت،
    ويصدر توصية إطار وزاوية تصوير مخصّصة لهذا المقطع تحديداً لملف studio.py.
    """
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

    if dur < 8.0 or w < MIN_ACCEPTABLE_WIDTH or h < MIN_ACCEPTABLE_HEIGHT or total_f < 15:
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

        # قياس الحدة الكلية والعلوية والوسطى لمنع دخول خامات مشوشة أو مكسورة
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

    # استنتاج الإطار وزاوية التصوير المثالية لهذا المقطع بناءً على خطة الحملة + هندسة الفيديو الفعلية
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

    # حماية إضافية: إذا كانت الدقة المتوسطة أقل من 720p نمنع أي تكبير يسبّب بكسلة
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
    rules,
    source_key="",
    source_url="",
    blacklist=None,
):
    dur = get_duration(video_path)
    if dur < 8.0:
        return False

    if is_black_screen_cta_overlay(video_path):
        print(f"   🏷️ CTA Overlay Banner detected: '{label}'")
        overlay_list.append(video_path)
        return True

    prof = inspect_video_geometry_and_quality(video_path, label, rules)
    if prof["reject_reason"]:
        print(f"   🚫 [Pre-Harvest Scanner] Rejected '{label}': {prof['reject_reason']}")
        if blacklist is not None and source_key:
            blacklist_source(blacklist, source_key, prof["reject_reason"])
        return False

    role_is_bg = is_background_role_candidate(label, source_url, rules)
    if role_is_bg:
        # قفل صارم للخلفية: نرفض تماماً أي خلفية فيها ترجمة مدمجة أو تعليق صوتي مرتفع (مثل كارثة GTA السابقة)
        if prof["has_burned_subtitles"]:
            print(f"   🚫 [BG Guard] Rejected background '{label}': contains burned-in subtitles.")
            if blacklist is not None and source_key:
                blacklist_source(blacklist, source_key, "bg_has_burned_subtitles")
            return False
        if prof["audio"]["has_audible_sound"] and prof["audio"]["mean_volume_db"] > -24.0:
            print(f"   🚫 [BG Guard] Rejected background '{label}': loud speech/commentary audio ({prof['audio']['mean_volume_db']:.1f} dB).")
            if blacklist is not None and source_key:
                blacklist_source(blacklist, source_key, "bg_has_loud_commentary")
            return False
        print(
            f"   🎮 Clean Silent Background: '{label}' ({prof['duration_sec']}s | {prof['width']}x{prof['height']} | sharp={prof['sharpness_score']})"
        )
        bg_clean_list.append({"path": video_path, "profile": prof})
        return True

    # تقييم المقطع الأساسي (Primary)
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
    print(
        f"   ℹ️ Kept '{label}' ({prof['duration_sec']}s | {prof['width']}x{prof['height']}) in fallback pool ({reason_tag})."
    )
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

    # أولوية مطلقة للروابط التي لصقها المستخدم يدوياً قبل أي روابط مكتشفة تلقائياً
    pasted_urls = extract_all_clean_urls(pasted)
    header_urls = extract_all_clean_urls(raw.split(marker, 1)[0]) if marker in raw else []
    ordered_urls = list(dict.fromkeys(pasted_urls + header_urls))

    meta["all_user_urls"] = ordered_urls
    meta["asset_urls"] = [u for u in ordered_urls if is_real_asset_url(u)]
    return meta


def select_target_briefs():
    target_fp = os.environ.get("TARGET_BRIEF_FILE", "").strip()
    if target_fp and os.path.exists(target_fp):
        print(f"🎯 [Direct Target] Processing edited brief: {target_fp}")
        b_meta = parse_brief_file(target_fp)
        if not b_meta["asset_urls"]:
            print(f"❌ No downloadable source links found in '{target_fp}'.")
            return []
        clean_ok, bad_w = is_content_ethically_clean(f"{b_meta['campaign_name']} {b_meta['user_pasted_content']}")
        if not clean_ok:
            print(f"🚫 Rejected '{b_meta['campaign_name']}' by ethical filter ({bad_w}).")
            return []
        return [b_meta]

    files = sorted(glob.glob(os.path.join(BRIEFS_DIR, "*.txt")))
    print(f"📂 [Scanner] Found {len(files)} brief files in {BRIEFS_DIR}/.")
    ready = []
    for fp in files:
        if os.path.basename(fp).lower() == "readme.txt":
            continue
        b_meta = parse_brief_file(fp)
        if not b_meta["asset_urls"]:
            print(f"   ⏭️ Skipping '{os.path.basename(fp)}' (no user source links pasted yet).")
            continue
        clean_ok, bad_w = is_content_ethically_clean(f"{b_meta['campaign_name']} {b_meta['user_pasted_content']}")
        if not clean_ok:
            print(f"   🚫 Rejected '{os.path.basename(fp)}' ({bad_w}).")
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


# ==============================================================================
# PHASE 1 READERS: Google Docs, Google Sheets, Notion, DOCX, PDF, XLSX, TXT/CSV
# ==============================================================================


def fetch_google_doc_by_id(doc_id):
    txt_out = ""
    hidden_links = []

    export_txt = build_safe_url(["docs", "google", "com"], ["document", "d", doc_id, "export"]) + "?format=txt"
    try:
        r = requests.get(export_txt, headers={"User-Agent": "Mozilla/5.0"}, timeout=15)
        if r.status_code == 200 and "text/html" not in (r.headers.get("content-type") or "").lower() and len(r.text.strip()) > 20:
            txt_out = r.text
    except Exception:
        pass

    export_html = build_safe_url(["docs", "google", "com"], ["document", "d", doc_id, "export"]) + "?format=html"
    try:
        rh = requests.get(export_html, headers={"User-Agent": "Mozilla/5.0"}, timeout=15)
        if rh.status_code == 200 and rh.text and "<html" in rh.text.lower():
            for raw_href in re.findall(r'href=["\'](https?://[^"\']+)["\']', rh.text, flags=re.IGNORECASE):
                unwrapped = unwrap_google_redirect(raw_href)
                if not unwrapped or doc_id in unwrapped:
                    continue
                if any(skip in unwrapped.lower() for skip in ("fonts.googleapis.com", "gstatic.com", "schemas.openxmlformats")):
                    continue
                if is_real_asset_url(unwrapped) and unwrapped not in hidden_links:
                    hidden_links.append(unwrapped)
    except Exception:
        pass

    if txt_out or hidden_links:
        print(f"✅ [Google Docs] Extracted {len(txt_out)} chars & {len(hidden_links)} hidden hyperlink(s).")
    return txt_out, hidden_links


def fetch_google_doc_text_and_links(doc_url):
    m = re.search(r"/document/d/([a-zA-Z0-9_-]+)", doc_url)
    if not m:
        return "", []
    return fetch_google_doc_by_id(m.group(1))


def fetch_google_sheet_by_id(sheet_id):
    export_u = build_safe_url(["docs", "google", "com"], ["spreadsheets", "d", sheet_id, "export"]) + "?format=csv"
    try:
        r = requests.get(export_u, headers={"User-Agent": "Mozilla/5.0"}, timeout=15)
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


def fetch_notion_page_text_and_links(notion_url):
    """يقرأ جميع نطاقات Notion بعد اكتمال تحميل المحتوى ويستخرج النص وكل الروابط."""
    clean_u = clean_and_normalize_url(notion_url)
    print(f"📘 [Notion Reader] Rendering Notion page: {clean_u}")
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            context = browser.new_context(
                locale="en-US",
                viewport={"width": 1366, "height": 900},
                user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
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
            raw_links = list(data.get("urls", [])) + extract_all_clean_urls(txt)
            links = []
            for raw_u in raw_links:
                cu = unwrap_google_redirect(raw_u)
                if cu and cu != clean_u and is_real_asset_url(cu) and cu not in links:
                    links.append(cu)
            if txt or links:
                print(f"   ✅ Extracted {len(txt)} chars and {len(links)} link(s) from Notion.")
            return txt[:8000], links
    except Exception as exc:
        print(f"   -> Notion read note: {exc}")
    return "", []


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
                urls.extend(extract_all_clean_urls(text_out))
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
    return text_out[:8000], clean_urls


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
    urls.extend(extract_all_clean_urls(full_txt))
    clean_urls = [u for u in dict.fromkeys(urls) if is_real_asset_url(u)]
    return full_txt[:8000], clean_urls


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
                txt = f.read()[:8000]
            return txt, [u for u in extract_all_clean_urls(txt) if is_real_asset_url(u)]
        except Exception:
            return "", []
    return "", []


# ==============================================================================
# GOOGLE DRIVE DUAL-ENGINE INVENTORY (gdown exact metadata + Playwright fallback)
# ==============================================================================


def _classify_drive_item(label, hint=""):
    combo = f"{label} {hint}".lower()
    if VIDEO_EXT_RE.search(combo):
        return "video"
    if DOC_EXT_RE.search(combo):
        return "doc_file"
    if any(k in combo for k in ("google docs", "google document", "type: document")):
        return "gdoc"
    if any(k in combo for k in ("google sheets", "spreadsheet", "feuille de calcul")):
        return "gsheet"
    if any(k in combo for k in ("video", "vidéo", "quicktime", "mpeg", "movie")):
        return "video"
    if any(k in combo for k in ("pdf", "word", "document", "readme", "rules", "guide", "brief", "instruction", "caption", "script")):
        return "doc_file"
    return "unknown"


def download_gdrive_file(file_id, file_name, target_dir, expect_doc=False):
    safe_name = re.sub(r"[^a-zA-Z0-9._-]", "_", file_name).strip("_") or f"{file_id}"
    has_doc_ext = bool(DOC_EXT_RE.search(safe_name))
    has_vid_ext = bool(VIDEO_EXT_RE.search(safe_name))
    if not expect_doc and not has_doc_ext and not has_vid_ext:
        safe_name += ".mp4"
    out_path = os.path.join(target_dir, f"{file_id[:8]}_{safe_name}")

    def _valid_file(p):
        if not p or not os.path.exists(p):
            return False
        if expect_doc or has_doc_ext:
            return os.path.getsize(p) > 25
        return get_duration(p) >= 8.0

    try:
        res = gdown.download(id=file_id, output=out_path, quiet=True, fuzzy=True)
        if _valid_file(res):
            return res
    except Exception as exc:
        print(f"   -> gdown note ({file_id}): {exc}")

    dl_u = build_safe_url(["drive", "usercontent", "google", "com"], ["download"]) + f"?id={file_id}&export=download&confirm=t"
    try:
        with requests.get(dl_u, headers={"User-Agent": "Mozilla/5.0"}, stream=True, timeout=180) as r:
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
            context = browser.new_context(
                locale="en-US",
                viewport={"width": 1366, "height": 900},
                user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
            )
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
                    const addCand = (s) => {
                        if (s && s.trim()) candidates.push(s.trim());
                    };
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

                    let bestLabel = candidates.find(c => /\\.(mp4|mov|mkv|webm|pdf|docx|doc|txt|md|xlsx|xls|csv)\\b/i.test(c) && !c.endsWith('...'))
                        || candidates.find(c => !c.endsWith('...') && c.length >= 3)
                        || (innerLines[0] || '');

                    const hasFileExt = /\\.(mp4|mov|mkv|webm|m4v|avi|pdf|docx|doc|txt|md|xlsx|xls|csv)\\b/i.test(hint);
                    const looksMediaOrDoc = hasFileExt || /\\b(video|vidéo|quicktime|google docs|google sheets|document|spreadsheet|pdf)\\b/i.test(hintLow);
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


def inventory_gdrive_folder(folder_url, work_dir, depth=0, visited_folders=None):
    """يجرد مجلد Google Drive بالكامل (مستندات + فيديوهات) ويقرأ كل ملفات القواعد فيه فوراً."""
    if visited_folders is None:
        visited_folders = set()
    m_fid = re.search(r"/folders/([a-zA-Z0-9_-]+)", folder_url)
    fid_key = m_fid.group(1) if m_fid else folder_url
    if depth > 2 or fid_key in visited_folders:
        return [], [], []
    visited_folders.add(fid_key)

    print(f"📂 [Drive Inventory] Scanning folder (depth={depth}): {folder_url}")
    gdown_items = _list_gdrive_folder_via_gdown(folder_url)
    if gdown_items:
        print(f"   ✅ gdown indexed {len(gdown_items)} file(s) with exact names.")

    has_doc_in_gdown = any(_classify_drive_item(it["label"], it["hint"]) in ("doc_file", "gdoc", "gsheet") for it in gdown_items)
    pw_items = []
    if not gdown_items or not has_doc_in_gdown:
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

    docs_texts = []
    discovered_urls = []
    video_candidates = []
    subfolders = []

    for item in merged_by_id.values():
        fid = item["id"]
        label = item.get("label") or f"item_{fid[:8]}"
        hint = item.get("hint") or ""

        if item.get("is_folder"):
            subfolders.append(build_safe_url(["drive", "google", "com"], ["drive", "folders", fid]))
            continue

        kind = _classify_drive_item(label, hint)
        if kind == "gdoc":
            txt, links = fetch_google_doc_by_id(fid)
            if txt:
                docs_texts.append(f"[Drive Google Doc: {label}]\n{txt}")
            discovered_urls.extend(links)
        elif kind == "gsheet":
            sh = fetch_google_sheet_by_id(fid)
            if sh:
                docs_texts.append(f"[Drive Google Sheet: {label}]\n{sh[:5000]}")
                discovered_urls.extend([u for u in extract_all_clean_urls(sh) if is_real_asset_url(u)])
        elif kind == "doc_file":
            print(f"   📄 Reading Drive document: '{label}'...")
            p_doc = download_gdrive_file(fid, label, work_dir, expect_doc=True)
            if p_doc:
                dt, du = extract_text_and_links_from_local_file(p_doc)
                if dt:
                    print(f"   ✅ Extracted {len(dt)} chars from Drive doc '{label}'.")
                    docs_texts.append(f"[Drive Doc: {label}]\n{dt}")
                discovered_urls.extend(du)
            else:
                txt, links = fetch_google_doc_by_id(fid)
                if txt:
                    docs_texts.append(f"[Drive Google Doc: {label}]\n{txt}")
                discovered_urls.extend(links)
        elif kind == "video":
            video_candidates.append({"source": "gdrive", "id": fid, "label": label, "hint": hint})
        else:
            txt, links = fetch_google_doc_by_id(fid)
            if txt or links:
                if txt:
                    docs_texts.append(f"[Drive Doc: {label}]\n{txt}")
                discovered_urls.extend(links)
            else:
                video_candidates.append({"source": "gdrive", "id": fid, "label": label, "hint": hint})

    if depth < 2 and subfolders:
        for sf in list(dict.fromkeys(subfolders))[:5]:
            s_docs, s_urls, s_vids = inventory_gdrive_folder(sf, work_dir, depth=depth + 1, visited_folders=visited_folders)
            docs_texts.extend(s_docs)
            discovered_urls.extend(s_urls)
            video_candidates.extend(s_vids)

    return docs_texts, list(dict.fromkeys(discovered_urls)), video_candidates


# ==============================================================================
# DROPBOX SMART INDIVIDUAL-FILE INVENTORY (JSON interception — no broken ZIP)
# ==============================================================================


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


def _download_dropbox_single_file(file_url, out_path, max_mb=950):
    dl_u = _to_dropbox_direct_dl_url(file_url)
    try:
        with requests.get(
            dl_u,
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"},
            stream=True,
            allow_redirects=True,
            timeout=150,
        ) as r:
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
            if os.path.exists(out_path) and os.path.getsize(out_path) > 30:
                return out_path
    except Exception as exc:
        print(f"   -> Dropbox single file download note: {exc}")
    return None


def _scan_extracted_dir_for_media(extract_dir, docs_texts, discovered_urls, local_video_paths):
    for root_d, _, files in os.walk(extract_dir):
        for fn in sorted(files):
            if fn.startswith(".") or "__MACOSX" in root_d:
                continue
            fp = os.path.join(root_d, fn)
            if DOC_EXT_RE.search(fn):
                dt, du = extract_text_and_links_from_local_file(fp)
                if dt:
                    docs_texts.append(f"[Dropbox Doc: {fn}]\n{dt}")
                discovered_urls.extend(du)
            elif VIDEO_EXT_RE.search(fn):
                if get_duration(fp) >= 8.0:
                    local_video_paths.append({"source": "local", "path": fp, "label": fn})


def inventory_dropbox_url(dbx_url, work_dir, depth=0, visited_dbx=None):
    """يجرد Dropbox عبر التقاط JSON الشبكي والـ DOM لجلب المستندات وروابط الفيديوهات الفردية دون تحميل ZIP ضخم مقطوع."""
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
        base_name = os.path.basename(urlparse(clean_u).path) or f"dbx_{int(time.time())}.mp4"
        if DOC_EXT_RE.search(base_name):
            out_doc = os.path.join(work_dir, re.sub(r"[^a-zA-Z0-9._-]", "_", base_name))
            p_doc = _download_dropbox_single_file(clean_u, out_doc, max_mb=40)
            if p_doc:
                dt, du = extract_text_and_links_from_local_file(p_doc)
                if dt:
                    docs_texts.append(f"[Dropbox Doc: {base_name}]\n{dt}")
                discovered_urls.extend(du)
        else:
            video_candidates.append({"source": "dropbox_file", "url": clean_u, "label": base_name, "bytes": 0})
        return docs_texts, list(dict.fromkeys(discovered_urls)), video_candidates

    print(f"📦 [Dropbox Inventory] Inspecting folder individually (no giant ZIP): {clean_u[:85]}...")
    found_files = []
    found_dirs = []

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            context = browser.new_context(
                locale="en-US",
                viewport={"width": 1366, "height": 900},
                user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
            )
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

    print(f"   -> Dropbox discovered {len(found_files)} individual file(s) & {len(found_dirs)} subfolder(s).")

    for f_ent in found_files:
        fn = f_ent["filename"]
        fh = f_ent["href"]
        if DOC_EXT_RE.search(fn):
            print(f"   📄 Reading Dropbox document: '{fn}'...")
            safe_fn = re.sub(r"[^a-zA-Z0-9._-]", "_", fn)
            p_doc = _download_dropbox_single_file(fh, os.path.join(work_dir, f"dbx_{safe_fn}"), max_mb=40)
            if p_doc:
                dt, du = extract_text_and_links_from_local_file(p_doc)
                if dt:
                    print(f"   ✅ Extracted {len(dt)} chars from Dropbox doc '{fn}'.")
                    docs_texts.append(f"[Dropbox Doc: {fn}]\n{dt}")
                discovered_urls.extend(du)
        elif VIDEO_EXT_RE.search(fn) or "/scl/fi/" in fh:
            video_candidates.append({"source": "dropbox_file", "url": fh, "label": fn, "bytes": f_ent.get("bytes", 0)})

    if not found_files and not found_dirs:
        dl_zip_u = _to_dropbox_direct_dl_url(clean_u)
        try:
            with requests.get(
                dl_zip_u,
                headers={"User-Agent": "Mozilla/5.0"},
                stream=True,
                allow_redirects=True,
                timeout=45,
            ) as r:
                ctype = (r.headers.get("content-type") or "").lower()
                clen = int(r.headers.get("content-length") or 0)
                max_zip_mb = 550
                if r.status_code == 200 and "text/html" not in ctype:
                    if clen > max_zip_mb * 1024 * 1024:
                        print(f"   ⚠️ Dropbox folder ZIP is {clen / (1024 * 1024):.0f} MB (too large for bulk ZIP); skipping.")
                    else:
                        tmp_zip = os.path.join(work_dir, f"dbx_small_{int(time.time())}.bin")
                        got = 0
                        exceeded = False
                        with open(tmp_zip, "wb") as f:
                            for chunk in r.iter_content(chunk_size=1048576):
                                if chunk:
                                    f.write(chunk)
                                    got += len(chunk)
                                    if got > max_zip_mb * 1024 * 1024:
                                        exceeded = True
                                        break
                        if not exceeded and zipfile.is_zipfile(tmp_zip):
                            ex_dir = os.path.join(work_dir, f"dbx_unzip_{int(time.time())}")
                            os.makedirs(ex_dir, exist_ok=True)
                            with zipfile.ZipFile(tmp_zip, "r") as zf:
                                zf.extractall(ex_dir)
                            _scan_extracted_dir_for_media(ex_dir, docs_texts, discovered_urls, video_candidates)
                        elif not exceeded and get_duration(tmp_zip) >= 8.0:
                            mp4_p = tmp_zip + ".mp4"
                            os.rename(tmp_zip, mp4_p)
                            video_candidates.append({"source": "local", "path": mp4_p, "label": "dropbox_video.mp4"})
        except Exception as exc:
            print(f"   -> Dropbox safe ZIP fallback note: {exc}")

    if depth < 1 and found_dirs:
        for d_ent in found_dirs[:3]:
            sd, su, sv = inventory_dropbox_url(d_ent["href"], work_dir, depth=depth + 1, visited_dbx=visited_dbx)
            docs_texts.extend(sd)
            discovered_urls.extend(su)
            video_candidates.extend(sv)

    return docs_texts, list(dict.fromkeys(discovered_urls)), video_candidates


# ==============================================================================
# YOUTUBE & UNIVERSAL VIDEO DOWNLOADERS (Intact WARP + ProxyChains4 + 1080p)
# ==============================================================================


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


def _short_err(stderr_text):
    lines = [ln.strip() for ln in (stderr_text or "").splitlines() if ln.strip() and ("ERROR" in ln or "403" in ln or "HTTP" in ln or "Sign in" in ln)]
    if lines:
        return " | ".join(lines[-2:])[:220]
    tail = [ln.strip() for ln in (stderr_text or "").splitlines() if ln.strip()]
    return tail[-1][:220] if tail else "unknown error"


def resolve_youtube_channel_to_videos(channel_url):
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
                ["yt-dlp", "--flat-playlist", "--dump-single-json", "--playlist-end", "6", "--no-warnings", tab_u],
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
        if len(found_videos) >= 3:
            break

    print(f"   ✅ Resolved {len(found_videos)} YouTube videos/VODs.")
    return found_videos[:5]


def get_youtube_metadata(canonical_url):
    for use_warp in ([True, False] if HAS_PROXYCHAINS else [False]):
        cmd = _wrap_net_cmd(
            ["yt-dlp", "--dump-single-json", "--no-playlist", "--no-warnings"] + JS_RUNTIME_ARGS + [canonical_url],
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
                    "heatmap": data.get("heatmap") or [],
                }
            except Exception:
                pass
    return {"duration": 0.0, "live_status": "", "title": "", "heatmap": []}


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


def _find_downloaded_file(prefix_base):
    for cand in sorted(glob.glob(f"{prefix_base}.*")):
        if cand.endswith((".part", ".ytdl", ".tmp")):
            continue
        if get_duration(cand) >= 10.0:
            return cand
    return None


def download_youtube_smart_slices(video_url, dl_dir, max_slices=3):
    m = re.search(r"(?:v=|youtu\.be/|/embed/|/live/)([a-zA-Z0-9_-]{11})", video_url)
    if not m:
        return []
    vid_id = m.group(1)
    canonical_url = build_safe_url(["www", "youtube", "com"], ["watch"]) + f"?v={vid_id}"

    meta = get_youtube_metadata(canonical_url)
    dur = meta["duration"]
    live_st = meta["live_status"]
    heatmap = meta.get("heatmap", [])
    print(f"🎬 [YouTube Slicer] Video={vid_id} | Title='{meta['title'][:45]}' | Dur={dur:.0f}s | Status={live_st or 'vod'}")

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
                    "-f", "bv*[height<=1080][ext=mp4]+ba[ext=m4a]/bv*[height<=1080]+ba/b[height<=1080][ext=mp4]/b[height<=1080]/b",
                    "--merge-output-format", "mp4",
                    "-o", f"{out_base}.%(ext)s",
                ]
                + JS_RUNTIME_ARGS
                + extra_args
                + [canonical_url]
            )
            res = run_cmd(_wrap_net_cmd(base_cmd, use_warp=use_warp), timeout=150)
            dl_file = _find_downloaded_file(out_base)
            if dl_file:
                if not is_black_screen_cta_overlay(dl_file):
                    res_str = get_video_resolution(dl_file)
                    print(f"   ✅ Sliced clip #{idx} via {pname} ({section_arg}, {get_duration(dl_file):.1f}s | {res_str})!")
                    harvested.append((dl_file, meta["title"] or os.path.basename(dl_file)))
                    slice_ok = True
                    break
                slice_ok = True
                break
            print(f"   ⚠️ Slice #{idx} failed ({pname}): {_short_err(res.stderr)}")
        if not slice_ok and idx == 1:
            break

    return harvested


def download_universal_video_fallback(url, dl_dir, idx_tag=0):
    clean_u = clean_and_normalize_url(url)
    parsed = urlparse(clean_u)
    host = (parsed.netloc or "").lower().split(":")[0]
    if not (_host_matches(host, KNOWN_VIDEO_PLATFORM_DOMAINS) or VIDEO_EXT_RE.search(parsed.path or "")):
        return None

    print(f"🌐 [Universal Video Harvester] Trying URL: {clean_u[:80]}...")
    out_base = os.path.join(dl_dir, f"univ_{idx_tag}")

    if VIDEO_EXT_RE.search(parsed.path or ""):
        out_mp4 = f"{out_base}.mp4"
        try:
            with requests.get(clean_u, headers={"User-Agent": "Mozilla/5.0"}, stream=True, timeout=120) as r:
                if r.status_code == 200:
                    with open(out_mp4, "wb") as f:
                        for chunk in r.iter_content(chunk_size=1048576):
                            if chunk:
                                f.write(chunk)
                    if get_duration(out_mp4) >= 8.0:
                        print(f"   ✅ Downloaded direct video ({get_duration(out_mp4):.1f}s)")
                        return out_mp4
        except Exception:
            pass

    for use_warp in ([False, True] if HAS_PROXYCHAINS else [False]):
        cmd = _wrap_net_cmd(
            [
                "yt-dlp", "--no-playlist", "--no-check-certificates",
                "-f", "bv*[height<=1080][ext=mp4]+ba[ext=m4a]/bv*[height<=1080]+ba/b[height<=1080][ext=mp4]/b[height<=1080]/b",
                "--merge-output-format", "mp4",
                "-o", f"{out_base}.%(ext)s",
                clean_u,
            ],
            use_warp=use_warp,
        )
        run_cmd(cmd, timeout=150)
        dl_f = _find_downloaded_file(out_base)
        if dl_f and not is_black_screen_cta_overlay(dl_f):
            print(f"   ✅ Extracted video via Universal Harvester ({get_duration(dl_f):.1f}s | {get_video_resolution(dl_f)})")
            return dl_f

    return None


# ==============================================================================
# RULE & SMART BLUEPRINT ANALYSIS (Syncs with scout.py Blueprint Engine)
# ==============================================================================


def extract_platform_specific_mentions(full_text, ai_platform_mentions):
    """يفصل منشن كل منصة بدقة (بما فيها الاختصارات YT: وTT: وIG:) بدون خلطها معاً."""
    explicit_map = {"tiktok": [], "instagram": [], "youtube": []}

    for line in full_text.splitlines():
        low_l = line.lower()
        handles_in_line = re.findall(r"@[a-zA-Z0-9_.-]{2,30}", line)
        if not handles_in_line:
            continue
        mentions_tiktok = bool(re.search(r"\b(?:tiktok|tik\s?tok|tt)\b", low_l))
        mentions_ig = bool(re.search(r"\b(?:instagram|insta|reels|ig)\b", low_l))
        mentions_yt = bool(re.search(r"\b(?:youtube|shorts|yt)\b", low_l))
        if mentions_tiktok or mentions_ig or mentions_yt:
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
                    if isinstance(v, str) and v.startswith("@") and v not in plat_map[p_key]:
                        plat_map[p_key].append(v)

    return plat_map


def extract_mandatory_caption_notes(full_text):
    """يستخرج أي شروط وصف إلزامية صريحة لضمان التزام Stage 3 بها."""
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
                "tag ",
                "first line of caption",
            )
        ):
            notes.append(st[:220])
            for tg in re.findall(r"#[a-zA-Z0-9_éèêàùç]{2,30}", st):
                if tg not in priority_tags:
                    priority_tags.append(tg)
    return " | ".join(list(dict.fromkeys(notes))[:4]), priority_tags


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


def build_rules_schema_with_ai(full_text, campaign_name, creator_brand, explicit_platforms, all_user_urls, niche_hint=""):
    ai_res = ai_brain.analyze_brief_stage2(campaign_name, full_text, all_user_urls) or {}
    low = f"{campaign_name} {full_text}".lower()
    urls_low = " ".join(all_user_urls).lower()

    # إعادة تحليل خطة الإنتاج الذكية على كامل النصوص المستخرجة (بما فيها Docs وNotion وما لصقه المستخدم)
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
    elif archetype == "APP_PRODUCT_DEMO":
        content_mode = "product_demo"
    elif archetype == "MUSIC_AUDIO_PROMO":
        content_mode = "music_promo"
    elif archetype == "SPORTS_ACTION":
        content_mode = "sports_action"
    elif archetype == "PODCAST_INTERVIEW":
        content_mode = "podcast_speech"
    elif ai_mode in ("gaming_visual", "podcast_speech"):
        content_mode = ai_mode
    else:
        content_mode = "comedy_clips" if archetype == "COMEDY_CLIPS_REACTION" else "podcast_speech"

    ai_plats = [str(p).lower().strip() for p in ai_res.get("target_platforms", []) if str(p).lower().strip() in ("tiktok", "instagram", "youtube")]
    det_plats = []
    if any(k in low for k in ("tiktok", "tik tok")):
        det_plats.append("tiktok")
    if any(k in low for k in ("instagram", "reels")):
        det_plats.append("instagram")
    if any(k in low for k in ("youtube", "shorts")):
        det_plats.append("youtube")
    final_platforms = ai_plats or det_plats or explicit_platforms or ["tiktok", "instagram", "youtube"]

    # ضبط المدة باحترام شروط الحملة وحدود Shorts الآمنة (15-52 ثانية كحد أقصى)
    min_dur = float(blueprint.get("duration_min_sec", 18))
    max_dur = float(blueprint.get("duration_max_sec", 48))
    try:
        a_min, a_max = float(ai_res.get("min_duration_sec", 0)), float(ai_res.get("max_duration_sec", 0))
        if 12.0 <= a_min < a_max <= 55.0:
            min_dur, max_dur = a_min, min(52.0, a_max)
    except Exception:
        pass
    min_dur = max(12.0, min(min_dur, 40.0))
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
    all_mentions = [m for m in all_mentions if f"youtube.com/{m}".lower() not in urls_low]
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
    must_edit_cut = bool(ai_res.get("must_edit_cut", False)) or any(k in low for k in ("no raw clips", "must be edited", "edited + cut", "edited and cut"))
    require_creator_focus = content_mode in ("gaming_visual", "product_demo") or any(k in low for k in ("main focus", "must appear", "streamer"))
    allow_hook = False if (content_mode in ("gaming_visual", "product_demo") or no_branding) else bool(ai_res.get("allow_top_hook_overlay", True))

    ai_constraints = str(ai_res.get("owner_constraints", "")).strip()
    bp_rules_str = " | ".join(blueprint.get("extracted_rules", [])[:3])
    constraints_parts = [p for p in (mandatory_notes, bp_rules_str, ai_constraints) if p]
    constraints = " | ".join(dict.fromkeys(constraints_parts))[:700]

    prod_kws = [str(k).lower().strip() for k in ai_res.get("product_keywords", []) if isinstance(k, str) and len(k.strip()) >= 3]
    if "kitsch" in low and "kitsch" not in prod_kws:
        prod_kws.append("kitsch")

    ai_source_urls = [clean_and_normalize_url(u) for u in ai_res.get("source_video_urls", []) if isinstance(u, str) and is_real_asset_url(u)]
    ai_doc_urls = [clean_and_normalize_url(u) for u in ai_res.get("rule_doc_urls", []) if isinstance(u, str)]
    ai_ignore = {clean_and_normalize_url(u) for u in (ai_res.get("example_urls", []) + ai_res.get("ignore_urls", [])) if isinstance(u, str)}

    print(
        f"🧠 [Stage 2 Smart Blueprint] Archetype={archetype} | Mode={content_mode} | Layout={blueprint['recommended_layout']} "
        f"| Frame={blueprint['framing_angle_mode']} | MaxZoom={blueprint['max_safe_zoom']} | Split={blueprint['split_screen_policy']} "
        f"| Lang={language.upper()} | Dur={min_dur:.0f}-{max_dur:.0f}s"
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
        "topic_keywords": [str(k).lower() for k in ai_res.get("topic_keywords", []) if isinstance(k, str)][:25],
        "ai_source_urls": ai_source_urls,
        "ai_doc_urls": ai_doc_urls,
        "ai_ignore_urls": list(ai_ignore),
    }


def normalize_to_pool_clip(raw_path, dest_path, max_len=56.0, mute_audio=False):
    """
    يحفظ المقطع بدقة 1080p حقيقية مع الحفاظ الكامل على دقة الفيديوهات العمودية (1080x1920)
    والأفقية (1920x1080) دون تقليصها أو تشويش تفاصيل الوجه.
    """
    dur = get_duration(raw_path)
    if dur < 8.0:
        return False
    w, h = get_video_dimensions(raw_path)
    # إصلاح حاسم: العمودي يُحجّم بالعرض (1080x1920)، والأفقي بالارتفاع (1920x1080)
    if h > w and w > 0:
        vf_scale = "scale='min(1080,iw)':-2:flags=lanczos"
    else:
        vf_scale = "scale=-2:'min(1080,ih)':flags=lanczos"

    clip_d = min(max_len, max(8.0, dur - 0.1))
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
    return get_duration(dest_path) >= 8.0


def harvest_single_brief(b_meta):
    c_name = b_meta["campaign_name"]
    print(f"\n🎯 [Stage 2] Processing '{c_name}' ({b_meta['payout_rate']})")
    print(f"🔗 [Valid Asset/Rule URLs in Brief] {b_meta['asset_urls']}")

    blacklist = load_source_blacklist()
    all_docs = [b_meta["full_brief_raw"]]
    expanded_urls = list(b_meta["asset_urls"])

    visited_docs = set()
    visited_gdrive_folders = set()
    visited_dropbox = set()

    gdrive_video_queue = []
    dropbox_video_queue = []
    local_video_queue = []

    # ------------------------------------------------------------------
    # PHASE 1: قراءة كل الروابط والمستندات أولاً لفهم كامل شروط الحملة
    # ------------------------------------------------------------------
    print("📚 [Phase 1] Reading all campaign rules, Notion pages, Google Docs & folder documents...")
    idx_u = 0
    while idx_u < len(expanded_urls) and idx_u < 28:
        u = expanded_urls[idx_u]
        idx_u += 1
        if u in visited_docs:
            continue
        ul = u.lower()

        if "docs.google.com/document" in ul:
            visited_docs.add(u)
            txt, hidden_links = fetch_google_doc_text_and_links(u)
            if txt:
                all_docs.append(txt)
                for cu in extract_all_clean_urls(txt):
                    if is_real_asset_url(cu) and cu not in expanded_urls:
                        expanded_urls.append(cu)
            for hu in hidden_links:
                if is_real_asset_url(hu) and hu not in expanded_urls:
                    expanded_urls.append(hu)
        elif "docs.google.com/spreadsheets" in ul:
            visited_docs.add(u)
            sh = fetch_google_sheet_text(u)
            if sh:
                all_docs.append(sh[:5000])
                for cu in extract_all_clean_urls(sh):
                    if is_real_asset_url(cu) and cu not in expanded_urls:
                        expanded_urls.append(cu)
        elif is_notion_url(u):
            visited_docs.add(u)
            nt_txt, nt_links = fetch_notion_page_text_and_links(u)
            if nt_txt:
                all_docs.append(f"[Notion Rules]\n{nt_txt}")
            for cu in nt_links:
                if is_real_asset_url(cu) and cu not in expanded_urls:
                    expanded_urls.append(cu)
        elif "drive.google.com" in ul and ("/folders/" in ul or "drive/u/" in ul):
            visited_docs.add(u)
            d_docs, d_urls, d_vids = inventory_gdrive_folder(u, TEMP_DL, depth=0, visited_folders=visited_gdrive_folders)
            all_docs.extend(d_docs)
            for du in d_urls:
                if is_real_asset_url(du) and du not in expanded_urls:
                    expanded_urls.append(du)
            for vc in d_vids:
                if vc["id"] not in [x["id"] for x in gdrive_video_queue]:
                    gdrive_video_queue.append(vc)
        elif "dropbox.com" in ul:
            visited_docs.add(u)
            x_docs, x_urls, x_vids = inventory_dropbox_url(u, TEMP_DL, depth=0, visited_dbx=visited_dropbox)
            all_docs.extend(x_docs)
            for xu in x_urls:
                if is_real_asset_url(xu) and xu not in expanded_urls:
                    expanded_urls.append(xu)
            for vc in x_vids:
                if vc["source"] == "local":
                    local_video_queue.append(vc)
                elif vc["url"] not in [x["url"] for x in dropbox_video_queue]:
                    dropbox_video_queue.append(vc)

    combined_rules_text = "\n\n".join(doc for doc in all_docs if doc and doc.strip())
    print(f"🧠 [Phase 1 Complete] Total campaign context gathered: {len(combined_rules_text)} chars | Drive videos={len(gdrive_video_queue)} | Dropbox videos={len(dropbox_video_queue)}")

    rules = build_rules_schema_with_ai(
        combined_rules_text,
        c_name,
        b_meta["creator_brand"],
        b_meta["allowed_platforms"],
        expanded_urls,
        niche_hint=b_meta.get("niche", ""),
    )

    # ------------------------------------------------------------------
    # PHASE 2: سحب وفحص الفيديوهات (عزل الأساسي عن الخلفية + القائمة السوداء)
    # ------------------------------------------------------------------
    ignore_set = set(rules["ai_ignore_urls"])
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
            cta_overlays, clean_bg_videos, rules, blacklist=blacklist,
        )

    # 1) Google Drive single file links pasted directly
    for u in list(remaining_urls):
        ul = u.lower()
        if "drive.google.com/file/d/" in ul or "drive.google.com/open?id=" in ul:
            m_fid = re.search(r"(?:/file/d/|id=)([a-zA-Z0-9_-]{20,})", u)
            if m_fid and m_fid.group(1) not in [x["id"] for x in gdrive_video_queue]:
                gdrive_video_queue.insert(0, {"source": "gdrive", "id": m_fid.group(1), "label": f"drive_file_{m_fid.group(1)[:8]}.mp4"})
            remaining_urls.remove(u)

    # 2) Download from Google Drive inventoried videos FIRST
    if gdrive_video_queue and len(real_raw_videos) < 3:
        print(f"⬇️ [Phase 2 - Google Drive] Inspecting up to 10 Drive candidate(s)...")
        for g_item in gdrive_video_queue[:12]:
            if len(real_raw_videos) >= 3:
                break
            src_key = f"gdrive:{g_item['id']}"
            if src_key in blacklist:
                print(f"   ⏭️ Skipping blacklisted Drive video '{g_item['label']}' ({blacklist[src_key].get('reason')})")
                continue
            print(f"   ⬇️ Downloading Drive video: '{g_item['label']}'...")
            pv = download_gdrive_file(g_item["id"], g_item["label"], TEMP_DL, expect_doc=False)
            if pv:
                classify_video_candidate(
                    pv, g_item["label"], real_raw_videos, fallback_videos,
                    cta_overlays, clean_bg_videos, rules, source_key=src_key, blacklist=blacklist,
                )

    # 3) Download from Dropbox individual files SECOND
    if dropbox_video_queue and len(real_raw_videos) < 3:
        sorted_dbx = sorted(dropbox_video_queue, key=lambda x: (x.get("bytes") or 0) if (x.get("bytes") or 0) > 50000 else 10**12)
        print(f"⬇️ [Phase 2 - Dropbox] Inspecting from {len(sorted_dbx)} individual Dropbox video(s)...")
        for idx_dbx, d_item in enumerate(sorted_dbx[:10]):
            if len(real_raw_videos) >= 3:
                break
            src_key = f"dropbox:{d_item['url']}"
            if src_key in blacklist:
                print(f"   ⏭️ Skipping blacklisted Dropbox file '{d_item['label']}'")
                continue
            print(f"   ⬇️ Downloading Dropbox file: '{d_item['label']}'...")
            safe_l = re.sub(r"[^a-zA-Z0-9._-]", "_", d_item["label"])
            if not VIDEO_EXT_RE.search(safe_l):
                safe_l += ".mp4"
            out_p = os.path.join(TEMP_DL, f"dbx_{idx_dbx:02d}_{safe_l}")
            pv = _download_dropbox_single_file(d_item["url"], out_p, max_mb=950)
            if pv:
                classify_video_candidate(
                    pv, d_item["label"], real_raw_videos, fallback_videos,
                    cta_overlays, clean_bg_videos, rules, source_key=src_key, source_url=d_item["url"], blacklist=blacklist,
                )

    # 4) YouTube channels/videos THIRD
    yt_video_queue = []
    other_video_urls = []
    for u in remaining_urls:
        ul = u.lower()
        if is_youtube_channel_or_tab_url(u):
            yt_video_queue.extend(resolve_youtube_channel_to_videos(u))
        elif "youtube.com/watch?v=" in ul or "youtu.be/" in ul:
            yt_video_queue.append(u)
        else:
            other_video_urls.append(u)

    for yt_u in list(dict.fromkeys(yt_video_queue)):
        if len(real_raw_videos) >= 3:
            break
        src_key = f"yt:{yt_u}"
        if src_key in blacklist:
            print(f"   ⏭️ Skipping blacklisted YouTube URL: {yt_u}")
            continue
        needed = 3 - len(real_raw_videos)
        clips = download_youtube_smart_slices(yt_u, TEMP_DL, max_slices=needed)
        for cp, cp_label in clips:
            classify_video_candidate(
                cp, cp_label, real_raw_videos, fallback_videos,
                cta_overlays, clean_bg_videos, rules, source_key=src_key, source_url=yt_u, blacklist=blacklist,
            )

    # 5) Other known video hosts FOURTH
    for idx_o, oth_u in enumerate(list(dict.fromkeys(other_video_urls))):
        if len(real_raw_videos) >= 3:
            break
        src_key = f"univ:{oth_u}"
        if src_key in blacklist:
            continue
        uv = download_universal_video_fallback(oth_u, TEMP_DL, idx_tag=idx_o)
        if uv:
            classify_video_candidate(
                uv, os.path.basename(uv), real_raw_videos, fallback_videos,
                cta_overlays, clean_bg_videos, rules, source_key=src_key, source_url=oth_u, blacklist=blacklist,
            )

    # ترتيب المقاطع الأساسية حسب أعلى جودة وحدة بصرية
    real_raw_videos.sort(key=lambda x: (x["profile"]["sharpness_score"], x["profile"]["width"]), reverse=True)
    fallback_videos.sort(key=lambda x: (x["profile"]["sharpness_score"], x["profile"]["width"]), reverse=True)

    final_video_pool = list(real_raw_videos)
    if len(final_video_pool) < 3 and fallback_videos:
        needed = 3 - len(final_video_pool)
        print(f"ℹ️ [Fallback Pool] Adding {min(needed, len(fallback_videos))} campaign clip(s) (Stage 3 Guard active).")
        final_video_pool.extend(fallback_videos[:needed])

    if not final_video_pool:
        if cta_overlays:
            print("❌ [Banner-Only Warning] Source folder contains ONLY black-screen CTA overlay banners and NO raw footage.")
        else:
            print("❌ [Harvest Failed] Could not download any quality-verified primary video clips from the provided links.")
        return False

    for item in os.listdir(POOL_DIR):
        if item.endswith(".mp4") or item == "manifest.json":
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

    # حفظ مقاطع الخلفية الصامتة المعزولة (مكتومة الصوت إجبارياً 100%)
    saved_bg_files = []
    bg_profiles = {}
    for idx_bg, bg_item in enumerate(clean_bg_videos[:2], start=1):
        dest_bg = os.path.join(POOL_DIR, f"bg_silent_{idx_bg:02d}.mp4")
        if normalize_to_pool_clip(bg_item["path"], dest_bg, max_len=56.0, mute_audio=True):
            bg_name = os.path.basename(dest_bg)
            saved_bg_files.append(bg_name)
            bg_profiles[bg_name] = bg_item["profile"]
            print(f"🎮 Saved SILENT BACKGROUND #{idx_bg}: {dest_bg} (Audio Muted 100%)")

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
        "production_blueprint": rules["production_blueprint"],
        "rules_schema": rules,
        "full_instructions": combined_rules_text[:18000],
    }
    with open(os.path.join(POOL_DIR, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)

    mark_campaign_completed_today(c_name)
    return True


def main():
    print(f"🚀 [Stage 2] Universal AI Harvester + Pre-Harvest Scanner (Brain: {ai_brain.get_active_ollama_model()})...")
    briefs = select_target_briefs()
    if not briefs:
        if os.environ.get("TARGET_BRIEF_FILE"):
            sys.exit(1)
        print("⏸️ [Idle] No campaign briefs with user links found in Daily_Briefs/.")
        sys.exit(0)

    for b_meta in briefs:
        if harvest_single_brief(b_meta):
            shutil.rmtree(TEMP_DL, ignore_errors=True)
            print(f"✅ STAGE 2 SUCCESS: Quality-Verified Pool Ready for Stage 3 -> '{b_meta['campaign_name']}'")
            sys.exit(0)

    print("❌ STAGE 2 FAILED: No quality-verified footage could be harvested.")
    sys.exit(1)


if __name__ == "__main__":
    main()
