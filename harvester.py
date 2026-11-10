import os
import re
import sys
import time
import glob
import json
import shutil
import zipfile
import subprocess
import requests
import gdown
import cv2
import numpy as np
from datetime import datetime, timezone
from urllib.parse import urlparse, urlunparse
from playwright.sync_api import sync_playwright

BRIEFS_DIR = "Daily_Briefs"
POOL_DIR = "Harvested_Pool"
OUTPUT_DIR = "Ready_To_Publish"
TEMP_DL = "temp_stage2_dl"
LEDGER_FILE = os.path.join(POOL_DIR, "daily_campaigns_ledger.json")

os.makedirs(POOL_DIR, exist_ok=True)
os.makedirs(OUTPUT_DIR, exist_ok=True)
os.makedirs(TEMP_DL, exist_ok=True)

STRICT_BANNED_KEYWORDS = [
    "casino", "roulette", "gambling", "betting", "sportsbook", "poker", "blackjack",
    "slot machine", "slots", "stake.com", "roobet", "1xbet", "bet365", "parions",
    "pari sportif", "jeux d'argent", "porn", "porno", "xxx", "nsfw", "onlyfans",
    "nudity", "nude", "naked", "strip", "sex", "erotic", "camgirl", "escort",
    "dating app", "tinder", "bumble", "hookup", "rencontre coquine"
]


def clean_and_normalize_url(raw_url):
    """تنظيف أي رابط من أقواس Markdown أو علامات الترقيم الزائدة"""
    u = str(raw_url).strip()
    m = re.search(r"https?://[^\s\"'<>)\]]+", u)
    if m:
        u = m.group(0)
    u = u.rstrip(".,;)]>'\"")
    u = re.sub(r"^Https://", "https://", u)
    u = re.sub(r"^Http://", "http://", u)
    return u


def purge_old_pool_files():
    print("🧹 [Auto-Cleaner] Cleaning old video clips from Harvested_Pool/...")
    for folder in [POOL_DIR, TEMP_DL]:
        if os.path.exists(folder):
            for item in os.listdir(folder):
                if item in (".gitkeep", "daily_campaigns_ledger.json"):
                    continue
                p = os.path.join(folder, item)
                if os.path.isdir(p):
                    shutil.rmtree(p, ignore_errors=True)
                else:
                    try:
                        os.remove(p)
                    except Exception:
                        pass


def is_content_ethically_clean(text_to_check):
    if not text_to_check:
        return True, ""
    low = text_to_check.lower()
    for bad_w in STRICT_BANNED_KEYWORDS:
        if re.search(r"\b" + re.escape(bad_w) + r"\b", low):
            return False, bad_w
    return True, ""


def run_cmd(cmd, check=False, timeout=95):
    try:
        return subprocess.run(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, check=check, timeout=timeout
        )
    except subprocess.TimeoutExpired:
        print(f"⏱️ [Timeout Guard] Command exceeded {timeout}s: {' '.join(cmd[:3])}")
        return subprocess.CompletedProcess(cmd, returncode=124, stdout="", stderr="Timeout")
    except Exception as e:
        return subprocess.CompletedProcess(cmd, returncode=1, stdout="", stderr=str(e))


def get_duration(file_path):
    if not file_path or not os.path.exists(file_path) or os.path.getsize(file_path) < 15000:
        return 0.0
    try:
        res = run_cmd([
            "ffprobe", "-v", "error", "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1", file_path
        ], check=False, timeout=15)
        return float(res.stdout.strip())
    except Exception:
        return 0.0


def check_warp_proxy_alive():
    trace_u = "https://" + "[www.cloudflare.com/cdn-cgi/trace](https://www.cloudflare.com/cdn-cgi/trace)"
    for _ in range(3):
        try:
            r = requests.get(
                trace_u,
                proxies={"http": "socks5h://127.0.0.1:40000", "https": "socks5h://127.0.0.1:40000"},
                timeout=5
            )
            if r.status_code == 200 and "warp=on" in r.text:
                print("🛡️ [Cloudflare WARP Tunnel] Active on socks5://127.0.0.1:40000!")
                return "socks5://127.0.0.1:40000"
        except Exception:
            time.sleep(2)
    return ""


WARP_PROXY_URL = check_warp_proxy_alive()


def has_burned_in_center_subtitles(video_path):
    """فحص بصري (بأسلوب ReaVideo) لرفض المقاطع العمودية الممنتجة مسبقاً وعليها مربعات ترجمة ملونة"""
    cap = cv2.VideoCapture(video_path)
    w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
    h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
    total_f = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    if w <= 0 or h <= 0 or total_f < 30:
        cap.release()
        return False

    if w > h:
        cap.release()
        return False

    high_contrast_hits = 0
    for ratio in (0.2, 0.4, 0.6, 0.8):
        cap.set(cv2.CAP_PROP_POS_FRAMES, int(total_f * ratio))
        ret, frame = cap.read()
        if ret and frame is not None:
            roi = frame[int(h * 0.45):int(h * 0.78), int(w * 0.12):int(w * 0.88)]
            hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)
            sat_mask = (hsv[:, :, 1] > 165) & (hsv[:, :, 2] > 150)
            if float(np.mean(sat_mask)) > 0.045:
                high_contrast_hits += 1
    cap.release()
    return high_contrast_hits >= 2


def parse_numeric_payout_value(payout_str, body_text=""):
    """استخراج القيمة الرقمية للسعر لكل 1000 مشاهدة لترتيب أفضل 3 حملات يومياً حسب الأعلى ربحاً"""
    combined = f"{payout_str} {body_text[:600]}"
    matches = re.findall(r"(?:\$|€|USD|EUR)?\s*(\d+(?:[.,]\d{1,2})?)\s*(?:\$|€)?\s*(?:/|\bper\b|\bpour\b)?\s*(?:1k|1000|1,000|k)\b", combined, flags=re.IGNORECASE)
    if matches:
        try:
            return float(matches[0].replace(",", "."))
        except Exception:
            pass
    m_simple = re.search(r"(\d+(?:\.\d+)?)", str(payout_str))
    if m_simple:
        try:
            return float(m_simple.group(1))
        except Exception:
            pass
    return 1.0


def parse_brief_file(filepath):
    with open(filepath, "r", encoding="utf-8") as f:
        raw = f.read()
    meta = {
        "filepath": filepath,
        "campaign_name": os.path.splitext(os.path.basename(filepath))[0],
        "creator_brand": "",
        "payout_rate": "$2.00 / 1K Views",
        "payout_numeric": 2.0,
        "allowed_platforms": [],
        "extracted_urls": [],
        "user_pasted_content": ""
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
    pasted = re.sub(r"\bHttps://", "https://", pasted)
    pasted = re.sub(r"\bHttp://", "http://", pasted)
    meta["user_pasted_content"] = pasted
    meta["payout_numeric"] = parse_numeric_payout_value(meta["payout_rate"], pasted)
    urls = [clean_and_normalize_url(u) for u in re.findall(r"https?://[^\s\"'<>)\]]+", pasted)]
    meta["extracted_urls"] = list(dict.fromkeys([u for u in urls if u]))
    return meta


def select_best_daily_campaign_from_top_3():
    """
    يفحص جميع الحملات الموجودة في Daily_Briefs/،
    يرتبها من الأعلى سعراً (PAYOUT_RATE) إلى الأقل ليختار أفضل 3 حملات يومياً،
    وينفذ الحملة الأعلى ربحاً التي لم تنفذ بعد في هذا اليوم!
    """
    populated_briefs = []
    for fp in sorted(glob.glob(os.path.join(BRIEFS_DIR, "*.txt"))):
        b_meta = parse_brief_file(fp)
        if len(b_meta["user_pasted_content"]) >= 10 and b_meta["extracted_urls"]:
            is_clean, _ = is_content_ethically_clean(f"{b_meta['campaign_name']} {b_meta['user_pasted_content']}")
            if is_clean:
                populated_briefs.append(b_meta)

    if not populated_briefs:
        return None

    # ترتيب تنازلي حسب الأعلى ربحاً لكل 1000 مشاهدة
    populated_briefs.sort(key=lambda x: x["payout_numeric"], reverse=True)
    top_3_daily = populated_briefs[:3]

    today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    ledger = {"date": today_str, "completed_today": []}
    if os.path.exists(LEDGER_FILE):
        try:
            with open(LEDGER_FILE, "r", encoding="utf-8") as f:
                saved_l = json.load(f)
            if saved_l.get("date") == today_str:
                ledger = saved_l
        except Exception:
            pass

    print(f"💰 [Daily Top-3 Payout Selector] Found {len(populated_briefs)} active campaigns. Top {len(top_3_daily)} by Payout:")
    for idx, b in enumerate(top_3_daily, start=1):
        print(f"   #{idx}: {b['campaign_name']} — Payout: {b['payout_rate']} (${b['payout_numeric']:.2f}/1K)")

    selected = None
    for b in top_3_daily:
        if b["campaign_name"] not in ledger["completed_today"]:
            selected = b
            break

    if not selected:
        # إذا اكتملت الـ 3 حملات اليومية، نبدأ دورة جديدة من الحملة رقم 1 الأعلى سعراً
        selected = top_3_daily[0]
        ledger["completed_today"] = []

    ledger["completed_today"].append(selected["campaign_name"])
    with open(LEDGER_FILE, "w", encoding="utf-8") as f:
        json.dump(ledger, f, ensure_ascii=False, indent=2)

    print(f"🎯 [Selected Campaign for Current Slot] '{selected['campaign_name']}' ({selected['payout_rate']})")
    return selected


def extract_campaign_rules_schema(full_text, campaign_name, creator_brand, explicit_platforms):
    """
    استخراج شروط صاحب الحملة بدقة:
    1. اللغة (فرنسية / إنجليزية).
    2. المنصات التي يريد صاحب الحملة النشر عليها من بين حساباتنا الثلاثة (TikTok, Instagram, YouTube Shorts).
    3. مدة الفيديو المشروطة (الحد الأدنى والحد الأقصى بالثواني).
    4. المنشن والهاشتاغات الإجبارية.
    """
    low = full_text.lower()
    is_fr = any(w in low for w in ["français", "french", "martingale", "investissement", "épisode", "vidéo"])
    language = "fr" if is_fr else "en"

    # تحديد المنصات المطلوبة من صاحب الحملة
    detected_platforms = []
    if any(k in low for k in ["tiktok", "tik tok"]):
        detected_platforms.append("tiktok")
    if any(k in low for k in ["instagram", "reels", "insta", "ig"]):
        detected_platforms.append("instagram")
    if any(k in low for k in ["youtube", "shorts", "yt"]):
        detected_platforms.append("youtube")

    final_platforms = detected_platforms if detected_platforms else (explicit_platforms if explicit_platforms else ["tiktok", "instagram", "youtube"])

    # استخراج شروط مدة الفيديو (إن وجدت في نص الحملة، مثل "minimum 20 seconds" أو "15-45 secondes")
    min_dur, max_dur = 18.0, 36.0
    m_range = re.search(r"\b(\d{2})\s*(?:to|à|-|–)\s*(\d{2})\s*(?:s|sec|secondes|seconds)\b", low)
    if m_range:
        v1, v2 = float(m_range.group(1)), float(m_range.group(2))
        if 10.0 <= v1 < v2 <= 59.0:
            min_dur, max_dur = v1, min(55.0, v2)
    else:
        m_min = re.search(r"(?:min|minimum|au moins|at least)\s*(\d{2})\s*(?:s|sec|secondes|seconds)", low)
        if m_min:
            v_min = float(m_min.group(1))
            if 12.0 <= v_min <= 45.0:
                min_dur = v_min
                max_dur = max(min_dur + 12.0, 38.0)

    mentions = list(dict.fromkeys(re.findall(r"@[a-zA-Z0-9_.-]{3,30}", full_text)))
    hashtags = list(dict.fromkeys(re.findall(r"#[a-zA-Z0-9_éèêàùç]{2,30}", full_text)))

    if not mentions and creator_brand:
        clean_b = re.sub(r"[^a-zA-Z0-9]", "", creator_brand).lower()
        if clean_b:
            mentions = [f"@{clean_b}"]

    if not hashtags:
        if language == "fr":
            hashtags = ["#investissement", "#finance", "#business", "#podcast", "#entrepreneur"]
        else:
            hashtags = ["#investing", "#finance", "#business", "#podcast", "#wealth"]

    stopwords = {
        "https", "drive", "google", "document", "folders", "youtube", "watch", "shorts",
        "video", "videos", "channel", "please", "must", "avec", "dans", "pour", "cette", "votre"
    }
    words = re.findall(r"\b[a-zA-Zéèêàùç]{5,18}\b", low)
    keywords = []
    for w in words:
        if w not in stopwords and w not in keywords:
            keywords.append(w)
            if len(keywords) >= 40:
                break

    print(
        f"📜 [Campaign Rules Schema] Lang={language.upper()} | "
        f"Platforms={final_platforms} | Duration={min_dur:.0f}s-{max_dur:.0f}s | "
        f"Mentions={mentions[:3]} | Hashtags={hashtags[:5]}"
    )
    return {
        "language": language,
        "target_platforms": final_platforms,
        "min_duration_sec": min_dur,
        "max_duration_sec": max_dur,
        "required_mentions": mentions[:5],
        "required_hashtags": hashtags[:8],
        "topic_keywords": keywords
    }


def score_direct_video_candidate(u, context_text="", instructions_keywords=None):
    low = u.lower()
    if "/shorts/" in low or "[tiktok.com/](https://tiktok.com/)" in low or "[instagram.com/reel](https://instagram.com/reel)" in low:
        return -100
    if any(skip in low for skip in [
        "schemas.openxmlformats", "w3.org", "microsoft.com", "[google.com/policies](https://google.com/policies)",
        "discord.gg", "[whop.com/hub](https://whop.com/hub)", "[apple.com/](https://apple.com/)", "[spotify.com/](https://spotify.com/)", "[deezer.com/](https://deezer.com/)", "purl.org",
        "[docs.google.com/document](https://docs.google.com/document)", "[docs.google.com/spreadsheets](https://docs.google.com/spreadsheets)",
        "[drive.google.com/drive/folders/](https://drive.google.com/drive/folders/)", "[drive.google.com/drive/u/](https://drive.google.com/drive/u/)",
        "[youtube.com/](https://youtube.com/)@", "[youtube.com/channel/](https://youtube.com/channel/)", "[youtube.com/c/](https://youtube.com/c/)", "[youtube.com/user/](https://youtube.com/user/)"
    ]):
        return -100

    base_score = 0
    if "[drive.google.com/file/d/](https://drive.google.com/file/d/)" in low or "[drive.google.com/open?id=](https://drive.google.com/open?id=)" in low or "[drive.google.com/uc](https://drive.google.com/uc)?" in low:
        base_score = 100
    elif any(ext in low for ext in [".mp4", ".mov", ".webm", "[dropbox.com/s/](https://dropbox.com/s/)", "[streamable.com/](https://streamable.com/)", "[vimeo.com/](https://vimeo.com/)"]):
        base_score = 96
    elif "[youtube.com/watch?v=](https://youtube.com/watch?v=)" in low or "youtu.be/" in low or "[youtube.com/live/](https://youtube.com/live/)" in low:
        base_score = 92

    if base_score > 0 and context_text and instructions_keywords:
        ctx_low = context_text.lower()
        matches = sum(1 for kw in instructions_keywords if kw in ctx_low)
        base_score += min(20, matches * 4)

    return base_score


def fetch_google_doc_plain_text(doc_url):
    m = re.search(r"/document/d/([a-zA-Z0-9_-]+)", doc_url)
    if not m:
        return ""
    export_u = "https://" + f"[docs.google.com/document/d/](https://docs.google.com/document/d/){m.group(1)}/export?format=txt"
    try:
        r = requests.get(export_u, headers={"User-Agent": "Mozilla/5.0"}, timeout=15)
        if r.status_code == 200 and len(r.text.strip()) > 20:
            print(f"✅ [Google Docs Reader] Extracted {len(r.text)} chars of rules.")
            return r.text
    except Exception:
        pass
    return ""


def fetch_google_sheet_plain_text(sheet_url):
    m = re.search(r"/spreadsheets/d/([a-zA-Z0-9_-]+)", sheet_url)
    if not m:
        return ""
    export_u = "https://" + f"[docs.google.com/spreadsheets/d/](https://docs.google.com/spreadsheets/d/){m.group(1)}/export?format=csv"
    try:
        r = requests.get(export_u, headers={"User-Agent": "Mozilla/5.0"}, timeout=15)
        if r.status_code == 200 and len(r.text.strip()) > 10:
            print(f"✅ [Google Sheets Reader] Extracted {len(r.text)} chars.")
            return r.text
    except Exception:
        pass
    return ""


def parse_xlsx_file_for_links_and_text(xlsx_path, instructions_keywords=None):
    extracted_chunks = []
    url_with_context = {}
    all_discovered_links = []
    try:
        import openpyxl
        wb = openpyxl.load_workbook(xlsx_path, data_only=True)
        for sheet in wb.sheetnames:
            ws = wb[sheet]
            for row in ws.iter_rows(values_only=False):
                row_vals = []
                row_urls = []
                for cell in row:
                    if cell.value is not None:
                        s_val = str(cell.value).strip()
                        row_vals.append(s_val)
                        for u in re.findall(r"https?://[^\s\"'<>)\]]+", s_val):
                            row_urls.append(clean_and_normalize_url(u))
                    if cell.hyperlink and cell.hyperlink.target:
                        t_u = clean_and_normalize_url(cell.hyperlink.target)
                        if t_u.startswith("http"):
                            row_urls.append(t_u)
                if row_vals:
                    row_str = " | ".join(row_vals)
                    extracted_chunks.append(row_str)
                    for ru in row_urls:
                        all_discovered_links.append(ru)
                        if score_direct_video_candidate(ru) > 0:
                            url_with_context[ru] = row_str
    except Exception:
        pass

    try:
        with zipfile.ZipFile(xlsx_path, "r") as zf:
            for name in zf.namelist():
                if name.endswith(".xml") or name.endswith(".rels"):
                    content = zf.read(name).decode("utf-8", errors="ignore")
                    for u in re.findall(r"https?://[^\s\"'<>)\]]+", content):
                        cu = clean_and_normalize_url(u)
                        all_discovered_links.append(cu)
                        if score_direct_video_candidate(cu) > 0 and cu not in url_with_context:
                            url_with_context[cu] = ""
    except Exception:
        pass

    ranked_candidates = list(url_with_context.keys())
    ranked_candidates.sort(
        key=lambda u: score_direct_video_candidate(u, url_with_context.get(u, ""), instructions_keywords),
        reverse=True
    )
    sub_folders = list(dict.fromkeys([
        u for u in all_discovered_links
        if "[drive.google.com/drive/folders/](https://drive.google.com/drive/folders/)" in u.lower() or "[drive.google.com/drive/u/](https://drive.google.com/drive/u/)" in u.lower()
    ]))
    print(f"📊 [Excel Deep Parser] Ranked {len(ranked_candidates)} direct raw episodes | Sub-folders={len(sub_folders)}")
    return "\n".join(extracted_chunks[:350]), ranked_candidates, sub_folders


def download_gdrive_file_with_gdown(file_id, file_name, target_dir):
    safe_name = re.sub(r"[^a-zA-Z0-9._-]", "_", file_name).strip("_") or f"{file_id}.mp4"
    is_doc_file = safe_name.lower().endswith((".txt", ".xlsx", ".csv", ".md"))
    if not is_doc_file and not safe_name.lower().endswith((".mp4", ".mov", ".mkv", ".webm")):
        safe_name += ".mp4"
    out_path = os.path.join(target_dir, safe_name)

    try:
        dl_res = gdown.download(id=file_id, output=out_path, quiet=True, fuzzy=True)
        if dl_res and os.path.exists(out_path):
            if is_doc_file and os.path.getsize(out_path) > 40:
                return out_path
            if not is_doc_file and get_duration(out_path) >= 10.0:
                return out_path
    except Exception as e_gd:
        print(f"   -> gdown note for {file_id}: {e_gd}")

    direct_urls = [
        "https://" + f"[drive.usercontent.google.com/download?id=](https://drive.usercontent.google.com/download?id=){file_id}&export=download&confirm=t",
        "https://" + f"[docs.google.com/spreadsheets/d/](https://docs.google.com/spreadsheets/d/){file_id}/export?format=xlsx"
    ]
    session = requests.Session()
    for d_url in direct_urls:
        if "spreadsheets" in d_url and not safe_name.lower().endswith(".xlsx"):
            continue
        try:
            r = session.get(d_url, headers={"User-Agent": "Mozilla/5.0"}, stream=True, timeout=30)
            ctype = (r.headers.get("content-type") or "").lower()
            if r.status_code == 200 and "text/html" not in ctype:
                with open(out_path, "wb") as f:
                    for chunk in r.iter_content(chunk_size=524288):
                        if chunk:
                            f.write(chunk)
                if is_doc_file and os.path.exists(out_path) and os.path.getsize(out_path) > 40:
                    return out_path
                if not is_doc_file and get_duration(out_path) >= 10.0:
                    return out_path
        except Exception:
            pass
    return None


def harvest_gdrive_folder_via_playwright(folder_url, gdrive_dir, instructions_keywords=None, depth=0):
    if depth > 2:
        return [], [], []
    print(f"📂 [Smart Drive Harvester] Inspecting Google Drive folder (depth={depth}): {folder_url}")
    folder_id_m = re.search(r"/folders/([a-zA-Z0-9_-]+)", folder_url)
    current_folder_id = folder_id_m.group(1) if folder_id_m else ""
    discovered_items = []
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page()
            page.goto(folder_url, timeout=20000, wait_until="domcontentloaded")
            page.wait_for_timeout(3000)
            discovered_items = page.evaluate("""(parentFolderId) => {
                const out = [];
                const seen = new Set();
                document.querySelectorAll('[data-id]').forEach(el => {
                    const id = el.getAttribute('data-id');
                    const txt = (el.innerText || el.getAttribute('aria-label') || '').trim();
                    const htmlStr = (el.innerHTML || '').toLowerCase();
                    const firstLine = txt.split('\\n')[0].trim();
                    const hasFileExt = /\\.(mp4|mov|mkv|webm|xlsx|xls|csv|txt|pdf|doc|docx)$/i.test(firstLine);
                    const isFolder = !hasFileExt && (htmlStr.includes('folder') || txt.toLowerCase().includes('dossier') || !firstLine.includes('.'));
                    if (id && id.length >= 20 && id !== parentFolderId && !seen.has(id)) {
                        seen.add(id);
                        out.push({id: id, label: firstLine, is_folder: isFolder});
                    }
                });
                return out;
            }""", current_folder_id)
            browser.close()
    except Exception:
        pass

    print(f"   -> Found {len(discovered_items)} valid child items inside Google Drive folder.")
    videos_out = []
    texts_out = []
    candidate_urls_out = []
    subfolders_to_visit = []

    for item in discovered_items:
        fid = item["id"]
        label = item["label"] or f"item_{fid[:8]}"
        low_l = label.lower()

        if low_l.endswith((".xlsx", ".xls", ".csv")) or "xlsx" in low_l:
            print(f"   📊 Downloading Spreadsheet via gdown: '{label}' (ID: {fid})...")
            p_x = download_gdrive_file_with_gdown(fid, label if label.endswith(".xlsx") else label + ".xlsx", gdrive_dir)
            if p_x and os.path.exists(p_x):
                xt, x_cands, x_folders = parse_xlsx_file_for_links_and_text(p_x, instructions_keywords)
                if xt:
                    texts_out.append(xt)
                candidate_urls_out.extend(x_cands)
                subfolders_to_visit.extend(x_folders)

        elif any(low_l.endswith(ext) for ext in [".mp4", ".mov", ".mkv", ".webm"]):
            if len(videos_out) < 3:
                print(f"   ⬇️ Downloading raw studio Drive video via gdown: '{label}' (ID: {fid})...")
                p_v = download_gdrive_file_with_gdown(fid, label, gdrive_dir)
                if p_v and get_duration(p_v) >= 12.0:
                    if not has_burned_in_center_subtitles(p_v):
                        videos_out.append(p_v)
                        print(f"   ✅ Downloaded CLEAN raw Drive video: '{label}' ({get_duration(p_v):.1f}s)!")
                    else:
                        print(f"   ⚠️ Skipped '{label}' because burned-in subtitles were detected.")

        elif item.get("is_folder"):
            sub_u = "https://" + f"[drive.google.com/drive/folders/](https://drive.google.com/drive/folders/){fid}"
            if sub_u not in subfolders_to_visit:
                subfolders_to_visit.append(sub_u)

    if len(videos_out) < 2 and depth < 2 and subfolders_to_visit:
        for sf_url in list(dict.fromkeys(subfolders_to_visit))[:4]:
            v_sub, t_sub, c_sub = harvest_gdrive_folder_via_playwright(
                sf_url, gdrive_dir, instructions_keywords, depth=depth + 1
            )
            videos_out.extend(v_sub)
            texts_out.extend(t_sub)
            candidate_urls_out.extend(c_sub)
            if len(videos_out) >= 2:
                break

    return videos_out, texts_out, candidate_urls_out


def expand_youtube_channel_into_long_episodes(channel_url):
    clean_u = clean_and_normalize_url(channel_url)
    parsed = urlparse(clean_u)
    base_path = parsed.path.rstrip("/")
    for suffix in ("/shorts", "/videos", "/streams"):
        if base_path.lower().endswith(suffix):
            base_path = base_path[:-len(suffix)]
    clean_channel_base = urlunparse((parsed.scheme, parsed.netloc, base_path, "", "", ""))

    discovered_eps = []
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
    px_dict = {"http": WARP_PROXY_URL, "https": WARP_PROXY_URL} if WARP_PROXY_URL else None
    try:
        r = requests.get(clean_channel_base + "/videos", headers=headers, proxies=px_dict, timeout=12)
        if r.status_code == 200:
            v_ids = list(dict.fromkeys(re.findall(r'"videoId":"([a-zA-Z0-9_-]{11})"', r.text)))
            for vid in v_ids[:5]:
                discovered_eps.append("https://" + f"[www.youtube.com/watch?v=](https://www.youtube.com/watch?v=){vid}")
    except Exception:
        pass
    return discovered_eps


def find_best_timestamp_from_youtube_transcript(vid_id, topic_keywords):
    canonical_url = "https://" + f"[www.youtube.com/watch?v=](https://www.youtube.com/watch?v=){vid_id}"
    proxy_opt = ["--proxy", WARP_PROXY_URL] if WARP_PROXY_URL else []
    sub_prefix = os.path.join(TEMP_DL, f"sub_{vid_id}")
    cmd = [
        "yt-dlp", "--skip-download", "--write-auto-sub", "--write-sub",
        "--sub-langs", "fr.*,en.*", "--sub-format", "json3",
        "-o", sub_prefix,
        "--extractor-args", "youtube:player_client=ios,android_vr;fetch_pot=always;youtubepot-bgutilhttp:base_url=[http://127.0.0.1:4416](http://127.0.0.1:4416)"
    ] + proxy_opt + [canonical_url]
    run_cmd(cmd, check=False, timeout=25)

    json3_files = glob.glob(f"{sub_prefix}*.json3")
    if not json3_files:
        return 75.0

    try:
        with open(json3_files[0], "r", encoding="utf-8", errors="ignore") as f:
            data = json.load(f)
        events = data.get("events", [])
        best_sec = 75.0
        best_score = -1
        for ev in events:
            t_start = float(ev.get("tStartMs", 0)) / 1000.0
            if t_start < 45.0 or t_start > 2400.0:
                continue
            segs = ev.get("segs", [])
            txt = " ".join(s.get("utf8", "") for s in segs).lower()
            if len(txt) < 15:
                continue
            score = sum(3 for kw in (topic_keywords or []) if kw in txt)
            if any(num in txt for num in ["%", "$", "€", "milliard", "million", "secret", "conseil", "invest"]):
                score += 5
            if score > best_score:
                best_score = score
                best_sec = t_start
        print(f"   🎯 [YouTube Transcript Router] Matched optimal campaign timestamp at {best_sec:.1f}s!")
        return best_sec
    except Exception:
        return 75.0


def download_raw_youtube_episode_complete(video_url, dl_dir, topic_keywords=None):
    m = re.search(r"(?:v=|youtu\.be/|/embed/|/live/)([a-zA-Z0-9_-]{11})", video_url)
    if not m:
        return None, 75.0
    vid_id = m.group(1)
    canonical_url = "https://" + f"[www.youtube.com/watch?v=](https://www.youtube.com/watch?v=){vid_id}"
    best_start_sec = find_best_timestamp_from_youtube_transcript(vid_id, topic_keywords)
    proxy_opt = ["--proxy", WARP_PROXY_URL] if WARP_PROXY_URL else []

    for prof_name, ext_args in [
        ("warp+ios+vr", "youtube:player_client=ios,android_vr,mediaconnect;fetch_pot=always;youtubepot-bgutilhttp:base_url=[http://127.0.0.1:4416](http://127.0.0.1:4416)"),
        ("direct+ios+vr", "youtube:player_client=ios,android_vr,tv_embedded;fetch_pot=always;youtubepot-bgutilhttp:base_url=[http://127.0.0.1:4416](http://127.0.0.1:4416)")
    ]:
        use_px = proxy_opt if prof_name.startswith("warp") and proxy_opt else []
        out_y = os.path.join(dl_dir, f"ep_{vid_id}_{prof_name[:6]}.mp4")
        cmd = [
            "yt-dlp", "--no-playlist", "--no-check-certificates", "--force-ipv4",
            "--socket-timeout", "15", "--retries", "2", "--concurrent-fragments", "4",
            "-f", "18/b[height<=480][ext=mp4]/wv*[height>=360][ext=mp4]+wa[ext=m4a]/b[ext=mp4]/b",
            "--merge-output-format", "mp4", "-o", out_y, "--extractor-args", ext_args
        ] + use_px + [canonical_url]

        run_cmd(cmd, check=False, timeout=95)
        if get_duration(out_y) >= 15.0:
            if not has_burned_in_center_subtitles(out_y):
                print(f"   ✅ [YouTube Raw Harvester ({prof_name})] Downloaded clean episode ({get_duration(out_y):.1f}s)!")
                return out_y, best_start_sec
    return None, 75.0


def download_direct_http_video(url, dl_dir):
    out_p = os.path.join(dl_dir, f"direct_{int(time.time())}.mp4")
    try:
        r = requests.get(clean_and_normalize_url(url), headers={"User-Agent": "Mozilla/5.0"}, stream=True, timeout=30)
        if r.status_code == 200:
            with open(out_p, "wb") as f:
                for chunk in r.iter_content(chunk_size=524288):
                    if chunk:
                        f.write(chunk)
            if get_duration(out_p) >= 12.0 and not has_burned_in_center_subtitles(out_p):
                return out_p
    except Exception:
        pass
    return None


def normalize_clip_to_clean_segment(raw_path, dest_path, preferred_start=60.0, max_len=44.0):
    dur = get_duration(raw_path)
    if dur < 12.0:
        return False
    st = preferred_start if dur > (preferred_start + 32.0) else (25.0 if dur > 65.0 else 0.0)
    clip_d = min(max_len, max(15.0, dur - st - 0.5))
    run_cmd([
        "ffmpeg", "-y", "-ss", f"{st:.2f}", "-i", raw_path, "-t", f"{clip_d:.2f}",
        "-vf", "scale=-2:1080", "-r", "30",
        "-c:v", "libx264", "-preset", "superfast", "-crf", "18", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k", dest_path
    ], check=False, timeout=60)
    return get_duration(dest_path) >= 12.0


def main():
    purge_old_pool_files()

    b_meta = select_best_daily_campaign_from_top_3()
    if not b_meta:
        print("No populated campaign brief found in Daily_Briefs/.")
        sys.exit(0)

    c_name = b_meta["campaign_name"]
    all_rules_docs = [b_meta["user_pasted_content"]]
    urls_to_process = list(b_meta["extracted_urls"])
    excel_and_channel_candidates = []
    raw_videos_with_start = []

    idx_u = 0
    while idx_u < len(urls_to_process) and idx_u < 25:
        u = urls_to_process[idx_u]
        idx_u += 1
        u_low = u.lower()
        if "[docs.google.com/document](https://docs.google.com/document)" in u_low:
            txt = fetch_google_doc_plain_text(u)
            if txt:
                all_rules_docs.append(txt)
                for mu in re.findall(r"https?://[^\s\"'<>)\]]+", txt):
                    cu = clean_and_normalize_url(mu)
                    if cu not in urls_to_process:
                        urls_to_process.append(cu)
        elif "[docs.google.com/spreadsheets](https://docs.google.com/spreadsheets)" in u_low:
            sh = fetch_google_sheet_plain_text(u)
            if sh:
                all_rules_docs.append(sh[:4000])
                for mu in re.findall(r"https?://[^\s\"'<>)\]]+", sh):
                    cu = clean_and_normalize_url(mu)
                    if cu not in urls_to_process:
                        urls_to_process.append(cu)

    full_docs_text = "\n\n".join(all_rules_docs)
    rules_schema = extract_campaign_rules_schema(
        full_docs_text, c_name, b_meta["creator_brand"], b_meta["allowed_platforms"]
    )
    instructions_keywords = rules_schema["topic_keywords"]

    processed_drive_ids = set()
    for u in list(urls_to_process):
        u_low = u.lower()
        if "drive.google.com" in u_low and ("/folders/" in u_low or "drive/u/" in u_low):
            m_id = re.search(r"/folders/([a-zA-Z0-9_-]+)", u)
            d_key = m_id.group(1) if m_id else u
            if d_key in processed_drive_ids:
                continue
            processed_drive_ids.add(d_key)
            v_l, t_l, c_l = harvest_gdrive_folder_via_playwright(u, TEMP_DL, instructions_keywords)
            for vp in v_l:
                raw_videos_with_start.append((vp, 60.0))
            all_rules_docs.extend(t_l)
            for cu in c_l:
                if cu not in excel_and_channel_candidates:
                    excel_and_channel_candidates.append(cu)

    if len(raw_videos_with_start) < 2:
        for u in list(urls_to_process):
            if "youtube.com" in u.lower() and any(p in u.lower() for p in ["/@", "/channel/", "/c/", "/user/"]):
                for ep_u in expand_youtube_channel_into_long_episodes(u):
                    if ep_u not in excel_and_channel_candidates:
                        excel_and_channel_candidates.append(ep_u)

        valid_candidates = []
        for u in urls_to_process + excel_and_channel_candidates:
            if score_direct_video_candidate(u, "", instructions_keywords) >= 85 and u not in valid_candidates:
                valid_candidates.append(u)

        valid_candidates.sort(key=lambda x: score_direct_video_candidate(x, "", instructions_keywords), reverse=True)
        for cand in valid_candidates[:5]:
            if len(raw_videos_with_start) >= 2:
                break
            c_low = cand.lower()
            if "[drive.google.com/file/d/](https://drive.google.com/file/d/)" in c_low or "[drive.google.com/open?id=](https://drive.google.com/open?id=)" in c_low:
                m_fid = re.search(r"(?:/file/d/|id=)([a-zA-Z0-9_-]{20,})", cand)
                if m_fid:
                    pv = download_gdrive_file_with_gdown(m_fid.group(1), f"raw_drive_{len(raw_videos_with_start)}.mp4", TEMP_DL)
                    if pv and get_duration(pv) >= 12.0 and not has_burned_in_center_subtitles(pv):
                        raw_videos_with_start.append((pv, 60.0))
            elif "youtube.com" in c_low or "youtu.be" in c_low:
                pv, best_st = download_raw_youtube_episode_complete(cand, TEMP_DL, instructions_keywords)
                if pv and get_duration(pv) >= 12.0:
                    raw_videos_with_start.append((pv, best_st))
            elif any(ext in c_low for ext in [".mp4", ".mov", ".webm"]):
                pv = download_direct_http_video(cand, TEMP_DL)
                if pv:
                    raw_videos_with_start.append((pv, 30.0))

    if not raw_videos_with_start:
        print("❌ Could not harvest any clean raw assets from provided campaign links.")
        sys.exit(1)

    max_clip_window = rules_schema.get("max_duration_sec", 36.0) + 6.0
    saved_files = []
    for i, (rv, st_sec) in enumerate(raw_videos_with_start[:3], start=1):
        dest = os.path.join(POOL_DIR, f"source_clip_{i:02d}.mp4")
        slice_start = st_sec + ((i - 1) * 35.0)
        if normalize_clip_to_clean_segment(rv, dest, preferred_start=slice_start, max_len=max_clip_window):
            saved_files.append(os.path.basename(dest))
            print(f"📦 Saved clean raw pool video #{i}: {dest} ({get_duration(dest):.1f}s)")

    if not saved_files:
        sys.exit(1)

    manifest = {
        "campaign_name": c_name,
        "creator_brand": b_meta["creator_brand"] or c_name,
        "payout_rate": b_meta["payout_rate"],
        "payout_numeric": b_meta["payout_numeric"],
        "allowed_platforms": rules_schema["target_platforms"],
        "pool_videos": saved_files,
        "rules_schema": rules_schema,
        "full_instructions": "\n\n".join(all_rules_docs)[:15000]
    }
    with open(os.path.join(POOL_DIR, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)

    shutil.rmtree(TEMP_DL, ignore_errors=True)
    print(f"✅ STAGE 2 SUCCESS: Harvested {len(saved_files)} clean raw clips for '{c_name}'!")


if __name__ == "__main__":
    main()
