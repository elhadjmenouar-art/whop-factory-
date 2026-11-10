import os
import re
import sys
import subprocess
import requests

MAESTRO_SYSTEM_CONSTITUTION = """
[MAESTRO SYSTEM MISSION & UNBREAKABLE CONSTITUTION]
أنت العقل الهندسي لنظام أتمتة المحتوى القصير المخصص للربح من المشاهدات (Pay-Per-View Content Rewards).
الهدف التجاري والهندسي للنظام الذي لا يجوز تغييره أو نسيانه أبداً:
1. العمل على الحملات الموجودة في Daily_Briefs/ بالترتيب حسب الأعلى سعراً (PAYOUT_RATE) لـ 3 حملات يومياً.
2. الالتزام الحرفي بالروابط الموجودة داخل ملف الحملة فقط (Google Docs, Excel .xlsx, Google Drive, YouTube).
3. منع سحب مقاطع YouTube Shorts (/shorts/) لتجنب الترجمة المزدوجة، وسحب الفيديوهات الخام فقط.
4. ضبط مدة الفيديو حسب شروط صاحب الحملة (أو 20s-36s افتراضياً) بملء الشاشة 1080x1920 وبدون تجميد إطارات.
5. كتابة الوصف والهاشتاغات والمنشن الإجباري في Promo_Kit.txt للمنصات التي يطلبها صاحب الحملة (TikTok, Instagram, YouTube Shorts) مع سؤال تفاعلي لرفع المشاهدات.

أصلح الخطأ البرمجي المرفق في السجل دون حذف أي ميزة. أعد كتابة الكود المصحح بالكامل داخل بلوك ```python فقط.
"""

PACKAGE_IMPORT_MAP = {
    "cv2": "opencv-python-headless",
    "openpyxl": "openpyxl",
    "gdown": "gdown",
    "yt_dlp": "yt-dlp[default,curl-cffi]",
    "bs4": "beautifulsoup4",
    "lxml": "lxml",
    "playwright": "playwright",
    "faster_whisper": "faster-whisper",
    "mediapipe": "mediapipe",
    "PIL": "Pillow",
    "numpy": "numpy",
    "requests": "requests[socks]"
}


def build_safe_url(host_parts, path_parts):
    """بناء الرابط بدون أي إمكانية لتدخل متصفح الهاتف أو إضافة أقواس Markdown"""
    raw = "https://" + ".".join(host_parts) + "/" + "/".join(path_parts)
    for bad_ch in ("[", "]", "(", ")", "<", ">", " ", "'", '"'):
        raw = raw.replace(bad_ch, "")
    return raw


def run_ruff_linter(script_name):
    print(f"🔍 [Maestro /diagnose] Running Ruff syntax check on {script_name}...")
    subprocess.run(["ruff", "check", "--fix", script_name], check=False)


def auto_install_missing_module_if_needed(error_log):
    m = re.search(r"ModuleNotFoundError:\s*No module named ['\"]([^'\"]+)['\"]", error_log)
    if not m:
        return False
    missing_mod = m.group(1).split(".")[0]
    pkg_to_install = PACKAGE_IMPORT_MAP.get(missing_mod, missing_mod)
    print(f"📦 [Maestro /fortify] Auto-installing missing package '{pkg_to_install}'...")
    res = subprocess.run(["pip", "install", "-U", pkg_to_install], check=False)
    return res.returncode == 0


def heal_script_with_maestro_ai(script_name, error_log):
    with open(script_name, "r", encoding="utf-8") as f:
        current_code = f.read()

    prompt = (
        f"{MAESTRO_SYSTEM_CONSTITUTION}\n\n"
        f"=== TARGET SCRIPT: {script_name} ===\n{current_code}\n\n"
        f"=== RUNTIME ERROR LOG ===\n{error_log[-3500:]}"
    )

    gh_token = os.environ.get("GITHUB_TOKEN", "").strip()
    endpoints = [
        (build_safe_url(["models", "inference", "ai", "azure", "com"], ["chat", "completions"]), "gpt-4o", True),
        (build_safe_url(["models", "github", "ai"], ["inference", "chat", "completions"]), "openai/gpt-4o", True),
        (build_safe_url(["text", "pollinations", "ai"], ["openai"]), "openai", False)
    ]

    for ep, model_name, needs_auth in endpoints:
        headers = {"Content-Type": "application/json"}
        if needs_auth:
            if not gh_token:
                continue
            headers["Authorization"] = f"Bearer {gh_token}"

        try:
            r = requests.post(
                ep,
                headers=headers,
                json={"model": model_name, "messages": [{"role": "user", "content": prompt}], "temperature": 0.1},
                timeout=50
            )
            if r.status_code == 200 and r.text.strip().startswith("{"):
                reply = r.json()["choices"][0]["message"]["content"]
                m_code = re.search(r"```(?:python)?\s*(.*?)```", reply, flags=re.DOTALL)
                new_code = m_code.group(1).strip() if m_code else reply.strip()
                if "def main(" in new_code and len(new_code) > 600:
                    with open(script_name, "w", encoding="utf-8") as f:
                        f.write(new_code + "\n")
                    print(f"🛠️ [Maestro /refine] Auto-healed {script_name} via {model_name}!")
                    return True
        except Exception as e:
            print(f"   -> Healer endpoint note ({model_name}): {e}")
    return False


def main():
    if len(sys.argv) < 2:
        sys.exit(1)
    target_script = sys.argv[1]

    for attempt in range(1, 4):
        run_ruff_linter(target_script)
        print(f"🚀 [Maestro Runner] Executing {target_script} (Attempt {attempt}/3)...")
        proc = subprocess.run(
            ["python3", "-u", target_script],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
        )
        print(proc.stdout)
        if proc.returncode == 0:
            sys.exit(0)

        print(f"⚠️ [Maestro Runner] {target_script} exited with code {proc.returncode}.")
        if auto_install_missing_module_if_needed(proc.stdout):
            print("🔄 Retrying immediately after installing missing package...")
            continue

        if attempt < 3:
            if not heal_script_with_maestro_ai(target_script, proc.stdout):
                break

    sys.exit(1)


if __name__ == "__main__":
    main()
