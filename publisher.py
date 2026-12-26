from datetime import datetime, timezone
import glob
import json
import os
import re
import sys

import requests

import qa_utils

OUTPUT_DIR = "Ready_To_Publish"
HISTORY_DIR = "Published_History"
HISTORY_LOG = os.path.join(HISTORY_DIR, "published_log.json")

os.makedirs(HISTORY_DIR, exist_ok=True)

MAX_DRAFTS_PER_RUN = int(os.environ.get("MAX_DRAFTS_PER_RUN", "2"))
BRIDGE_RETENTION_DAYS = int(os.environ.get("BRIDGE_RETENTION_DAYS", "7"))
TIKTOK_SAFE_CAPTION_LIMIT = 148
YOUTUBE_TITLE_LIMIT = 98
YOUTUBE_DESC_LIMIT = 4900

BROWSER_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
)

DISCOVERY_PROMO_SERVICES = {"pinterest", "threads", "bluesky", "twitter", "x", "facebook"}

EXTERNAL_PROMO_FORBIDDEN_SIGNALS = (
    "organic only",
    "organic traffic only",
    "organic feed only",
    "no external traffic",
    "no external promotion",
    "no cross-posting",
    "no crossposting",
    "no reposting",
    "no reposts",
    "do not repost",
    "in-app views only",
    "fyp views only",
)

T1_AUDIENCE_SIGNALS = (
    "t1 required",
    "t1 audience",
    "tier 1",
    "tier-1",
    "us, uk",
    "us/uk",
    "us audience",
    "western audience",
    "north america",
)

GENERIC_COMMENT_MARKERS = (
    "what do you think about this",
    "drop your take below",
    "vous en pensez quoi",
    "donnez votre avis",
)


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
        json.dump(records[-250:], f, ensure_ascii=False, indent=2)


def read_text_file_safe(path):
    if not path or not os.path.exists(path):
        return ""
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            return f.read()
    except Exception:
        return ""


def sanitize_yt_text(text, max_len):
    s = str(text or "").replace("<", "").replace(">", "").strip()
    return s[:max_len].strip()


def trim_at_word_boundary(text, max_len):
    s = re.sub(r"\s+", " ", str(text or "").strip())
    if len(s) <= max_len:
        return s
    cut = s[: max_len + 1].rsplit(" ", 1)[0].strip()
    cut = re.sub(r"[\-–—,:;]+$", "", cut).strip()
    return cut if cut else s[:max_len].strip()


def extract_promo_kit_details(promo_text):
    details = {
        "audience_rule": "WORLDWIDE / OPEN",
        "owner_rules": "",
        "hook": "",
        "transcript": "",
    }
    if not promo_text:
        return details

    for ln in promo_text.splitlines():
        if "AUDIENCE RULE" in ln and ":" in ln:
            details["audience_rule"] = ln.split(":", 1)[1].strip()
        elif "OWNER RULES" in ln and ":" in ln:
            details["owner_rules"] = ln.split(":", 1)[1].strip()
        elif "HOOK / ANGLE" in ln and ":" in ln:
            details["hook"] = ln.split(":", 1)[1].strip()

    marker = "=== 📝 VERIFIED TRANSCRIPT ==="
    if marker in promo_text:
        details["transcript"] = promo_text.split(marker, 1)[1].strip()[:1200]

    return details


def detect_language_from_meta(meta, transcript=""):
    blob = " ".join(
        [
            str(meta.get("youtube_title") or ""),
            str(meta.get("tiktok_caption") or ""),
            str(transcript or ""),
        ]
    ).lower()
    fr_hits = sum(
        1 for w in (" le ", " la ", " les ", " des ", " vous ", " dans ", " est ", " avec ", " pour ")
        if w in f" {blob} "
    )
    return "fr" if fr_hits >= 3 else "en"


def build_auto_engagement_trigger(meta, lang="en"):
    """يولّد سؤال تصويت/جدل قصير يتكيّف مع نوع الحملة لتحفيز التعليقات تلقائياً دون تدخل بشري."""
    existing = str(meta.get("pinned_comment_bait") or "").strip()
    archetype = str(meta.get("archetype") or "").upper()
    active_mode = str(meta.get("active_mode") or "").lower()
    is_generic = (not existing) or any(m in existing.lower() for m in GENERIC_COMMENT_MARKERS)

    if lang == "fr":
        by_type = {
            "GAMING_STREAMER": "Notez ce move sur 10 — chance pure ou vrai talent ? 👇",
            "PODCAST_INTERVIEW": "D'accord ou pas d'accord ? Tapez 1 (Oui) ou 2 (Non) 👇",
            "APP_PRODUCT_DEMO": "Vous l'utiliseriez au quotidien ? Notez sur 10 👇",
            "SPORTS_ACTION": "Action de l'année ou coup de chance ? Notez sur 10 👇",
            "COMEDY_CLIPS_REACTION": "Qui a ri avant la fin ? Notez sur 10 😂👇",
            "MUSIC_AUDIO_PROMO": "Vous lui mettez combien sur 10 ? 🔥👇",
        }
        fallback = "Votre note sur 10 pour ce moment ? 👇"
    else:
        by_type = {
            "GAMING_STREAMER": "Rate this play 1–10 — pure skill or pure luck? 👇",
            "PODCAST_INTERVIEW": "Agree or disagree? Drop 1 (Yes) or 2 (No) 👇",
            "APP_PRODUCT_DEMO": "Would you actually use this? Rate it 1–10 👇",
            "SPORTS_ACTION": "Insane skill or pure luck? Rate it 1–10 👇",
            "COMEDY_CLIPS_REACTION": "Did you expect that ending? Rate it 1–10 😂👇",
            "MUSIC_AUDIO_PROMO": "Be honest — 1 to 10, how hard does this hit? 🔥👇",
        }
        fallback = "Rate this moment 1–10 👇"

    if not is_generic:
        return existing
    if archetype in by_type:
        return by_type[archetype]
    if active_mode == "gaming_visual":
        return by_type["GAMING_STREAMER"]
    if active_mode == "product_demo":
        return by_type["APP_PRODUCT_DEMO"]
    return fallback


def analyze_campaign_promo_compliance(meta, promo_details):
    combined = " ".join(
        [
            str(meta.get("campaign_name") or ""),
            str(promo_details.get("audience_rule") or ""),
            str(promo_details.get("owner_rules") or ""),
            str(meta.get("owner_rules") or ""),
            str(meta.get("youtube_description") or ""),
        ]
    ).lower()

    is_t1 = any(sig in combined for sig in T1_AUDIENCE_SIGNALS)
    external_restricted = any(sig in combined for sig in EXTERNAL_PROMO_FORBIDDEN_SIGNALS)
    lang = detect_language_from_meta(meta, promo_details.get("transcript", ""))
    engagement_prompt = build_auto_engagement_trigger(meta, lang=lang)

    return {
        "language": lang,
        "t1_required": is_t1,
        "external_promo_allowed": not external_restricted,
        "engagement_prompt": engagement_prompt,
    }


def build_auto_promoted_youtube_description(raw_desc, engagement_prompt, required_hashtags=None):
    base = sanitize_yt_text(raw_desc or "", YOUTUBE_DESC_LIMIT - 220)
    parts = [base] if base else []

    if engagement_prompt and engagement_prompt.lower() not in base.lower():
        parts.append(engagement_prompt)

    extra_tags = []
    low_joined = "\n".join(parts).lower()
    for tg in list(required_hashtags or []) + ["#shorts"]:
        t = str(tg).strip()
        if not t:
            continue
        if not t.startswith("#"):
            t = "#" + t
        if t.lower() not in low_joined and t.lower() not in {x.lower() for x in extra_tags}:
            extra_tags.append(t)

    if extra_tags:
        parts.append(" ".join(extra_tags[:8]))

    return sanitize_yt_text("\n\n".join(parts), YOUTUBE_DESC_LIMIT)


def build_safe_tiktok_caption(raw_caption, required_hashtags=None, engagement_prompt="", max_len=TIKTOK_SAFE_CAPTION_LIMIT):
    raw = re.sub(r"\s+", " ", str(raw_caption or "").strip())
    if not raw:
        raw = engagement_prompt or "#fyp #viral"

    mentions = []
    tags = []
    body_words = []

    for tok in raw.split():
        if tok.startswith("@") and len(tok) > 1:
            if tok.lower() not in {m.lower() for m in mentions}:
                mentions.append(tok)
        elif tok.startswith("#") and len(tok) > 1:
            if tok.lower() not in {t.lower() for t in tags}:
                tags.append(tok)
        else:
            body_words.append(tok)

    merged_tags = []
    for t in list(required_hashtags or []) + tags:
        ts = str(t).strip()
        if not ts:
            continue
        if not ts.startswith("#"):
            ts = "#" + ts
        if ts.lower() not in {x.lower() for x in merged_tags}:
            merged_tags.append(ts)

    generic_tags = {"#fyp", "#viral", "#shorts", "#reels", "#clips", "#foryou"}
    ordered_tags = [t for t in merged_tags if t.lower() not in generic_tags] + [t for t in merged_tags if t.lower() in generic_tags]

    reserved_tokens = list(mentions[:3])
    for tg in ordered_tags:
        candidate = " ".join(reserved_tokens + [tg])
        if len(candidate) <= max_len - 24:
            reserved_tokens.append(tg)
        elif tg.lower() in ("#ad", "#sponsored") and len(candidate) <= max_len:
            reserved_tokens.insert(0, tg)

    tail = " ".join(reserved_tokens).strip()
    body_text = " ".join(body_words).strip()

    if engagement_prompt and "?" not in body_text and len(body_text) + len(engagement_prompt) + len(tail) + 3 <= max_len:
        body_text = f"{body_text} — {engagement_prompt}" if body_text else engagement_prompt

    if not tail:
        return trim_at_word_boundary(body_text or raw, max_len)

    avail_for_body = max_len - len(tail) - 1
    if avail_for_body < 12:
        return trim_at_word_boundary(tail, max_len)

    trimmed_body = trim_at_word_boundary(body_text, avail_for_body)
    return f"{trimmed_body} {tail}".strip() if trimmed_body else tail


def build_discovery_channel_caption(meta, engagement_prompt, max_len=240):
    title = str(meta.get("youtube_title") or meta.get("campaign_name") or "").strip()
    tags = " ".join((meta.get("required_hashtags") or [])[:4])
    raw = f"{title}\n{engagement_prompt}\n{tags}".strip()
    return trim_at_word_boundary(raw, max_len)


# ==============================================================================
# GITHUB PUBLIC RELEASE BRIDGE + AUTO-CLEANUP + DIRECT MP4 (ftyp) VERIFICATION
# ==============================================================================


def _verify_mp4_url(url, provider_name):
    """يتحقق أن الرابط يرجع ملف MP4 حقيقياً (بصمة ftyp وليس صفحة HTML) وبنوع content-type صالح لـ Buffer."""
    if not url or not url.startswith("http"):
        return False
    try:
        with requests.get(
            url,
            headers={"User-Agent": BROWSER_UA, "Range": "bytes=0-127"},
            stream=True,
            allow_redirects=True,
            timeout=25,
        ) as r:
            ctype = (r.headers.get("content-type") or "").lower()
            clen = r.headers.get("content-length") or "?"
            if r.status_code not in (200, 206):
                print(f"   ⚠️ [{provider_name}] Verify HTTP {r.status_code} (ctype={ctype})")
                return False
            if "text/html" in ctype or "application/json" in ctype:
                print(f"   ⚠️ [{provider_name}] Rejected non-video Content-Type: {ctype}")
                return False

            head_bytes = b""
            for chunk in r.iter_content(chunk_size=128):
                if chunk:
                    head_bytes += chunk
                    if len(head_bytes) >= 64:
                        break

            is_real_mp4 = b"ftyp" in head_bytes[:48]
            if not is_real_mp4:
                print(f"   ⚠️ [{provider_name}] Rejected: URL did not return MP4 header bytes (ctype={ctype}).")
                return False

            print(f"   ✅ [{provider_name}] Verified durable MP4 stream (ctype={ctype}, len={clen}): {url}")
            return True
    except Exception as exc:
        print(f"   ⚠️ [{provider_name}] Verify exception: {exc}")
        return False


def cleanup_old_github_bridge_releases(repo_slug, token, max_age_days=BRIDGE_RETENTION_DAYS):
    """يحذف تلقائياً الإصدارات القديمة (الأقدم من 7 أيام) والوسوم المرتبطة بها من مستودع الجسر العام."""
    if not repo_slug or not token:
        return
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "whop-factory-publisher/1.0",
    }
    try:
        r = requests.get(f"https://api.github.com/repos/{repo_slug}/releases?per_page=40", headers=headers, timeout=25)
        if r.status_code != 200:
            return
        now_dt = datetime.now(timezone.utc)
        deleted_cnt = 0
        for rel in r.json() or []:
            tag = str(rel.get("tag_name") or "")
            if not tag.startswith("vid-"):
                continue
            created_str = str(rel.get("created_at") or "")
            if not created_str:
                continue
            created_dt = datetime.fromisoformat(created_str.replace("Z", "+00:00"))
            age_days = (now_dt - created_dt).total_seconds() / 86400.0
            if age_days > max_age_days:
                rel_id = rel.get("id")
                if rel_id:
                    requests.delete(f"https://api.github.com/repos/{repo_slug}/releases/{rel_id}", headers=headers, timeout=20)
                requests.delete(f"https://api.github.com/repos/{repo_slug}/git/refs/tags/{tag}", headers=headers, timeout=20)
                deleted_cnt += 1
        if deleted_cnt:
            print(f"🧹 [GitHub Bridge Cleanup] Pruned {deleted_cnt} old video release(s) older than {max_age_days} days.")
    except Exception as exc:
        print(f"   ⚠️ [GitHub Bridge Cleanup] Note: {exc}")


def _stage_via_github_release_bridge(video_path, fname):
    """يرفع الفيديو إلى قسم Releases في مستودع GitHub العام كجسر CDN دائم وسريع ومضمون 100% لـ Buffer."""
    token = os.environ.get("MEDIA_BRIDGE_TOKEN", "").strip()
    repo_slug = os.environ.get("MEDIA_BRIDGE_REPO", "").strip()
    if not token or not repo_slug or "/" not in repo_slug:
        print("   ⚠️ [GitHub Bridge] MEDIA_BRIDGE_TOKEN or MEDIA_BRIDGE_REPO secret is missing.")
        return None

    cleanup_old_github_bridge_releases(repo_slug, token, max_age_days=BRIDGE_RETENTION_DAYS)

    api_headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "whop-factory-publisher/1.0",
    }

    safe_fn = re.sub(r"[^a-zA-Z0-9._-]", "_", fname)
    tag_name = f"vid-{datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')}-{os.getpid()}"

    rel_payload = {
        "tag_name": tag_name,
        "name": f"Media Stage {safe_fn}",
        "body": "Automated durable video staging asset for Buffer publishing.",
        "draft": False,
        "prerelease": False,
    }
    r_rel = requests.post(
        f"https://api.github.com/repos/{repo_slug}/releases",
        headers=api_headers,
        json=rel_payload,
        timeout=45,
    )
    if r_rel.status_code not in (200, 201):
        print(f"   ⚠️ [GitHub Bridge] Release create failed ({r_rel.status_code}): {r_rel.text[:220]}")
        return None

    rel_data = r_rel.json()
    upload_url_tmpl = str(rel_data.get("upload_url") or "")
    upload_base = upload_url_tmpl.split("{", 1)[0]
    if not upload_base:
        return None

    upload_headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "Content-Type": "video/mp4",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "whop-factory-publisher/1.0",
    }
    with open(video_path, "rb") as vf:
        r_up = requests.post(
            f"{upload_base}?name={safe_fn}",
            headers=upload_headers,
            data=vf,
            timeout=240,
        )
    if r_up.status_code not in (200, 201):
        print(f"   ⚠️ [GitHub Bridge] Asset upload failed ({r_up.status_code}): {r_up.text[:220]}")
        return None

    asset_data = r_up.json()
    dl_url = str(asset_data.get("browser_download_url") or "").strip()
    if dl_url.startswith("https://"):
        return dl_url
    return None


def _stage_via_pixeldrain(video_path, fname):
    """احتياط طويل الأمد (120 يوماً) بصلاحية مباشرة لملف الفيديو."""
    safe_fn = re.sub(r"[^a-zA-Z0-9._-]", "_", fname)
    with open(video_path, "rb") as vf:
        r = requests.put(
            f"https://pixeldrain.com/api/file/{safe_fn}",
            headers={"User-Agent": BROWSER_UA, "Content-Type": "video/mp4"},
            data=vf,
            timeout=180,
        )
    if r.status_code in (200, 201):
        try:
            fid = r.json().get("id")
            if fid:
                return f"https://pixeldrain.com/api/file/{fid}"
        except Exception:
            pass
    print(f"   ⚠️ Pixeldrain note ({r.status_code}): {(r.text or '')[:160]}")
    return None


def _stage_via_litterbox_72h(video_path, fname):
    """احتياط 72 ساعة في حال تعذر الجسر الأساسي."""
    with open(video_path, "rb") as vf:
        r = requests.post(
            "https://litterbox.catbox.moe/resources/internals/api.php",
            headers={
                "User-Agent": BROWSER_UA,
                "Origin": "https://litterbox.catbox.moe",
                "Referer": "https://litterbox.catbox.moe/",
                "Accept": "*/*",
            },
            data={"reqtype": "fileupload", "time": "72h"},
            files={"fileToUpload": (fname, vf, "video/mp4")},
            timeout=180,
        )
    cand = (r.text or "").strip()
    if r.status_code == 200 and cand.startswith("https://"):
        return cand
    print(f"   ⚠️ Litterbox 72h note ({r.status_code}): {cand[:160]}")
    return None


STAGING_PROVIDERS = [
    ("GitHub Release Bridge (Durable)", _stage_via_github_release_bridge),
    ("Pixeldrain (120d)", _stage_via_pixeldrain),
    ("Litterbox (72h)", _stage_via_litterbox_72h),
]


def iter_verified_staged_urls(video_path):
    """يولّد روابط MP4 دائمة ومفحوصة واحداً تلو الآخر حتى يقبل Buffer قراءة الفيديو بنجاح."""
    fname = os.path.basename(video_path)
    size_mb = os.path.getsize(video_path) / (1024 * 1024)
    print(f"☁️ [Durable Media Staging] Preparing long-lived MP4 URL for '{fname}' ({size_mb:.1f} MB)...")

    for prov_name, fn in STAGING_PROVIDERS:
        try:
            cand_url = fn(video_path, fname)
            if cand_url and _verify_mp4_url(cand_url, prov_name):
                yield prov_name, cand_url
        except Exception as exc:
            print(f"   ⚠️ {prov_name} exception: {exc}")


# ==============================================================================
# BUFFER GRAPHQL API CLIENT (Schema-Adaptive + Auto-Fallback Drafts Engine)
# ==============================================================================


class BufferGraphQLClient:
    def __init__(self, api_key):
        self.api_key = api_key.strip()
        self.endpoints = ["https://api.buffer.com", "https://api.buffer.com/graphql"]
        self.active_endpoint = self.endpoints[0]
        self._type_cache = {}

    def execute(self, query, variables=None):
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
            "User-Agent": "whop-factory-publisher/1.0",
        }
        payload = {"query": query}
        if variables is not None:
            payload["variables"] = variables

        last_err = ""
        for idx, ep in enumerate([self.active_endpoint] + [e for e in self.endpoints if e != self.active_endpoint]):
            try:
                r = requests.post(ep, headers=headers, json=payload, timeout=90)
                if r.status_code == 404 and idx == 0:
                    continue
                data = r.json() if r.text.strip().startswith("{") else {"raw_text": r.text[:400]}
                if r.status_code in (200, 201):
                    self.active_endpoint = ep
                    return data
                last_err = f"HTTP {r.status_code}: {str(data)[:350]}"
            except Exception as exc:
                last_err = str(exc)
        return {"errors": [{"message": last_err or "Buffer API unreachable"}]}

    def introspect_type(self, type_name):
        if not type_name:
            return None
        if type_name in self._type_cache:
            return self._type_cache[type_name]
        q = """
        query IntrospectType($name: String!) {
          __type(name: $name) {
            name
            kind
            enumValues { name }
            inputFields {
              name
              type {
                name
                kind
                ofType {
                  name
                  kind
                  ofType {
                    name
                    kind
                    ofType { name kind }
                  }
                }
              }
            }
          }
        }
        """
        res = self.execute(q, {"name": type_name})
        t_obj = (res.get("data") or {}).get("__type")
        self._type_cache[type_name] = t_obj
        return t_obj

    @staticmethod
    def _unwrap_type_name(type_ref):
        cur = type_ref
        while isinstance(cur, dict):
            if cur.get("name"):
                return cur["name"]
            cur = cur.get("ofType")
        return ""

    @staticmethod
    def _is_list_type(type_ref):
        cur = type_ref
        while isinstance(cur, dict):
            if cur.get("kind") == "LIST":
                return True
            cur = cur.get("ofType")
        return False

    def discover_channels(self):
        q_orgs = """
        query GetAccountOrgs {
          account {
            organizations {
              id
              name
            }
          }
        }
        """
        res_orgs = self.execute(q_orgs)
        orgs = ((res_orgs.get("data") or {}).get("account") or {}).get("organizations") or []

        if not orgs:
            q_alt = """
            query GetDirectChannels {
              account {
                organizations {
                  id
                  name
                  channels {
                    id
                    name
                    displayName
                    service
                  }
                }
              }
            }
            """
            res_alt = self.execute(q_alt)
            orgs_alt = ((res_alt.get("data") or {}).get("account") or {}).get("organizations") or []
            all_ch = []
            for org in orgs_alt:
                for ch in (org.get("channels") or []):
                    ch["organization_id"] = org.get("id")
                    all_ch.append(ch)
            if all_ch:
                return all_ch
            print(f"❌ [Buffer Channels] Could not list organizations: {res_orgs.get('errors') or res_orgs}")
            return []

        all_channels = []
        q_ch = """
        query GetOrgChannels($orgId: OrganizationId!) {
          channels(input: { organizationId: $orgId }) {
            id
            name
            displayName
            service
          }
        }
        """
        for org in orgs:
            org_id = org.get("id")
            if not org_id:
                continue
            r_ch = self.execute(q_ch, {"orgId": org_id})
            ch_list = (r_ch.get("data") or {}).get("channels") or []
            if not ch_list and r_ch.get("errors"):
                q_ch_str = f"""
                query {{
                  channels(input: {{ organizationId: "{org_id}" }}) {{
                    id
                    name
                    service
                  }}
                }}
                """
                r_ch = self.execute(q_ch_str)
                ch_list = (r_ch.get("data") or {}).get("channels") or []

            for ch in ch_list:
                ch["organization_id"] = org_id
                all_channels.append(ch)

        return all_channels

    def _pick_enum(self, type_name, preferred_candidates):
        t_info = self.introspect_type(type_name)
        if not t_info or not t_info.get("enumValues"):
            return preferred_candidates[0] if preferred_candidates else None
        valid = [ev["name"] for ev in t_info["enumValues"]]
        valid_low = {v.lower(): v for v in valid}
        for pref in preferred_candidates:
            if pref.lower() in valid_low:
                return valid_low[pref.lower()]
        return valid[0] if valid else None

    def _build_video_assets_payload(self, assets_type_name, video_url, title=""):
        t_assets = self.introspect_type(assets_type_name)
        if not t_assets or not t_assets.get("inputFields"):
            return {"videos": [{"url": video_url}]}

        afields = {f["name"]: f for f in t_assets["inputFields"]}
        if "videos" in afields:
            vid_type_name = self._unwrap_type_name(afields["videos"]["type"])
            t_vid = self.introspect_type(vid_type_name)
            vid_obj = {"url": video_url}
            if t_vid and t_vid.get("inputFields"):
                vfields = {f["name"] for f in t_vid["inputFields"]}
                if "url" not in vfields and "sourceUrl" in vfields:
                    vid_obj = {"sourceUrl": video_url}
                if title and "title" in vfields:
                    vid_obj["title"] = title
            return {"videos": [vid_obj] if self._is_list_type(afields["videos"]["type"]) else vid_obj}

        if "video" in afields:
            return {"video": {"url": video_url}}

        return {"videos": [{"url": video_url}]}

    def _build_metadata_payload(self, meta_type_name, service, meta, safe_yt_title, first_comment="", minimal=False):
        t_meta = self.introspect_type(meta_type_name)
        if not t_meta or not t_meta.get("inputFields"):
            if service == "youtube":
                return {"youtube": {"title": safe_yt_title}}
            return None

        mfields = {f["name"]: f for f in t_meta["inputFields"]}
        svc_key = next((k for k in mfields if k.lower() == service.lower()), None)
        if not svc_key:
            return None

        sub_type_name = self._unwrap_type_name(mfields[svc_key]["type"])
        t_sub = self.introspect_type(sub_type_name)
        if not t_sub or not t_sub.get("inputFields"):
            return {svc_key: {"title": safe_yt_title}} if service == "youtube" else None

        sfields = {f["name"]: f for f in t_sub["inputFields"]}
        sub_obj = {}

        if service == "youtube":
            if "title" in sfields:
                sub_obj["title"] = safe_yt_title
            if not minimal:
                if "categoryId" in sfields:
                    sub_obj["categoryId"] = "20" if meta.get("active_mode") == "gaming_visual" else "22"
                if "type" in sfields:
                    enum_t = self._unwrap_type_name(sfields["type"]["type"])
                    chosen = self._pick_enum(enum_t, ["short", "shorts", "video"])
                    if chosen:
                        sub_obj["type"] = chosen
                if "privacy" in sfields:
                    enum_p = self._unwrap_type_name(sfields["privacy"]["type"])
                    chosen_p = self._pick_enum(enum_p, ["public", "unlisted", "private"])
                    if chosen_p:
                        sub_obj["privacy"] = chosen_p
                if "notifySubscribers" in sfields:
                    sub_obj["notifySubscribers"] = True
                if "madeForKids" in sfields:
                    sub_obj["madeForKids"] = False
                if first_comment and "firstComment" in sfields:
                    sub_obj["firstComment"] = first_comment

        elif service == "tiktok":
            if not minimal:
                if "title" in sfields:
                    sub_obj["title"] = trim_at_word_boundary(safe_yt_title, 90)
                if "allowComments" in sfields:
                    sub_obj["allowComments"] = True
                if "allowDuet" in sfields:
                    sub_obj["allowDuet"] = True
                if "allowStitch" in sfields:
                    sub_obj["allowStitch"] = True
                if first_comment and "firstComment" in sfields:
                    sub_obj["firstComment"] = first_comment

        elif service == "pinterest":
            if "title" in sfields:
                sub_obj["title"] = trim_at_word_boundary(safe_yt_title, 95)

        return {svc_key: sub_obj} if sub_obj else None

    def _submit_create_post(self, post_input):
        mutation = """
        mutation CreateDraftPost($input: CreatePostInput!) {
          createPost(input: $input) {
            ... on PostActionSuccess {
              post {
                id
                status
                text
              }
            }
            ... on MutationError {
              message
            }
          }
        }
        """
        res = self.execute(mutation, {"input": post_input})
        if res.get("errors") and "PostActionSuccess" in str(res["errors"]):
            mutation_simple = """
            mutation CreateDraftPost($input: CreatePostInput!) {
              createPost(input: $input) {
                __typename
              }
            }
            """
            res = self.execute(mutation_simple, {"input": post_input})
        return res

    @staticmethod
    def _is_url_read_error(err_msg):
        low = str(err_msg or "").lower()
        return any(k in low for k in ("could not be read from its url", "unable to download", "failed to fetch", "invalid media url"))

    def create_video_draft(self, channel_id, service, video_url, post_text, meta, first_comment=""):
        """يرجع (result_dict, error_message) لتمكين التبديل التلقائي إلى مستضيف آخر عند تعذّر قراءة الرابط."""
        safe_yt_title = sanitize_yt_text(meta.get("youtube_title") or meta.get("campaign_name") or "Short Clip #shorts", YOUTUBE_TITLE_LIMIT)
        t_input = self.introspect_type("CreatePostInput")
        in_fields = {f["name"]: f for f in (t_input.get("inputFields") or [])} if t_input else {}

        def _build_input(minimal_mode=False):
            p_in = {"channelId": channel_id, "text": post_text}
            if not in_fields or "saveToDraft" in in_fields:
                p_in["saveToDraft"] = True
            elif "isDraft" in in_fields:
                p_in["isDraft"] = True
            elif "draft" in in_fields:
                p_in["draft"] = True

            if not in_fields or "schedulingType" in in_fields:
                sched_type_name = self._unwrap_type_name(in_fields["schedulingType"]["type"]) if "schedulingType" in in_fields else ""
                p_in["schedulingType"] = self._pick_enum(sched_type_name, ["automatic"]) or "automatic"

            if "mode" in in_fields:
                mode_type_name = self._unwrap_type_name(in_fields["mode"]["type"])
                chosen_mode = self._pick_enum(mode_type_name, ["addToQueue", "customScheduled", "shareNow"])
                if chosen_mode:
                    p_in["mode"] = chosen_mode

            if not in_fields or "assets" in in_fields:
                assets_type_name = self._unwrap_type_name(in_fields["assets"]["type"]) if "assets" in in_fields else ""
                p_in["assets"] = self._build_video_assets_payload(assets_type_name, video_url, title=safe_yt_title)

            if "metadata" in in_fields:
                meta_type_name = self._unwrap_type_name(in_fields["metadata"]["type"])
                meta_payload = self._build_metadata_payload(
                    meta_type_name, service, meta, safe_yt_title,
                    first_comment="" if minimal_mode else first_comment,
                    minimal=minimal_mode,
                )
                if meta_payload:
                    p_in["metadata"] = meta_payload

            return p_in

        res = self._submit_create_post(_build_input(minimal_mode=False))
        cp = (res.get("data") or {}).get("createPost") or {}
        err_msg = str(cp.get("message") or res.get("errors") or "")
        failed_first = bool(res.get("errors")) or (bool(cp.get("message")) and not cp.get("post"))

        if failed_first and not self._is_url_read_error(err_msg):
            print(f"   🔁 [Buffer {service.upper()}] Retrying with minimal safe draft metadata...")
            res = self._submit_create_post(_build_input(minimal_mode=True))
            cp = (res.get("data") or {}).get("createPost") or {}
            err_msg = str(cp.get("message") or res.get("errors") or "")

        if res.get("errors"):
            print(f"❌ [Buffer {service.upper()} Draft] GraphQL Error: {res['errors']}")
            return None, err_msg

        if cp.get("message") and not cp.get("post"):
            print(f"❌ [Buffer {service.upper()} Draft] Rejected: {cp['message']}")
            return None, str(cp["message"])

        post_obj = cp.get("post") or {}
        post_id = post_obj.get("id") or cp.get("__typename") or "created"
        status = post_obj.get("status") or "draft"
        print(f"✅ [Buffer {service.upper()} Draft Ready] PostID={post_id} | Status={status}")
        return {"post_id": post_id, "channel_id": channel_id, "status": status}, ""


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


def write_github_run_summary(uploaded_records):
    step_summary = os.environ.get("GITHUB_STEP_SUMMARY", "").strip()
    if not step_summary or not uploaded_records:
        return
    lines = ["## ✅ Stage 4: Sent to Buffer Drafts (GitHub Public Media Bridge)", ""]
    for idx, rec in enumerate(uploaded_records, start=1):
        sent_to = []
        if rec.get("buffer_youtube"):
            sent_to.append("YouTube")
        if rec.get("buffer_tiktok"):
            sent_to.append("TikTok")
        for extra_svc in (rec.get("buffer_discovery_promo") or {}).keys():
            sent_to.append(f"{extra_svc.title()} (Auto-Promo)")

        overlays = ", ".join(rec.get("applied_overlays") or []) or "None"
        host_lbl = rec.get("staging_provider") or "GitHub Bridge"
        lines.append(
            f"{idx}. **{rec.get('campaign_name', '')}** — Drafts ready on: `{', '.join(sent_to)}` | "
            f"Media Host: `{host_lbl}` | Overlays: `{overlays}`"
        )

        cflags = rec.get("compliance_flags") or {}
        if cflags.get("requires_bio_link"):
            lines.append("   - ⚠️ **Manual Check:** Campaign asks for creator link(s) in account Bio.")
        if cflags.get("requires_community_join"):
            lines.append(f"   - ⚠️ **Manual Join:** {', '.join(cflags['requires_community_join'])}")

    try:
        with open(step_summary, "a", encoding="utf-8") as sf:
            sf.write("\n".join(lines) + "\n")
    except Exception:
        pass


def main():
    print("🚀 [Stage 4] Buffer Drafts Auto-Publisher (GitHub Media Bridge + Auto-Promo)...")
    if os.environ.get("PAUSE_PIPELINE", "false").lower() == "true":
        print("⏸️ [Paused] PAUSE_PIPELINE is enabled. Exiting cleanly.")
        sys.exit(0)

    meta_files = sorted(glob.glob(os.path.join(OUTPUT_DIR, "*_meta.json")), key=os.path.getmtime)
    if not meta_files:
        print("⏸️ [Queue Empty] No finished videos waiting in Ready_To_Publish/.")
        sys.exit(0)

    buffer_key = os.environ.get("BUFFER_API_KEY", "").strip()
    if not buffer_key:
        print("⏸️ [Standby] BUFFER_API_KEY secret is not configured yet. Videos remain safely in Ready_To_Publish/.")
        sys.exit(0)

    client = BufferGraphQLClient(buffer_key)
    channels = client.discover_channels()
    if not channels:
        print("❌ [Buffer] No connected channels found or API key invalid. Keeping videos safe in Ready_To_Publish/.")
        sys.exit(1)

    yt_channel = None
    tt_channel = None
    discovery_channels = []

    for ch in channels:
        svc = str(ch.get("service") or "").lower()
        ch_name = ch.get("displayName") or ch.get("name") or ch.get("id")
        print(f"   🔗 Connected Buffer Channel: service={svc} | name='{ch_name}' | id={ch.get('id')}")
        if svc == "youtube" and yt_channel is None:
            yt_channel = ch
        elif svc == "tiktok" and tt_channel is None:
            tt_channel = ch
        elif svc in DISCOVERY_PROMO_SERVICES:
            discovery_channels.append(ch)

    if not yt_channel and not tt_channel:
        print("❌ [Buffer] Neither YouTube nor TikTok channel found in Buffer account.")
        sys.exit(1)

    history = load_history()
    already_uploaded = {rec.get("video_file") for rec in history if rec.get("video_file")}
    newly_uploaded = []

    for meta_fp in meta_files[:MAX_DRAFTS_PER_RUN]:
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
            print(f"⏭️ Skipping already uploaded video '{video_fn}' and removing from Ready_To_Publish/.")
            cleanup_queue_entry(meta_fp, meta)
            continue

        promo_fn = meta.get("promo_kit_file", "")
        promo_text = read_text_file_safe(os.path.join(OUTPUT_DIR, promo_fn)) if promo_fn else ""
        promo_details = extract_promo_kit_details(promo_text)
        compliance = analyze_campaign_promo_compliance(meta, promo_details)
        eng_prompt = compliance["engagement_prompt"]

        clip_phash_sig = meta.get("clip_phash_signature") or []
        transcript_fp = str(meta.get("transcript_fingerprint") or "").strip() or qa_utils.normalize_transcript_fingerprint(
            promo_details.get("transcript", "") or meta.get("transcript_summary", "")
        )
        is_dup, dup_reason = qa_utils.find_duplicate_in_history(clip_phash_sig, transcript_fp, history)
        if is_dup:
            print(f"♻️ [Stage 4 Dedup Guard] Blocked duplicate '{video_fn}' ({dup_reason}) -> cleaning queue.")
            cleanup_queue_entry(meta_fp, meta)
            continue

        targets = [p.lower() for p in (meta.get("target_platforms") or ["youtube", "tiktok"])]
        want_yt = bool(yt_channel) and ("youtube" in targets or not targets)
        want_tt = bool(tt_channel) and ("tiktok" in targets)

        if not want_yt and not want_tt:
            print(f"⏭️ Skipping '{video_fn}': allowed platforms {targets} do not match connected Buffer channels.")
            continue

        print(
            f"\n📤 Sending to Buffer Drafts: {video_fn} | Campaign: {meta.get('campaign_name')} | "
            f"YT={want_yt} | TT={want_tt} | AutoExternalPromo={compliance['external_promo_allowed']}"
        )

        rules_blob = "\n".join(
            [
                str(promo_details.get("owner_rules") or ""),
                str(meta.get("owner_rules") or ""),
            ]
        )
        directives = qa_utils.extract_caption_rule_directives(
            rules_blob,
            campaign_name=meta.get("campaign_name", ""),
            creator_brand=meta.get("creator_brand", ""),
        )
        req_tags = list(meta.get("required_hashtags") or [])
        tt_mentions_in_cap = re.findall(r"(?<!\w)@[a-zA-Z0-9_.]{2,35}", str(meta.get("tiktok_caption") or ""))
        yt_mentions_in_desc = re.findall(r"(?<!\w)@[a-zA-Z0-9_.]{2,35}", str(meta.get("youtube_description") or ""))
        fallback_body = str(meta.get("youtube_title") or meta.get("campaign_name") or "Gaming Highlight").strip()

        raw_yt_title = sanitize_yt_text(meta.get("youtube_title") or meta.get("campaign_name") or "Gaming Highlight #shorts", YOUTUBE_TITLE_LIMIT)
        raw_yt_desc = build_auto_promoted_youtube_description(
            meta.get("youtube_description") or raw_yt_title,
            engagement_prompt=eng_prompt,
            required_hashtags=req_tags,
        )
        raw_tt_cap = build_safe_tiktok_caption(
            meta.get("tiktok_caption") or raw_yt_title,
            required_hashtags=req_tags,
            engagement_prompt=eng_prompt,
            max_len=TIKTOK_SAFE_CAPTION_LIMIT,
        )

        safe_yt_title, rep_yt_t = qa_utils.verify_and_fix_platform_copy(
            raw_yt_title, "youtube_title", directives, yt_mentions_in_desc, req_tags + ["#shorts"], fallback_body=fallback_body, max_len=YOUTUBE_TITLE_LIMIT
        )
        safe_yt_desc, rep_yt_d = qa_utils.verify_and_fix_platform_copy(
            raw_yt_desc, "youtube", directives, yt_mentions_in_desc, req_tags + ["#shorts"], fallback_body=fallback_body, max_len=YOUTUBE_DESC_LIMIT
        )
        safe_tt_cap, rep_tt = qa_utils.verify_and_fix_platform_copy(
            raw_tt_cap, "tiktok", directives, tt_mentions_in_cap, req_tags + ["#fyp"], fallback_body=fallback_body, max_len=TIKTOK_SAFE_CAPTION_LIMIT
        )
        meta = dict(meta)
        meta["youtube_title"] = safe_yt_title

        caption_qa = {
            "forbid_all_mentions": directives["forbid_all_mentions"],
            "require_mention_first_line": directives["require_mention_first_line"],
            "youtube_title": rep_yt_t,
            "youtube_description": rep_yt_d,
            "tiktok_caption": rep_tt,
            "all_passed": all(r["passed"] for r in (rep_yt_t, rep_yt_d, rep_tt)),
        }
        print(
            f"🛡️ [Stage 4 Caption QA] Passed={caption_qa['all_passed']} | "
            f"NoTags={directives['forbid_all_mentions']} | FirstLineTag={directives['require_mention_first_line']} | "
            f"StrippedTT={rep_tt['stripped_mentions']}"
        )

        yt_res = None
        tt_res = None
        discovery_results = {}
        working_url = ""
        working_provider = ""

        for prov_name, staged_url in iter_verified_staged_urls(video_path):
            url_rejected_by_buffer = False

            if want_yt and not yt_res:
                yt_res, yt_err = client.create_video_draft(
                    channel_id=yt_channel["id"],
                    service="youtube",
                    video_url=staged_url,
                    post_text=safe_yt_desc,
                    meta=meta,
                    first_comment=eng_prompt,
                )
                if not yt_res and client._is_url_read_error(yt_err):
                    print(f"   🔁 Buffer could not read '{prov_name}' URL -> trying next staging host...")
                    url_rejected_by_buffer = True

            if url_rejected_by_buffer:
                continue

            if want_tt and not tt_res:
                tt_res, tt_err = client.create_video_draft(
                    channel_id=tt_channel["id"],
                    service="tiktok",
                    video_url=staged_url,
                    post_text=safe_tt_cap,
                    meta=meta,
                    first_comment=eng_prompt,
                )
                if not tt_res and not yt_res and client._is_url_read_error(tt_err):
                    print(f"   🔁 Buffer could not read '{prov_name}' URL -> trying next staging host...")
                    continue

            if yt_res or tt_res:
                working_url = staged_url
                working_provider = prov_name
                break

        if (yt_res or tt_res) and working_url and discovery_channels and compliance["external_promo_allowed"]:
            disc_cap = build_discovery_channel_caption(meta, eng_prompt)
            for d_ch in discovery_channels[:1]:
                d_svc = str(d_ch.get("service") or "").lower()
                print(f"📣 [Auto Discovery Promo] Campaign allows external seeding -> sending draft to '{d_svc}'.")
                d_res, _ = client.create_video_draft(
                    channel_id=d_ch["id"],
                    service=d_svc,
                    video_url=working_url,
                    post_text=disc_cap,
                    meta=meta,
                )
                if d_res:
                    discovery_results[d_svc] = d_res
        elif discovery_channels and not compliance["external_promo_allowed"]:
            print("🛡️ [Promo Compliance Guard] Campaign restricts external traffic -> skipped 3rd discovery channel automatically.")

        if yt_res or tt_res:
            record = {
                "uploaded_at_utc": datetime.now(timezone.utc).isoformat(),
                "video_file": video_fn,
                "campaign_name": meta.get("campaign_name", ""),
                "creator_brand": meta.get("creator_brand", ""),
                "payout_rate": meta.get("payout_rate", ""),
                "archetype": meta.get("archetype", ""),
                "framing_angle_mode": meta.get("framing_angle_mode", ""),
                "active_mode": meta.get("active_mode", ""),
                "duration_sec": meta.get("duration_sec", 0),
                "allowed_platforms": targets,
                "staging_provider": working_provider,
                "staged_media_url": working_url,
                "applied_overlays": meta.get("applied_overlays") or [],
                "compliance_flags": meta.get("compliance_flags") or {},
                "buffer_youtube": yt_res,
                "buffer_tiktok": tt_res,
                "buffer_discovery_promo": discovery_results,
                "youtube_title": safe_yt_title,
                "tiktok_caption": safe_tt_cap,
                "auto_engagement_prompt": eng_prompt,
                "external_promo_allowed": compliance["external_promo_allowed"],
                "clip_phash_signature": clip_phash_sig,
                "transcript_fingerprint": transcript_fp,
                "caption_qa": caption_qa,
                "transcript_summary": promo_details.get("transcript", "")[:500] or meta.get("transcript_summary", ""),
                "owner_rules": promo_details.get("owner_rules", "") or meta.get("owner_rules", ""),
            }
            history.append(record)
            save_history(history)
            newly_uploaded.append(record)
            cleanup_queue_entry(meta_fp, meta)
            print(f"🧹 Cleaned '{video_fn}' from Ready_To_Publish/ (safely staged on {working_provider}).")
        else:
            print(f"⚠️ Buffer draft creation failed for '{video_fn}' — keeping files safely in Ready_To_Publish/ for retry.")

    if newly_uploaded:
        write_github_run_summary(newly_uploaded)
        print(f"\n✅ STAGE 4 COMPLETE: {len(newly_uploaded)} video(s) sent to Buffer Drafts & removed from Ready_To_Publish/.")
    else:
        print("\n⚠️ STAGE 4 FINISHED: No new videos were uploaded to Buffer Drafts.")
        sys.exit(1)


if __name__ == "__main__":
    main()
