def download_gdrive_file(file_id, file_name, target_dir, expected_kind="unknown"):
    safe_name = re.sub(r"[^a-zA-Z0-9._-]", "_", file_name).strip("_") or f"{file_id}"
    has_known_ext = bool(
        DOC_EXT_RE.search(safe_name)
        or VIDEO_EXT_RE.search(safe_name)
        or IMAGE_EXT_RE.search(safe_name)
        or AUDIO_EXT_RE.search(safe_name)
        or ARCHIVE_EXT_RE.search(safe_name)
    )
    if expected_kind == "video" and not has_known_ext:
        safe_name += ".mp4"
    out_path = os.path.join(target_dir, f"{file_id[:8]}_{safe_name}")

    def _valid_file(p):
        if not p or not os.path.exists(p) or os.path.getsize(p) < 25:
            return False
        if expected_kind == "video":
            return get_duration(p) >= 2.0
        return True

    try:
        res = gdown.download(id=file_id, output=out_path, quiet=True)
        if _valid_file(res):
            return res
    except Exception as exc:
        print(f"   -> gdown note ({file_id}): {exc}")

    dl_u = build_safe_url(["drive", "usercontent", "google", "com"], ["download"]) + f"?id={file_id}&export=download&confirm=t"
    try:
        with requests.get(dl_u, headers={"User-Agent": BROWSER_UA}, stream=True, timeout=180) as r:
            ctype = (r.headers.get("content-type") or "").lower()
            if r.status_code == 200 and "text/html" not in ctype:
                with open(out_path, "wb") as f:
                    for chunk in r.iter_content(chunk_size=1048576):
                        if chunk:
                            f.write(chunk)
                if _valid_file(out_path):
                    return out_path
    except Exception:
        pass
    return None
