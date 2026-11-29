import argparse
from datetime import datetime, timezone
import json
import os
import random
import re
import sys
import time

import requests

HISTORY_DIR = "Published_History"
PUBLISHED_LOG = os.path.join(HISTORY_DIR, "published_log.json")
REPLIED_LOG = os.path.join(HISTORY_DIR, "replied_comments.json")
PENDING_CACHE = "temp_pending_comments.json"

os.makedirs(HISTORY_DIR, exist_ok=True)

MAX_REPLIES_PER_RUN = int(os.environ.get("MAX_REPLIES_PER_RUN", "5"))
MAX_REPLIES_PER_POST = int(os.environ.get("MAX_REPLIES_PER_POST", "6"))
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434/api/generate")
OLLAMA_MODEL = os.environ.get("OLLAMA_MODEL", "qwen2.5:1.5b")

SPAM_PATTERNS = (
    r"https?://",
    r"\bwww\.",
    r"\.(com|net|org|io|xyz|ru|me|gg|ly)\b",
    r"\b(whatsapp|telegram|t\.me|dm me|check my bio|free money|crypto|forex|bitcoin|invest|click here|sub4sub|follow back)\b",
    r"\b(casino|porn|xxx|onlyfans|nsfw|nude|sex|scam)\b",
)

TOXIC_WORDS = {
    "fuck", "shit", "bitch", "asshole", "idiot", "stupid", "kill yourself",
    "kys", "retard", "trash", "garbage", "scammer", "fake", "connard", "pute", "merde",
}

SENSITIVE_CLAIM_TRIGGERS = (
    "price", "cost", "how much", "refund", "warranty", "guarantee", "promo code",
    "coupon", "discount", "free trial", "is it safe", "virus", "scam", "support",
    "download link", "where to buy", "prix", "remboursement", "gratuit", "code promo",
)

AI_META_BAD_PREFIXES = (
    "as an ai", "i am an ai", "here is", "here's a", "sure,", "certainly",
    "reply:", "response:", "comment:", "output:",
)

ARCHETYPE_TONE_HINTS = {
    "GAMING_STREAMER": "Energetic gamer vibe, hyped and punchy, reacts to the gameplay moment.",
    "PODCAST_INTERVIEW": "Thoughtful, curious, conversational tone that encourages debate.",
    "APP_PRODUCT_DEMO": "Friendly, helpful, clean tone. Never invent features, prices, or promises.",
    "SPORTS_ACTION": "High-energy sports fan tone celebrating the play or debate.",
    "COMEDY_CLIPS_REACTION": "Witty, playful, light humor matching a funny short clip.",
    "MUSIC_AUDIO_PROMO": "Chill music-lover vibe appreciating the track or beat.",
}


def load_json_safe(path, default):
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return default


def save_json_safe(path, payload):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)


def load_replied_state():
    data = load_json_safe(REPLIED_LOG, {})
    if not isinstance(data, dict):
        data = {}
    return {
        "replied_ids": list(data.get("replied_ids") or []),
        "per_post_counts": dict(data.get("per_post_counts") or {}),
        "last_run_utc": data.get("last_run_utc", ""),
    }


def save_replied_state(state):
    state["replied_ids"] = state["replied_ids"][-1000:]
    state["last_run_utc"] = datetime.now(timezone.utc).isoformat()
    save_json_safe(REPLIED_LOG, state)


def is_safe_comment_to_reply(comment_text, author_name="", own_channel_names=None):
    txt = re.sub(r"\s+", " ", str(comment_text or "").strip())
    if len(txt) < 2 or len(txt) > 360:
        return False, "length_out_of_range"

    low = txt.lower()
    if own_channel_names:
        auth_low = str(author_name or "").strip().lower()
        if auth_low and any(auth_low == n.lower() or n.lower() in auth_low for n in own_channel_names if n):
            return False, "own_channel_comment"

    for pat in SPAM_PATTERNS:
        if re.search(pat, low, flags=re.IGNORECASE):
            return False, "spam_or_link"

    if any(re.search(r"\b" + re.escape(tw) + r"\b", low) for tw in TOXIC_WORDS):
        return False, "toxic_or_profane"

    # تجاهل التعليقات المكونة من رموز فقط بدون كلمة أو رقم
    if not re.search(r"[a-zA-Z0-9\u0600-\u06FFéèêàùçñ]", txt):
        return False, "symbols_only"

    return True, "ok"


def match_campaign_memory(comment_item, published_records):
    """يطابق التعليق مع ذاكرة الحملة المحفوظة في Published_History/published_log.json."""
    if not published_records:
        return {}

    c_post_id = str(comment_item.get("post_id") or "").strip()
    c_post_text = str(comment_item.get("post_text") or "").lower()
    c_service = str(comment_item.get("service") or "").lower()

    for rec in reversed(published_records):
        yt_id = str((rec.get("buffer_youtube") or {}).get("post_id") or "")
        tt_id = str((rec.get("buffer_tiktok") or {}).get("post_id") or "")
        if c_post_id and c_post_id in (yt_id, tt_id):
            return rec

    if c_post_text:
        best_rec = None
        best_overlap = 0
        post_words = set(re.findall(r"[a-z0-9]{3,}", c_post_text))
        for rec in reversed(published_records):
            ref_blob = " ".join(
                [
                    str(rec.get("youtube_title") or ""),
                    str(rec.get("tiktok_caption") or ""),
                    str(rec.get("campaign_name") or ""),
                ]
            ).lower()
            ref_words = set(re.findall(r"[a-z0-9]{3,}", ref_blob))
            overlap = len(post_words & ref_words)
            if overlap > best_overlap:
                best_overlap = overlap
                best_rec = rec
        if best_rec and best_overlap >= 2:
            return best_rec

    # آخر فيديو منشور على نفس المنصة كمرجع احتياطي
    for rec in reversed(published_records):
        if c_service == "youtube" and rec.get("buffer_youtube"):
            return rec
        if c_service == "tiktok" and rec.get("buffer_tiktok"):
            return rec
    return published_records[-1]


# ==============================================================================
# SCHEMA-ADAPTIVE BUFFER GRAPHQL COMMUNITY CLIENT
# ==============================================================================


class BufferCommunityClient:
    def __init__(self, api_key):
        self.api_key = api_key.strip()
        self.endpoints = ["https://api.buffer.com", "https://api.buffer.com/graphql"]
        self.active_endpoint = self.endpoints[0]
        self._type_cache = {}

    def execute(self, query, variables=None):
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
            "User-Agent": "whop-factory-community-bot/1.0",
        }
        payload = {"query": query}
        if variables is not None:
            payload["variables"] = variables

        last_err = ""
        for idx, ep in enumerate([self.active_endpoint] + [e for e in self.endpoints if e != self.active_endpoint]):
            try:
                r = requests.post(ep, headers=headers, json=payload, timeout=45)
                if r.status_code == 404 and idx == 0:
                    continue
                data = r.json() if r.text.strip().startswith("{") else {"raw_text": r.text[:350]}
                if r.status_code in (200, 201):
                    self.active_endpoint = ep
                    return data
                last_err = f"HTTP {r.status_code}: {str(data)[:300]}"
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
            fields {
              name
              args {
                name
                type {
                  name
                  kind
                  ofType {
                    name
                    kind
                    ofType { name kind ofType { name kind } }
                  }
                }
              }
              type {
                name
                kind
                ofType {
                  name
                  kind
                  ofType { name kind ofType { name kind } }
                }
              }
            }
            inputFields {
              name
              type {
                name
                kind
                ofType {
                  name
                  kind
                  ofType { name kind ofType { name kind } }
                }
              }
            }
            enumValues { name }
          }
        }
        """
        res = self.execute(q, {"name": type_name})
        t_obj = (res.get("data") or {}).get("__type")
        self._type_cache[type_name] = t_obj
        return t_obj

    @staticmethod
    def _unwrap_name(t_ref):
        cur = t_ref
        while isinstance(cur, dict):
            if cur.get("name"):
                return cur["name"]
            cur = cur.get("ofType")
        return ""

    @staticmethod
    def _format_gql_type(t_ref):
        if not isinstance(t_ref, dict):
            return "String"
        kind = t_ref.get("kind")
        if kind == "NON_NULL":
            return f"{BufferCommunityClient._format_gql_type(t_ref.get('ofType'))}!"
        if kind == "LIST":
            return f"[{BufferCommunityClient._format_gql_type(t_ref.get('ofType'))}]"
        return t_ref.get("name") or "String"

    def discover_org_and_channels(self):
        q_orgs = """
        query {
          account {
            organizations {
              id
              name
            }
          }
        }
        """
        res = self.execute(q_orgs)
        orgs = ((res.get("data") or {}).get("account") or {}).get("organizations") or []
        if not orgs:
            return [], []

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
                r_ch = self.execute(f'query {{ channels(input: {{ organizationId: "{org_id}" }}) {{ id name service }} }}')
                ch_list = (r_ch.get("data") or {}).get("channels") or []
            for ch in ch_list:
                ch["organization_id"] = org_id
                all_channels.append(ch)

        return orgs, all_channels

    def discover_engagement_schema(self):
        """يكتشف تلقائياً استعلامات قراءة التعليقات والرد عليها المتوفرة فعلياً في Buffer GraphQL."""
        q_root = self.introspect_type("Query") or {}
        m_root = self.introspect_type("Mutation") or {}

        keywords = ("engagement", "comment", "conversation", "interaction", "inbox", "reply")
        read_ops = [
            f for f in (q_root.get("fields") or [])
            if any(k in f["name"].lower() for k in keywords)
        ]
        write_ops = [
            f for f in (m_root.get("fields") or [])
            if any(k in f["name"].lower() for k in keywords)
        ]
        return read_ops, write_ops

    def _build_selection_set_for_item(self, item_type_name, depth=0):
        t_obj = self.introspect_type(item_type_name)
        if not t_obj or not t_obj.get("fields"):
            return "id"

        fields = t_obj.get("fields") or []
        fmap = {f["name"]: f for f in fields}

        # التعامل مع نمط Relay Connection (edges { node { ... } } أو nodes { ... })
        if "edges" in fmap and depth < 2:
            edge_type = self._unwrap_name(fmap["edges"]["type"])
            e_obj = self.introspect_type(edge_type) or {}
            e_map = {f["name"]: f for f in (e_obj.get("fields") or [])}
            if "node" in e_map:
                node_type = self._unwrap_name(e_map["node"]["type"])
                inner = self._build_selection_set_for_item(node_type, depth + 1)
                return f"edges {{ node {{ {inner} }} }}"
        if "nodes" in fmap and depth < 2:
            node_type = self._unwrap_name(fmap["nodes"]["type"])
            inner = self._build_selection_set_for_item(node_type, depth + 1)
            return f"nodes {{ {inner} }}"

        scalar_wants = (
            "id", "text", "body", "content", "message", "status", "type",
            "createdAt", "updatedAt", "channelId", "postId", "externalId",
            "isReplied", "replied", "isAnswered", "answered", "sentiment",
            "authorName", "username", "name", "service",
        )
        selected = []
        for fn in scalar_wants:
            if fn in fmap:
                ft = fmap[fn]["type"]
                t_unwrapped = self.introspect_type(self._unwrap_name(ft))
                kind = (t_unwrapped or {}).get("kind", "SCALAR")
                if kind in ("SCALAR", "ENUM"):
                    selected.append(fn)

        if depth < 1:
            for sub_name in ("author", "sender", "user", "channel", "post"):
                if sub_name in fmap:
                    sub_t = self._unwrap_name(fmap[sub_name]["type"])
                    sub_obj = self.introspect_type(sub_t) or {}
                    sub_scalars = []
                    for sf in (sub_obj.get("fields") or []):
                        if sf["name"] in ("id", "name", "displayName", "username", "handle", "service", "text", "title"):
                            st_u = self.introspect_type(self._unwrap_name(sf["type"]))
                            if (st_u or {}).get("kind", "SCALAR") in ("SCALAR", "ENUM"):
                                sub_scalars.append(sf["name"])
                    if sub_scalars:
                        selected.append(f"{sub_name} {{ {' '.join(sub_scalars)} }}")

        return " ".join(selected) if selected else "id"

    def _build_args_for_read_op(self, op_field, org_id, channel_ids):
        args = op_field.get("args") or []
        if not args:
            return "", "", {}

        var_defs = []
        arg_pass = []
        variables = {}

        for arg in args:
            aname = arg["name"]
            gql_type = self._format_gql_type(arg["type"])
            u_name = self._unwrap_name(arg["type"])
            u_info = self.introspect_type(u_name)

            if aname == "input" and u_info and u_info.get("inputFields"):
                in_obj = {}
                in_map = {f["name"]: f for f in u_info["inputFields"]}
                if "organizationId" in in_map and org_id:
                    in_obj["organizationId"] = org_id
                if "channelIds" in in_map and channel_ids:
                    in_obj["channelIds"] = channel_ids
                elif "channelId" in in_map and channel_ids:
                    in_obj["channelId"] = channel_ids[0]
                if "filter" in in_map:
                    ft_name = self._unwrap_name(in_map["filter"]["type"])
                    ft_info = self.introspect_type(ft_name) or {}
                    f_sub = {}
                    for ff in (ft_info.get("inputFields") or []):
                        if ff["name"] == "channelIds" and channel_ids:
                            f_sub["channelIds"] = channel_ids
                        elif ff["name"] in ("isReplied", "replied", "answered"):
                            f_sub[ff["name"]] = False
                    if f_sub:
                        in_obj["filter"] = f_sub
                if in_obj:
                    var_defs.append(f"${aname}: {gql_type}")
                    arg_pass.append(f"{aname}: ${aname}")
                    variables[aname] = in_obj
            elif aname == "organizationId" and org_id:
                var_defs.append(f"${aname}: {gql_type}")
                arg_pass.append(f"{aname}: ${aname}")
                variables[aname] = org_id
            elif aname == "channelId" and channel_ids:
                var_defs.append(f"${aname}: {gql_type}")
                arg_pass.append(f"{aname}: ${aname}")
                variables[aname] = channel_ids[0]
            elif aname in ("first", "limit"):
                var_defs.append(f"${aname}: {gql_type}")
                arg_pass.append(f"{aname}: ${aname}")
                variables[aname] = 20

        v_header = f"({', '.join(var_defs)})" if var_defs else ""
        a_call = f"({', '.join(arg_pass)})" if arg_pass else ""
        return v_header, a_call, variables

    @staticmethod
    def _extract_items_list(raw_payload):
        if isinstance(raw_payload, list):
            return raw_payload
        if isinstance(raw_payload, dict):
            if isinstance(raw_payload.get("edges"), list):
                return [e["node"] for e in raw_payload["edges"] if isinstance(e, dict) and e.get("node")]
            if isinstance(raw_payload.get("nodes"), list):
                return raw_payload["nodes"]
        return []

    def fetch_unanswered_comments(self, org_id, channels):
        read_ops, write_ops = self.discover_engagement_schema()
        read_names = [f["name"] for f in read_ops]
        write_names = [f["name"] for f in write_ops]
        print(f"🔎 [Buffer Schema Audit] Engagement Queries={read_names} | Mutations={write_names}")

        if not read_ops:
            print("ℹ️ [Buffer Community API] No public engagement/comment query exposed on this API token yet.")
            return [], write_ops

        ch_by_id = {c["id"]: c for c in channels if c.get("id")}
        channel_ids = list(ch_by_id.keys())

        # تفضيل الاستعلامات التي ترجع قوائم التعليقات/المحادثات
        priority = sorted(
            read_ops,
            key=lambda f: (
                0 if any(k in f["name"].lower() for k in ("comments", "engagements", "conversations")) else 1,
                len(f["name"]),
            ),
        )

        normalized = []
        for op in priority[:4]:
            op_name = op["name"]
            ret_type = self._unwrap_name(op["type"])
            sel = self._build_selection_set_for_item(ret_type)
            v_hdr, a_call, variables = self._build_args_for_read_op(op, org_id, channel_ids)
            q = f"query FetchEngagements{v_hdr} {{ {op_name}{a_call} {{ {sel} }} }}"
            res = self.execute(q, variables or None)
            if res.get("errors"):
                print(f"   ⚠️ Query '{op_name}' note: {str(res['errors'])[:220]}")
                continue

            raw_data = (res.get("data") or {}).get(op_name)
            items = self._extract_items_list(raw_data)
            if not items:
                continue

            for it in items:
                if not isinstance(it, dict):
                    continue
                if it.get("isReplied") is True or it.get("replied") is True or it.get("isAnswered") is True:
                    continue
                cid = str(it.get("id") or "").strip()
                txt = str(it.get("text") or it.get("body") or it.get("content") or it.get("message") or "").strip()
                if not cid or not txt:
                    continue

                author_obj = it.get("author") or it.get("sender") or it.get("user") or {}
                author_name = (
                    it.get("authorName")
                    or (author_obj.get("name") if isinstance(author_obj, dict) else "")
                    or (author_obj.get("username") if isinstance(author_obj, dict) else "")
                    or ""
                )
                ch_obj = it.get("channel") or {}
                ch_id = it.get("channelId") or (ch_obj.get("id") if isinstance(ch_obj, dict) else "")
                svc = (
                    it.get("service")
                    or (ch_obj.get("service") if isinstance(ch_obj, dict) else "")
                    or (ch_by_id.get(ch_id, {}).get("service") if ch_id else "")
                )
                post_obj = it.get("post") or {}
                post_id = it.get("postId") or (post_obj.get("id") if isinstance(post_obj, dict) else "")
                post_text = (post_obj.get("text") or post_obj.get("title") or "") if isinstance(post_obj, dict) else ""

                normalized.append(
                    {
                        "comment_id": cid,
                        "channel_id": str(ch_id or ""),
                        "service": str(svc or "").lower(),
                        "post_id": str(post_id or ""),
                        "post_text": str(post_text or ""),
                        "author_name": str(author_name or ""),
                        "text": txt,
                        "created_at": str(it.get("createdAt") or ""),
                    }
                )
            if normalized:
                print(f"📥 [Buffer Community] Found {len(normalized)} unanswered item(s) via '{op_name}'.")
                break

        return normalized, write_ops

    def send_reply(self, comment_item, reply_text, write_ops):
        if not write_ops:
            print("ℹ️ [Buffer Community API] No reply mutation exposed in current GraphQL schema.")
            return False

        reply_ops = sorted(
            write_ops,
            key=lambda f: (0 if "reply" in f["name"].lower() else 1, len(f["name"])),
        )

        for op in reply_ops[:3]:
            op_name = op["name"]
            args = op.get("args") or []
            var_defs = []
            arg_pass = []
            variables = {}

            for arg in args:
                aname = arg["name"]
                gql_type = self._format_gql_type(arg["type"])
                u_name = self._unwrap_name(arg["type"])
                u_info = self.introspect_type(u_name)

                if aname == "input" and u_info and u_info.get("inputFields"):
                    in_map = {f["name"]: f for f in u_info["inputFields"]}
                    in_obj = {}
                    for id_key in ("commentId", "engagementId", "conversationId", "parentId", "id"):
                        if id_key in in_map:
                            in_obj[id_key] = comment_item["comment_id"]
                            break
                    for txt_key in ("text", "body", "message", "content", "replyText"):
                        if txt_key in in_map:
                            in_obj[txt_key] = reply_text
                            break
                    if "channelId" in in_map and comment_item.get("channel_id"):
                        in_obj["channelId"] = comment_item["channel_id"]
                    if in_obj:
                        var_defs.append(f"${aname}: {gql_type}")
                        arg_pass.append(f"{aname}: ${aname}")
                        variables[aname] = in_obj
                elif aname in ("commentId", "engagementId", "conversationId", "id"):
                    var_defs.append(f"${aname}: {gql_type}")
                    arg_pass.append(f"{aname}: ${aname}")
                    variables[aname] = comment_item["comment_id"]
                elif aname in ("text", "body", "message", "replyText"):
                    var_defs.append(f"${aname}: {gql_type}")
                    arg_pass.append(f"{aname}: ${aname}")
                    variables[aname] = reply_text

            if not variables:
                continue

            v_hdr = f"({', '.join(var_defs)})"
            a_call = f"({', '.join(arg_pass)})"
            mut = f"mutation SendAutoReply{v_hdr} {{ {op_name}{a_call} {{ __typename }} }}"
            res = self.execute(mut, variables)
            if not res.get("errors"):
                print(f"✅ [Replied via {op_name}] Comment={comment_item['comment_id']} -> '{reply_text}'")
                return True
            print(f"   ⚠️ Mutation '{op_name}' note: {str(res['errors'])[:220]}")

        return False


# ==============================================================================
# LOCAL OLLAMA ADAPTIVE REPLY GENERATOR (ZERO COST + CAMPAIGN SAFE)
# ==============================================================================


def generate_adaptive_reply_ollama(comment_item, campaign_rec):
    comment_txt = comment_item.get("text", "").strip()
    low_c = comment_txt.lower()

    archetype = str(campaign_rec.get("archetype") or "GENERAL_CREATOR_CLIPS").upper()
    brand = str(campaign_rec.get("creator_brand") or campaign_rec.get("campaign_name") or "the creator").strip()
    video_title = str(campaign_rec.get("youtube_title") or campaign_rec.get("tiktok_caption") or "").strip()
    transcript = str(campaign_rec.get("transcript_summary") or "").strip()[:320]
    owner_rules = str(campaign_rec.get("owner_rules") or "Standard compliance").strip()[:200]
    tone_hint = ARCHETYPE_TONE_HINTS.get(archetype, "Warm, natural, casual short-form creator tone.")

    # حماية فورية ضد الأسئلة المالية/التقنية الحساسة على حملات التطبيقات والمنتجات
    if any(tr in low_c for tr in SENSITIVE_CLAIM_TRIGGERS):
        return None, "sensitive_claim_question_skipped"

    prompt = (
        "You are replying as a human short-form video creator on YouTube Shorts / TikTok.\n"
        f"Campaign Niche: {archetype}\n"
        f"Tone Style: {tone_hint}\n"
        f"Video Brand/Topic: {brand}\n"
        f"Video Title: {video_title}\n"
        f"Clip Context: {transcript or 'Short viral clip'}\n"
        f"Compliance Rules (NEVER violate): {owner_rules}\n\n"
        f"Viewer Comment: \"{comment_txt}\"\n\n"
        "Strict rules for your reply:\n"
        "1. Reply in the EXACT SAME language as the viewer comment.\n"
        "2. Keep it very short and human: 3 to 10 words maximum.\n"
        "3. Match the niche tone naturally (max 1 emoji).\n"
        "4. NEVER invent facts, prices, links, promo codes, or guarantees.\n"
        "5. If the comment asks a specific technical/support/pricing question not answered above, output ONLY: SKIP\n"
        "6. Output ONLY the raw reply text with no quotes and no prefix."
    )

    try:
        r = requests.post(
            OLLAMA_URL,
            json={
                "model": OLLAMA_MODEL,
                "prompt": prompt,
                "stream": False,
                "options": {"temperature": 0.65, "num_predict": 42},
            },
            timeout=45,
        )
        if r.status_code != 200:
            return None, f"ollama_http_{r.status_code}"
        raw = str(r.json().get("response") or "").strip()
    except Exception as exc:
        return None, f"ollama_error: {exc}"

    cleaned = raw.splitlines()[0].strip().strip('"\' ')
    cleaned = re.sub(r"\s+", " ", cleaned)
    low_r = cleaned.lower()

    if not cleaned or low_r == "skip" or low_r.startswith("skip "):
        return None, "model_chose_skip"
    if any(low_r.startswith(bp) for bp in AI_META_BAD_PREFIXES):
        return None, "meta_prefix_rejected"
    if re.search(r"https?://|\bwww\.|#", low_r):
        return None, "link_or_hashtag_rejected"
    if len(cleaned) > 105 or len(cleaned.split()) > 15:
        return None, "reply_too_long"
    if any(re.search(r"\b" + re.escape(tw) + r"\b", low_r) for tw in TOXIC_WORDS):
        return None, "toxic_output_rejected"

    return cleaned, "ok"


def set_github_output(key, value):
    out_file = os.environ.get("GITHUB_OUTPUT", "").strip()
    if out_file:
        try:
            with open(out_file, "a", encoding="utf-8") as f:
                f.write(f"{key}={value}\n")
        except Exception:
            pass


def run_check_phase(client):
    orgs, channels = client.discover_org_and_channels()
    if not orgs or not channels:
        print("⏸️ [Community Bot] No Buffer organization/channels accessible.")
        set_github_output("has_comments", "false")
        return 0

    own_names = [
        str(c.get("displayName") or c.get("name") or "").strip()
        for c in channels
    ]
    raw_comments, write_ops = client.fetch_unanswered_comments(orgs[0]["id"], channels)
    if not raw_comments:
        print("✅ [Community Bot] No pending unanswered comments right now.")
        set_github_output("has_comments", "false")
        return 0

    state = load_replied_state()
    replied_set = set(state["replied_ids"])
    per_post = state["per_post_counts"]
    published_records = load_json_safe(PUBLISHED_LOG, [])

    eligible = []
    for item in raw_comments:
        cid = item["comment_id"]
        pid = item.get("post_id") or "default"
        if cid in replied_set:
            continue
        if int(per_post.get(pid, 0)) >= MAX_REPLIES_PER_POST:
            continue
        safe_ok, reason = is_safe_comment_to_reply(item["text"], item.get("author_name", ""), own_names)
        if not safe_ok:
            print(f"   🛡️ Skipped comment {cid} ({reason}).")
            continue

        item["matched_campaign"] = match_campaign_memory(item, published_records)
        eligible.append(item)
        if len(eligible) >= MAX_REPLIES_PER_RUN:
            break

    if not eligible:
        print("✅ [Community Bot] All fetched comments were already handled or filtered by safety guards.")
        set_github_output("has_comments", "false")
        return 0

    save_json_safe(
        PENDING_CACHE,
        {
            "eligible_comments": eligible,
            "has_write_ops": bool(write_ops),
        },
    )
    print(f"🎯 [Community Bot] Queued {len(eligible)} safe comment(s) for local Ollama adaptive replies.")
    set_github_output("has_comments", "true")
    return 0


def run_reply_phase(client):
    cache = load_json_safe(PENDING_CACHE, {})
    eligible = cache.get("eligible_comments") or []
    if not eligible:
        print("⏸️ [Community Bot] No cached comments to process.")
        return 0

    _, write_ops = client.discover_engagement_schema()
    state = load_replied_state()
    replied_count = 0

    for item in eligible[:MAX_REPLIES_PER_RUN]:
        cid = item["comment_id"]
        pid = item.get("post_id") or "default"
        camp_rec = item.get("matched_campaign") or {}

        reply_text, status = generate_adaptive_reply_ollama(item, camp_rec)
        if not reply_text:
            print(f"   ⏭️ Skipped comment {cid} ({status}).")
            continue

        print(
            f"🤖 [Adaptive Reply] Niche={camp_rec.get('archetype', 'GENERAL')} | "
            f"Comment='{item['text'][:60]}' -> Reply='{reply_text}'"
        )

        if client.send_reply(item, reply_text, write_ops):
            state["replied_ids"].append(cid)
            state["per_post_counts"][pid] = int(state["per_post_counts"].get(pid, 0)) + 1
            replied_count += 1
            time.sleep(random.uniform(3.0, 6.5))

    if replied_count > 0:
        save_replied_state(state)

    if os.path.exists(PENDING_CACHE):
        try:
            os.remove(PENDING_CACHE)
        except Exception:
            pass

    print(f"✅ [Community Bot Complete] Sent {replied_count} adaptive human-like reply(ies).")
    return 0


def main():
    if os.environ.get("PAUSE_PIPELINE", "false").lower() == "true":
        print("⏸️ [Paused] PAUSE_PIPELINE is enabled.")
        set_github_output("has_comments", "false")
        sys.exit(0)

    buffer_key = os.environ.get("BUFFER_API_KEY", "").strip()
    if not buffer_key:
        print("⏸️ [Standby] BUFFER_API_KEY secret is missing.")
        set_github_output("has_comments", "false")
        sys.exit(0)

    parser = argparse.ArgumentParser(description="Standalone Adaptive Community Reply Bot")
    parser.add_argument("--check-only", action="store_true", help="Fast zero-Ollama comment check")
    parser.add_argument("--process-pending", action="store_true", help="Generate Ollama replies and send via Buffer")
    args = parser.parse_args()

    client = BufferCommunityClient(buffer_key)
    if args.check_only:
        sys.exit(run_check_phase(client))
    elif args.process_pending:
        sys.exit(run_reply_phase(client))
    else:
        run_check_phase(client)
        if os.path.exists(PENDING_CACHE):
            sys.exit(run_reply_phase(client))
        sys.exit(0)


if __name__ == "__main__":
    main()
