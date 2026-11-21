import re
import sys
import subprocess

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
    "requests": "requests[socks]"
}


def run_ruff_linter(script_name):
    print(f"🔍 [Maestro /diagnose] Running Ruff syntax check on {script_name}...")
    subprocess.run(["ruff", "check", "--fix", script_name], check=False)


def auto_install_missing_module_if_needed(error_log):
    m = re.search(r"ModuleNotFoundError:\s*No module named ['\"]([^'\"]+)['\"]", error_log)
    if not m:
        return False
    missing_mod = m.group(1).split(".")[0]
    pkg_to_install = PACKAGE_IMPORT_MAP.get(missing_mod, missing_mod)
    print(f"📦 [Maestro /fortify] Auto-installing missing package '{pkg_to_install}' for '{missing_mod}'...")
    res = subprocess.run(["pip", "install", "-U", pkg_to_install], check=False)
    return res.returncode == 0


def main():
    if len(sys.argv) < 2:
        print("Usage: python3 self_healer.py <script.py>")
        sys.exit(1)

    target_script = sys.argv[1]
    for attempt in range(1, 3):
        run_ruff_linter(target_script)
        print(f"🚀 [Maestro Runner] Executing {target_script} (Attempt {attempt}/2)...")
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
        break

    sys.exit(1)


if __name__ == "__main__":
    main()
