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

import cv2
import gdown
import numpy as np
from playwright.sync_api import sync_playwright
import requests

import ai_brain

BRIEFS_DIR = "Daily_Briefs"
POOL_DIR = "Harvested_Pool"
TEMP_DL = "temp_stage2_dl"
LEDGER_FILE = os.path.join(POOL_DIR, "daily_campaigns_ledger.json")

os.makedirs(POOL_DIR, exist_ok=True)
os.makedirs(TEMP_DL, exist_ok=True)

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


def is_real_asset_url(u):
    try:
        parsed = urlparse(u.strip())
        host = (parsed.netloc or "").lower().split(":")[0]
        path = (parsed.path or "").lower()
    except Exception:
        return False
    if not host or host in NON_ASSET_HOSTS:
        return False
    return "/shorts/" not in path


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


def get_video_resolution(file_path):
    try:
        res = run_cmd(
            ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height", "-of", "csv=s=x:p=0", file_path],
            timeout=15,
        )
        return res.stdout.strip() or "unknown"
    except Exception:
        return "unknown"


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


def has_burned_in_center_subtitles(video_path):
    cap = cv2.VideoCapture(video_path)
    w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
    h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
    total_f = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    if w <= 0 or h <= 0 or total_f < 30 or w > h:
        cap.release()
        return False

    hits = 0
    for ratio in (0.2, 0.4, 0.6, 0.8):
        cap.set(cv2.CAP_PROP_POS_FRAMES, int(total_f * ratio))
        ret, frame = cap.read()
        if ret and frame is not None:
            roi = frame[int(h * 0.45) : int(h * 0.78), int(w * 0.12) : int(w * 0.88)]
            hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)
            sat_mask = (hsv[:, :, 1] > 165) & (hsv[:, :, 2] > 150)
            if float(np.mean(sat_mask)) > 0.045:
                hits += 1
    cap.release()
    return hits >= 2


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
        "payout_rate": "$2.00 / 1K Views",
        "payout_numeric": 2.0,
        "allowed_platforms": [],
        "all_user_urls": [],
        "asset_urls": [],
        "user_pasted_content": "",
        "commit_ts": get_git_commit_timestamp(filepath),
    }
    for line in raw.splitlines():
        if line.startswith("CAMPAIGN_NAME:"):
            val = line.split(":", 1)[1].strip()
            if val:
                meta["campaign_name"] = val
        elif line.startswith("CREATOR_BRAND:"):
            meta["creator_brand"] = line.split(":", 1)[1].strip()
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
    meta["all_user_urls"] = extract_all_clean_urls(raw)
    meta["asset_urls"] = [u for u in meta["all_user_urls"] if is_real_asset_url(u)]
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


def fetch_google_doc_text_and_links(doc_url):
    """يقرأ نص مستند Google Docs + يستخرج كل الروابط المخفية خلف الكلمات (Hyperlinks) تلقائياً."""
    m = re.search(r"/document/d/([a-zA-Z0-9_-]+)", doc_url)
    if not m:
        return "", []
    doc_id = m.group(1)
    txt_out = ""
    hidden_links = []

    export_txt = build_safe_url(["docs", "google", "com"], ["document", "d", doc_id, "export"]) + "?format=txt"
    try:
        r = requests.get(export_txt, headers={"User-Agent": "Mozilla/5.0"}, timeout=15)
        if r.status_code == 200 and len(r.text.strip()) > 20:
            txt_out = r.text
    except Exception:
        pass

    export_html = build_safe_url(["docs", "google", "com"], ["document", "d", doc_id, "export"]) + "?format=html"
    try:
        rh = requests.get(export_html, headers={"User-Agent": "Mozilla/5.0"}, timeout=15)
        if rh.status_code == 200 and rh.text:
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


def fetch_google_sheet_text(sheet_url):
    m = re.search(r"/spreadsheets/d/([a-zA-Z0-9_-]+)", sheet_url)
    if not m:
        return ""
    export_u = build_safe_url(["docs", "google", "com"], ["spreadsheets", "d", m.group(1), "export"]) + "?format=csv"
    try:
        r = requests.get(export_u, headers={"User-Agent": "Mozilla/5.0"}, timeout=15)
        if r.status_code == 200 and len(r.text.strip()) > 10:
            print(f"✅ [Google Sheets] Extracted {len(r.text)} chars.")
            return r.text
    except Exception:
        pass
    return ""


def fetch_notion_page_text_and_links(notion_url):
    print(f"📘 [Notion Reader] Rendering Notion page: {notion_url}")
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page()
            page.goto(clean_and_normalize_url(notion_url), timeout=25000, wait_until="domcontentloaded")
            page.wait_for_timeout(4000)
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
            links = [unwrap_google_redirect(u) for u in data.get("urls", []) if is_real_asset_url(unwrap_google_redirect(u))]
            if txt:
                print(f"   ✅ Extracted {len(txt)} chars and {len(links)} links from Notion.")
            return txt, list(dict.fromkeys(links))
    except Exception as exc:
        print(f"   -> Notion read note: {exc}")
    return "", []


def parse_xlsx_links(xlsx_path):
    chunks, urls = [], []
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


def _to_dropbox_direct_dl_url(raw_url):
    clean_u = clean_and_normalize_url(raw_url)
    parsed = urlparse(clean_u)
    qs = parse_qs(parsed.query, keep_blank_values=True)
    qs.pop("e", None)
    qs["dl"] = ["1"]
    new_query = urlencode(qs, doseq=True)
    return urlunparse((parsed.scheme, parsed.netloc, parsed.path, parsed.params, new_query, ""))


def _scan_extracted_dir_for_media(extract_dir, real_videos, overlay_banners, texts_out, discovered_urls):
    for root_d, _, files in os.walk(extract_dir):
        for fn in sorted(files):
            if fn.startswith(".") or "__MACOSX" in root_d:
                continue
            fp = os.path.join(root_d, fn)
            low_fn = fn.lower()
            if low_fn.endswith((".xlsx", ".xls", ".csv")):
                xt, xu = parse_xlsx_links(fp)
                if xt:
                    texts_out.append(xt)
                discovered_urls.extend(xu)
            elif low_fn.endswith((".txt", ".md")):
                try:
                    with open(fp, "r", encoding="utf-8", errors="ignore") as tf:
                        t_content = tf.read()
                    texts_out.append(t_content[:3000])
                    discovered_urls.extend([u for u in extract_all_clean_urls(t_content) if is_real_asset_url(u)])
                except Exception:
                    pass
            elif low_fn.endswith((".mp4", ".mov", ".mkv", ".webm")):
                if len(real_videos) >= 3 and len(overlay_banners) >= 1:
                    continue
                if get_duration(fp) >= 8.0:
                    if is_black_screen_cta_overlay(fp):
                        print(f"   🏷️ Dropbox CTA Overlay Banner: '{fn}'")
                        overlay_banners.append(fp)
                    elif not has_burned_in_center_subtitles(fp):
                        print(f"   ✅ Clean raw Dropbox video: '{fn}' ({get_duration(fp):.1f}s)")
                        real_videos.append(fp)
                    else:
                        print(f"   ⚠️ Skipped '{fn}' (pre-burned subtitles detected).")


def harvest_dropbox_url(dbx_url, dl_dir):
    dl_u = _to_dropbox_direct_dl_url(dbx_url)
    print(f"📦 [Dropbox Harvester] Downloading from Dropbox: {dl_u[:90]}...")
    tmp_pkg = os.path.join(dl_dir, f"dbx_pkg_{int(time.time())}.bin")

    real_videos, overlay_banners, texts_out, discovered_urls = [], [], [], []
    got_binary = False
    hit_size_cap = False

    try:
        with requests.get(
            dl_u,
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"},
            stream=True,
            allow_redirects=True,
            timeout=120,
        ) as r:
            ctype = (r.headers.get("content-type") or "").lower()
            if r.status_code == 200 and "text/html" not in ctype:
                total_bytes = 0
                max_bytes = 1200 * 1024 * 1024
                with open(tmp_pkg, "wb") as f:
                    for chunk in r.iter_content(chunk_size=1048576):
                        if chunk:
                            f.write(chunk)
                            total_bytes += len(chunk)
                            if total_bytes >= max_bytes:
                                hit_size_cap = True
                                print("   ⚠️ Reached 1.2GB safety cap on Dropbox folder stream.")
                                break
                got_binary = os.path.exists(tmp_pkg) and os.path.getsize(tmp_pkg) > 15000
    except Exception as exc:
        print(f"   -> Dropbox HTTP stream note: {exc}")

    if got_binary and (zipfile.is_zipfile(tmp_pkg) or hit_size_cap):
        extract_dir = os.path.join(dl_dir, f"dbx_unzipped_{int(time.time())}")
        os.makedirs(extract_dir, exist_ok=True)
        try:
            with zipfile.ZipFile(tmp_pkg, "r") as zf:
                zf.extractall(extract_dir)
            print("   ✅ Extracted Dropbox folder ZIP archive.")
        except Exception:
            run_cmd(["unzip", "-q", "-o", tmp_pkg, "-d", extract_dir], timeout=90)
        _scan_extracted_dir_for_media(extract_dir, real_videos, overlay_banners, texts_out, discovered_urls)
        if real_videos or overlay_banners or texts_out or discovered_urls:
            return real_videos, overlay_banners, texts_out, discovered_urls

    if got_binary and get_duration(tmp_pkg) >= 8.0:
        vid_path = tmp_pkg + ".mp4"
        os.rename(tmp_pkg, vid_path)
        if is_black_screen_cta_overlay(vid_path):
            overlay_banners.append(vid_path)
        elif not has_burned_in_center_subtitles(vid_path):
            print(f"   ✅ Clean raw Dropbox single video ({get_duration(vid_path):.1f}s)")
            real_videos.append(vid_path)
        return real_videos, overlay_banners, texts_out, discovered_urls

    print("   🔎 Inspecting Dropbox folder via headless browser for individual files...")
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page()
            page.goto(clean_and_normalize_url(dbx_url), timeout=25000, wait_until="domcontentloaded")
            page.wait_for_timeout(4500)
            for _ in range(3):
                page.mouse.wheel(0, 1400)
                page.wait_for_timeout(900)
            file_links = page.evaluate("""() => {
                const res = [];
                const seen = new Set();
                document.querySelectorAll('a[href]').forEach(a => {
                    const h = a.href || '';
                    if ((h.includes('/scl/fi/') || h.includes('/s/')) && !seen.has(h)) {
                        seen.add(h);
                        res.push(h);
                    }
                });
                return res;
            }""")
            browser.close()

        print(f"   -> Found {len(file_links)} individual Dropbox file links.")
        for fl in file_links[:6]:
            if len(real_videos) >= 3:
                break
            f_dl = _to_dropbox_direct_dl_url(fl)
            out_f = os.path.join(dl_dir, f"dbx_item_{len(real_videos)}.mp4")
            r = requests.get(f_dl, headers={"User-Agent": "Mozilla/5.0"}, stream=True, timeout=120)
            if r.status_code == 200 and "text/html" not in (r.headers.get("content-type") or "").lower():
                with open(out_f, "wb") as f:
                    for chunk in r.iter_content(chunk_size=1048576):
                        if chunk:
                            f.write(chunk)
                if get_duration(out_f) >= 8.0:
                    if is_black_screen_cta_overlay(out_f):
                        overlay_banners.append(out_f)
                    elif not has_burned_in_center_subtitles(out_f):
                        print(f"   ✅ Downloaded Dropbox file ({get_duration(out_f):.1f}s)")
                        real_videos.append(out_f)
    except Exception as exc:
        print(f"   -> Dropbox browser fallback note: {exc}")

    return real_videos, overlay_banners, texts_out, discovered_urls


def download_gdrive_file(file_id, file_name, target_dir):
    safe_name = re.sub(r"[^a-zA-Z0-9._-]", "_", file_name).strip("_") or f"{file_id}.mp4"
    is_doc = safe_name.lower().endswith((".txt", ".xlsx", ".csv", ".md"))
    if not is_doc and not safe_name.lower().endswith((".mp4", ".mov", ".mkv", ".webm")):
        safe_name += ".mp4"
    out_path = os.path.join(target_dir, safe_name)

    try:
        res = gdown.download(id=file_id, output=out_path, quiet=True, fuzzy=True)
        if res and os.path.exists(out_path):
            if (is_doc and os.path.getsize(out_path) > 40) or (not is_doc and get_duration(out_path) >= 8.0):
                return out_path
    except Exception as exc:
        print(f"   -> gdown note ({file_id}): {exc}")

    dl_u = build_safe_url(["drive", "usercontent", "google", "com"], ["download"]) + f"?id={file_id}&export=download&confirm=t"
    try:
        r = requests.get(dl_u, headers={"User-Agent": "Mozilla/5.0"}, stream=True, timeout=120)
        if r.status_code == 200 and "text/html" not in (r.headers.get("content-type") or "").lower():
            with open(out_path, "wb") as f:
                for chunk in r.iter_content(chunk_size=1048576):
                    if chunk:
                        f.write(chunk)
            if (is_doc and os.path.getsize(out_path) > 40) or (not is_doc and get_duration(out_path) >= 8.0):
                return out_path
    except Exception:
        pass
    return None


def harvest_gdrive_folder(folder_url, gdrive_dir, depth=0):
    if depth > 2:
        return [], [], [], []
    print(f"📂 [Drive Harvester] Scanning folder (depth={depth}): {folder_url}")
    m_fid = re.search(r"/folders/([a-zA-Z0-9_-]+)", folder_url)
    parent_id = m_fid.group(1) if m_fid else ""
    items = []
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page()
            page.goto(clean_and_normalize_url(folder_url), timeout=20000, wait_until="domcontentloaded")
            page.wait_for_timeout(3000)
            items = page.evaluate("""(parentId) => {
                const out = [];
                const seen = new Set();
                document.querySelectorAll('[data-id]').forEach(el => {
                    const id = el.getAttribute('data-id');
                    const txt = (el.innerText || el.getAttribute('aria-label') || '').trim();
                    const htmlStr = (el.innerHTML || '').toLowerCase();
                    const firstLine = txt.split('\\n')[0].trim();
                    const hasExt = /\\.(mp4|mov|mkv|webm|xlsx|xls|csv|txt|pdf|doc|docx)$/i.test(firstLine);
                    const isFolder = !hasExt && (htmlStr.includes('folder') || txt.toLowerCase().includes('dossier') || !firstLine.includes('.'));
                    if (id && id.length >= 20 && id !== parentId && !seen.has(id)) {
                        seen.add(id);
                        out.push({id: id, label: firstLine, is_folder: isFolder});
                    }
                });
                return out;
            }""", parent_id)
            browser.close()
    except Exception as exc:
        print(f"   -> Drive scan note: {exc}")

    real_videos, overlay_banners, texts_out, discovered_urls, subfolders = [], [], [], [], []
    for item in items:
        fid = item["id"]
        label = item["label"] or f"item_{fid[:8]}"
        low_l = label.lower()

        if low_l.endswith((".xlsx", ".xls", ".csv")) or "xlsx" in low_l:
            px = download_gdrive_file(fid, label if low_l.endswith(".xlsx") else label + ".xlsx", gdrive_dir)
            if px:
                xt, xu = parse_xlsx_links(px)
                if xt:
                    texts_out.append(xt)
                discovered_urls.extend(xu)
        elif any(low_l.endswith(ext) for ext in (".mp4", ".mov", ".mkv", ".webm")):
            if len(real_videos) >= 3 and len(overlay_banners) >= 1:
                continue
            print(f"   ⬇️ Downloading Drive video: '{label}'...")
            pv = download_gdrive_file(fid, label, gdrive_dir)
            if pv and get_duration(pv) >= 8.0:
                if is_black_screen_cta_overlay(pv):
                    print(f"   🏷️ Detected CTA Overlay Banner (black-screen): '{label}'")
                    overlay_banners.append(pv)
                elif not has_burned_in_center_subtitles(pv):
                    print(f"   ✅ Clean raw Drive video: '{label}' ({get_duration(pv):.1f}s)")
                    real_videos.append(pv)
                else:
                    print(f"   ⚠️ Skipped '{label}' (pre-burned subtitles detected).")
        elif item.get("is_folder"):
            subfolders.append(build_safe_url(["drive", "google", "com"], ["drive", "folders", fid]))

    if len(real_videos) < 2 and depth < 2:
        for sf in list(dict.fromkeys(subfolders))[:4]:
            rv, ov, tx, du = harvest_gdrive_folder(sf, gdrive_dir, depth=depth + 1)
            real_videos.extend(rv)
            overlay_banners.extend(ov)
            texts_out.extend(tx)
            discovered_urls.extend(du)
            if len(real_videos) >= 2:
                break

    return real_videos, overlay_banners, texts_out, discovered_urls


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
            # جلب أعلى دقة حقيقية حتى 1080p (بما فيها 1080p60 للألعاب) دون السقوط إلى 480p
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
                if not has_burned_in_center_subtitles(dl_file) and not is_black_screen_cta_overlay(dl_file):
                    res_str = get_video_resolution(dl_file)
                    print(f"   ✅ Sliced clean clip #{idx} via {pname} ({section_arg}, {get_duration(dl_file):.1f}s | {res_str})!")
                    harvested.append(dl_file)
                    slice_ok = True
                    break
                print(f"   ⚠️ Skipped clip #{idx} (burned subtitles or black banner).")
                slice_ok = True
                break
            print(f"   ⚠️ Slice #{idx} failed ({pname}): {_short_err(res.stderr)}")
        if not slice_ok and idx == 1:
            break

    return harvested


def download_universal_video_fallback(url, dl_dir, idx_tag=0):
    clean_u = clean_and_normalize_url(url)
    print(f"🌐 [Universal Video Harvester] Trying URL: {clean_u[:80]}...")
    out_base = os.path.join(dl_dir, f"univ_{idx_tag}")

    if any(clean_u.lower().split("?")[0].endswith(ext) for ext in (".mp4", ".mov", ".mkv", ".webm")):
        out_mp4 = f"{out_base}.mp4"
        try:
            r = requests.get(clean_u, headers={"User-Agent": "Mozilla/5.0"}, stream=True, timeout=120)
            if r.status_code == 200:
                with open(out_mp4, "wb") as f:
                    for chunk in r.iter_content(chunk_size=1048576):
                        if chunk:
                            f.write(chunk)
                if get_duration(out_mp4) >= 8.0 and not has_burned_in_center_subtitles(out_mp4):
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
        if dl_f and not has_burned_in_center_subtitles(dl_f) and not is_black_screen_cta_overlay(dl_f):
            print(f"   ✅ Extracted video via Universal Harvester ({get_duration(dl_f):.1f}s | {get_video_resolution(dl_f)})")
            return dl_f

    return None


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

    plat_map = {"tiktok": list(explicit_map["tiktok"]), "instagram": list(explicit_map["instagram"]), "youtube": list(explicit_map["youtube"])}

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


def build_rules_schema_with_ai(full_text, campaign_name, creator_brand, explicit_platforms, all_user_urls):
    ai_res = ai_brain.analyze_brief_stage2(campaign_name, full_text, all_user_urls) or {}
    low = f"{campaign_name} {full_text}".lower()
    urls_low = " ".join(all_user_urls).lower()

    ai_lang = str(ai_res.get("language", "")).lower()
    if ai_lang in ("fr", "en"):
        language = ai_lang
    else:
        is_fr = any(w in low for w in ["français", "french", "martingale", "investissement", "épisode"])
        language = "fr" if is_fr else "en"
    if "must be in english" in low or "english captions" in low or "subtitles must be in english" in low:
        language = "en"

    strong_gaming_signals = [
        "gta", "gta 6", "gta vi", "gameplay", "fortnite", "minecraft", "valorant",
        "gaming", "marathon", "streamer", "vods", "streams", "npc", "/live", "/streams",
    ]
    has_gaming_signal = any(sig in low or sig in urls_low for sig in strong_gaming_signals)
    ai_mode = str(ai_res.get("content_mode", "")).lower()
    if has_gaming_signal:
        content_mode = "gaming_visual"
    elif ai_mode in ("gaming_visual", "podcast_speech"):
        content_mode = ai_mode
    else:
        content_mode = "podcast_speech"

    ai_plats = [str(p).lower().strip() for p in ai_res.get("target_platforms", []) if str(p).lower().strip() in ("tiktok", "instagram", "youtube")]
    det_plats = []
    if any(k in low for k in ("tiktok", "tik tok")):
        det_plats.append("tiktok")
    if any(k in low for k in ("instagram", "reels")):
        det_plats.append("instagram")
    if any(k in low for k in ("youtube", "shorts")):
        det_plats.append("youtube")
    final_platforms = ai_plats or det_plats or explicit_platforms or ["tiktok", "instagram", "youtube"]

    min_dur, max_dur = 20.0, 35.0
    try:
        a_min, a_max = float(ai_res.get("min_duration_sec", 0)), float(ai_res.get("max_duration_sec", 0))
        if 12.0 <= a_min < a_max <= 55.0:
            min_dur, max_dur = a_min, min(48.0, a_max)
    except Exception:
        pass

    plat_mentions = extract_platform_specific_mentions(full_text, ai_res.get("platform_mentions", {}))
    all_mentions = list(
        dict.fromkeys(
            plat_mentions["tiktok"]
            + plat_mentions["instagram"]
            + plat_mentions["youtube"]
            + [m for m in ai_res.get("required_mentions", []) if isinstance(m, str) and m.startswith("@")]
            + re.findall(r"@[a-zA-Z0-9_.-]{2,30}", full_text)
        )
    )
    all_mentions = [m for m in all_mentions if f"youtube.com/{m}".lower() not in urls_low]
    for p_k in ("tiktok", "instagram", "youtube"):
        if not plat_mentions[p_k]:
            plat_mentions[p_k] = all_mentions[:4]

    hashtags = list(
        dict.fromkeys(
            [h for h in ai_res.get("required_hashtags", []) if isinstance(h, str) and h.startswith("#")]
            + re.findall(r"#[a-zA-Z0-9_éèêàùç]{2,30}", full_text)
        )
    )
    if not hashtags:
        hashtags = ["#gaming", "#clips", "#viral", "#shorts"] if content_mode == "gaming_visual" else ["#clips", "#viral", "#fyp", "#shorts"]

    no_branding = any(k in low for k in ("no added watermarks", "third-party branding", "no watermark"))
    must_edit_cut = bool(ai_res.get("must_edit_cut", False)) or any(k in low for k in ("no raw clips", "must be edited", "edited + cut", "edited and cut"))
    require_creator_focus = content_mode == "gaming_visual" or any(k in low for k in ("main focus", "must appear", "streamer"))
    allow_hook = False if (content_mode == "gaming_visual" or no_branding) else bool(ai_res.get("allow_top_hook_overlay", True))
    constraints = str(ai_res.get("owner_constraints", "")).strip()

    prod_kws = [str(k).lower().strip() for k in ai_res.get("product_keywords", []) if isinstance(k, str) and len(k.strip()) >= 3]
    if "kitsch" in low and "kitsch" not in prod_kws:
        prod_kws.append("kitsch")

    ai_source_urls = [clean_and_normalize_url(u) for u in ai_res.get("source_video_urls", []) if isinstance(u, str) and is_real_asset_url(u)]
    ai_doc_urls = [clean_and_normalize_url(u) for u in ai_res.get("rule_doc_urls", []) if isinstance(u, str)]
    ai_ignore = {clean_and_normalize_url(u) for u in (ai_res.get("example_urls", []) + ai_res.get("ignore_urls", [])) if isinstance(u, str)}

    print(
        f"🧠 [Stage 2 Blueprint] Mode={content_mode} | Lang={language.upper()} | "
        f"MustCut={must_edit_cut} | PlatformMentions={plat_mentions}"
    )

    return {
        "language": language,
        "content_mode": content_mode,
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


def normalize_to_pool_clip(raw_path, dest_path, max_len=56.0):
    """يحفظ المقطع بدقة 1080p حقيقية ومعدل 30fps بجودة عالية (CRF 18) دون تشويش تفاصيل الوجه."""
    dur = get_duration(raw_path)
    if dur < 8.0:
        return False
    clip_d = min(max_len, max(8.0, dur - 0.1))
    run_cmd(
        [
            "ffmpeg", "-y", "-i", raw_path, "-t", f"{clip_d:.2f}",
            "-vf", "scale=-2:'min(1080,ih)':flags=lanczos", "-r", "30",
            "-c:v", "libx264", "-preset", "superfast", "-crf", "18",
            "-maxrate", "14M", "-bufsize", "28M", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k", dest_path,
        ],
        timeout=180,
    )
    return get_duration(dest_path) >= 8.0


def harvest_single_brief(b_meta):
    c_name = b_meta["campaign_name"]
    print(f"\n🎯 [Stage 2] Processing '{c_name}' ({b_meta['payout_rate']})")
    print(f"🔗 [Discovered URLs in Brief] {b_meta['asset_urls']}")

    all_docs = [b_meta["user_pasted_content"]]
    initial_urls = list(b_meta["asset_urls"])

    expanded_urls = list(initial_urls)
    visited_docs = set()
    idx_d = 0
    while idx_d < len(expanded_urls) and idx_d < 20:
        u = expanded_urls[idx_d]
        idx_d += 1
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
                all_docs.append(sh[:4000])
                for cu in extract_all_clean_urls(sh):
                    if is_real_asset_url(cu) and cu not in expanded_urls:
                        expanded_urls.append(cu)
        elif "notion.site" in ul or "notion.so" in ul:
            visited_docs.add(u)
            nt_txt, nt_links = fetch_notion_page_text_and_links(u)
            if nt_txt:
                all_docs.append(nt_txt[:4500])
            for cu in nt_links:
                if cu not in expanded_urls:
                    expanded_urls.append(cu)

    combined_rules_text = "\n\n".join(all_docs)
    rules = build_rules_schema_with_ai(
        combined_rules_text,
        c_name,
        b_meta["creator_brand"],
        b_meta["allowed_platforms"],
        expanded_urls,
    )

    ignore_set = set(rules["ai_ignore_urls"])
    work_urls = [u for u in list(dict.fromkeys(rules["ai_source_urls"] + expanded_urls)) if u not in ignore_set and u not in visited_docs and is_real_asset_url(u)]
    print(f"🗂️ [Harvest Queue] Media URLs to process ({len(work_urls)}): {work_urls}")

    real_raw_videos = []
    cta_overlays = []
    yt_video_queue = []
    other_video_urls = []

    for u in list(work_urls):
        if len(real_raw_videos) >= 3:
            break
        ul = u.lower()
        if "dropbox.com" in ul:
            rv, ov, tx, du = harvest_dropbox_url(u, TEMP_DL)
            real_raw_videos.extend(rv)
            cta_overlays.extend(ov)
            all_docs.extend(tx)
            for extra_u in du:
                if extra_u not in work_urls and is_real_asset_url(extra_u):
                    work_urls.append(extra_u)
        elif "drive.google.com" in ul and ("/folders/" in ul or "drive/u/" in ul):
            rv, ov, tx, du = harvest_gdrive_folder(u, TEMP_DL)
            real_raw_videos.extend(rv)
            cta_overlays.extend(ov)
            all_docs.extend(tx)
            for extra_u in du:
                if extra_u not in work_urls and is_real_asset_url(extra_u):
                    work_urls.append(extra_u)
        elif "drive.google.com/file/d/" in ul or "drive.google.com/open?id=" in ul:
            m_fid = re.search(r"(?:/file/d/|id=)([a-zA-Z0-9_-]{20,})", u)
            if m_fid:
                pv = download_gdrive_file(m_fid.group(1), f"drive_file_{len(real_raw_videos)}.mp4", TEMP_DL)
                if pv and get_duration(pv) >= 8.0:
                    if is_black_screen_cta_overlay(pv):
                        cta_overlays.append(pv)
                    elif not has_burned_in_center_subtitles(pv):
                        real_raw_videos.append(pv)
        elif is_youtube_channel_or_tab_url(u):
            yt_video_queue.extend(resolve_youtube_channel_to_videos(u))
        elif "youtube.com/watch?v=" in ul or "youtu.be/" in ul:
            yt_video_queue.append(u)
        else:
            other_video_urls.append(u)

    for yt_u in list(dict.fromkeys(yt_video_queue)):
        if len(real_raw_videos) >= 3:
            break
        needed = 3 - len(real_raw_videos)
        clips = download_youtube_smart_slices(yt_u, TEMP_DL, max_slices=needed)
        real_raw_videos.extend(clips)

    for idx_o, oth_u in enumerate(list(dict.fromkeys(other_video_urls))):
        if len(real_raw_videos) >= 3:
            break
        uv = download_universal_video_fallback(oth_u, TEMP_DL, idx_tag=idx_o)
        if uv:
            real_raw_videos.append(uv)

    if not real_raw_videos:
        if cta_overlays:
            print("❌ [Banner-Only Warning] Source folder contains ONLY black-screen CTA overlay banners and NO raw footage.")
        else:
            print("❌ [Harvest Failed] Could not download any clean raw video clips from the provided links.")
        return False

    for item in os.listdir(POOL_DIR):
        if item.endswith(".mp4") or item == "manifest.json":
            try:
                os.remove(os.path.join(POOL_DIR, item))
            except Exception:
                pass

    saved_files = []
    for idx, rv in enumerate(real_raw_videos[:3], start=1):
        dest = os.path.join(POOL_DIR, f"source_clip_{idx:02d}.mp4")
        if normalize_to_pool_clip(rv, dest, max_len=56.0):
            size_mb = os.path.getsize(dest) / (1024 * 1024)
            res_str = get_video_resolution(dest)
            saved_files.append(os.path.basename(dest))
            print(f"📦 Saved clean raw pool clip #{idx}: {dest} ({get_duration(dest):.1f}s | {res_str} | {size_mb:.1f} MB)")

    if not saved_files:
        return False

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
        "cta_overlay": saved_overlay,
        "rules_schema": rules,
        "full_instructions": "\n\n".join(all_docs)[:14000],
    }
    with open(os.path.join(POOL_DIR, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)

    mark_campaign_completed_today(c_name)
    return True


def main():
    print(f"🚀 [Stage 2] Universal AI Harvester (Brain: {ai_brain.get_active_ollama_model()})...")
    briefs = select_target_briefs()
    if not briefs:
        if os.environ.get("TARGET_BRIEF_FILE"):
            sys.exit(1)
        print("⏸️ [Idle] No campaign briefs with user links found in Daily_Briefs/.")
        sys.exit(0)

    for b_meta in briefs:
        if harvest_single_brief(b_meta):
            shutil.rmtree(TEMP_DL, ignore_errors=True)
            print(f"✅ STAGE 2 SUCCESS: Ready for Stage 3 -> '{b_meta['campaign_name']}'")
            sys.exit(0)

    print("❌ STAGE 2 FAILED: No clean raw footage could be harvested.")
    sys.exit(1)


if __name__ == "__main__":
    main()
