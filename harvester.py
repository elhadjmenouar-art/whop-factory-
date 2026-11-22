from datetime import datetime, timezone
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import time
from urllib.parse import urlparse, urlunparse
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
    "nudity", "nude", "naked", "strip", "sex", "erotic", "camgirl", "escort",
    "dating app", "tinder", "bumble", "hookup", "rencontre coquine",
]

NON_ASSET_DOMAINS = [
    "whop.com/", "contentrewards.com/", "t.me/", "telegram.me/", "discord.gg/",
    "discord.com/", "twitter.com/", "x.com/", "tiktok.com/", "vt.tiktok.com/",
    "vm.tiktok.com/", "instagram.com/", "facebook.com/",
]


def build_safe_url(host_parts, path_parts=None):
    base = "https://" + ".".join(host_parts)
    if path_parts:
        base += "/" + "/".join(p.strip("/") for p in path_parts if p)
    return base


def clean_and_normalize_url(raw_url):
    u = str(raw_url).strip().replace("[", "").replace("]", "")
    if "](" in str(raw_url):
        u = str(raw_url).split("](")[-1]
    m = re.search(r"https?://[^\s\"'<>)\]]+", u)
    if m:
        u = m.group(0)
    u = u.rstrip(".,;)]>'\"")
    u = re.sub(r"^Https://", "https://", u)
    u = re.sub(r"^Http://", "http://", u)
    return u


def extract_all_clean_urls(text):
    if not text:
        return []
    norm = re.sub(r"\bHttps://", "https://", str(text))
    norm = re.sub(r"\bHttp://", "http://", norm)
    out = []
    for rm in re.findall(r"https?://[^\s\"'<>)\]]+", norm):
        cu = clean_and_normalize_url(rm)
        if cu and len(cu) > 12 and cu not in out:
            out.append(cu)
    return out


def is_real_asset_url(u):
    low = u.lower()
    if any(dom in low for dom in NON_ASSET_DOMAINS):
        return False
    return "/shorts/" not in low


def is_content_ethically_clean(text):
    if not text:
        return True, ""
    low = text.lower()
    for bad_w in STRICT_BANNED_KEYWORDS:
        if re.search(r"\b" + re.escape(bad_w) + r"\b", low):
            return False, bad_w
    return True, ""


def run_cmd(cmd, check=False, timeout=90):
    try:
        return subprocess.run(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=check, timeout=timeout
        )
    except subprocess.TimeoutExpired:
        print(f"⏱️ [Timeout] Command exceeded {timeout}s: {' '.join(cmd[:3])}")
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


def is_black_screen_cta_overlay(video_path):
    """يكتشف ما إذا كان الفيديو عبارة عن لافتة إعلانية بشاشة سوداء (CTA Overlay) وليس فيديو خام"""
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
            black_ratio = float(np.mean(top_gray < 18))
            mean_luma = float(np.mean(top_gray))
            if black_ratio > 0.85 and mean_luma < 12.0:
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
    meta["user_pasted_content"] = pasted
    meta["payout_numeric"] = parse_numeric_payout(meta["payout_rate"], raw)
    meta["all_user_urls"] = extract_all_clean_urls(pasted)
    meta["asset_urls"] = [u for u in meta["all_user_urls"] if is_real_asset_url(u)]
    return meta


def select_target_briefs():
    """
    1. إذا عدّل المستخدم ملف حملة معين الآن (TARGET_BRIEF_FILE)، نعالجه هو وحده فوراً!
    2. وإلا نرتب الملفات التي تحتوي على روابط حقيقية حسب الأحدث تعديلاً ثم الأعلى سعراً.
    """
    target_fp = os.environ.get("TARGET_BRIEF_FILE", "").strip()
    if target_fp and os.path.exists(target_fp):
        print(f"🎯 [Direct Target] Processing the exact brief you just edited: {target_fp}")
        b_meta = parse_brief_file(target_fp)
        if not b_meta["asset_urls"]:
            print(f"❌ No downloadable source links (YouTube/Drive/Docs) found under marker in '{target_fp}'.")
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

    # الأحدث تعديلاً من المستخدم يأتي أولاً دائماً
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


def fetch_google_doc_text(doc_url):
    m = re.search(r"/document/d/([a-zA-Z0-9_-]+)", doc_url)
    if not m:
        return ""
    export_u = build_safe_url(["docs", "google", "com"], ["document", "d", m.group(1), "export"]) + "?format=txt"
    try:
        r = requests.get(export_u, headers={"User-Agent": "Mozilla/5.0"}, timeout=15)
        if r.status_code == 200 and len(r.text.strip()) > 20:
            print(f"✅ [Google Docs] Extracted {len(r.text)} chars.")
            return r.text
    except Exception:
        pass
    return ""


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
                        tu = clean_and_normalize_url(cell.hyperlink.target)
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
        r = requests.get(dl_u, headers={"User-Agent": "Mozilla/5.0"}, stream=True, timeout=30)
        if r.status_code == 200 and "text/html" not in (r.headers.get("content-type") or "").lower():
            with open(out_path, "wb") as f:
                for chunk in r.iter_content(chunk_size=524288):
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
                    print(f"   🏷️ Detected CTA Overlay Banner (black-screen overlay): '{label}'")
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
    return any(k in low for k in ("/@", "/channel/", "/c/", "/user/", "/live", "/streams", "/videos"))


def resolve_youtube_channel_to_videos(channel_url):
    """يفكك روابط القنوات والبثوث (@channel/live, /streams, /videos) بذكاء عبر yt-dlp ويجلب أحدث الفيديوهات/VODs"""
    clean_u = clean_and_normalize_url(channel_url)
    parsed = urlparse(clean_u)
    path = parsed.path.rstrip("/")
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
    proxy_opts = [["--proxy", WARP_PROXY_URL], []] if WARP_PROXY_URL else [[]]
    found_videos = []

    for tab_u in tabs:
        print(f"🔎 [YouTube Resolver] Inspecting tab: {tab_u}")
        for px in proxy_opts:
            res = run_cmd(
                ["yt-dlp", "--flat-playlist", "--dump-single-json", "--playlist-end", "6", "--no-warnings"]
                + px
                + [tab_u],
                timeout=30,
            )
            if res.returncode == 0 and res.stdout.strip().startswith("{"):
                try:
                    data = json.loads(res.stdout)
                    entries = data.get("entries")
                    if isinstance(entries, list) and entries:
                        for ent in entries:
                            if not isinstance(ent, dict):
                                continue
                            vid = ent.get("id", "")
                            live_st = str(ent.get("live_status") or "").lower()
                            if live_st == "is_upcoming":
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

    # خطة بديلة عبر HTML مباشرة إذا فشل flat-playlist
    if not found_videos:
        headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
        px_dict = {"http": WARP_PROXY_URL, "https": WARP_PROXY_URL} if WARP_PROXY_URL else None
        for tab_u in tabs:
            try:
                r = requests.get(tab_u, headers=headers, proxies=px_dict, timeout=12)
                if r.status_code == 200:
                    for vid in dict.fromkeys(re.findall(r'"videoId":"([a-zA-Z0-9_-]{11})"', r.text)):
                        watch_u = build_safe_url(["www", "youtube", "com"], ["watch"]) + f"?v={vid}"
                        if watch_u not in found_videos:
                            found_videos.append(watch_u)
                            if len(found_videos) >= 5:
                                break
            except Exception:
                pass
            if found_videos:
                break

    print(f"   ✅ Resolved {len(found_videos)} YouTube videos/VODs from channel.")
    return found_videos[:5]


def get_youtube_metadata(canonical_url, pot_arg):
    proxy_opts = [["--proxy", WARP_PROXY_URL], []] if WARP_PROXY_URL else [[]]
    for px in proxy_opts:
        res = run_cmd(
            ["yt-dlp", "--dump-single-json", "--no-playlist", "--no-warnings", "--extractor-args", pot_arg]
            + px
            + [canonical_url],
            timeout=25,
        )
        if res.returncode == 0 and res.stdout.strip().startswith("{"):
            try:
                data = json.loads(res.stdout)
                return {
                    "duration": float(data.get("duration") or 0),
                    "live_status": str(data.get("live_status") or "").lower(),
                    "title": str(data.get("title") or ""),
                }
            except Exception:
                pass
    return {"duration": 0.0, "live_status": "", "title": ""}


def download_youtube_smart_slices(video_url, dl_dir, max_slices=3):
    """
    يسحب مقاطع ذكية (45 ثانية لكل مقطع) مباشرة من فيديوهات يوتيوب أو بثوث الماراثون الطويلة
    باستخدام --download-sections أو البث المباشر بدون تحميل ملفات 5 ساعات بالكامل!
    """
    m = re.search(r"(?:v=|youtu\.be/|/embed/|/live/)([a-zA-Z0-9_-]{11})", video_url)
    if not m:
        return []
    vid_id = m.group(1)
    canonical_url = build_safe_url(["www", "youtube", "com"], ["watch"]) + f"?v={vid_id}"
    pot_clients = [
        ("warp", "youtube:player_client=ios,android_vr,mediaconnect;fetch_pot=always;youtubepot-bgutilhttp:base_url=http://127.0.0.1:4416"),
        ("direct", "youtube:player_client=ios,android_vr,tv_embedded;fetch_pot=always;youtubepot-bgutilhttp:base_url=http://127.0.0.1:4416"),
    ]

    meta = get_youtube_metadata(canonical_url, pot_clients[0][1])
    dur = meta["duration"]
    live_st = meta["live_status"]
    print(f"🎬 [YouTube Slicer] Video={vid_id} | Title='{meta['title'][:45]}' | Dur={dur:.0f}s | Status={live_st or 'vod'}")

    harvested = []

    # حالة 1: البث المباشر شغّال الآن (Live Now) -> نقتطع منه 42 ثانية مباشرة عبر FFmpeg
    if live_st == "is_live":
        for mode_name, ext_arg in pot_clients:
            px = ["--proxy", WARP_PROXY_URL] if (mode_name == "warp" and WARP_PROXY_URL) else []
            g_res = run_cmd(
                ["yt-dlp", "-f", "b[height<=720]/b", "-g", "--no-warnings", "--extractor-args", ext_arg] + px + [canonical_url],
                timeout=25,
            )
            stream_u = (g_res.stdout or "").strip().splitlines()[0] if (g_res.stdout or "").strip() else ""
            if stream_u.startswith("http"):
                out_live = os.path.join(dl_dir, f"yt_live_{vid_id}.mp4")
                run_cmd(
                    ["ffmpeg", "-y", "-i", stream_u, "-t", "42", "-c:v", "libx264", "-preset", "superfast", "-crf", "19", "-c:a", "aac", out_live],
                    timeout=85,
                )
                if get_duration(out_live) >= 12.0:
                    print(f"   ✅ Captured 42s clip from LIVE stream ({get_duration(out_live):.1f}s)!")
                    return [out_live]
        return []

    # حالة 2: فيديو عادي أو بث ماراثون مسجّل (VOD) -> نحدد 3 نقاط زمنية غنية بالحركة/الحوار
    if dur <= 0:
        start_points = [60.0, 240.0]
    elif dur < 90:
        start_points = [0.0]
    elif dur <= 400:
        start_points = [max(15.0, dur * 0.15), dur * 0.45, dur * 0.72]
    else:
        start_points = [dur * 0.18, dur * 0.45, dur * 0.68]

    for idx, st in enumerate(start_points[:max_slices], start=1):
        st_i = int(max(0, st))
        end_i = int(st_i + 48)
        section_arg = f"*{st_i}-{end_i}"
        out_p = os.path.join(dl_dir, f"yt_{vid_id}_s{idx}.mp4")

        success = False
        for mode_name, ext_arg in pot_clients:
            px = ["--proxy", WARP_PROXY_URL] if (mode_name == "warp" and WARP_PROXY_URL) else []
            cmd = (
                [
                    "yt-dlp", "--no-playlist", "--no-check-certificates", "--force-ipv4",
                    "--socket-timeout", "15", "--retries", "2",
                    "--download-sections", section_arg,
                    "-f", "18/b[height<=720][ext=mp4]/bv*[height<=720][ext=mp4]+ba[ext=m4a]/b[ext=mp4]/b",
                    "--merge-output-format", "mp4", "-o", out_p, "--extractor-args", ext_arg,
                ]
                + px
                + [canonical_url]
            )
            run_cmd(cmd, timeout=90)
            if get_duration(out_p) >= 12.0:
                if not has_burned_in_center_subtitles(out_p) and not is_black_screen_cta_overlay(out_p):
                    print(f"   ✅ Sliced clean clip #{idx} ({section_arg}, {get_duration(out_p):.1f}s)!")
                    harvested.append(out_p)
                    success = True
                    break
        if not success and dur > 0 and dur <= 480 and idx == 1:
            # خطة بديلة للفيديوهات المتوسطة فقط (<8 دقائق)
            full_p = os.path.join(dl_dir, f"yt_full_{vid_id}.mp4")
            for mode_name, ext_arg in pot_clients:
                px = ["--proxy", WARP_PROXY_URL] if (mode_name == "warp" and WARP_PROXY_URL) else []
                run_cmd(
                    [
                        "yt-dlp", "--no-playlist", "--no-check-certificates", "--force-ipv4",
                        "-f", "18/b[height<=480][ext=mp4]/b", "--merge-output-format", "mp4",
                        "-o", full_p, "--extractor-args", ext_arg,
                    ]
                    + px
                    + [canonical_url],
                    timeout=90,
                )
                if get_duration(full_p) >= 12.0:
                    harvested.append(full_p)
                    break
            break

    return harvested


def build_rules_schema_with_ai(full_text, campaign_name, creator_brand, explicit_platforms, all_user_urls):
    ai_res = ai_brain.analyze_brief_stage2(campaign_name, full_text, all_user_urls) or {}
    low = full_text.lower()

    ai_lang = str(ai_res.get("language", "")).lower()
    if ai_lang in ("fr", "en"):
        language = ai_lang
    else:
        is_fr = any(w in low for w in ["français", "french", "martingale", "investissement", "épisode"])
        language = "fr" if is_fr else "en"
    if "must be in english" in low or "english captions" in low:
        language = "en"

    gaming_hints = ["gta", "gameplay", "npc", "fortnite", "minecraft", "valorant", "gaming", "marathon", "stream moments"]
    ai_mode = str(ai_res.get("content_mode", "")).lower()
    if ai_mode in ("gaming_visual", "podcast_speech"):
        content_mode = ai_mode
    else:
        content_mode = "gaming_visual" if any(h in low or h in campaign_name.lower() for h in gaming_hints) else "podcast_speech"

    ai_plats = [str(p).lower().strip() for p in ai_res.get("target_platforms", []) if str(p).lower().strip() in ("tiktok", "instagram", "youtube")]
    det_plats = []
    if any(k in low for k in ("tiktok", "tik tok")):
        det_plats.append("tiktok")
    if any(k in low for k in ("instagram", "reels")):
        det_plats.append("instagram")
    if any(k in low for k in ("youtube", "shorts")):
        det_plats.append("youtube")
    final_platforms = ai_plats or det_plats or explicit_platforms or ["tiktok", "instagram", "youtube"]

    min_dur, max_dur = 18.0, 36.0
    try:
        a_min, a_max = float(ai_res.get("min_duration_sec", 0)), float(ai_res.get("max_duration_sec", 0))
        if 12.0 <= a_min < a_max <= 58.0:
            min_dur, max_dur = a_min, min(52.0, a_max)
    except Exception:
        pass

    mentions = list(
        dict.fromkeys(
            [m for m in ai_res.get("required_mentions", []) if isinstance(m, str) and m.startswith("@")]
            + re.findall(r"@[a-zA-Z0-9_.-]{3,30}", full_text)
        )
    )
    hashtags = list(
        dict.fromkeys(
            [h for h in ai_res.get("required_hashtags", []) if isinstance(h, str) and h.startswith("#")]
            + re.findall(r"#[a-zA-Z0-9_éèêàùç]{2,30}", full_text)
        )
    )
    if not hashtags:
        hashtags = ["#gaming", "#clips", "#viral", "#shorts"] if content_mode == "gaming_visual" else ["#podcast", "#clips", "#viral", "#shorts"]

    no_branding = any(k in low for k in ("no added watermarks", "third-party branding", "no watermark"))
    allow_hook = bool(ai_res.get("allow_top_hook_overlay", True))
    constraints = str(ai_res.get("owner_constraints", "")).strip()

    ai_source_urls = [clean_and_normalize_url(u) for u in ai_res.get("source_video_urls", []) if isinstance(u, str) and is_real_asset_url(u)]
    ai_doc_urls = [clean_and_normalize_url(u) for u in ai_res.get("rule_doc_urls", []) if isinstance(u, str)]
    ai_ignore = {clean_and_normalize_url(u) for u in (ai_res.get("example_urls", []) + ai_res.get("ignore_urls", [])) if isinstance(u, str)}

    print(
        f"🧠 [Stage 2 Blueprint] Mode={content_mode} | Lang={language.upper()} | "
        f"Platforms={final_platforms} | SourceURLs={len(ai_source_urls)} | IgnoredExamples={len(ai_ignore)}"
    )

    return {
        "language": language,
        "content_mode": content_mode,
        "target_platforms": final_platforms,
        "min_duration_sec": min_dur,
        "max_duration_sec": max_dur,
        "required_mentions": mentions[:5],
        "required_hashtags": hashtags[:8],
        "no_third_party_branding": no_branding,
        "allow_top_hook_overlay": allow_hook,
        "owner_constraints": constraints,
        "topic_keywords": [str(k).lower() for k in ai_res.get("topic_keywords", []) if isinstance(k, str)][:25],
        "ai_source_urls": ai_source_urls,
        "ai_doc_urls": ai_doc_urls,
        "ai_ignore_urls": list(ai_ignore),
    }


def normalize_to_pool_clip(raw_path, dest_path, max_len=45.0):
    dur = get_duration(raw_path)
    if dur < 8.0:
        return False
    clip_d = min(max_len, max(8.0, dur - 0.1))
    run_cmd(
        [
            "ffmpeg", "-y", "-i", raw_path, "-t", f"{clip_d:.2f}",
            "-vf", "scale=-2:1080", "-r", "30",
            "-c:v", "libx264", "-preset", "superfast", "-crf", "18", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k", dest_path,
        ],
        timeout=70,
    )
    return get_duration(dest_path) >= 8.0


def harvest_single_brief(b_meta):
    c_name = b_meta["campaign_name"]
    print(f"\n🎯 [Stage 2] Processing '{c_name}' ({b_meta['payout_rate']})")

    all_docs = [b_meta["user_pasted_content"]]
    rules = build_rules_schema_with_ai(
        b_meta["user_pasted_content"],
        c_name,
        b_meta["creator_brand"],
        b_meta["allowed_platforms"],
        b_meta["all_user_urls"],
    )

    ignore_set = set(rules["ai_ignore_urls"])
    work_urls = list(dict.fromkeys(rules["ai_doc_urls"] + rules["ai_source_urls"] + b_meta["asset_urls"]))
    work_urls = [u for u in work_urls if u not in ignore_set and is_real_asset_url(u)]

    # 1. قراءة روابط Google Docs / Sheets أولاً لاستخراج أي روابط فيديوهات إضافية بداخلها
    extra_urls = []
    for u in list(work_urls):
        ul = u.lower()
        if "docs.google.com/document" in ul:
            txt = fetch_google_doc_text(u)
            if txt:
                all_docs.append(txt)
                extra_urls.extend([cu for cu in extract_all_clean_urls(txt) if is_real_asset_url(cu)])
        elif "docs.google.com/spreadsheets" in ul:
            sh = fetch_google_sheet_text(u)
            if sh:
                all_docs.append(sh[:4000])
                extra_urls.extend([cu for cu in extract_all_clean_urls(sh) if is_real_asset_url(cu)])
    work_urls = list(dict.fromkeys(work_urls + extra_urls))

    real_raw_videos = []
    cta_overlays = []
    yt_video_queue = []

    # 2. معالجة مجلدات Google Drive
    for u in list(work_urls):
        ul = u.lower()
        if "drive.google.com" in ul and ("/folders/" in ul or "drive/u/" in ul):
            rv, ov, tx, du = harvest_gdrive_folder(u, TEMP_DL)
            real_raw_videos.extend(rv)
            cta_overlays.extend(ov)
            all_docs.extend(tx)
            work_urls.extend([cu for cu in du if cu not in work_urls])

    # 3. معالجة ملفات Drive المباشرة وروابط YouTube (قنوات + بثوث /live + فيديوهات)
    for u in list(work_urls):
        if len(real_raw_videos) >= 3:
            break
        ul = u.lower()
        if "drive.google.com/file/d/" in ul or "drive.google.com/open?id=" in ul:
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

    # 4. اقتطاع المقاطع الخام من روابط YouTube المجمعة
    for yt_u in list(dict.fromkeys(yt_video_queue)):
        if len(real_raw_videos) >= 3:
            break
        needed = 3 - len(real_raw_videos)
        clips = download_youtube_smart_slices(yt_u, TEMP_DL, max_slices=needed)
        real_raw_videos.extend(clips)

    if not real_raw_videos:
        if cta_overlays:
            print("❌ [Banner-Only Warning] Drive folder contains ONLY black-screen CTA overlay banners and NO raw gameplay/footage! Paste a YouTube/Drive footage link too.")
        else:
            print("❌ [Harvest Failed] Could not download any clean raw video clips from the provided links.")
        return False

    # 5. تنظيف مجلد Harvested_Pool من أي حملة سابقة ثم حفظ المقاطع الجديدة فقط
    for item in os.listdir(POOL_DIR):
        if item.endswith(".mp4") or item == "manifest.json":
            try:
                os.remove(os.path.join(POOL_DIR, item))
            except Exception:
                pass

    saved_files = []
    max_len = max(42.0, float(rules.get("max_duration_sec", 36.0)) + 8.0)
    for idx, rv in enumerate(real_raw_videos[:3], start=1):
        dest = os.path.join(POOL_DIR, f"source_clip_{idx:02d}.mp4")
        if normalize_to_pool_clip(rv, dest, max_len=max_len):
            saved_files.append(os.path.basename(dest))
            print(f"📦 Saved clean raw pool clip #{idx}: {dest} ({get_duration(dest):.1f}s)")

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
        "full_instructions": "\n\n".join(all_docs)[:12000],
    }
    with open(os.path.join(POOL_DIR, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)

    mark_campaign_completed_today(c_name)
    return True


def main():
    print(f"🚀 [Stage 2] Smart AI Harvester (Brain: {ai_brain.get_active_ollama_model()})...")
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
