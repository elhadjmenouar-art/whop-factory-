import re
import subprocess
import sys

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
    "scenedetect": "scenedetect[opencv]",
    "PIL": "Pillow",
    "numpy": "numpy",
    "requests": "requests[socks]",
    "pypdf": "pypdf",
    "imagehash": "imagehash",
    "librosa": "librosa",
    "soundfile": "soundfile",
}


def run_ruff_linter(script_name):
    """يفحص أخطاء الصياغة القاتلة فقط دون تعديل الكود أو إغراق السجل بتحذيرات التنسيق."""
    print(f"🔍 [Syntax Check] Checking {script_name}...", flush=True)
    try:
        subprocess.run(
            ["ruff", "check", "--select", "E9,F63,F7,F82", script_name],
            check=False,
        )
    except FileNotFoundError:
        pass


def auto_install_missing_module(error_log):
    m = re.search(r"ModuleNotFoundError:\s*No module named ['\"]([^'\"]+)['\"]", error_log)
    if not m:
        return False
    missing_mod = m.group(1).split(".")[0]
    pkg = PACKAGE_IMPORT_MAP.get(missing_mod, missing_mod)
    print(f"📦 [Auto-Installer] Installing missing package '{pkg}'...", flush=True)
    res = subprocess.run(["pip", "install", "-U", pkg], check=False)
    return res.returncode == 0


def run_script_live(target_script):
    """يشغّل السكربت ويطبع المخرجات سطراً بسطر فوراً دون حجزها في الذاكرة."""
    proc = subprocess.Popen(
        ["python3", "-u", target_script],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
    )
    tail_lines = []
    if proc.stdout is not None:
        for line in proc.stdout:
            print(line, end="", flush=True)
            tail_lines.append(line)
            if len(tail_lines) > 250:
                tail_lines.pop(0)
    rc = proc.wait()
    return rc, "".join(tail_lines)


def main():
    if len(sys.argv) < 2:
        print("Usage: python3 self_healer.py <script.py>")
        sys.exit(1)

    target_script = sys.argv[1]
    for attempt in range(1, 3):
        run_ruff_linter(target_script)
        print(f"🚀 [Runner] Executing {target_script} (Attempt {attempt}/2)...", flush=True)
        rc, recent_log = run_script_live(target_script)
        if rc == 0:
            sys.exit(0)

        print(f"⚠️ [Runner] {target_script} exited with code {rc}.", flush=True)
        if auto_install_missing_module(recent_log):
            continue
        sys.exit(rc if rc > 0 else 1)

    sys.exit(1)


if __name__ == "__main__":
    main()
