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
PROMO_GUIDE_MD = os.path.join(HISTORY_DIR, "Latest_Promo_Actions.md")

os.makedirs(HISTORY_DIR, exist_ok=True)

MAX_DRAFTS_PER_RUN = int(os.environ.get("MAX_DRAFTS_PER_RUN", "2"))
TIKTOK_SAFE_CAPTION_LIMIT = 148
YOUTUBE_TITLE_LIMIT = 98
YOUTUBE_DESC_LIMIT = 4900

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


def build_safe_tiktok_caption(raw_caption, required_hashtags=None, max_len=TIKTOK_SAFE_CAPTION_LIMIT):
    """
    مُعدّل طول وصف تيك توك الذكي:
    يحجز أولاً مكان المنشن (@) والهاشتاغات الإلزامية (#) حتى لا يسقط أي شرط من شروط الحملة،
    ثم يختصر النص التمهيدي الإضافي فقط ليظل الوصف دائماً ضمن الحد الآمن لـ Buffer وتيك توك.
    """
    raw = re.sub(r"\s+", " ", str(raw_caption or "").strip())
    if not raw:
        return "#fyp #viral"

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

    # دمج أي هاشتاغ إلزامي قد يكون مفقوداً مع أولوية قصوى لـ #ad ووسوم العلامة
    merged_tags = []
    for t in list(required_hashtags or []) + tags:
        ts = str(t).strip()
        if not ts:
            continue
        if not ts.startswith("#"):
            ts = "#" + ts
        if ts.lower() not in {x.lower() for x in merged_tags}:
            merged_tags.append(ts)

    # ترتيب الهاشتاغات: الإلزامية والخاصة بالحملة أولاً، ثم العامة
    generic_tags = {"#fyp", "#viral", "#shorts", "#reels", "#clips", "#foryou"}
    priority_tags = [t for t in merged_tags if t.lower() not in generic_tags]
    extra_tags = [t for t in merged_tags if t.lower() in generic_tags]
    ordered_tags = priority_tags + extra_tags

    reserved_tokens = list(mentions[:3])
    for tg in ordered_tags:
        candidate = " ".join(reserved_tokens + [tg])
        if len(candidate) <= max_len - 24:
            reserved_tokens.append(tg)
        elif tg.lower() in ("#ad", "#sponsored") and len(candidate) <= max_len:
            reserved_tokens.insert(0, tg)

    tail = " ".join(reserved_tokens).strip()
    body_text = " ".join(body_words).strip()

    if not tail:
        return trim_at_word_boundary(raw, max_len)

    avail_for_body = max_len - len(tail) - 1
    if avail_for_body < 12:
        return trim_at_word_boundary(tail, max_len)

    trimmed_body = trim_at_word_boundary(body_text, avail_for_body)
    return f"{trimmed_body} {tail}".strip() if trimmed_body else tail


# ==============================================================================
# COMPLIANCE & LEGAL PROMOTION PLAYBOOK ENGINE
# ==============================================================================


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
    fr_hits = sum(1 for w in (" le ", " la ", " les ", " des ", " vous ", " dans ", " est ", " avec ", " pour ") if w in f" {blob} ")
    return "fr" if fr_hits >= 3 else "en"


def build_poll_pinned_comment_and_replies(meta, promo_details, lang="en"):
    """
    يحوّل التعليق المثبّت إلى سؤال تصويت أو جدل يجعل الجمهور يردّ على بعضه تلقائياً
    دون حاجة لأن تفهم المجال أو تكتب ردوداً تقنية، مع 3 ردود محايدة قصيرة اختيارية.
    """
    existing = str(meta.get("pinned_comment_bait") or "").strip()
    archetype = str(meta.get("archetype") or "").upper()
    active_mode = str(meta.get("active_mode") or "").lower()
    is_generic = (not existing) or any(m in existing.lower() for m in GENERIC_COMMENT_MARKERS)

    if lang == "fr":
        poll_by_type = {
            "GAMING_STREAMER": "Notez ce move sur 10 — chance pure ou vrai talent ? 👇",
            "PODCAST_INTERVIEW": "Vous êtes d'accord avec ce qu'il vient de dire ? OUI ou NON 👇",
            "APP_PRODUCT_DEMO": "Vous utiliseriez cet outil au quotidien ? Notez sur 10 👇",
            "SPORTS_ACTION": "Action de l'année ou coup de chance ? Votre note sur 10 👇",
            "COMEDY_CLIPS_REACTION": "Qui d'autre a ri avant la fin ? Notez sur 10 😂👇",
            "MUSIC_AUDIO_PROMO": "Ce passage passe en boucle — vous lui mettez combien sur 10 ? 🔥👇",
        }
        neutral_replies = ["100% d'accord 🔥", "Haha exactement 😂", "Merci pour ton avis 🙌"]
        fallback_poll = "Votre note sur 10 pour ce moment ? 👇"
    else:
        poll_by_type = {
            "GAMING_STREAMER": "Rate this play from 1 to 10 — pure skill or pure luck? 👇",
            "PODCAST_INTERVIEW": "Agree or disagree with this take? Drop 1 (Yes) or 2 (No) 👇",
            "APP_PRODUCT_DEMO": "Would you actually use this? Rate it 1 to 10 👇",
            "SPORTS_ACTION": "Insane skill or pure luck? Rate this 1 to 10 👇",
            "COMEDY_CLIPS_REACTION": "Be honest, did you expect that ending? Rate it 1-10 😂👇",
            "MUSIC_AUDIO_PROMO": "Be honest — 1 to 10, how hard does this part hit? 🔥👇",
        }
        neutral_replies = ["100% facts 🔥", "Pure chaos 😂", "Appreciate you 🙌"]
        fallback_poll = "Rate this moment from 1 to 10 👇"

    if is_generic:
        if archetype in poll_by_type:
            pinned = poll_by_type[archetype]
        elif active_mode == "gaming_visual":
            pinned = poll_by_type["GAMING_STREAMER"]
        elif active_mode == "product_demo":
            pinned = poll_by_type["APP_PRODUCT_DEMO"]
        else:
            pinned = fallback_poll
    else:
        pinned = existing

    return pinned, neutral_replies


def build_legal_promotion_plan(meta, promo_details, previous_records):
    """
    يحلّل شروط الحملة ويولّد خطة ترويج شرعية ومجانية 100% متوافقة مع قيود Content Rewards:
    - يميّز بين الحملات التي تسمح بتوزيع خارجي مجاني (Pinterest / X / مجتمعات النيش)
      والحملات التي تشترط مشاهدات داخلية فقط (Organic Feed Only).
    """
    combined = " ".join(
        [
            str(meta.get("campaign_name") or ""),
            str(promo_details.get("audience_rule") or ""),
            str(promo_details.get("owner_rules") or ""),
            str(meta.get("youtube_description") or ""),
        ]
    ).lower()

    is_t1 = any(sig in combined for sig in T1_AUDIENCE_SIGNALS)
    external_restricted = any(sig in combined for sig in EXTERNAL_PROMO_FORBIDDEN_SIGNALS)
    lang = detect_language_from_meta(meta, promo_details.get("transcript", ""))
    pinned_comment, quick_replies = build_poll_pinned_comment_and_replies(meta, promo_details, lang=lang)

    prev_same_niche = ""
    cur_arch = str(meta.get("archetype") or "")
    for rec in reversed(previous_records):
        if rec.get("youtube_title") and (not cur_arch or rec.get("archetype") == cur_arch):
            prev_same_niche = rec.get("youtube_title")
            break
    if not prev_same_niche and previous_records:
        prev_same_niche = previous_records[-1].get("youtube_title", "")

    yt_title = str(meta.get("youtube_title") or meta.get("campaign_name") or "").strip()
    tags_preview = " ".join((meta.get("required_hashtags") or [])[:4])
    x_post_template = f"{yt_title}\n\nWatch the full Short 👇 [PASTE_YT_LINK]\n{tags_preview}".strip()

    return {
        "language": lang,
        "t1_required": is_t1,
        "external_promo_allowed": not external_restricted,
        "external_promo_status": (
            "RESTRICTED — IN-PLATFORM ORGANIC ONLY (Campaign prohibits external seeding/reposting)"
            if external_restricted
            else "ALLOWED — FREE ORGANIC CROSS-SEEDING SAFE (Pinterest / X / Niche Communities)"
        ),
        "pinned_comment": pinned_comment,
        "neutral_quick_replies": quick_replies,
        "related_video_suggestion": prev_same_niche or "Link to your previous Short on Apex Minds Daily",
        "x_pinterest_seed_copy": "" if external_restricted else x_post_template,
    }


# ==============================================================================
# ZERO-COST TEMPORARY HTTPS VIDEO STAGING (Required for Private GitHub Repos)
# ==============================================================================


def _verify_staged_url(url):
    if not url or not url.startswith("http"):
        return False
    try:
        r = requests.head(url, allow_redirects=True, timeout=15, headers={"User-Agent": "Mozilla/5.0"})
        if r.status_code in (200, 206):
            return True
    except Exception:
        pass
    try:
        r = requests.get(url, stream=True, timeout=15, headers={"User-Agent": "Mozilla/5.0", "Range": "bytes=0-1024"})
        return r.status_code in (200, 206)
    except Exception:
        return False


def stage_video_for_buffer(video_path):
    """
    يرفع الفيديو مؤقتاً لمدة ساعة واحدة عبر استضافة HTTPS مجانية (بدون حساب أو بطاقة)
    حتى تتمكن خوادم Buffer من سحب ملف الـ MP4 من مستودع GitHub الخاص، ثم يُحذف الرابط تلقائياً بعد ساعة.
    """
    fname = os.path.basename(video_path)
    size_mb = os.path.getsize(video_path) / (1024 * 1024)
    print(f"☁️ [Media Staging] Staging '{fname}' ({size_mb:.1f} MB) for Buffer ingestion (auto-expires in 1h)...")

    # 1) Litterbox (Catbox temporary 1-hour direct HTTPS MP4 link)
    try:
        with open(video_path, "rb") as vf:
            r = requests.post(
                "https://litterbox.catbox.moe/resources/internals/api.php",
                data={"reqtype": "fileupload", "time": "1h"},
                files={"fileToUpload": (fname, vf, "video/mp4")},
                timeout=180,
            )
        cand_url = (r.text or "").strip()
        if r.status_code == 200 and cand_url.startswith("https://") and _verify_staged_url(cand_url):
            print(f"   ✅ Staged cleanly via Litterbox (1h auto-expiry): {cand_url}")
            return cand_url
        print(f"   ⚠️ Litterbox note ({r.status_code}): {cand_url[:160]}")
    except Exception as exc:
        print(f"   ⚠️ Litterbox exception: {exc}")

    # 2) tmpfiles.org fallback (60-minute expiry)
    try:
        with open(video_path, "rb") as vf:
            r = requests.post(
                "https://tmpfiles.org/api/v1/upload",
                files={"file": (fname, vf, "video/mp4")},
                timeout=180,
            )
        if r.status_code == 200:
            raw_u = str((r.json().get("data") or {}).get("url") or "").strip()
            direct_u = raw_u.replace("http://", "https://").replace("tmpfiles.org/", "tmpfiles.org/dl/", 1)
            if direct_u.startswith("https://") and _verify_staged_url(direct_u):
                print(f"   ✅ Staged cleanly via tmpfiles.org (1h auto-expiry): {direct_u}")
                return direct_u
        print(f"   ⚠️ tmpfiles.org note ({r.status_code}): {r.text[:160]}")
    except Exception as exc:
        print(f"   ⚠️ tmpfiles.org exception: {exc}")

    # 3) 0x0.st fallback
    try:
        with open(video_path, "rb") as vf:
            r = requests.post(
                "https://0x0.st",
                files={"file": (fname, vf, "video/mp4")},
                headers={"User-Agent": "whop-factory-publisher/1.0"},
                timeout=180,
            )
        cand_url = (r.text or "").strip()
        if r.status_code == 200 and cand_url.startswith("https://") and _verify_staged_url(cand_url):
            print(f"   ✅ Staged cleanly via 0x0.st: {cand_url}")
            return cand_url
    except Exception as exc:
        print(f"   ⚠️ 0x0.st exception: {exc}")

    print("❌ [Media Staging] Failed to obtain temporary HTTPS URL for Buffer.")
    return None


# ==============================================================================
# BUFFER GRAPHQL API CLIENT (Schema-Adaptive Drafts Engine — Single API Key)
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
                r = requests.post(ep, headers=headers, json=payload, timeout=60)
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
        """يكتشف تلقائياً قناتي YouTube وTikTok المربوطتين بحساب Buffer عبر المفتاح الواحد."""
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
            # محاولة بديلة في حال كانت القنوات متداخلة مباشرة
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
                # محاولة بنوع ID/String العام إن تغيّر اسم الـ scalar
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
                if title and "metadata" in vfields:
                    pass
                elif title and "title" in vfields:
                    vid_obj["title"] = title
            return {"videos": [vid_obj] if self._is_list_type(afields["videos"]["type"]) else vid_obj}

        if "video" in afields:
            return {"video": {"url": video_url}}

        return {"videos": [{"url": video_url}]}

    def _build_metadata_payload(self, meta_type_name, service, meta, safe_yt_title):
        t_meta = self.introspect_type(meta_type_name)
        if not t_meta or not t_meta.get("inputFields"):
            if service == "youtube":
                return {"youtube": {"title": safe_yt_title}}
            return None

        mfields = {f["name"]: f for f in t_meta["inputFields"]}
        svc_key = None
        for k in mfields:
            if k.lower() == service.lower():
                svc_key = k
                break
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

        elif service == "tiktok":
            if "title" in sfields:
                sub_obj["title"] = trim_at_word_boundary(safe_yt_title, 90)
            if "allowComments" in sfields:
                sub_obj["allowComments"] = True
            if "allowDuet" in sfields:
                sub_obj["allowDuet"] = True
            if "allowStitch" in sfields:
                sub_obj["allowStitch"] = True

        return {svc_key: sub_obj} if sub_obj else None

    def create_video_draft(self, channel_id, service, video_url, post_text, meta):
        """ينشئ مسودة فيديو جاهزة (Draft) داخل Buffer بالاعتماد على بنية الـ GraphQL الفعلية."""
        safe_yt_title = sanitize_yt_text(meta.get("youtube_title") or meta.get("campaign_name") or "Short Clip #shorts", YOUTUBE_TITLE_LIMIT)
        t_input = self.introspect_type("CreatePostInput")
        in_fields = {f["name"]: f for f in (t_input.get("inputFields") or [])} if t_input else {}

        post_input = {
            "channelId": channel_id,
            "text": post_text,
        }

        if not in_fields or "saveToDraft" in in_fields:
            post_input["saveToDraft"] = True
        elif "isDraft" in in_fields:
            post_input["isDraft"] = True
        elif "draft" in in_fields:
            post_input["draft"] = True

        if not in_fields or "schedulingType" in in_fields:
            sched_type_name = self._unwrap_type_name(in_fields["schedulingType"]["type"]) if "schedulingType" in in_fields else ""
            post_input["schedulingType"] = self._pick_enum(sched_type_name, ["automatic"]) or "automatic"

        if "mode" in in_fields:
            mode_type_name = self._unwrap_type_name(in_fields["mode"]["type"])
            chosen_mode = self._pick_enum(mode_type_name, ["addToQueue", "customScheduled", "shareNow"])
            if chosen_mode:
                post_input["mode"] = chosen_mode

        if not in_fields or "assets" in in_fields:
            assets_type_name = self._unwrap_type_name(in_fields["assets"]["type"]) if "assets" in in_fields else ""
            post_input["assets"] = self._build_video_assets_payload(assets_type_name, video_url, title=safe_yt_title)

        if "metadata" in in_fields:
            meta_type_name = self._unwrap_type_name(in_fields["metadata"]["type"])
            meta_payload = self._build_metadata_payload(meta_type_name, service, meta, safe_yt_title)
            if meta_payload:
                post_input["metadata"] = meta_payload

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

        # في حال رفض نوع الـ union في الاستجابة، نحاول استعلاماً أبسط
        if res.get("errors") and "PostActionSuccess" in str(res["errors"]):
            mutation_simple = """
            mutation CreateDraftPost($input: CreatePostInput!) {
              createPost(input: $input) {
                __typename
              }
            }
            """
            res = self.execute(mutation_simple, {"input": post_input})

        if res.get("errors"):
            print(f"❌ [Buffer {service.upper()} Draft] GraphQL Error: {res['errors']}")
            if in_fields:
                print(f"   ℹ️ [Schema Diagnostic] CreatePostInput fields: {sorted(in_fields.keys())}")
            return None

        cp = (res.get("data") or {}).get("createPost") or {}
        if cp.get("message") and not cp.get("post"):
            print(f"❌ [Buffer {service.upper()} Draft] Rejected: {cp['message']}")
            return None

        post_obj = cp.get("post") or {}
        post_id = post_obj.get("id") or cp.get("__typename") or "created"
        status = post_obj.get("status") or "draft"
        print(f"✅ [Buffer {service.upper()} Draft Ready] PostID={post_id} | Status={status}")
        return {"post_id": post_id, "channel_id": channel_id, "status": status}


# ==============================================================================
# QUEUE CLEANUP & ACTIONABLE PROMO REPORT
# ==============================================================================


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


def write_promo_action_sheet(uploaded_records):
    if not uploaded_records:
        return

    now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    lines = [
        f"# Ready in Buffer Drafts — Legal Promotion & Action Sheet ({now_str})",
        "",
        "Open the **Buffer** app on your phone -> tap **Drafts** -> tap **Publish Now** whenever you are ready -> paste the links in **Content Rewards**.",
        "",
    ]

    for idx, rec in enumerate(uploaded_records, start=1):
        promo = rec.get("promo_plan") or {}
        plats = []
        if rec.get("buffer_youtube"):
            plats.append("YouTube Shorts (`Apex Minds Daily`)")
        if rec.get("buffer_tiktok"):
            plats.append("TikTok (`apex.minds.daily`)")

        lines.extend(
            [
                f"## {idx}. {rec.get('campaign_name', 'Campaign')} ({rec.get('payout_rate', '')})",
                f"- **Uploaded to Buffer Drafts:** {', '.join(plats)}",
                f"- **YouTube Title (SEO):** `{rec.get('youtube_title', '')}`",
                f"- **TikTok Caption (Auto-Fitted):** `{rec.get('tiktok_caption', '')}`",
                f"- **Audience Alert:** {'⚠️ T1 REQUIRED (Prioritize YouTube Shorts)' if promo.get('t1_required') else '🌍 Worldwide / Open'}",
                f"- **External Promo Compliance:** `{promo.get('external_promo_status', '')}`",
                "",
                "### Step 1 — Copy & Pin This First Comment Right After Publishing (Zero Niche Knowledge Needed)",
                "```text",
                promo.get("pinned_comment", "Rate this moment from 1 to 10 👇"),
                "```",
                "",
                "### Step 2 — 3-Second Engagement Boost (Safe on 100% of Campaigns)",
                "- Like & **Pin** the comment above immediately after publishing.",
                "- Tap the **Creator Heart ❤️** on the first 2–3 real viewer comments (no typing required).",
                f"- **YouTube Related Video Loop:** In YouTube Studio app -> link this Short to `{promo.get('related_video_suggestion', '')}`.",
                f"- **Optional Neutral Replies (if you want):** {' | '.join(f'`{r}`' for r in promo.get('neutral_quick_replies', []))}",
                "",
            ]
        )

        if promo.get("external_promo_allowed") and promo.get("x_pinterest_seed_copy"):
            lines.extend(
                [
                    "### Step 3 — Optional Free Organic Cross-Seeding (Allowed by This Campaign)",
                    "Share your published Short link on **X / Pinterest / niche community** using this clean template:",
                    "```text",
                    promo["x_pinterest_seed_copy"],
                    "```",
                    "",
                ]
            )
        else:
            lines.extend(
                [
                    "### Step 3 — External Seeding Guard",
                    "- ⛔ **Skip external links for this campaign** (campaign restricts views to in-platform organic feed).",
                    "",
                ]
            )

        lines.append("---")
        lines.append("")

    content = "\n".join(lines).strip() + "\n"
    with open(PROMO_GUIDE_MD, "w", encoding="utf-8") as f:
        f.write(content)

    step_summary = os.environ.get("GITHUB_STEP_SUMMARY", "").strip()
    if step_summary:
        try:
            with open(step_summary, "a", encoding="utf-8") as sf:
                sf.write(content)
        except Exception:
            pass


def main():
    print("🚀 [Stage 4] Buffer Drafts Auto-Publisher + Legal Promo Engine...")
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
    for ch in channels:
        svc = str(ch.get("service") or "").lower()
        ch_name = ch.get("displayName") or ch.get("name") or ch.get("id")
        print(f"   🔗 Connected Buffer Channel: service={svc} | name='{ch_name}' | id={ch.get('id')}")
        if svc == "youtube" and yt_channel is None:
            yt_channel = ch
        elif svc == "tiktok" and tt_channel is None:
            tt_channel = ch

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
        promo_plan = build_legal_promotion_plan(meta, promo_details, history)

        targets = [p.lower() for p in (meta.get("target_platforms") or ["youtube", "tiktok"])]
        want_yt = bool(yt_channel) and ("youtube" in targets or not targets)
        want_tt = bool(tt_channel) and ("tiktok" in targets)

        if not want_yt and not want_tt:
            print(f"⏭️ Skipping '{video_fn}': allowed platforms {targets} do not match connected Buffer channels.")
            continue

        print(f"\n📤 Sending to Buffer Drafts: {video_fn} | Campaign: {meta.get('campaign_name')} | Targets: YT={want_yt}, TT={want_tt}")
        staged_url = stage_video_for_buffer(video_path)
        if not staged_url:
            print(f"⚠️ Keeping '{video_fn}' safely in Ready_To_Publish/ for next retry.")
            continue

        safe_yt_title = sanitize_yt_text(meta.get("youtube_title") or meta.get("campaign_name") or "Short Clip #shorts", YOUTUBE_TITLE_LIMIT)
        safe_yt_desc = sanitize_yt_text(meta.get("youtube_description") or safe_yt_title, YOUTUBE_DESC_LIMIT)
        safe_tt_cap = build_safe_tiktok_caption(
            meta.get("tiktok_caption") or safe_yt_title,
            required_hashtags=meta.get("required_hashtags", []),
            max_len=TIKTOK_SAFE_CAPTION_LIMIT,
        )

        yt_res = None
        tt_res = None

        if want_yt:
            yt_res = client.create_video_draft(
                channel_id=yt_channel["id"],
                service="youtube",
                video_url=staged_url,
                post_text=safe_yt_desc,
                meta=meta,
            )

        if want_tt:
            tt_res = client.create_video_draft(
                channel_id=tt_channel["id"],
                service="tiktok",
                video_url=staged_url,
                post_text=safe_tt_cap,
                meta=meta,
            )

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
                "buffer_youtube": yt_res,
                "buffer_tiktok": tt_res,
                "youtube_title": safe_yt_title,
                "tiktok_caption": safe_tt_cap,
                "pinned_comment_bait": promo_plan["pinned_comment"],
                "transcript_summary": promo_details.get("transcript", "")[:500],
                "owner_rules": promo_details.get("owner_rules", ""),
                "promo_plan": promo_plan,
            }
            history.append(record)
            save_history(history)
            newly_uploaded.append(record)
            cleanup_queue_entry(meta_fp, meta)
            print(f"🧹 Cleaned '{video_fn}' from Ready_To_Publish/ (now safely stored in Buffer Drafts).")
        else:
            print(f"⚠️ Buffer draft creation failed for '{video_fn}' — keeping files safely in Ready_To_Publish/ for retry.")

    if newly_uploaded:
        write_promo_action_sheet(newly_uploaded)
        print(f"\n✅ STAGE 4 COMPLETE: {len(newly_uploaded)} video(s) sent to Buffer Drafts & removed from Ready_To_Publish/.")
        print(f"📋 Action & Legal Promo Sheet updated: {PROMO_GUIDE_MD}")
    else:
        print("\n⚠️ STAGE 4 FINISHED: No new videos were uploaded to Buffer Drafts.")
        sys.exit(1)


if __name__ == "__main__":
    main()
