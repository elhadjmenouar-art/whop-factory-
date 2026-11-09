import os
import re
import sys
import subprocess
import requests

SYSTEM_CONSTITUTION_PROMPT = """
أنت مهندس أتمتة خبير في Python و FFmpeg و yt-dlp على Ubuntu 24.04.
مهمتك إصلاح الخطأ البرمجي في السكريبت المرفق مع الالتزام الصارم بهذه القواعد التي لا يجوز كسرها أبداً:
1. ممنوع تحميل مقاطع YouTube Shorts (/shorts/) لأنها تحتوي على ترجمة مدمجة تسبب تكرار الكتابة مرتين.
2. ممنوع تقطيع الفيديو في حلقة بنفس الاسم الثابت (seg.mp4) لتجنب تجميد الصورة.
3. يجب أن يملأ الفيديو الشاشة العمودية بالكامل (1080x1920) وأن تظل بوابة الفحص verify_video_not_frozen_qa_gate مفعلة.
أعد كتابة ملف البايثون المصحح بالكامل فقط داخل بلوك كود ```python بدون أي شرح إضافي.
"""


def run_linter_and_auto_fix(script_name):
    print(f"🔍 [Ruff Linter] Checking & auto-fixing syntax/imports in {script_name}...")
    subprocess.run(["ruff", "check", "--fix", script_name], check=False)


def heal_script_with_ai(script_name, error_log):
    gh_token = os.environ.get("GITHUB_TOKEN", "").strip()
    if not gh_token:
        return False

    with open(script_name, "r", encoding="utf-8") as f:
        current_code = f.read()

    prompt = f"{SYSTEM_CONSTITUTION_PROMPT}\n\n=== FILE: {script_name} ===\n{current_code}\n\n=== ERROR TRACEBACK ===\n{error_log[-3500:]}"

    for ep, m_id in [
        ("[https://models.inference.ai.azure.com/chat/completions](https://models.inference.ai.azure.com/chat/completions)", "gpt-4o"),
        ("[https://models.github.ai/inference/chat/completions](https://models.github.ai/inference/chat/completions)", "openai/gpt-4o")
    ]:
        try:
            r = requests.post(
                ep,
                headers={"Authorization": f"Bearer {gh_token}", "Content-Type": "application/json"},
                json={"model": m_id, "messages": [{"role": "user", "content": prompt}], "temperature": 0.1},
                timeout=45
            )
            if r.status_code == 200:
                reply = r.json()["choices"][0]["message"]["content"]
                m_code = re.search(r"```(?:python)?\s*(.*?)```", reply, flags=re.DOTALL)
                new_code = m_code.group(1).strip() if m_code else reply.strip()
                if "def main(" in new_code and len(new_code) > 500:
                    with open(script_name, "w", encoding="utf-8") as f:
                        f.write(new_code + "\n")
                    print(f"🛠️ [AI Self-Healer] Patched {script_name} using {m_id}!")
                    return True
        except Exception as e:
            print(f"   -> Healer API note: {e}")
    return False


def main():
    if len(sys.argv) < 2:
        sys.exit(1)
    target_script = sys.argv[1]

    for attempt in range(1, 3):
        run_linter_and_auto_fix(target_script)
        print(f"🚀 [Runner] Executing {target_script} (Attempt {attempt}/2)...")
        proc = subprocess.run(
            ["python3", "-u", target_script],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
        )
        print(proc.stdout)
        if proc.returncode == 0:
            sys.exit(0)

        print(f"⚠️ [Runner] {target_script} failed with exit code {proc.returncode}.")
        if attempt == 1:
            if not heal_script_with_ai(target_script, proc.stdout):
                break

    sys.exit(1)


if __name__ == "__main__":
    main()
