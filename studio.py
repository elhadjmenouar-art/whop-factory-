import os
import re
import sys
import glob
import json
import wave
import html
import shutil
import subprocess
import requests
import cv2
import numpy as np
from datetime import datetime, timezone
from faster_whisper import WhisperModel
from playwright.sync_api import sync_playwright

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


def verify_video_not_frozen_qa_gate(video_path):
    """
    بوابة الفحص البصري التلقائي (Automated Video QA Gate):
    تتحقق من أن الفيديو:
    1. مدته بين 15 و 45 ثانية.
    2. أبعاده 1080x1920.
    3. صورته تتحرك فعلياً وليست متجمدة!
    """
    dur = get_duration(video_path)
    if dur < 14.0 or dur > 48.0:
        print(f"❌ [QA Gate Failed] Invalid duration: {dur:.1f}s")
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
            # نفحص منطقة منتصف الفيديو (بعيداً عن شريط التقدم والترجمة)
            crop_center = cv2.cvtColor(frm[400:1200, 150:930], cv2.COLOR_BGR2GRAY)
            frames.append(crop_center)
    cap.release()

    if len(frames) >= 3:
        diff_1 = float(np.mean(cv2.absdiff(frames[0], frames[1])))
        diff_2 = float(np.mean(cv2.absdiff(frames[1], frames[2])))
        if diff_1 < 0.8 and diff_2 < 0.8:
            print(f"❌ [QA Gate Failed] Video frame freeze detected (diff={diff_1:.2f}, {diff_2:.2f})!")
            return False

    print(f"✅ [QA Gate Passed] Video verified: {dur:.1f}s, 1080x1920, active motion confirmed!")
    return True


def load_wav_as_float32(wav_path):
    with wave.open(wav_path, "rb") as wf:
        frames = wf.readframes(wf.getnframes())
        return np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0


def strip_emojis_and_clean(text):
    if not text:
        return ""
    cleaned = re.sub(r"[\U0001F1E0-\U0001FAFF\u2600-\u27BF\uFE0F]", " ", str(text))
    cleaned = re.sub(r"[★☆✔✅❌🔥🚨💰⏰🟪⬛🟥📌📝🏷️🔗🌐🏆🔍⭐📋]", " ", cleaned)
    # الحفاظ على الفاصلة الفرنسية متصلة بالحرف (مثل L'IPO, D'UNE, N'AURONT)
    cleaned = re.sub(r"\b([A-Za-z])\s*'\s*", r"\1'", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def evaluate_pool_and_select_best_window(video_paths, instructions_text, whisper_model):
    best_clip = None
    best_words = []
    best_transcript = ""
    best_score = -1

    for idx, vp in enumerate(video_paths, start=1):
        total_dur = get_duration(vp)
        if total_dur < 12.0:
            continue

        clip_len = min(33.0, max(16.0, total_dur - 0.2))
        sub_mp4 = os.path.join(WORK_DIR, f"eval_{idx:02d}.mp4")
        wav_16k = os.path.join(WORK_DIR, f"eval_{idx:02d}.wav")

        run_cmd([
            "ffmpeg", "-y", "-i", vp, "-t", f"{clip_len:.2f}",
            "-c:v", "libx264", "-preset", "superfast", "-crf", "18", "-c:a", "aac", sub_mp4
        ], check=False, timeout=60)
        run_cmd([
            "ffmpeg", "-y", "-i", sub_mp4, "-vn", "-acodec", "pcm_s16le", "-ar", "16000", "-ac", "1", wav_16k
        ], check=False, timeout=30)

        if os.path.exists(wav_16k) and os.path.getsize(wav_16k) > 10000:
            try:
                audio_np = load_wav_as_float32(wav_16k)
                segments, _ = whisper_model.transcribe(audio_np, word_timestamps=True)
                words_list = []
                txt_parts = []
                for seg in segments:
                    if seg.text.strip():
                        txt_parts.append(seg.text.strip())
                    if seg.words:
                        for w in seg.words:
                            raw_tok = strip_emojis_and_clean(w.word).upper().replace("{", "").replace("}", "").replace("\\", "")
                            if not raw_tok:
                                continue
                            # دمج الكلمات التي تبدأ بفاصلة علوية أو علامة ترقيم مع الكلمة السابقة
                            if words_list and (
                                raw_tok.startswith(("'", ",", ".", "%", "!", "?", ":", ";"))
                                or words_list[-1]["word"].endswith("'")
                            ):
                                words_list[-1]["word"] += raw_tok
                                words_list[-1]["end"] = w.end
                            else:
                                words_list.append({"word": raw_tok, "start": w.start, "end": w.end})

                transcript_candidate = " ".join(txt_parts)
                clean_flag, _ = is_content_ethically_clean(transcript_candidate)
                if not clean_flag:
                    continue

                sentence_end_sec = None
                for w_item in reversed(words_list):
                    if w_item["end"] >= 16.0 and w_item["word"].endswith((".", "!", "?")):
                        sentence_end_sec = min(clip_len, w_item["end"] + 0.3)
                        break
                if sentence_end_sec and sentence_end_sec < (clip_len - 0.5):
                    trimmed_mp4 = os.path.join(WORK_DIR, f"eval_trim_{idx:02d}.mp4")
                    run_cmd(["ffmpeg", "-y", "-i", sub_mp4, "-t", f"{sentence_end_sec:.2f}", "-c", "copy", trimmed_mp4], check=False, timeout=20)
                    if get_duration(trimmed_mp4) >= 15.0:
                        sub_mp4 = trimmed_mp4
                        words_list = [w for w in words_list if w["start"] <= sentence_end_sec]

                cand_score = len(words_list)
                if cand_score > best_score:
                    best_score = cand_score
                    best_clip = sub_mp4
                    best_words = words_list
                    best_transcript = transcript_candidate
            except Exception:
                pass

    return best_clip, best_words, best_transcript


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


def build_continuous_full_screen_vertical_track(source_clip, target_duration):
    """
    معالجة الفيديو بفلتر FFmpeg واحد متصل (Continuous Single-Pass Filter) بدون تقطيعه لملفات seg
    مما يستحيل معه حدوث تجميد للصورة، مع ملء الشاشة العمودية بالكامل (1080x1920) وتمركز ذكي حول الوجه!
    """
    src_w, src_h = get_video_dimensions(source_clip)
    face_x, face_y = detect_speaker_2d_face_center(source_clip)
    safe_dur = min(target_duration, max(14.0, get_duration(source_clip) - 0.1))

    aspect = float(src_w) / float(max(1, src_h))
    if aspect >= 1.0:
        # فيديو أفقي (16:9) -> نكبر الارتفاع إلى 1920 ونقتطع 1080 حول مركز وجه المتحدث لملء الشاشة العمودية بالكامل
        scaled_w = max(1080, int(round(1920 * aspect)))
        scaled_w += (scaled_w % 2)
        crop_x = int(round(max(0, min(scaled_w - 1080, (scaled_w * face_x) - 540))))
        vf = f"scale={scaled_w}:1920,crop=1080:1920:{crop_x}:0,fps=30,format=yuv420p"
    else:
        # فيديو عمودي -> ملء الشاشة مباشرة 1080x1920
        vf = "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,fps=30,format=yuv420p"

    framed_visual = os.path.join(WORK_DIR, "continuous_vertical_hd.mp4")
    run_cmd([
        "ffmpeg", "-y", "-i", source_clip, "-t", f"{safe_dur:.2f}",
        "-an", "-vf", vf,
        "-c:v", "libx264", "-preset", "superfast", "-crf", "18", "-pix_fmt", "yuv420p",
        framed_visual
    ], check=True, timeout=120)
    return framed_visual, safe_dur


def call_llm_brain(prompt_text):
    gh_token = os.environ.get("GITHUB_TOKEN", "").strip()
    if gh_token:
        for ep, m_id in [
            ("https://models.inference.ai.azure.com/chat/completions", "gpt-4o"),
            ("https://models.github.ai/inference/chat/completions", "openai/gpt-4o")
        ]:
            try:
                r = requests.post(
                    ep,
                    headers={"Authorization": f"Bearer {gh_token}", "Content-Type": "application/json"},
                    json={"model": m_id, "messages": [{"role": "user", "content": prompt_text}], "temperature": 0.3},
                    timeout=18
                )
                if r.status_code == 200:
                    txt = r.json()["choices"][0]["message"]["content"]
                    cleaned = re.sub(r"^```(?:json)?|```$", "", txt.strip(), flags=re.MULTILINE).strip()
                    return json.loads(cleaned[cleaned.find("{"):cleaned.rfind("}") + 1])
            except Exception:
                pass
    return {}


def generate_compliant_campaign_packaging(manifest, transcript_text):
    c_name = manifest["campaign_name"]
    creator = manifest["creator_brand"] or c_name
    full_instructions = manifest.get("full_instructions", "")
    is_french = any(w in full_instructions.lower() for w in ["french", "français", "martingale"])
    lang_rule = "FRENCH (Français)" if is_french else "ENGLISH"

    prompt = f"""Create viral metadata for '{c_name}' by '{creator}' in {lang_rule} based strictly on this transcript:
    Transcript: {transcript_text[:1000]}
    Return ONLY valid JSON:
    {{
      "hook_headline": "POWERFUL 4-6 WORD HOOK FROM THE TRANSCRIPT IN {lang_rule}",
      "creator_pill": "{creator.upper()[:22]}",
      "youtube_title": "Viral title in {lang_rule}",
      "youtube_description": "Description in {lang_rule}",
      "tiktok_caption": "Caption in {lang_rule} #podcast #finance",
      "instagram_caption": "Caption in {lang_rule} #podcast #finance"
    }}"""
    ai_plan = call_llm_brain(prompt) or {}
    if not ai_plan.get("hook_headline"):
        # استخراج أول 5 كلمات قوية من النص الحقيقي كعنوان بدلاً من الجملة العامة
        first_words = " ".join(transcript_text.split()[:5]).upper()
        ai_plan["hook_headline"] = first_words if len(first_words) > 8 else f"LE SECRET DE {creator.upper()}"
    ai_plan["creator_pill"] = f"{creator.upper()[:22]}"
    return ai_plan


def render_themed_html5_overlay(hook_headline, creator_pill):
    overlay_png = os.path.join(WORK_DIR, "overlay.png")
    html_code = f"""<!DOCTYPE html><html><head><style>
    body {{ width: 1080px; height: 1920px; background: transparent; font-family: 'Liberation Sans', sans-serif; overflow: hidden; }}
    .box {{ position: absolute; top: 70px; left: 42px; right: 42px; display: flex; flex-direction: column; align-items: center; gap: 14px; }}
    .badge {{ background: rgba(10, 20, 32, 0.92); border: 2.5px solid #00E5FF; color: #00E5FF; padding: 7px 26px; border-radius: 50px; font-size: 24px; font-weight: 900; }}
    .card {{ background: rgba(255, 255, 255, 0.97); color: #070B12; padding: 18px 36px; border-radius: 24px; font-size: 38px; font-weight: 900; text-align: center; border: 3.5px solid #00E5FF; max-width: 980px; }}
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
    cs = min(99, int(round((seconds - int(seconds)) * 100)))
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def build_opusclip_active_word_ass(words, ass_path):
    active_col = "&H00FFFF00&"
    header_lines = [
        "[Script Info]", "ScriptType: v4.00+", "PlayResX: 1080", "PlayResY: 1920", "WrapStyle: 0", "ScaledBorderAndShadow: yes", "",
        "[V4+ Styles]", "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        "Style: OpusPop,Liberation Sans,70,&H00FFFFFF,&H0000FFFF,&H00000000,&H90000000,-1,0,0,0,100,100,1,0,1,9,4,2,70,70,340,1", "",
        "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"
    ]
    chunks, cur_chunk, cur_chars = [], [], 0
    for w in words:
        w_len = len(w["word"])
        if cur_chunk and (cur_chars + 1 + w_len > 16 or len(cur_chunk) >= 3):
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


def main():
    manifest_path = os.path.join(POOL_DIR, "manifest.json")
    if not os.path.exists(manifest_path):
        print("No manifest.json found in Harvested_Pool/.")
        sys.exit(1)

    with open(manifest_path, "r", encoding="utf-8") as f:
        manifest = json.load(f)

    pool_videos = sorted(glob.glob(os.path.join(POOL_DIR, "*.mp4")))
    if not pool_videos:
        print("No pool videos found.")
        sys.exit(1)

    c_name = manifest["campaign_name"]
    full_instructions = manifest.get("full_instructions", "")
    whisper_model = WhisperModel("small", device="cpu", compute_type="int8")

    best_clip, words_timed, transcript_str = evaluate_pool_and_select_best_window(pool_videos, full_instructions, whisper_model)
    if not best_clip:
        print("No valid clip found.")
        sys.exit(1)

    ai_plan = generate_compliant_campaign_packaging(manifest, transcript_str)
    master_wav = os.path.join(WORK_DIR, "master.wav")
    run_cmd(["ffmpeg", "-y", "-i", best_clip, "-vn", "-ar", "44100", "-ac", "2", master_wav], check=True, timeout=60)
    dur = min(34.0, max(15.0, get_duration(master_wav)))

    framed_v, final_dur = build_continuous_full_screen_vertical_track(best_clip, dur)
    ov_png = render_themed_html5_overlay(ai_plan["hook_headline"], ai_plan["creator_pill"])
    ass_p = os.path.join(WORK_DIR, "subs.ass")
    build_opusclip_active_word_ass(words_timed, ass_p)

    slug = re.sub(r"[^a-zA-Z0-9]+", "_", c_name).strip("_").lower()[:28]
    base_out = f"Ready_{slug}_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M')}"
    final_mp4 = os.path.join(OUTPUT_DIR, f"{base_out}.mp4")
    promo_txt = os.path.join(OUTPUT_DIR, f"{base_out}_Promo_Kit.txt")

    filter_c = f"[0:v][1:v]overlay=0:0,drawbox=x=0:y=0:w='iw*(t/{final_dur:.2f})':h=10:color=0x00E5FF@1.0:t=fill,ass={ass_p}[v]"
    run_cmd([
        "ffmpeg", "-y", "-i", framed_v, "-i", ov_png, "-i", master_wav,
        "-filter_complex", filter_c, "-map", "[v]", "-map", "2:a:0",
        "-t", f"{final_dur:.2f}", "-c:v", "libx264", "-preset", "superfast", "-crf", "18",
        "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", final_mp4
    ], check=True, timeout=240)

    # بوابة الفحص التلقائي للفيديو قبل اعتماده!
    if not verify_video_not_frozen_qa_gate(final_mp4):
        os.remove(final_mp4)
        sys.exit(1)

    with open(promo_txt, "w", encoding="utf-8") as f:
        f.write(f"CAMPAIGN: {c_name}\nHOOK: {ai_plan['hook_headline']}\nCAPTION: {ai_plan.get('instagram_caption', '')}\n")

    shutil.rmtree(WORK_DIR, ignore_errors=True)
    print(f"✅ STAGE 3 COMPLETE & QA VERIFIED: {final_mp4}")


if __name__ == "__main__":
    main()
