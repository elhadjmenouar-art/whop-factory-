import hashlib
import re

BANNED_PLACEHOLDER_PATTERNS = (
    "complete 4",
    "4 to 6",
    "word hook",
    "reflecting the clip",
    "hook headline",
    "viral hook",
    "catchy shorts",
    "short engaging",
    "clean description",
    "placeholder",
    "insert ",
    "your hook",
    "in english",
    "in french",
    "he did not expect this",
    "il ne s'attendait pas à ça",
    "best moment",
    "un moment fort",
    "what do you think about this? drop a comment!",
    "vous en pensez quoi en commentaire ?",
)

NO_BRAND_TAGS_PATTERNS = (
    r"\bno\s+(?:brand\s+)?tags?\b",
    r"\bdon['’]?t\s+tag(?:\s+the\s+brand|\s+us|\s+anyone|\s+accounts?)?\b",
    r"\bdo\s+not\s+tag(?:\s+the\s+brand|\s+us|\s+anyone|\s+accounts?)?\b",
    r"\bwithout\s+tagging\b",
    r"\bno\s+mentions?\b",
    r"\bdo\s+not\s+mention\s+with\s+@\b",
    r"\bno\s+@\s*tags?\b",
    r"\bne\s+pas\s+tag(?:uer|ger)\b",
    r"\bsans\s+tag\b",
)

FIRST_LINE_TAG_PATTERNS = (
    r"\b(?:tag|mention)\b.{0,45}?\b(?:first\s+line|line\s+1|top\s+line|very\s+beginning|start\s+of\s+(?:the\s+)?caption)\b",
    r"\b(?:first\s+line|line\s+1)\b.{0,45}?\b(?:tag|mention|@)\b",
    r"\bmust\s+tag\b.{0,45}?\bfirst\b",
)

SPECIFIC_FORBIDDEN_TAG_PATTERNS = (
    r"\b(?:don['’]?t|do\s+not|never|avoid)\s+tag(?:ging)?\s+(@[a-zA-Z0-9_.]{2,32})",
    r"\bno\s+(@[a-zA-Z0-9_.]{2,32})\s+tag\b",
)


def contains_placeholder_text(text):
    low = re.sub(r"\s+", " ", str(text or "").strip().lower())
    if not low:
        return True
    if any(p in low for p in BANNED_PLACEHOLDER_PATTERNS):
        return True
    return False


def _dedupe_preserve_order(items):
    out = []
    seen = set()
    for item in items or []:
        s = str(item or "").strip()
        if not s:
            continue
        k = s.lower()
        if k not in seen:
            seen.add(k)
            out.append(s)
    return out


def _trim_word_boundary(text, max_len):
    s = re.sub(r"\s+", " ", str(text or "").strip())
    if max_len <= 0:
        return ""
    if len(s) <= max_len:
        return s
    cut = s[: max_len + 1].rsplit(" ", 1)[0].strip()
    cut = re.sub(r"[\-–—,:;]+$", "", cut).strip()
    return cut if cut else s[:max_len].strip()


def extract_caption_rule_directives(rules_text, campaign_name="", creator_brand=""):
    """Parse deterministic positive, negative, and placement rules for captions."""
    raw = str(rules_text or "").replace("\u2019", "'")
    low = raw.lower()

    forbidden_mentions = set()
    for pat in SPECIFIC_FORBIDDEN_TAG_PATTERNS:
        for m in re.finditer(pat, raw, flags=re.IGNORECASE):
            handle = m.group(1).strip().rstrip(".,;:!?")
            if handle.startswith("@"):
                forbidden_mentions.add(handle.lower())

    forbid_all_mentions = False
    for pat in NO_BRAND_TAGS_PATTERNS:
        m = re.search(pat, low, flags=re.IGNORECASE)
        if m:
            # Make sure it's not only forbidding a single specific handle
            if not forbidden_mentions:
                forbid_all_mentions = True
            else:
                after_snippet = low[m.start() : m.end() + 40]
                if not re.search(r"@[a-z0-9_.]{2,}", after_snippet):
                    forbid_all_mentions = True

    require_mention_first_line = False
    if not forbid_all_mentions:
        require_mention_first_line = any(
            re.search(pat, low, flags=re.IGNORECASE) for pat in FIRST_LINE_TAG_PATTERNS
        )

    # Extract any hashtag explicitly tied to "must include" / "required"
    must_hashtags = []
    for line in raw.splitlines():
        ll = line.lower()
        if any(k in ll for k in ("must include", "must contain", "required hashtag", "caption must", "all posts")):
            for tg in re.findall(r"(?<![a-zA-Z0-9_])#[a-zA-Z][a-zA-Z0-9_]{1,30}", line):
                must_hashtags.append(tg)

    return {
        "forbid_all_mentions": forbid_all_mentions,
        "forbidden_mentions": sorted(forbidden_mentions),
        "require_mention_first_line": require_mention_first_line,
        "must_hashtags": _dedupe_preserve_order(must_hashtags),
        "campaign_name": str(campaign_name or "").strip(),
        "creator_brand": str(creator_brand or "").strip(),
    }


def _strip_mentions_from_text(text, forbid_all=False, forbidden_set=None):
    removed = []
    forbidden_low = {m.lower() for m in (forbidden_set or [])}

    def _repl(match):
        tok = match.group(0)
        tl = tok.lower().rstrip(".,;:!?")
        if forbid_all or tl in forbidden_low:
            removed.append(tok)
            return ""
        return tok

    cleaned = re.sub(r"(?<!\w)@[a-zA-Z0-9_.]{2,35}", _repl, str(text or ""))
    # Clean leftover double spaces per line while preserving newlines
    lines = [re.sub(r"[ \t]{2,}", " ", ln).strip() for ln in cleaned.splitlines()]
    cleaned = "\n".join(ln for ln in lines if ln)
    return cleaned, _dedupe_preserve_order(removed)


def _filter_allowed_mentions(mentions, directives):
    if directives.get("forbid_all_mentions"):
        return []
    forbidden = {m.lower() for m in directives.get("forbidden_mentions", [])}
    out = []
    for m in mentions or []:
        ms = str(m or "").strip()
        if not ms:
            continue
        if not ms.startswith("@"):
            ms = "@" + ms
        if ms.lower() not in forbidden:
            out.append(ms)
    return _dedupe_preserve_order(out)


def verify_and_fix_platform_copy(
    text,
    platform,
    directives,
    required_mentions=None,
    required_hashtags=None,
    fallback_body="",
    max_len=None,
):
    """Deterministically enforce negative tag rules, first-line rules, required tags, and zero placeholders."""
    plat = str(platform or "tiktok").lower()
    raw = str(text or "").strip()
    report = {
        "platform": plat,
        "stripped_mentions": [],
        "added_mentions": [],
        "added_hashtags": [],
        "first_line_enforced": False,
        "replaced_placeholder": False,
        "passed": True,
    }

    if contains_placeholder_text(raw):
        raw = str(fallback_body or "").strip()
        report["replaced_placeholder"] = True

    allowed_req_mentions = _filter_allowed_mentions(required_mentions, directives)
    merged_tags = _dedupe_preserve_order(
        list(directives.get("must_hashtags") or []) + list(required_hashtags or [])
    )
    merged_tags = [t if t.startswith("#") else f"#{t}" for t in merged_tags if t]

    # Step 1: Strip forbidden mentions
    cleaned, removed = _strip_mentions_from_text(
        raw,
        forbid_all=bool(directives.get("forbid_all_mentions")),
        forbidden_set=directives.get("forbidden_mentions"),
    )
    report["stripped_mentions"] = removed

    # Separate body tokens, existing mentions, and existing hashtags
    body_lines = []
    existing_mentions = []
    existing_tags = []
    for ln in cleaned.splitlines():
        b_words = []
        for tok in ln.split():
            if tok.startswith("@") and len(tok) > 1:
                existing_mentions.append(tok.rstrip(".,;:!?"))
            elif tok.startswith("#") and len(tok) > 1:
                existing_tags.append(tok.rstrip(".,;:!?"))
            else:
                b_words.append(tok)
        if b_words:
            body_lines.append(" ".join(b_words))

    body_text = "\n".join(body_lines).strip()
    if contains_placeholder_text(body_text):
        fb_clean, _ = _strip_mentions_from_text(
            fallback_body,
            forbid_all=bool(directives.get("forbid_all_mentions")),
            forbidden_set=directives.get("forbidden_mentions"),
        )
        fb_words = [t for t in fb_clean.split() if not t.startswith(("@", "#"))]
        body_text = " ".join(fb_words).strip() or "Insane Gaming Highlight"
        report["replaced_placeholder"] = True

    # Step 2: Reconcile mentions (never add mentions on YouTube titles or when forbidden)
    is_yt_title = plat == "youtube_title"
    if directives.get("forbid_all_mentions") or is_yt_title:
        final_mentions = []
    else:
        existing_allowed = _filter_allowed_mentions(existing_mentions, directives)
        final_mentions = _dedupe_preserve_order(allowed_req_mentions + existing_allowed)
        existing_low = {m.lower() for m in existing_allowed}
        report["added_mentions"] = [m for m in allowed_req_mentions if m.lower() not in existing_low]

    # Step 3: Reconcile hashtags (dedupe case-insensitively, keep priority tags first)
    generic_tags = {"#fyp", "#viral", "#shorts", "#reels", "#clips", "#foryou"}
    all_tags = _dedupe_preserve_order(merged_tags + existing_tags)
    priority_tags = [t for t in all_tags if t.lower() not in generic_tags]
    tail_generic = [t for t in all_tags if t.lower() in generic_tags]
    ordered_tags = priority_tags + tail_generic
    if is_yt_title:
        yt_title_tags = priority_tags[:2]
        if "#shorts" not in {t.lower() for t in yt_title_tags}:
            yt_title_tags.append("#shorts")
        ordered_tags = yt_title_tags

    existing_tags_low = {t.lower() for t in existing_tags}
    report["added_hashtags"] = [t for t in ordered_tags if t.lower() not in existing_tags_low]

    # Step 4: Assemble respecting first-line mention rule and platform limits
    first_line = bool(directives.get("require_mention_first_line")) and bool(final_mentions) and not is_yt_title
    mention_str = " ".join(final_mentions[:4]).strip()
    tag_str = " ".join(ordered_tags[:8]).strip()

    if is_yt_title:
        limit = max_len or 98
        kept_tags = []
        for tg in ordered_tags:
            cand = " ".join(kept_tags + [tg])
            if len(cand) + 18 <= limit:
                kept_tags.append(tg)
        t_part = " ".join(kept_tags).strip()
        avail = limit - (len(t_part) + 1 if t_part else 0)
        body_fit = _trim_word_boundary(body_text, max(12, avail))
        final_text = f"{body_fit} {t_part}".strip() if t_part else body_fit
    elif first_line:
        report["first_line_enforced"] = True
        if max_len:
            reserved_prefix = f"{mention_str} "
            kept_tags = []
            for tg in ordered_tags:
                cand_tail = " ".join(kept_tags + [tg])
                if len(reserved_prefix) + len(cand_tail) + 14 <= max_len:
                    kept_tags.append(tg)
            t_part = " ".join(kept_tags).strip()
            avail = max_len - len(reserved_prefix) - (len(t_part) + 1 if t_part else 0)
            body_one_line = _trim_word_boundary(body_text, max(8, avail))
            if t_part:
                final_text = f"{mention_str} {body_one_line} {t_part}".strip() if body_one_line else f"{mention_str} {t_part}".strip()
            else:
                final_text = f"{mention_str} {body_one_line}".strip()
        else:
            body_clean = body_text.strip()
            parts = [f"{mention_str} {body_clean}".strip() if body_clean else mention_str]
            if tag_str:
                parts.append(tag_str)
            final_text = "\n".join(parts).strip()
    else:
        if max_len:
            reserved = list(final_mentions[:4])
            for tg in ordered_tags:
                cand = " ".join(reserved + [tg])
                if len(cand) <= max_len - 18:
                    reserved.append(tg)
                elif tg.lower() in ("#ad", "#sponsored") and len(cand) <= max_len:
                    reserved.insert(0, tg)
            tail = " ".join(reserved).strip()
            if not tail:
                final_text = _trim_word_boundary(body_text, max_len)
            else:
                avail = max_len - len(tail) - 1
                if avail < 10:
                    final_text = _trim_word_boundary(tail, max_len)
                else:
                    body_fit = _trim_word_boundary(body_text, avail)
                    final_text = f"{body_fit} {tail}".strip() if body_fit else tail
        else:
            tail_tokens = _dedupe_preserve_order(final_mentions[:4] + ordered_tags[:8])
            tail = " ".join(tail_tokens).strip()
            if body_text and tail:
                final_text = f"{body_text}\n{tail}".strip()
            else:
                final_text = (body_text or tail).strip()

    # Final verification assertions
    low_final = final_text.lower()
    if directives.get("forbid_all_mentions") and "@" in final_text:
        final_text, _ = _strip_mentions_from_text(final_text, forbid_all=True)
        low_final = final_text.lower()
    for fm in directives.get("forbidden_mentions", []):
        if fm in low_final:
            report["passed"] = False
    if first_line and allowed_req_mentions:
        line0 = final_text.splitlines()[0].lower() if final_text else ""
        if allowed_req_mentions[0].lower() not in line0:
            report["passed"] = False
    if contains_placeholder_text(final_text):
        report["passed"] = False

    return final_text.strip(), report


# ==============================================================================
# PERCEPTUAL DEDUPLICATION (imagehash + Pillow fallback + transcript fingerprint)
# ==============================================================================


def normalize_transcript_fingerprint(text):
    tokens = re.findall(r"[a-z0-9]{2,}", str(text or "").lower())
    if len(tokens) < 8:
        return ""
    sample = " ".join(tokens[:80])
    return hashlib.sha256(sample.encode("utf-8")).hexdigest()[:24]


def _dhash_hex_pil(pil_img, hash_size=8):
    gray = pil_img.convert("L").resize((hash_size + 1, hash_size))
    pixels = list(gray.getdata())
    bits = []
    width = hash_size + 1
    for row in range(hash_size):
        offset = row * width
        for col in range(hash_size):
            bits.append("1" if pixels[offset + col] < pixels[offset + col + 1] else "0")
    return f"{int(''.join(bits), 2):0{(hash_size * hash_size) // 4}x}"


def compute_video_phash_signature(video_path, sample_fracs=(0.15, 0.35, 0.55, 0.75)):
    """Sample frames across the rendered MP4 and return a list of hex perceptual hashes."""
    if not video_path:
        return []
    try:
        import cv2
        from PIL import Image
    except Exception:
        return []

    use_imagehash = None
    try:
        import imagehash
        use_imagehash = imagehash
    except Exception:
        pass

    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        return []

    hashes = []
    try:
        total_f = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        if total_f <= 0:
            return []
        for frac in sample_fracs:
            idx = max(0, min(total_f - 1, int(round(total_f * frac))))
            cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
            ok, frame = cap.read()
            if not ok or frame is None:
                continue
            rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            pil_img = Image.fromarray(rgb)
            if use_imagehash is not None:
                hashes.append(str(use_imagehash.phash(pil_img)))
            else:
                hashes.append(_dhash_hex_pil(pil_img))
    except Exception:
        return []
    finally:
        cap.release()

    return hashes


def phash_hamming_distance(hex_a, hex_b):
    try:
        a = str(hex_a or "").strip()
        b = str(hex_b or "").strip()
        if not a or not b or len(a) != len(b):
            return 999
        return bin(int(a, 16) ^ int(b, 16)).count("1")
    except Exception:
        return 999


def is_phash_duplicate(sig_a, sig_b, max_dist=8, min_matches=2):
    if not sig_a or not sig_b:
        return False
    needed = min(min_matches, len(sig_a), len(sig_b))
    matches = 0
    for ha in sig_a:
        best = min((phash_hamming_distance(ha, hb) for hb in sig_b), default=999)
        if best <= max_dist:
            matches += 1
    return matches >= max(1, needed)


def find_duplicate_in_history(phash_sig, transcript_fp, history_records, max_dist=8, min_matches=2):
    """Check candidate hashes and transcript fingerprint against existing history entries."""
    for rec in history_records or []:
        if not isinstance(rec, dict):
            continue
        hist_sig = rec.get("clip_phash_signature") or []
        if phash_sig and hist_sig and is_phash_duplicate(phash_sig, hist_sig, max_dist=max_dist, min_matches=min_matches):
            return True, f"perceptual_hash_match:{rec.get('video_file', 'unknown')}"
        hist_tfp = str(rec.get("transcript_fingerprint") or "").strip()
        if not hist_tfp and rec.get("transcript_summary"):
            hist_tfp = normalize_transcript_fingerprint(rec.get("transcript_summary"))
        if transcript_fp and hist_tfp and transcript_fp == hist_tfp:
            return True, f"transcript_fingerprint_match:{rec.get('video_file', 'unknown')}"
    return False, ""
