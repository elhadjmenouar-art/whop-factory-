import os
import re
import sys
import glob
import json
import wave
import html
import shutil
import subprocess
import cv2
import numpy as np
from datetime import datetime, timezone
from faster_whisper import WhisperModel
from playwright.sync_api import sync_playwright
import ai_brain

BRAND_HANDLE = "@apexmindsdaily"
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
    "dating app", "tinder", "bumble", "hookup", "rencontre coquine"
]

CONTEXTUAL_FRENCH_CORRECTIONS = {
    "CAHIMENT": "CAÏMANS", "CAÏMAN": "CAÏMANS", "CAYMAN": "CAÏMANS",
    "SPACE X": "SPACEX", "STAR LINK": "STARLINK", "I P O": "IPO",
    "S P V": "SPV", "BLACK ROCK": "BLACKROCK", "BIT COIN": "BITCOIN"
}


def purge_previous_outputs():
    print("🧹 [Studio Auto-Cleaner] Cleaning previous outputs in Ready_To_Publish/...")
    for folder in [OUTPUT_DIR, WORK_DIR]:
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


def is_content_ethically_clean(text_to_check):
    if not text_to_check:
        return True, ""
    low = text_to_check.lower()
    for bad_w in STRICT_BANNED_KEYWORDS:
        if re.search(r"\b" + re.escape(bad_w) + r"\b", low):
            return False, bad_w
    return True, ""


def run_cmd(cmd, check=False, timeout=240):
    try:
        return subprocess.run(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, check=check, timeout=timeout
        )
    except Exception as e:
        return subprocess.CompletedProcess(cmd, returncode=1, stdout="", stderr=str(e))


def get_duration(file_path):
    if not file_path or not os.path.exists(file_path) or os.path.getsize(file_path) < 15000:
        return 0.0
    try:
        res = run_cmd([
            "ffprobe", "-v", "error", "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1", file_path
        ], check=False, timeout=20)
        return float(res.stdout.strip())
    except Exception:
        return 0.0


def has_audio_stream(file_path):
    res = run_cmd([
        "ffprobe", "-v", "error", "-select_streams", "a:0",
        "-show_entries", "stream=codec_type", "-of", "default=noprint_wrappers=1:nokey=1", file_path
    ], check=False, timeout=15)
    return "audio" in (res.stdout or "").lower()


def get_video_dimensions(file_path):
    try:
        res = run_cmd([
            "ffprobe", "-v", "error", "-select_streams", "v:0",
            "-show_entries", "stream=width,height", "-of", "csv=s=x:p=0", file_path
        ], check=False, timeout=20)
        parts = res.stdout.strip().split("x")
        if len(parts) == 2:
            return int(parts[0]), int(parts[1])
    except Exception:
        pass
    return 1920, 1080


def verify_video_not_frozen_qa_gate(video_path, min_dur=10.0, max_dur=58.0):
    dur = get_duration(video_path)
    if dur < max(8.0, min_dur - 3.0) or dur > (max_dur + 4.0):
        print(f"❌ [QA Gate Failed] Duration {dur:.1f}s outside campaign window ({min_dur:.0f}s-{max_dur:.0f}s)")
        return False

    w, h = get_video_dimensions(video_path)
    if w != 1080 or h != 1920:
        print(f"❌ [QA Gate Failed] Invalid dimensions: {w}x{h}")
        return False

    cap = cv2.VideoCapture(video_path)
    total_f = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    if total_f < 60:
        cap.release()
        return False

    sample_points = [int(total_f * 0.15), int(total_f * 0.45), int(total_f * 0.75)]
    frames = []
    for sp in sample_points:
        cap.set(cv2.CAP_PROP_POS_FRAMES, sp)
        ret, frm = cap.read()
        if ret and frm is not None:
            frames.append(cv2.cvtColor(frm[400:1200, 150:930], cv2.COLOR_BGR2GRAY))
    cap.release()

    if len(frames) >= 3:
        diff_1 = float(np.mean(cv2.absdiff(frames[0], frames[1])))
        diff_2 = float(np.mean(cv2.absdiff(frames[1], frames[2])))
        if diff_1 < 0.8 and diff_2 < 0.8:
            print(f"❌ [QA Gate Failed] Video frame freeze detected (diff={diff_1:.2f}, {diff_2:.2f})!")
            return False

    print(f"✅ [QA Gate Passed] Verified {dur:.1f}s, 1080x1920 Full-Screen HD, active motion confirmed!")
    return True


def load_wav_as_float32(wav_path):
    with wave.open(wav_path, "rb") as wf:
        frames = wf.readframes(wf.getnframes())
        return np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0


def clean_and_fix_french_apostrophes(text):
    if not text:
        return ""
    cleaned = re.sub(r"[\U0001F1E0-\U0001FAFF\u2600-\u27BF\uFE0F]", " ", str(text))
    cleaned = re.sub(r"[★☆✔✅❌🔥🚨💰⏰🟪⬛🟥📌📝🏷️🔗🌐🏆🔍⭐📋]", " ", cleaned)
    cleaned = cleaned.replace("’", "'").replace("‘", "'")
    cleaned = re.sub(r"\b([CDJLMNQRSTVcdjlmnqrstv]|QU|Qu|qu|JUSQU|Jusqu|PUISQU|Puisqu)\s*'\s*", r"\1'", cleaned)
    for wrong_w, right_w in CONTEXTUAL_FRENCH_CORRECTIONS.items():
        cleaned = re.sub(r"\b" + re.escape(wrong_w) + r"\b", right_w, cleaned, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", cleaned).strip()


def merge_apostrophe_tokens_in_word_list(raw_words):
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
            merged[-1]["word"] = clean_and_fix_french_apostrophes(merged[-1]["word"] + tok)
            merged[-1]["end"] = item["end"]
        elif merged and re.match(r"^(?:[CDJLMNQRSTV]|QU)$", merged[-1]["word"]) and tok.startswith("'"):
            merged[-1]["word"] = clean_and_fix_french_apostrophes(merged[-1]["word"] + tok)
            merged[-1]["end"] = item["end"]
        else:
            merged.append({"word": clean_and_fix_french_apostrophes(tok), "start": item["start"], "end": item["end"]})
    return merged


def compute_video_motion_action_profile(video_path):
    """تحليل كثافة الحركة عبر OpenCV + PySceneDetect لاقتناص أقوى لحظة أكشن في مقاطع الألعاب"""
    scene_count = 0
    try:
        from scenedetect import detect, ContentDetector
        scenes = detect(video_path, ContentDetector(threshold=28.0))
        scene_count = len(scenes)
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
    step = max(1, int(fps / 2))  # عينتان في الثانية
    for f_idx in range(0, total_f, step):
        cap.set(cv2.CAP_PROP_POS_FRAMES, f_idx)
        ret, frame = cap.read()
        if not ret or frame is None:
            continue
        small_g = cv2.resize(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), (160, 90))
        if prev_gray is not None:
            diff_val = float(np.mean(cv2.absdiff(prev_gray, small_g)))
            sec_scores.append((f_idx / fps, diff_val))
        prev_gray = small_g
    cap.release()

    if not sec_scores:
        return 0.0, 0.0

    avg_motion = float(np.mean([s[1] for s in sec_scores]))
    # اختيار نقطة بداية حماسية (تتجنب البدايات البطيئة وتحقق Hook in the first second)
    best_start_sec = 0.0
    best_burst = -1.0
    for t_sec, m_val in sec_scores:
        if t_sec <= max(0.0, (total_f / fps) - 16.0) and m_val > best_burst:
            best_burst = m_val
            best_start_sec = max(0.0, t_sec - 0.5)

    total_score = avg_motion + (scene_count * 1.5)
    return total_score, best_start_sec


def evaluate_pool_dual_mode(video_paths, rules_schema, whisper_model):
    """
    محرك التقييم ثنائي الوضع:
    1. يفحص الكلام بـ faster-whisper + Silero VAD المدمج (vad_filter=True).
    2. يفحص الحركة والأكشن بـ PySceneDetect + OpenCV.
    3. إذا كانت الحملة بودكاست ووجد كلاماً (>= 8 كلمات)، يختار أفضل نافذة حوارية.
    4. إذا كانت الحملة ألعاباً (مثل GTA 6) أو بدون حوار طويل، ينتقل تلقائياً للوضع البصري ولا يرفض الفيديو أبداً!
    """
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
            print(f"   ⏭️ Clip #{idx} too short ({total_dur:.1f}s).")
            continue

        motion_score, action_start = compute_video_motion_action_profile(vp)
        clip_start = action_start if (content_mode == "gaming_visual" and total_dur > (min_dur + 4.0)) else 0.0
        clip_len = min(max_dur, max(min(min_dur, total_dur - 0.1), total_dur - clip_start - 0.1))

        sub_mp4 = os.path.join(WORK_DIR, f"eval_{idx:02d}.mp4")
        wav_16k = os.path.join(WORK_DIR, f"eval_{idx:02d}.wav")

        run_cmd([
            "ffmpeg", "-y", "-ss", f"{clip_start:.2f}", "-i", vp, "-t", f"{clip_len:.2f}",
            "-c:v", "libx264", "-preset", "superfast", "-crf", "18", "-c:a", "aac", sub_mp4
        ], check=False, timeout=60)

        words_list = []
        transcript_candidate = ""

        if has_audio_stream(sub_mp4):
            run_cmd([
                "ffmpeg", "-y", "-i", sub_mp4, "-vn", "-acodec", "pcm_s16le", "-ar", "16000", "-ac", "1", wav_16k
            ], check=False, timeout=30)

            if os.path.exists(wav_16k) and os.path.getsize(wav_16k) > 8000:
                try:
                    audio_np = load_wav_as_float32(wav_16k)
                    segments, _ = whisper_model.transcribe(
                        audio_np, language=lang_code, word_timestamps=True, vad_filter=True
                    )
                    raw_words, txt_parts = [], []
                    for seg in segments:
                        if seg.text.strip():
                            txt_parts.append(clean_and_fix_french_apostrophes(seg.text.strip()))
                        if seg.words:
                            for w in seg.words:
                                tok = clean_and_fix_french_apostrophes(w.word).upper().replace("{", "").replace("}", "").replace("\\", "")
                                if tok:
                                    raw_words.append({"word": tok, "start": w.start, "end": w.end})
                    words_list = merge_apostrophe_tokens_in_word_list(raw_words)
                    transcript_candidate = clean_and_fix_french_apostrophes(" ".join(txt_parts))
                except Exception as e_w:
                    print(f"   -> Whisper note on clip #{idx}: {e_w}")

        clean_flag, bad_w = is_content_ethically_clean(transcript_candidate)
        if not clean_flag:
            print(f"   🚫 Clip #{idx} rejected by ethical speech filter ('{bad_w}').")
            continue

        print(f"   🎬 Evaluated Clip #{idx}: dur={get_duration(sub_mp4):.1f}s | words={len(words_list)} | motion={motion_score:.1f}")

        # مرشح الوضع البصري/الألعاب (متاح دائماً لأي فيديو متحرك ونظيف)
        if best_visual is None or motion_score > best_visual["score"]:
            best_visual = {
                "score": motion_score,
                "clip": sub_mp4,
                "words": words_list if len(words_list) >= 4 else [],
                "transcript": transcript_candidate,
                "mode": "gaming_visual"
            }

        # مرشح وضع البودكاست/الحوار
        if len(words_list) >= 8:
            final_sub = sub_mp4
            final_words = words_list
            sentence_end_sec = None
            for w_item in reversed(words_list):
                if min_dur <= w_item["end"] <= max_dur and w_item["word"].endswith((".", "!", "?")):
                    sentence_end_sec = min(clip_len, w_item["end"] + 0.35)
                    break
            if sentence_end_sec and sentence_end_sec < (clip_len - 0.4):
                trimmed_mp4 = os.path.join(WORK_DIR, f"eval_trim_{idx:02d}.mp4")
                run_cmd(["ffmpeg", "-y", "-i", sub_mp4, "-t", f"{sentence_end_sec:.2f}", "-c", "copy", trimmed_mp4], check=False, timeout=20)
                if get_duration(trimmed_mp4) >= (min_dur - 1.5):
                    final_sub = trimmed_mp4
                    final_words = [w for w in words_list if w["start"] <= sentence_end_sec]

            kw_hits = sum(4 for kw in topic_kws if kw in transcript_candidate.lower())
            speech_score = len(final_words) + kw_hits
            if best_speech is None or speech_score > best_speech["score"]:
                best_speech = {
                    "score": speech_score,
                    "clip": final_sub,
                    "words": final_words,
                    "transcript": transcript_candidate,
                    "mode": "podcast_speech"
                }

    if content_mode == "gaming_visual" and best_visual:
        print("🎮 [Stage 3 Mode] Selected GAMING / HIGH-ACTION VISUAL MODE!")
        return best_visual["clip"], best_visual["words"], best_visual["transcript"], "gaming_visual"

    if best_speech:
        print("🎙️ [Stage 3 Mode] Selected PODCAST / ACTIVE-SPEECH MODE!")
        return best_speech["clip"], best_speech["words"], best_speech["transcript"], "podcast_speech"

    if best_visual:
        print("🎮 [Stage 3 Auto-Fallback] Low spoken dialogue detected — switched seamlessly to VISUAL/GAMING MODE!")
        return best_visual["clip"], best_visual["words"], best_visual["transcript"], "gaming_visual"

    return None, [], "", content_mode


def detect_speaker_2d_face_center(video_path):
    cap = cv2.VideoCapture(video_path)
    total_f = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    if total_f <= 0:
        cap.release()
        return 0.5, 0.42
    x_list, y_list = [], []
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
                        y_list.append(box.ymin + box.height * 0.5)
    except Exception:
        pass
    cap.release()
    if x_list:
        return float(np.clip(np.median(x_list), 0.15, 0.85)), float(np.clip(np.median(y_list), 0.20, 0.75))
    return 0.5, 0.42


def build_continuous_full_screen_vertical_track(source_clip, target_duration, active_mode):
    src_w, src_h = get_video_dimensions(source_clip)
    face_x = 0.5 if active_mode == "gaming_visual" else detect_speaker_2d_face_center(source_clip)[0]
    safe_dur = min(target_duration, max(8.0, get_duration(source_clip) - 0.1))

    aspect = float(src_w) / float(max(1, src_h))
    if aspect >= 1.0:
        scaled_w = max(1080, int(round(1920 * aspect)))
        scaled_w += (scaled_w % 2)
        crop_x = int(round(max(0, min(scaled_w - 1080, (scaled_w * face_x) - 540))))
        vf = f"scale={scaled_w}:1920,crop=1080:1920:{crop_x}:0,fps=30,format=yuv420p"
    else:
        vf = "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,fps=30,format=yuv420p"

    framed_visual = os.path.join(WORK_DIR, "continuous_vertical_hd.mp4")
    run_cmd([
        "ffmpeg", "-y", "-i", source_clip, "-t", f"{safe_dur:.2f}",
        "-an", "-vf", vf,
        "-c:v", "libx264", "-preset", "superfast", "-crf", "18", "-pix_fmt", "yuv420p",
        framed_visual
    ], check=True, timeout=120)
    return framed_visual, safe_dur


def build_fallback_hook(manifest, transcript_text, active_mode):
    lang = manifest.get("rules_schema", {}).get("language", "en")
    c_name = manifest.get("campaign_name", "CLIP")
    if active_mode == "gaming_visual":
        return "WAIT FOR THIS INSANE MOMENT" if lang == "en" else "ATTENDEZ CE MOMENT INCROYABLE"
    sentences = [s.strip() for s in re.split(r"[.!?]+", transcript_text) if len(s.strip()) > 12]
    for s in sentences:
        words = s.split()
        if 4 <= len(words) <= 7:
            return clean_and_fix_french_apostrophes(" ".join(words)).upper()
    return f"THE TRUTH ABOUT {c_name.upper()[:18]}" if lang == "en" else f"LE SECRET DE {c_name.upper()[:18]}"


def generate_compliant_campaign_packaging(manifest, transcript_text, active_mode):
    c_name = manifest["campaign_name"]
    creator = manifest["creator_brand"] or c_name
    rules = manifest.get("rules_schema", {})
    lang = rules.get("language", "en")
    target_platforms = rules.get("target_platforms", ["tiktok", "instagram", "youtube"])
    mentions_str = " ".join(rules.get("required_mentions", []))
    hashtags_str = " ".join(rules.get("required_hashtags", ["#viral", "#shorts", "#fyp"]))

    ai_plan = ai_brain.generate_packaging_stage3(manifest, transcript_text, active_mode) or {}
    hook = clean_and_fix_french_apostrophes(ai_plan.get("hook_headline", "")).upper()
    bad_endings = (" DANS LE", " DANS LA", " DE LA", " DU", " DES", " SUR LE", " AVEC", " POUR", " THE", " OF", " IN", " TO")
    if not hook or len(hook) < 8 or len(hook.split()) > 9 or any(hook.endswith(be) for be in bad_endings):
        hook = build_fallback_hook(manifest, transcript_text, active_mode)

    if lang == "fr":
        default_comment = "Vous avez vu ça venir ? Dites-le en commentaire ! 👇"
        default_caption = f"🔥 {hook}\n\n💬 {default_comment}\n{mentions_str} {hashtags_str} #pourtoi #shorts"
        default_title = f"{hook} 😱 | {creator} #shorts"
    else:
        default_comment = "Did you expect that to happen? Drop your reaction below! 👇"
        default_caption = f"🔥 {hook}\n\n💬 {default_comment}\n{mentions_str} {hashtags_str} #fyp #shorts"
        default_title = f"{hook} 😱 | {creator} #shorts"

    return {
        "hook_headline": hook,
        "creator_pill": clean_and_fix_french_apostrophes(ai_plan.get("creator_pill") or creator.upper()[:22]).upper(),
        "target_platforms": target_platforms,
        "pinned_comment_bait": ai_plan.get("pinned_comment_bait") or default_comment,
        "youtube_title": ai_plan.get("youtube_title") or default_title,
        "tiktok_caption": ai_plan.get("tiktok_caption") or default_caption,
        "instagram_caption": ai_plan.get("instagram_caption") or default_caption,
        "youtube_description": ai_plan.get("youtube_description") or default_caption,
        "mentions_str": mentions_str,
        "hashtags_str": hashtags_str
    }


def render_themed_html5_overlay(hook_headline, creator_pill):
    overlay_png = os.path.join(WORK_DIR, "overlay.png")
    html_code = f"""<!DOCTYPE html><html><head><style>
    body {{ width: 1080px; height: 1920px; background: transparent; font-family: 'Liberation Sans', sans-serif; overflow: hidden; }}
    .box {{ position: absolute; top: 72px; left: 42px; right: 42px; display: flex; flex-direction: column; align-items: center; gap: 14px; }}
    .badge {{ background: rgba(10, 20, 32, 0.92); border: 2.5px solid #00E5FF; color: #00E5FF; padding: 7px 26px; border-radius: 50px; font-size: 24px; font-weight: 900; }}
    .card {{ background: rgba(255, 255, 255, 0.96); color: #070B12; padding: 18px 36px; border-radius: 24px; font-size: 38px; font-weight: 900; text-align: center; border: 3.5px solid #00E5FF; max-width: 980px; line-height: 1.25; }}
    </style></head><body><div class="box"><div class="badge">★ {html.escape(creator_pill)}</div><div class="card">{html.escape(hook_headline)}</div></div></body></html>"""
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


def build_opusclip_active_word_ass(words, ass_path):
    if not words:
        return None
    active_col = "&H00FFFF00&"
    header_lines = [
        "[Script Info]", "ScriptType: v4.00+", "PlayResX: 1080", "PlayResY: 1920", "WrapStyle: 0", "ScaledBorderAndShadow: yes", "",
        "[V4+ Styles]", "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        "Style: OpusPop,Liberation Sans,70,&H00FFFFFF,&H0000FFFF,&H00000000,&H90000000,-1,0,0,0,100,100,1,0,1,9,4,2,70,70,430,1", "",
        "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"
    ]
    chunks, cur_chunk, cur_chars = [], [], 0
    for w in words:
        w_len = len(w["word"])
        if cur_chunk and (cur_chars + 1 + w_len > 17 or len(cur_chunk) >= 3):
            chunks.append(cur_chunk)
            cur_chunk, cur_chars = [w], w_len
        else:
            cur_chunk.append(w)
            cur_chars += (w_len + (1 if cur_chars > 0 else 0))
    if cur_chunk:
        chunks.append(cur_chunk)

    events = []
    for chunk in chunks:
        for active_idx, active_w in enumerate(chunk):
            st = format_ass_time(active_w["start"])
            et = format_ass_time(max(active_w["end"], chunk[active_idx + 1]["start"]) if active_idx + 1 < len(chunk) else active_w["end"] + 0.08)
            parts = [f"{{\\c{active_col}}}{w_item['word']}{{\\c&H00FFFFFF&}}" if idx_w == active_idx else w_item["word"] for idx_w, w_item in enumerate(chunk)]
            events.append(f"Dialogue: 1,{st},{et},OpusPop,,0,0,0,,{{\\fscx106\\fscy106\\t(0,80,\\fscx100\\fscy100)}}{' '.join(parts)}")
    with open(ass_path, "w", encoding="utf-8") as f:
        f.write("\n".join(header_lines + events) + "\n")
    return ass_path


def write_complete_promo_kit(promo_txt, manifest, ai_plan, final_dur, transcript_str, active_mode):
    c_name = manifest["campaign_name"]
    creator = manifest["creator_brand"] or c_name
    payout = manifest.get("payout_rate", "$2.00 / 1K Views")
    plats = [p.upper() for p in ai_plan["target_platforms"]]
    constraints = manifest.get("rules_schema", {}).get("owner_constraints", "")

    sections = [
        "================================================================================",
        f"💰 CAMPAIGN SUBMISSION & VIRAL BOOST KIT ({BRAND_HANDLE})",
        "================================================================================",
        f"📌 CAMPAIGN NAME      : {c_name}",
        f"💵 PAYOUT RATE        : {payout}",
        f"👤 CREATOR / BRAND    : {creator}",
        f"🎬 EDITING MODE       : {active_mode.upper()}",
        f"📱 TARGET ACCOUNTS    : {', '.join(plats)} (Publish ONLY on these allowed platforms)",
        f"⏱️ COMPLIANT DURATION : {final_dur:.1f}s (1080x1920 Full-Screen HD)",
        f"🎯 ON-SCREEN HOOK     : {ai_plan['hook_headline']}",
        f"🏷️ MANDATORY TAGS     : {ai_plan['mentions_str']} {ai_plan['hashtags_str']}",
        f"⚠️ OWNER CONSTRAINTS  : {constraints or 'Standard campaign compliance'}",
        "================================================================================",
        "",
        "🔥 VIRAL ALGORITHMIC HACK (POST THIS IMMEDIATELY AS FIRST PINNED COMMENT):",
        f"💬 {ai_plan['pinned_comment_bait']}",
        ""
    ]

    if "tiktok" in ai_plan["target_platforms"]:
        sections.extend([
            "--------------------------------------------------------------------------------",
            "🎵 [ACCOUNT 1: TIKTOK] READY CAPTION & HASHTAGS:",
            "--------------------------------------------------------------------------------",
            ai_plan["tiktok_caption"], ""
        ])

    if "instagram" in ai_plan["target_platforms"]:
        sections.extend([
            "--------------------------------------------------------------------------------",
            "📸 [ACCOUNT 2: INSTAGRAM REELS] READY CAPTION & HASHTAGS:",
            "--------------------------------------------------------------------------------",
            ai_plan["instagram_caption"], ""
        ])

    if "youtube" in ai_plan["target_platforms"]:
        sections.extend([
            "--------------------------------------------------------------------------------",
            "▶️ [ACCOUNT 3: YOUTUBE SHORTS] TITLE & DESCRIPTION:",
            "--------------------------------------------------------------------------------",
            f"TITLE:\n{ai_plan['youtube_title']}\n",
            f"DESCRIPTION:\n{ai_plan['youtube_description']}", ""
        ])

    sections.extend([
        "================================================================================",
        "📝 VERIFIED CLIP TRANSCRIPT:",
        transcript_str or "[Visual / Gaming Clip — No long spoken dialogue]",
        "================================================================================"
    ])

    with open(promo_txt, "w", encoding="utf-8") as f:
        f.write("\n".join(sections) + "\n")


def main():
    print(f"🚀 [Stage 3] Starting Dual-Mode AI Video Studio (Brain: {ai_brain.get_active_ollama_model()})...")
    manifest_path = os.path.join(POOL_DIR, "manifest.json")
    if not os.path.exists(manifest_path):
        print("❌ No manifest.json found in Harvested_Pool/.")
        sys.exit(1)

    purge_previous_outputs()

    with open(manifest_path, "r", encoding="utf-8") as f:
        manifest = json.load(f)

    pool_videos = sorted(glob.glob(os.path.join(POOL_DIR, "*.mp4")))
    if not pool_videos:
        print("❌ No pool videos found in Harvested_Pool/.")
        sys.exit(1)

    c_name = manifest["campaign_name"]
    rules_schema = manifest.get("rules_schema", {
        "language": "en",
        "content_mode": "podcast_speech",
        "target_platforms": ["tiktok", "instagram", "youtube"],
        "min_duration_sec": 15.0,
        "max_duration_sec": 36.0,
        "topic_keywords": []
    })

    whisper_model = WhisperModel("small", device="cpu", compute_type="int8")
    best_clip, words_timed, transcript_str, active_mode = evaluate_pool_dual_mode(pool_videos, rules_schema, whisper_model)
    if not best_clip:
        print("❌ No usable clip found after scanning all harvested pool videos.")
        sys.exit(1)

    ai_plan = generate_compliant_campaign_packaging(manifest, transcript_str, active_mode)
    clip_dur = get_duration(best_clip)
    min_d = float(rules_schema.get("min_duration_sec", 15.0))
    max_d = float(rules_schema.get("max_duration_sec", 36.0))
    dur = min(max_d, max(min(min_d, clip_dur - 0.1), clip_dur - 0.1))

    master_wav = os.path.join(WORK_DIR, "master.wav")
    if has_audio_stream(best_clip):
        run_cmd(["ffmpeg", "-y", "-i", best_clip, "-vn", "-t", f"{dur:.2f}", "-ar", "44100", "-ac", "2", master_wav], check=True, timeout=60)
    else:
        run_cmd(["ffmpeg", "-y", "-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=44100", "-t", f"{dur:.2f}", master_wav], check=True, timeout=30)

    framed_v, final_dur = build_continuous_full_screen_vertical_track(best_clip, dur, active_mode)
    ov_png = render_themed_html5_overlay(ai_plan["hook_headline"], ai_plan["creator_pill"])
    ass_p = build_opusclip_active_word_ass(words_timed, os.path.join(WORK_DIR, "subs.ass")) if words_timed else None

    slug = re.sub(r"[^a-zA-Z0-9]+", "_", c_name).strip("_").lower()[:28]
    base_out = f"Ready_{slug}_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M')}"
    final_mp4 = os.path.join(OUTPUT_DIR, f"{base_out}.mp4")
    promo_txt = os.path.join(OUTPUT_DIR, f"{base_out}_Promo_Kit.txt")

    if ass_p and os.path.exists(ass_p):
        filter_c = f"[0:v][1:v]overlay=0:0,drawbox=x=0:y=0:w='iw*(t/{final_dur:.2f})':h=10:color=0x00E5FF@1.0:t=fill,ass={ass_p}[v]"
    else:
        filter_c = f"[0:v][1:v]overlay=0:0,drawbox=x=0:y=0:w='iw*(t/{final_dur:.2f})':h=10:color=0x00E5FF@1.0:t=fill[v]"

    run_cmd([
        "ffmpeg", "-y", "-i", framed_v, "-i", ov_png, "-i", master_wav,
        "-filter_complex", filter_c, "-map", "[v]", "-map", "2:a:0",
        "-t", f"{final_dur:.2f}", "-c:v", "libx264", "-preset", "superfast", "-crf", "18",
        "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", final_mp4
    ], check=True, timeout=240)

    if not verify_video_not_frozen_qa_gate(final_mp4, min_dur=min_d, max_dur=max_d):
        os.remove(final_mp4)
        sys.exit(1)

    write_complete_promo_kit(promo_txt, manifest, ai_plan, final_dur, transcript_str, active_mode)
    shutil.rmtree(WORK_DIR, ignore_errors=True)
    print(f"✅ STAGE 3 COMPLETE & QA VERIFIED ({active_mode}): {final_mp4}")


if __name__ == "__main__":
    main()
