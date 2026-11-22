from datetime import datetime, timezone
import glob
import html
import json
import os
import re
import shutil
import subprocess
import sys
import wave

import cv2
from faster_whisper import WhisperModel
import numpy as np
from playwright.sync_api import sync_playwright

import ai_brain

POOL_DIR = "Harvested_Pool"
OUTPUT_DIR = "Ready_To_Publish"
WORK_DIR = "temp_stage3_studio"

os.makedirs(OUTPUT_DIR, exist_ok=True)
os.makedirs(WORK_DIR, exist_ok=True)

STRICT_BANNED_KEYWORDS = [
    "casino", "roulette", "gambling", "betting", "sportsbook", "poker", "blackjack",
    "slot machine", "slots", "stake.com", "roobet", "1xbet", "bet365", "parions",
    "pari sportif", "jeux d'argent", "porn", "porno", "xxx", "nsfw", "onlyfans",
    "nudity", "nude", "naked", "strip", "sex", "erotic", "camgirl", "escort",
    "dating app", "tinder", "bumble", "hookup", "rencontre coquine",
]

CONTEXTUAL_FRENCH_CORRECTIONS = {
    "CAHIMENT": "CAÏMANS", "CAÏMAN": "CAÏMANS", "CAYMAN": "CAÏMANS",
    "SPACE X": "SPACEX", "STAR LINK": "STARLINK", "I P O": "IPO",
    "S P V": "SPV", "BLACK ROCK": "BLACKROCK", "BIT COIN": "BITCOIN",
}


def purge_previous_outputs():
    print("🧹 [Stage 3] Cleaning previous outputs...")
    for folder in (OUTPUT_DIR, WORK_DIR):
        if os.path.exists(folder):
            for item in os.listdir(folder):
                p = os.path.join(folder, item)
                if os.path.isdir(p):
                    shutil.rmtree(p, ignore_errors=True)
                elif item != ".gitkeep":
                    try:
                        os.remove(p)
                    except Exception:
                        pass


def is_content_ethically_clean(text):
    if not text:
        return True, ""
    low = text.lower()
    for bad_w in STRICT_BANNED_KEYWORDS:
        if re.search(r"\b" + re.escape(bad_w) + r"\b", low):
            return False, bad_w
    return True, ""


def run_cmd(cmd, check=False, timeout=240):
    try:
        return subprocess.run(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=check, timeout=timeout
        )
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


def verify_video_qa_gate(video_path, min_dur=10.0, max_dur=58.0):
    dur = get_duration(video_path)
    if dur < max(8.0, min_dur - 3.0) or dur > (max_dur + 4.0):
        print(f"❌ [QA Gate] Duration {dur:.1f}s outside allowed window ({min_dur:.0f}s-{max_dur:.0f}s).")
        return False

    w, h = get_video_dimensions(video_path)
    if w != 1080 or h != 1920:
        print(f"❌ [QA Gate] Invalid dimensions: {w}x{h}")
        return False

    cap = cv2.VideoCapture(video_path)
    total_f = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    if total_f < 60:
        cap.release()
        return False

    frames = []
    for ratio in (0.12, 0.32, 0.52, 0.72, 0.88):
        cap.set(cv2.CAP_PROP_POS_FRAMES, int(total_f * ratio))
        ret, frm = cap.read()
        if ret and frm is not None:
            frames.append(cv2.resize(cv2.cvtColor(frm, cv2.COLOR_BGR2GRAY), (270, 480)))
    cap.release()

    if len(frames) >= 3:
        diffs = [float(np.mean(cv2.absdiff(frames[i], frames[i + 1]))) for i in range(len(frames) - 1)]
        if max(diffs) < 1.0 and float(np.mean(diffs)) < 0.6:
            print(f"❌ [QA Gate] Video appears frozen/static (diffs={[round(d, 2) for d in diffs]}).")
            return False

    print(f"✅ [QA Gate Passed] {dur:.1f}s | 1080x1920 HD | Active motion verified.")
    return True


def load_wav_as_float32(wav_path):
    with wave.open(wav_path, "rb") as wf:
        frames = wf.readframes(wf.getnframes())
        return np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0


def clean_text_tokens(text):
    if not text:
        return ""
    cleaned = re.sub(r"[\U0001F1E0-\U0001FAFF\u2600-\u27BF\uFE0F]", " ", str(text))
    cleaned = re.sub(r"[★☆✔✅❌🔥🚨💰⏰🟪⬛🟥📌📝🏷️🔗🌐🏆🔍⭐📋]", " ", cleaned)
    cleaned = cleaned.replace("’", "'").replace("‘", "'")
    cleaned = re.sub(r"\b([CDJLMNQRSTVcdjlmnqrstv]|QU|Qu|qu|JUSQU|Jusqu|PUISQU|Puisqu)\s*'\s*", r"\1'", cleaned)
    for wrong_w, right_w in CONTEXTUAL_FRENCH_CORRECTIONS.items():
        cleaned = re.sub(r"\b" + re.escape(wrong_w) + r"\b", right_w, cleaned, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", cleaned).strip()


def merge_apostrophe_words(raw_words):
    merged = []
    for item in raw_words:
        tok = item["word"]
        if not tok:
            continue
        if merged and (
            tok.startswith(("'", ",", ".", "%", "!", "?", ":", ";", "$", "€"))
            or merged[-1]["word"].endswith(("'", "$", "#"))
            or re.match(r"^(?:[CDJLMNQRSTV]|QU|PUISQU|LORSQU)'$", merged[-1]["word"])
        ):
            merged[-1]["word"] = clean_text_tokens(merged[-1]["word"] + tok)
            merged[-1]["end"] = item["end"]
        else:
            merged.append({"word": clean_text_tokens(tok), "start": item["start"], "end": item["end"]})
    return merged


def compute_motion_profile(video_path):
    scene_count = 0
    try:
        from scenedetect import ContentDetector, detect

        scene_count = len(detect(video_path, ContentDetector(threshold=28.0)))
    except Exception:
        pass

    cap = cv2.VideoCapture(video_path)
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    total_f = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    if total_f < 30:
        cap.release()
        return 0.0, 0.0

    sec_scores = []
    prev_gray = None
    step = max(1, int(fps / 2))
    for f_idx in range(0, total_f, step):
        cap.set(cv2.CAP_PROP_POS_FRAMES, f_idx)
        ret, frame = cap.read()
        if not ret or frame is None:
            continue
        small_g = cv2.resize(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), (160, 90))
        if prev_gray is not None:
            sec_scores.append((f_idx / fps, float(np.mean(cv2.absdiff(prev_gray, small_g)))))
        prev_gray = small_g
    cap.release()

    if not sec_scores:
        return 0.0, 0.0

    avg_motion = float(np.mean([s[1] for s in sec_scores]))
    best_start, best_burst = 0.0, -1.0
    max_allowed_start = max(0.0, (total_f / fps) - 18.0)
    for t_sec, m_val in sec_scores:
        if t_sec <= max_allowed_start and m_val > best_burst:
            best_burst = m_val
            best_start = max(0.0, t_sec - 0.5)
    return avg_motion + (scene_count * 1.5), best_start


def evaluate_pool_dual_mode(video_paths, rules_schema, whisper_model):
    lang_code = rules_schema.get("language", "en")
    content_mode = rules_schema.get("content_mode", "podcast_speech")
    topic_kws = rules_schema.get("topic_keywords", [])
    min_dur = float(rules_schema.get("min_duration_sec", 16.0))
    max_dur = float(rules_schema.get("max_duration_sec", 36.0))

    best_speech = None
    best_visual = None

    for idx, vp in enumerate(video_paths, start=1):
        total_dur = get_duration(vp)
        if total_dur < 8.0:
            continue

        motion_score, action_start = compute_motion_profile(vp)
        clip_start = action_start if (content_mode == "gaming_visual" and total_dur > (min_dur + 4.0)) else 0.0
        clip_len = min(max_dur, max(min(min_dur, total_dur - 0.1), total_dur - clip_start - 0.1))

        sub_mp4 = os.path.join(WORK_DIR, f"eval_{idx:02d}.mp4")
        wav_16k = os.path.join(WORK_DIR, f"eval_{idx:02d}.wav")

        run_cmd(
            ["ffmpeg", "-y", "-ss", f"{clip_start:.2f}", "-i", vp, "-t", f"{clip_len:.2f}", "-c:v", "libx264", "-preset", "superfast", "-crf", "18", "-c:a", "aac", sub_mp4],
            timeout=60,
        )

        words_list = []
        transcript = ""

        if has_audio_stream(sub_mp4):
            run_cmd(["ffmpeg", "-y", "-i", sub_mp4, "-vn", "-acodec", "pcm_s16le", "-ar", "16000", "-ac", "1", wav_16k], timeout=30)
            if os.path.exists(wav_16k) and os.path.getsize(wav_16k) > 8000:
                try:
                    audio_np = load_wav_as_float32(wav_16k)
                    segments, _ = whisper_model.transcribe(
                        audio_np, language=lang_code, beam_size=1, word_timestamps=True, vad_filter=True
                    )
                    raw_words, txt_parts = [], []
                    for seg in segments:
                        if seg.text.strip():
                            txt_parts.append(clean_text_tokens(seg.text.strip()))
                        if seg.words:
                            for w in seg.words:
                                tok = clean_text_tokens(w.word).upper().replace("{", "").replace("}", "").replace("\\", "")
                                if tok:
                                    raw_words.append({"word": tok, "start": w.start, "end": w.end})
                    words_list = merge_apostrophe_words(raw_words)
                    transcript = clean_text_tokens(" ".join(txt_parts))
                except Exception as exc:
                    print(f"   -> Whisper note on clip #{idx}: {exc}")

        clean_ok, bad_w = is_content_ethically_clean(transcript)
        if not clean_ok:
            print(f"   🚫 Clip #{idx} rejected by ethical speech filter ('{bad_w}').")
            continue

        print(f"   🎬 Clip #{idx}: dur={get_duration(sub_mp4):.1f}s | words={len(words_list)} | motion={motion_score:.1f}")

        # مرشح الألعاب/الحركة (مع الحفاظ على الترجمة الصوتية إن كان الستريمر يتحدث!)
        vis_score = motion_score + (min(25, len(words_list)) * 0.4)
        if best_visual is None or vis_score > best_visual["score"]:
            best_visual = {
                "score": vis_score,
                "clip": sub_mp4,
                "words": words_list if len(words_list) >= 4 else [],
                "transcript": transcript,
            }

        if len(words_list) >= 8:
            final_sub, final_words = sub_mp4, words_list
            sentence_end = None
            for w_item in reversed(words_list):
                if min_dur <= w_item["end"] <= max_dur and w_item["word"].endswith((".", "!", "?")):
                    sentence_end = min(clip_len, w_item["end"] + 0.35)
                    break
            if sentence_end and sentence_end < (clip_len - 0.4):
                trimmed = os.path.join(WORK_DIR, f"eval_trim_{idx:02d}.mp4")
                run_cmd(["ffmpeg", "-y", "-i", sub_mp4, "-t", f"{sentence_end:.2f}", "-c", "copy", trimmed], timeout=20)
                if get_duration(trimmed) >= (min_dur - 1.5):
                    final_sub = trimmed
                    final_words = [w for w in words_list if w["start"] <= sentence_end]

            kw_hits = sum(4 for kw in topic_kws if kw in transcript.lower())
            sp_score = len(final_words) + kw_hits + (motion_score * 0.5)
            if best_speech is None or sp_score > best_speech["score"]:
                best_speech = {
                    "score": sp_score,
                    "clip": final_sub,
                    "words": final_words,
                    "transcript": transcript,
                }

    if content_mode == "gaming_visual" and best_visual:
        print("🎮 [Stage 3 Mode] GAMING / STREAM ACTION MODE selected.")
        return best_visual["clip"], best_visual["words"], best_visual["transcript"], "gaming_visual"
    if best_speech:
        print("🎙️ [Stage 3 Mode] PODCAST / ACTIVE-SPEECH MODE selected.")
        return best_speech["clip"], best_speech["words"], best_speech["transcript"], "podcast_speech"
    if best_visual:
        print("🎮 [Stage 3 Mode] Auto-switched to VISUAL ACTION MODE.")
        return best_visual["clip"], best_visual["words"], best_visual["transcript"], "gaming_visual"
    return None, [], "", content_mode


def detect_face_x_center(video_path):
    cap = cv2.VideoCapture(video_path)
    total_f = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    if total_f <= 0:
        cap.release()
        return 0.5
    x_list = []
    step = max(1, total_f // 15)
    try:
        import mediapipe as mp

        with mp.solutions.face_detection.FaceDetection(model_selection=1, min_detection_confidence=0.5) as fd:
            for f_idx in range(0, total_f, step):
                cap.set(cv2.CAP_PROP_POS_FRAMES, f_idx)
                ret, frame = cap.read()
                if ret and frame is not None:
                    res = fd.process(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
                    if res.detections:
                        box = max(res.detections, key=lambda d: d.location_data.relative_bounding_box.width).location_data.relative_bounding_box
                        x_list.append(box.xmin + box.width * 0.5)
    except Exception:
        pass
    cap.release()
    return float(np.clip(np.median(x_list), 0.15, 0.85)) if x_list else 0.5


def build_vertical_track(source_clip, target_duration, active_mode):
    src_w, src_h = get_video_dimensions(source_clip)
    face_x = detect_face_x_center(source_clip)
    safe_dur = min(target_duration, max(8.0, get_duration(source_clip) - 0.1))

    aspect = float(src_w) / float(max(1, src_h))
    if aspect >= 1.0:
        scaled_w = max(1080, int(round(1920 * aspect)))
        scaled_w += scaled_w % 2
        crop_x = int(round(max(0, min(scaled_w - 1080, (scaled_w * face_x) - 540))))
        vf = f"scale={scaled_w}:1920,crop=1080:1920:{crop_x}:0,fps=30,format=yuv420p"
    else:
        vf = "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,fps=30,format=yuv420p"

    out_v = os.path.join(WORK_DIR, "vertical_hd.mp4")
    run_cmd(
        ["ffmpeg", "-y", "-i", source_clip, "-t", f"{safe_dur:.2f}", "-an", "-vf", vf, "-c:v", "libx264", "-preset", "superfast", "-crf", "18", "-pix_fmt", "yuv420p", out_v],
        check=True,
        timeout=120,
    )
    return out_v, safe_dur


def build_packaging(manifest, transcript_text, active_mode):
    c_name = manifest["campaign_name"]
    creator = manifest["creator_brand"] or c_name
    rules = manifest.get("rules_schema", {})
    lang = rules.get("language", "en")
    target_platforms = rules.get("target_platforms", ["tiktok", "instagram", "youtube"])
    mentions_str = " ".join(rules.get("required_mentions", []))
    hashtags_str = " ".join(rules.get("required_hashtags", ["#viral", "#shorts"]))

    ai_plan = ai_brain.generate_packaging_stage3(manifest, transcript_text, active_mode) or {}
    hook = clean_text_tokens(ai_plan.get("hook_headline", "")).upper()
    bad_endings = (" DANS LE", " DANS LA", " DE LA", " DU", " DES", " THE", " OF", " IN", " TO", " FOR")
    if not hook or len(hook) < 8 or len(hook.split()) > 9 or any(hook.endswith(be) for be in bad_endings):
        hook = "WAIT FOR THIS WILD MOMENT" if lang == "en" else "ATTENDEZ CE MOMENT INCROYABLE"

    if lang == "fr":
        default_comment = "Vous en pensez quoi ? Donnez votre avis en commentaire ! 👇"
        default_cap = f"🔥 {hook}\n\n{mentions_str} {hashtags_str} #pourtoi #shorts".strip()
    else:
        default_comment = "What would you have done here? Drop your take below! 👇"
        default_cap = f"🔥 {hook}\n\n{mentions_str} {hashtags_str} #fyp #shorts".strip()

    # التأكد من وجود كل الهاشتاغات الإجبارية في جميع الأوصاف
    def ensure_tags(text_val):
        base = (text_val or default_cap).strip()
        for tag in rules.get("required_hashtags", []):
            if tag.lower() not in base.lower():
                base += f" {tag}"
        for ment in rules.get("required_mentions", []):
            if ment.lower() not in base.lower():
                base += f" {ment}"
        return base.strip()

    return {
        "hook_headline": hook,
        "target_platforms": target_platforms,
        "pinned_comment_bait": ai_plan.get("pinned_comment_bait") or default_comment,
        "youtube_title": (ai_plan.get("youtube_title") or f"{hook} | {creator} #shorts")[:95],
        "tiktok_caption": ensure_tags(ai_plan.get("tiktok_caption")),
        "instagram_caption": ensure_tags(ai_plan.get("instagram_caption")),
        "youtube_description": ensure_tags(ai_plan.get("youtube_description")),
        "mentions_str": mentions_str,
        "hashtags_str": hashtags_str,
    }


def render_hook_overlay(hook_headline, no_branding=False):
    overlay_png = os.path.join(WORK_DIR, "overlay.png")
    html_code = f"""<!DOCTYPE html><html><head><style>
    body {{ width: 1080px; height: 1920px; background: transparent; font-family: 'Liberation Sans', sans-serif; overflow: hidden; }}
    .box {{ position: absolute; top: 84px; left: 48px; right: 48px; display: flex; justify-content: center; }}
    .card {{ background: rgba(255, 255, 255, 0.95); color: #070B12; padding: 16px 34px; border-radius: 22px; font-size: 36px; font-weight: 900; text-align: center; border: 3px solid #00E5FF; max-width: 960px; line-height: 1.25; box-shadow: 0 8px 24px rgba(0,0,0,0.35); }}
    </style></head><body><div class="box"><div class="card">{html.escape(hook_headline)}</div></div></body></html>"""
    hp = os.path.join(WORK_DIR, "ov.html")
    with open(hp, "w", encoding="utf-8") as f:
        f.write(html_code)
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1080, "height": 1920})
        page.goto(f"file://{os.path.abspath(hp)}")
        page.wait_for_timeout(120)
        page.screenshot(path=overlay_png, omit_background=True)
        browser.close()
    return overlay_png


def format_ass_time(seconds):
    seconds = max(0.0, float(seconds))
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = int(seconds % 60)
    cs = min(99, round((seconds - int(seconds)) * 100))
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def build_active_word_ass(words, ass_path):
    if not words:
        return None
    active_col = "&H00FFFF00&"
    header = [
        "[Script Info]", "ScriptType: v4.00+", "PlayResX: 1080", "PlayResY: 1920", "WrapStyle: 0", "ScaledBorderAndShadow: yes", "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        "Style: OpusPop,Liberation Sans,70,&H00FFFFFF,&H0000FFFF,&H00000000,&H90000000,-1,0,0,0,100,100,1,0,1,9,4,2,70,70,430,1", "",
        "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    chunks, cur_chunk, cur_chars = [], [], 0
    for w in words:
        w_len = len(w["word"])
        if cur_chunk and (cur_chars + 1 + w_len > 17 or len(cur_chunk) >= 3):
            chunks.append(cur_chunk)
            cur_chunk, cur_chars = [w], w_len
        else:
            cur_chunk.append(w)
            cur_chars += w_len + (1 if cur_chars > 0 else 0)
    if cur_chunk:
        chunks.append(cur_chunk)

    events = []
    for chunk in chunks:
        for active_idx, active_w in enumerate(chunk):
            st = format_ass_time(active_w["start"])
            et = format_ass_time(
                max(active_w["end"], chunk[active_idx + 1]["start"])
                if active_idx + 1 < len(chunk)
                else active_w["end"] + 0.08
            )
            parts = [
                f"{{\\c{active_col}}}{w_item['word']}{{\\c&H00FFFFFF&}}" if i == active_idx else w_item["word"]
                for i, w_item in enumerate(chunk)
            ]
            events.append(f"Dialogue: 1,{st},{et},OpusPop,,0,0,0,,{{\\fscx106\\fscy106\\t(0,80,\\fscx100\\fscy100)}}{' '.join(parts)}")
    with open(ass_path, "w", encoding="utf-8") as f:
        f.write("\n".join(header + events) + "\n")
    return ass_path


def write_promo_kit(promo_txt, manifest, ai_plan, final_dur, transcript_str, active_mode):
    c_name = manifest["campaign_name"]
    creator = manifest["creator_brand"] or c_name
    payout = manifest.get("payout_rate", "$2.00 / 1K Views")
    plats = [p.upper() for p in ai_plan["target_platforms"]]
    constraints = manifest.get("rules_schema", {}).get("owner_constraints", "")

    sections = [
        "================================================================================",
        f"💰 READY-TO-PUBLISH CAMPAIGN KIT — {c_name}",
        "================================================================================",
        f"💵 PAYOUT RATE        : {payout}",
        f"👤 CREATOR / BRAND    : {creator}",
        f"🎬 EDITING MODE       : {active_mode.upper()}",
        f"📱 ALLOWED PLATFORMS  : {', '.join(plats)}",
        f"⏱️ DURATION           : {final_dur:.1f}s (1080x1920 9:16 HD)",
        f"🎯 HOOK               : {ai_plan['hook_headline']}",
        f"🏷️ MANDATORY TAGS     : {ai_plan['mentions_str']} {ai_plan['hashtags_str']}",
        f"⚠️ OWNER RULES        : {constraints or 'Standard compliance'}",
        "================================================================================",
        "",
        "💬 FIRST PINNED COMMENT (TO BOOST RETENTION & COMMENTS):",
        ai_plan["pinned_comment_bait"],
        "",
    ]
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


def main():
    print(f"🚀 [Stage 3] Dual-Mode AI Video Studio (Brain: {ai_brain.get_active_ollama_model()})...")
    manifest_path = os.path.join(POOL_DIR, "manifest.json")
    if not os.path.exists(manifest_path):
        print("❌ No manifest.json found in Harvested_Pool/. Run Stage 2 first.")
        sys.exit(1)

    purge_previous_outputs()

    with open(manifest_path, "r", encoding="utf-8") as f:
        manifest = json.load(f)

    pool_videos = sorted(
        p for p in glob.glob(os.path.join(POOL_DIR, "*.mp4"))
        if os.path.basename(p) != "cta_overlay.mp4"
    )
    if not pool_videos:
        print("❌ No raw pool videos found in Harvested_Pool/.")
        sys.exit(1)

    c_name = manifest["campaign_name"]
    rules_schema = manifest.get("rules_schema", {})
    whisper_model = WhisperModel("small", device="cpu", compute_type="int8")

    best_clip, words_timed, transcript_str, active_mode = evaluate_pool_dual_mode(pool_videos, rules_schema, whisper_model)
    if not best_clip:
        print("❌ No usable clip found after evaluating pool.")
        sys.exit(1)

    ai_plan = build_packaging(manifest, transcript_str, active_mode)
    clip_dur = get_duration(best_clip)
    min_d = float(rules_schema.get("min_duration_sec", 15.0))
    max_d = float(rules_schema.get("max_duration_sec", 36.0))
    dur = min(max_d, max(min(min_d, clip_dur - 0.1), clip_dur - 0.1))

    master_wav = os.path.join(WORK_DIR, "master.wav")
    if has_audio_stream(best_clip):
        run_cmd(["ffmpeg", "-y", "-i", best_clip, "-vn", "-t", f"{dur:.2f}", "-ar", "44100", "-ac", "2", master_wav], check=True, timeout=60)
    else:
        run_cmd(["ffmpeg", "-y", "-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=44100", "-t", f"{dur:.2f}", master_wav], check=True, timeout=30)

    framed_v, final_dur = build_vertical_track(best_clip, dur, active_mode)
    ass_p = build_active_word_ass(words_timed, os.path.join(WORK_DIR, "subs.ass")) if words_timed else None

    use_hook = bool(rules_schema.get("allow_top_hook_overlay", True))
    ov_png = render_hook_overlay(ai_plan["hook_headline"], rules_schema.get("no_third_party_branding", False)) if use_hook else None

    cta_rel = manifest.get("cta_overlay", "")
    cta_path = os.path.join(POOL_DIR, cta_rel) if cta_rel else ""
    has_cta = bool(cta_path and os.path.exists(cta_path))

    slug = re.sub(r"[^a-zA-Z0-9]+", "_", c_name).strip("_").lower()[:28]
    base_out = f"Ready_{slug}_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M')}"
    final_mp4 = os.path.join(OUTPUT_DIR, f"{base_out}.mp4")
    promo_txt = os.path.join(OUTPUT_DIR, f"{base_out}_Promo_Kit.txt")

    cmd = ["ffmpeg", "-y", "-i", framed_v]
    cur_idx = 1
    filter_parts = []
    cur_label = "[0:v]"

    if ov_png and os.path.exists(ov_png):
        cmd.extend(["-i", ov_png])
        filter_parts.append(f"{cur_label}[{cur_idx}:v]overlay=0:0[v_hook]")
        cur_label = "[v_hook]"
        cur_idx += 1

    if has_cta:
        cmd.extend(["-stream_loop", "-1", "-i", cta_path])
        filter_parts.append(
            f"[{cur_idx}:v]scale=1080:1920:force_original_aspect_ratio=decrease,"
            f"pad=1080:1920:(ow-iw)/2:(oh-ih)/2:black,colorkey=0x000000:0.12:0.08[cta_k];"
            f"{cur_label}[cta_k]overlay=0:0:shortest=1[v_cta]"
        )
        cur_label = "[v_cta]"
        cur_idx += 1

    audio_idx = cur_idx
    cmd.extend(["-i", master_wav])

    tail_ops = [f"drawbox=x=0:y=0:w='iw*(t/{final_dur:.2f})':h=8:color=0x00E5FF@0.9:t=fill"]
    if ass_p and os.path.exists(ass_p):
        tail_ops.append(f"ass={ass_p}")
    filter_parts.append(f"{cur_label}{','.join(tail_ops)}[v_out]")

    cmd.extend(
        [
            "-filter_complex", ";".join(filter_parts),
            "-map", "[v_out]", "-map", f"{audio_idx}:a:0",
            "-t", f"{final_dur:.2f}",
            "-c:v", "libx264", "-preset", "superfast", "-crf", "18",
            "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart",
            final_mp4,
        ]
    )
    run_cmd(cmd, check=True, timeout=240)

    if not verify_video_qa_gate(final_mp4, min_dur=min_d, max_dur=max_d):
        if os.path.exists(final_mp4):
            os.remove(final_mp4)
        sys.exit(1)

    write_promo_kit(promo_txt, manifest, ai_plan, final_dur, transcript_str, active_mode)
    shutil.rmtree(WORK_DIR, ignore_errors=True)
    print(f"✅ STAGE 3 COMPLETE ({active_mode}): {final_mp4}")


if __name__ == "__main__":
    main()
