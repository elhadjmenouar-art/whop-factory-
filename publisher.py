from datetime import datetime, timezone
import glob
import json
import os
import re
import sys

import requests

OUTPUT_DIR = "Ready_To_Publish"
HISTORY_DIR = "Published_History"
HISTORY_LOG = os.path.join(HISTORY_DIR, "published_log.json")

os.makedirs(HISTORY_DIR, exist_ok=True)


def sanitize_yt_text(text, max_len):
    s = str(text or "").replace("<", "").replace(">", "").strip()
    return s[:max_len].strip()


def build_yt_tags(hashtags_list):
    tags = []
    total_len = 0
    for raw in hashtags_list or []:
        t = re.sub(r"[^a-zA-Z0-9\s_-]", "", str(raw).lstrip("#")).strip()
        if not t or t.lower() in {x.lower() for x in tags}:
            continue
        if len(tags) >= 15 or (total_len + len(t) + 2) > 450:
            break
        tags.append(t)
        total_len += len(t) + 2
    return tags


def load_history():
    if os.path.exists(HISTORY_LOG):
        try:
            with open(HISTORY_LOG, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, list):
                return data
        except Exception:
            pass
    return []


def save_history(records):
    with open(HISTORY_LOG, "w", encoding="utf-8") as f:
        json.dump(records[-200:], f, ensure_ascii=False, indent=2)


# ==============================================================================
# YOUTUBE DATA API v3 (Pure Requests — Fast, Zero Extra Dependency Conflicts)
# ==============================================================================


def get_youtube_access_token():
    client_id = os.environ.get("YT_CLIENT_ID", "").strip()
    client_secret = os.environ.get("YT_CLIENT_SECRET", "").strip()
    refresh_token = os.environ.get("YT_REFRESH_TOKEN", "").strip()
    if not (client_id and client_secret and refresh_token):
        return None

    r = requests.post(
        "https://oauth2.googleapis.com/token",
        data={
            "client_id": client_id,
            "client_secret": client_secret,
            "refresh_token": refresh_token,
            "grant_type": "refresh_token",
        },
        timeout=25,
    )
    if r.status_code != 200:
        print(f"❌ [YouTube OAuth] Token refresh failed ({r.status_code}): {r.text[:250]}")
        return None
    return r.json().get("access_token")


def upload_to_youtube(access_token, video_path, meta, privacy_status="private"):
    file_size = os.path.getsize(video_path)
    title = sanitize_yt_text(meta.get("youtube_title") or meta.get("campaign_name") or "Short Clip #shorts", 98)
    description = sanitize_yt_text(meta.get("youtube_description") or "", 4900)
    tags = build_yt_tags(meta.get("required_hashtags", []))
    category_id = "20" if meta.get("active_mode") == "gaming_visual" else "22"

    body = {
        "snippet": {
            "title": title,
            "description": description,
            "tags": tags,
            "categoryId": category_id,
        },
        "status": {
            "privacyStatus": privacy_status,
            "selfDeclaredMadeForKids": False,
        },
    }

    init_resp = requests.post(
        "https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status",
        headers={
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json; charset=UTF-8",
            "X-Upload-Content-Length": str(file_size),
            "X-Upload-Content-Type": "video/mp4",
        },
        json=body,
        timeout=30,
    )
    if init_resp.status_code not in (200, 201) or "Location" not in init_resp.headers:
        print(f"❌ [YouTube Upload Init] Failed ({init_resp.status_code}): {init_resp.text[:300]}")
        return None

    upload_url = init_resp.headers["Location"]
    with open(video_path, "rb") as vf:
        up_resp = requests.put(
            upload_url,
            headers={
                "Authorization": f"Bearer {access_token}",
                "Content-Type": "video/mp4",
                "Content-Length": str(file_size),
            },
            data=vf,
            timeout=300,
        )

    if up_resp.status_code not in (200, 201):
        print(f"❌ [YouTube Upload Binary] Failed ({up_resp.status_code}): {up_resp.text[:300]}")
        return None

    vid_id = up_resp.json().get("id")
    if not vid_id:
        return None

    print(f"✅ [YouTube Uploaded] Video ID={vid_id} | Privacy={privacy_status.upper()} | Studio=https://studio.youtube.com/video/{vid_id}/edit")

    comment_text = str(meta.get("pinned_comment_bait") or "").strip()
    if comment_text and privacy_status in ("public", "unlisted"):
        try:
            c_resp = requests.post(
                "https://www.googleapis.com/youtube/v3/commentThreads?part=snippet",
                headers={
                    "Authorization": f"Bearer {access_token}",
                    "Content-Type": "application/json; charset=UTF-8",
                },
                json={
                    "snippet": {
                        "videoId": vid_id,
                        "topLevelComment": {"snippet": {"textOriginal": comment_text}},
                    }
                },
                timeout=20,
            )
            if c_resp.status_code in (200, 201):
                print("   💬 Posted first interactive comment automatically.")
            else:
                print(f"   ℹ️ First comment skipped ({c_resp.status_code}).")
        except Exception as exc:
            print(f"   ℹ️ First comment note: {exc}")
    elif privacy_status == "private":
        print("   ⏸️ Pause mode (PRIVATE): Ready in YouTube Studio app for your publishing window.")

    return {
        "video_id": vid_id,
        "shorts_url": f"https://youtube.com/shorts/{vid_id}",
        "studio_url": f"https://studio.youtube.com/video/{vid_id}/edit",
        "privacy": privacy_status,
    }


# ==============================================================================
# TIKTOK OFFICIAL CONTENT POSTING API v2 (Inbox / Drafts Pause Mode — Optional)
# ==============================================================================


def get_tiktok_access_token():
    direct_tok = os.environ.get("TIKTOK_ACCESS_TOKEN", "").strip()
    client_key = os.environ.get("TIKTOK_CLIENT_KEY", "").strip()
    client_secret = os.environ.get("TIKTOK_CLIENT_SECRET", "").strip()
    refresh_token = os.environ.get("TIKTOK_REFRESH_TOKEN", "").strip()

    if client_key and client_secret and refresh_token:
        try:
            r = requests.post(
                "https://open.tiktokapis.com/v2/oauth/token/",
                headers={"Content-Type": "application/x-www-form-urlencoded"},
                data={
                    "client_key": client_key,
                    "client_secret": client_secret,
                    "grant_type": "refresh_token",
                    "refresh_token": refresh_token,
                },
                timeout=25,
            )
            if r.status_code == 200 and r.json().get("access_token"):
                return r.json()["access_token"]
        except Exception as exc:
            print(f"⚠️ [TikTok OAuth] Refresh note: {exc}")

    return direct_tok or None


def upload_to_tiktok_drafts(access_token, video_path):
    file_size = os.path.getsize(video_path)
    if file_size <= 64 * 1024 * 1024:
        chunk_size = file_size
        total_chunks = 1
    else:
        chunk_size = 10 * 1024 * 1024
        total_chunks = max(1, file_size // chunk_size)

    init_resp = requests.post(
        "https://open.tiktokapis.com/v2/post/publish/inbox/video/init/",
        headers={
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json; charset=UTF-8",
        },
        json={
            "source_info": {
                "source": "FILE_UPLOAD",
                "video_size": file_size,
                "chunk_size": chunk_size,
                "total_chunk_count": total_chunks,
            }
        },
        timeout=30,
    )
    if init_resp.status_code != 200:
        print(f"❌ [TikTok Draft Init] Failed ({init_resp.status_code}): {init_resp.text[:250]}")
        return None

    data = init_resp.json().get("data") or {}
    upload_url = data.get("upload_url")
    publish_id = data.get("publish_id")
    if not upload_url:
        print(f"❌ [TikTok Draft Init] Missing upload_url: {init_resp.text[:250]}")
        return None

    with open(video_path, "rb") as vf:
        for i in range(total_chunks):
            start = i * chunk_size
            end = (file_size - 1) if i == total_chunks - 1 else (start + chunk_size - 1)
            length = end - start + 1
            chunk_bytes = vf.read(length)
            put_resp = requests.put(
                upload_url,
                headers={
                    "Content-Type": "video/mp4",
                    "Content-Length": str(length),
                    "Content-Range": f"bytes {start}-{end}/{file_size}",
                },
                data=chunk_bytes,
                timeout=180,
            )
            if put_resp.status_code not in (200, 201, 206):
                print(f"❌ [TikTok Draft Upload] Chunk {i + 1}/{total_chunks} failed ({put_resp.status_code}).")
                return None

    print(f"✅ [TikTok Draft Ready] Sent to TikTok Inbox/Drafts (publish_id={publish_id}).")
    return {"publish_id": publish_id, "mode": "draft_inbox"}


def cleanup_queue_entry(meta_fp, meta):
    for key in ("video_file", "promo_kit_file"):
        fn = meta.get(key)
        if fn:
            fp = os.path.join(OUTPUT_DIR, fn)
            if os.path.exists(fp):
                try:
                    os.remove(fp)
                except Exception:
                    pass
    if os.path.exists(meta_fp):
        try:
            os.remove(meta_fp)
        except Exception:
            pass


def main():
    print("🚀 [Stage 4] Automated Queue Publisher (Pause/Draft Mode)...")
    if os.environ.get("PAUSE_PIPELINE", "false").lower() == "true":
        print("⏸️ [Paused] PAUSE_PIPELINE is enabled. Exiting cleanly.")
        sys.exit(0)

    meta_files = sorted(glob.glob(os.path.join(OUTPUT_DIR, "*_meta.json")), key=os.path.getmtime)
    if not meta_files:
        print("⏸️ [Queue Empty] No finished videos waiting in Ready_To_Publish/.")
        sys.exit(0)

    yt_token = get_youtube_access_token()
    tt_token = get_tiktok_access_token()
    if not yt_token and not tt_token:
        print("⏸️ [Standby] No YouTube or TikTok API secrets configured yet. Videos remain safely queued.")
        sys.exit(0)

    privacy_status = os.environ.get("YT_PRIVACY_STATUS", "private").strip().lower()
    if privacy_status not in ("private", "unlisted", "public"):
        privacy_status = "private"

    history = load_history()
    already_uploaded = {rec.get("video_file") for rec in history if rec.get("video_file")}
    processed_count = 0

    for meta_fp in meta_files[:2]:
        try:
            with open(meta_fp, "r", encoding="utf-8") as f:
                meta = json.load(f)
        except Exception as exc:
            print(f"⚠️ Could not read '{meta_fp}': {exc}")
            continue

        video_fn = meta.get("video_file", "")
        video_path = os.path.join(OUTPUT_DIR, video_fn)
        if not video_fn or not os.path.exists(video_path):
            print(f"⚠️ Missing video file for '{meta_fp}' -> cleaning orphan metadata.")
            cleanup_queue_entry(meta_fp, meta)
            continue

        if video_fn in already_uploaded:
            print(f"⏭️ Skipping already uploaded video '{video_fn}' and removing from queue.")
            cleanup_queue_entry(meta_fp, meta)
            continue

        targets = [p.lower() for p in (meta.get("target_platforms") or ["youtube", "tiktok"])]
        print(f"\n📤 Processing queued video: {video_fn} | Campaign: {meta.get('campaign_name')}")

        yt_res = None
        tt_res = None

        if yt_token and ("youtube" in targets or not targets):
            yt_res = upload_to_youtube(yt_token, video_path, meta, privacy_status=privacy_status)

        if tt_token and ("tiktok" in targets):
            tt_res = upload_to_tiktok_drafts(tt_token, video_path)

        if yt_res or tt_res:
            record = {
                "uploaded_at_utc": datetime.now(timezone.utc).isoformat(),
                "video_file": video_fn,
                "campaign_name": meta.get("campaign_name", ""),
                "payout_rate": meta.get("payout_rate", ""),
                "youtube": yt_res,
                "tiktok": tt_res,
                "youtube_title": meta.get("youtube_title", ""),
                "tiktok_caption": meta.get("tiktok_caption", ""),
                "pinned_comment_bait": meta.get("pinned_comment_bait", ""),
            }
            history.append(record)
            save_history(history)
            cleanup_queue_entry(meta_fp, meta)
            processed_count += 1
        else:
            print(f"⚠️ Upload did not succeed for '{video_fn}' — keeping video safely in Ready_To_Publish/ for retry.")

    print(f"\n✅ STAGE 4 COMPLETE: Uploaded {processed_count} video(s) into pause/draft mode.")


if __name__ == "__main__":
    main()
