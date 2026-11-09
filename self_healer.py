import os
import re
import sys
import subprocess
import requests

# دستور النظام الثابت (Maestro System Constitution) الذي لا ينساه الذكاء الاصطناعي أبداً
MAESTRO_SYSTEM_CONSTITUTION = """
[MAESTRO SYSTEM MISSION & UNBREAKABLE CONSTITUTION]
أنت العقل الهندسي لنظام أتمتة المحتوى القصير المخصص للربح من المشاهدات (Pay-Per-View Content Rewards).
الهدف التجاري والهندسي للنظام الذي لا يجوز تغييره أو نسيانه أبداً:

1. الهدف الأول (تعظيم الربح اليومي - 3 حملات يومياً):
   - نحن نعمل على 3 حملات يومياً (كل حملة في وقتها المجدول).
   - يقوم النظام بفرز ملفات Daily_Briefs/ واختيار الحملات ذات أعلى سعر لكل 1000 مشاهدة (PAYOUT_RATE) لإنجازها بالترتيب.

2. الهدف الثاني (الالتزام الحرفي بروابط الحملة فقط):
   - يُمنع منعاً باتاً جلب أي فيديو من خارج الروابط المرفقة في ملف الحملة.
   - يحلل النظام الروابط المرفقة (Google Docs, Excel .xlsx, Google Drive folders/files, YouTube videos/channels).
   - يمنع سحب مقاطع YouTube Shorts (/shorts/) لأنها تحتوي على ترجمة مدمجة تسبب تكرار الكتابة مرتين، ويسحب فقط الفيديوهات الخام (Raw Studio Cams أو الحلقات الطويلة).

3. الهدف الثالث (احترام مدة الفيديو وشروط القبول):
   - يستخرج النظام الحد الأدنى والأقصى لمدة الفيديو من شروط صاحب الحملة (مثلاً 20s-45s) ويقص الفيديو عند نهاية جملة تامة داخل هذا النطاق.
   - يجب أن يملأ الفيديو الشاشة العمودية بالكامل (1080x1920) بدون إطارات سوداء، وأن يمر عبر بوابة الفحص البصري (verify_video_not_frozen_qa_gate) لمنع أي إطار متجمد.

4. الهدف الرابع (حساباتنا الثلاثة والوصف والهاشتاغات وحيل المشاهدات):
   - نحن نملك 3 حسابات: TikTok و Instagram Reels و YouTube Shorts.
   - يفحص النظام أين يريد صاحب الحملة نشر الفيديو (ALLOWED_PLATFORMS)، ويكتب في ملف Promo_Kit.txt الوصف والهاشتاغات والمنشن الإجباري (@mention) المخصص للمنصات المطلوبة فقط، مع إضافة حيل رفع المشاهدات (Hook ناري في أول 3 ثوانٍ + سؤال جدلي في التعليق المثبت لرفع التفاعل + Loop سلس).

[MAESTRO SELF-HEALING DIRECTIVE (/diagnose -> /fortify -> /refine)]
أصلح الخطأ البرمجي المرفق في السجل دون حذف أي ميزة من الميزات الأربع أعلاه.
أعد كتابة كود البايثون المصحح بالكامل فقط داخل بلوك ```python بدون أي كلام إضافي.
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


def sanitize_url(raw_u):
    """منع تشوه الروابط بأقواس Markdown المربعة [https://...](https://...) نهائياً"""
    s = str(raw_u).strip()
    m = re.search(r"https?://[^\s\]\)\"'>]+", s)
    return m.group(0) if m else s


def run_ruff_linter(script_name):
    print(f"🔍 [Maestro /diagnose] Running Ruff linter on {script_name}...")
    subprocess.run(["ruff", "check", "--fix", script_name], check=False)


def auto_install_missing_module_if_needed(error_log):
    """إذا ظهر خطأ ModuleNotFoundError يقوم بتثبيت المكتبة المفقودة فوراً"""
    m = re.search(r"ModuleNotFoundError:\s*No module named ['\"]([^'\"]+)['\"]", error_log)
    if not m:
        return False
    missing_mod = m.group(1).split(".")[0]
    pkg_to_install = PACKAGE_IMPORT_MAP.get(missing_mod, missing_mod)
    print(f"📦 [Maestro /fortify] Auto-installing missing package '{pkg_to_install}' for module '{missing_mod}'...")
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
        ("https://" + "[models.inference.ai.azure.com/chat/completions](https://models.inference.ai.azure.com/chat/completions)", "gpt-4o", True),
        ("https://" + "models.github.ai/inference/chat/completions", "openai/gpt-4o", True),
        ("https://" + "text.pollinations.ai/openai", "openai", False)
    ]

    for raw_ep, model_name, needs_auth in endpoints:
        ep = sanitize_url(raw_ep)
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
            if r.status_code == 200:
                reply = r.json()["choices"][0]["message"]["content"]
                m_code = re.search(r"```(?:python)?\s*(.*?)```", reply, flags=re.DOTALL)
                new_code = m_code.group(1).strip() if m_code else reply.strip()
                if "def main(" in new_code and len(new_code) > 600:
                    with open(script_name, "w", encoding="utf-8") as f:
                        f.write(new_code + "\n")
                    print(f"🛠️ [Maestro /refine] Successfully healed {script_name} via {model_name}!")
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
