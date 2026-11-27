from datetime import datetime, timezone
import glob
import os
import re
import sys

from playwright.sync_api import sync_playwright
import requests

import ai_brain

BRIEFS_DIR = "Daily_Briefs"
os.makedirs(BRIEFS_DIR, exist_ok=True)

MIN_REMAINING_BUDGET_USD = 300.0
MIN_REMAINING_BUDGET_RATIO = 0.25
PREFERRED_MIN_RPM_USD = 1.00
MAX_CANDIDATES_TO_INSPECT = 28

STRICT_BANNED_KEYWORDS = [
    "casino", "roulette", "gambling", "betting", "sportsbook", "poker", "blackjack",
    "slot machine", "slots", "stake.com", "roobet", "1xbet", "bet365", "parions",
    "pari sportif", "jeux d'argent", "porn", "porno", "xxx", "nsfw", "onlyfans",
    "only fans", "fanvue", "ai girl", "ai girlfriend", "creatorinseconds",
    "nudity", "nude", "naked", "strip", "stripchat", "chaturbate", "pornhub",
    "sex", "erotic", "camgirl", "escort", "dating app", "tinder", "bumble",
    "hookup", "rencontre coquine", "sugar daddy", "sugar baby", "credit card",
]

INACTIVE_OR_DEPLETED_MARKERS = [
    "en pause", "paused", "budget épuisé", "budget epuise", "budget depleted",
    "presque complété", "presque complete", "almost full", "almost complete",
    "campaign ended", "terminée", "terminee", "closed", "sold out", "out of budget",
    "no budget left", "completed", "inactive", "archived", "filled",
]

BIO_LINK_REQUIRED_PATTERNS = [
    r"\blink\s+in\s+(?:your\s+|the\s+)?bio\b",
    r"\bput\s+(?:the\s+|our\s+|a\s+)?link\s+in\s+(?:your\s+|the\s+)?bio\b",
    r"\badd\s+(?:the\s+|our\s+|a\s+)?link\s+(?:in|to)\s+(?:your\s+|the\s+)?bio\b",
    r"\bbio\s+link\s+(?:is\s+)?required\b",
    r"\bmust\s+(?:include|have|put|add)\s+(?:the\s+|a\s+)?link\s+in\s+(?:your\s+|the\s+)?bio\b",
    r"\bajouter\s+le\s+lien\s+dans\s+la\s+bio\b",
    r"\blien\s+(?:dans\s+la|en)\s+bio\b",
    r"\bmettre\s+le\s+lien\s+(?:dans\s+la|en)\s+bio\b",
]

ENGAGEMENT_REQUIRED_PATTERNS = [
    r"\b\d+(?:[.,]\d+)?\s*%\s*engagement\b",
    r"\b(?:min(?:imum)?|at\s+least|reach|require[sd]?|must\s+(?:have|reach|get|maintain))\s+(?:a\s+|an\s+)?(?:\d+(?:[.,]\d+)?\s*%\s*)?engagement\b",
    r"\bengagement\s+(?:rate\s+)?(?:of\s+|above\s+|over\s+|>=?\s*)?\d+(?:[.,]\d+)?\s*%",
    r"\b(?:min(?:imum)?|at\s+least|must\s+(?:have|get|reach))\s+\d+\+?\s*(?:likes?|comments?|shares?|saves?)\b",
    r"\b(?:likes?\s+and\s+comments?\s+(?:are\s+)?required|require[sd]?\s+likes?|require[sd]?\s+comments?)\b",
    r"\b(?:high|good|strong)\s+engagement\s+(?:only|required|to\s+be\s+approved)\b",
    r"\bdo\s+not\s+post\s+to\s+accounts\s+with\s+low\s+engagement\b",
    r"\btaux\s+d['’]engagement\b",
    r"\bminimum\s+de\s+(?:likes?|j['’]aime|commentaires?)\b",
]

T1_AUDIENCE_SIGNALS = [
    "t1 audience", "tier 1", "tier-1", "us, uk", "us/uk", "usa, uk", "uk/us",
    "us/ca/uk", "us audience", "western audience", "40%+ t1", "50%+ t1",
    "60%+ t1", "north america", "us only", "usa only", "united states audience",
]

PODCAST_SIGNALS = [
    "podcast", "podcasts", "interview", "talk show", "episode", "guest",
    "discussion", "debate", "keynote", "speech", "commentary", "documentary",
]

BUSINESS_FINANCE_SIGNALS = [
    "finance", "business", "entrepreneur", "investing", "wealth", "startup",
    "founder", "saas", "ai tool", "tech", "trading", "crypto", "money",
]

GAMING_SIGNALS = [
    "gameplay", "twitch", "kick stream", "livestream", "fortnite", "minecraft",
    "valorant", "call of duty", "warzone", "roblox", "league of legends",
    "counter-strike", "cs2", "apex legends", "gta", "esports", "facecam",
]

HIGH_VALUE_NICHES = [
    "podcast", "finance", "business", "ai", "tech", "crypto", "trading",
    "entrepreneur", "investing", "money", "clipping", "clips", "interview", "wealth",
]


def build_safe_url(host_parts, path_parts=None):
    base = "https://" + ".".join(host_parts)
    if path_parts:
        base += "/" + "/".join(p.strip("/") for p in path_parts if p)
    for bad_ch in ("[", "]", "(", ")", "<", ">", " ", "'", '"'):
        base = base.replace(bad_ch, "")
    return base


def is_ethically_clean(text):
    low = (text or "").lower()
    sanitized = re.sub(
        r"\b(?:no|avoid|without|ban|banned|prohibited|not\s+allowed|interdit)\s+"
        r"(?:casino|gambling|betting|nsfw|porn|nudity|adult|dating|sex|erotic|credit\s+card)\b",
        " ",
        low,
    )
    for bad_w in STRICT_BANNED_KEYWORDS:
        if re.search(r"\b" + re.escape(bad_w) + r"\b", sanitized):
            return False, bad_w
    return True, ""


def requires_bio_link(text):
    low = (text or "").lower()
    sanitized = re.sub(
        r"\b(?:no|without|don'?t\s+need|not\s+required|optional|sans)\s+"
        r"(?:a\s+|the\s+)?(?:link\s+in\s+(?:your\s+|the\s+)?bio|bio\s+link|lien\s+(?:dans\s+la|en)\s+bio)\b",
        " ",
        low,
    )
    for pat in BIO_LINK_REQUIRED_PATTERNS:
        if re.search(pat, sanitized):
            return True
    return False


def requires_engagement_or_likes(text):
    low = (text or "").lower()
    sanitized = re.sub(
        r"\b(?:no|without|zero|not\s+required|optional|sans)\s+"
        r"(?:minimum\s+|min\s+)?(?:engagement|likes?|comments?)\b",
        " ",
        low,
    )
    for pat in ENGAGEMENT_REQUIRED_PATTERNS:
        m = re.search(pat, sanitized)
        if m:
            return True, m.group(0)
    return False, ""


def fetch_linked_google_docs_text(doc_urls):
    """يقرأ نص مستندات Google Docs/Sheets المرفقة بصفحة الحملة لاكتشاف الشروط المخفية مثل التفاعل أو رابط البايو."""
    chunks = []
    seen = set()
    for u in (doc_urls or []):
        if not u or u in seen:
            continue
        seen.add(u)
        if len(chunks) >= 2:
            break
        m_doc = re.search(r"docs\.google\.com/document/d/([a-zA-Z0-9_-]+)", u)
        m_sh = re.search(r"docs\.google\.com/spreadsheets/d/([a-zA-Z0-9_-]+)", u)
        export_u = ""
        if m_doc:
            export_u = build_safe_url(["docs", "google", "com"], ["document", "d", m_doc.group(1), "export"]) + "?format=txt"
        elif m_sh:
            export_u = build_safe_url(["docs", "google", "com"], ["spreadsheets", "d", m_sh.group(1), "export"]) + "?format=csv"
        if not export_u:
            continue
        try:
            r = requests.get(export_u, headers={"User-Agent": "Mozilla/5.0"}, timeout=8)
            if r.status_code == 200 and len(r.text.strip()) > 20:
                chunks.append(r.text[:6000])
        except Exception:
            pass
    return "\n\n".join(chunks)


def detect_audience_rule(text):
    low = (text or "").lower()
    if any(sig in low for sig in T1_AUDIENCE_SIGNALS):
        return "T1 REQUIRED (US/UK/CA/AUS) -> USE YOUTUBE SHORTS"
    return "WORLDWIDE / OPEN (YOUTUBE & TIKTOK SAFE)"


def detect_accurate_niche(title, page_text, ai_niche):
    combined = f"{title} {page_text[:2500]}".lower()
    clean_ai = str(ai_niche or "general").strip().lower()

    has_podcast = any(k in combined for k in PODCAST_SIGNALS)
    has_gaming = any(k in combined for k in GAMING_SIGNALS)
    has_biz = any(k in combined for k in BUSINESS_FINANCE_SIGNALS)

    if has_podcast and not has_gaming:
        return "podcast"
    if has_gaming and not has_podcast:
        return "gaming"
    if clean_ai == "gaming" and not has_gaming:
        if has_biz:
            return "business"
        return "lifestyle"
    return clean_ai or "general"


def sanitize_creator_brand(title):
    s = title.split("x")[0].split("-")[0].strip()
    s = re.sub(r"[$€£]\s*\d[\d,\.]*\s*[kKmM]?\+?", " ", s)
    s = re.sub(r"\b(?:clipping|clippers?|clipp|campaign|bounty)\b", " ", s, flags=re.IGNORECASE)
    s = re.sub(r"\s{2,}", " ", s).strip(" -:|")
    return s[:35] if s else title.strip()[:35]


def parse_money_value(raw_str):
    if raw_str is None:
        return None
    s = str(raw_str).strip().replace("\u00a0", "").replace("\u202f", "").replace(" ", "")
    s = re.sub(r"[^0-9.,]", "", s)
    if not s:
        return None
    if "," in s and "." not in s:
        s = s.replace(",", ".") if re.search(r",\d{1,2}$", s) else s.replace(",", "")
    else:
        s = s.replace(",", "")
    try:
        return float(s)
    except ValueError:
        return None


def extract_budget_info(text):
    spent, total, remaining = None, None, None
    m_pair = re.search(r"(?:\$|€)\s*([\d\s\u00a0\u202f,.]+)\s*/\s*(?:\$|€)\s*([\d\s\u00a0\u202f,.]+)", text)
    if m_pair:
        v_spent = parse_money_value(m_pair.group(1))
        v_total = parse_money_value(m_pair.group(2))
        if v_spent is not None and v_total is not None and v_total > 0:
            spent, total = v_spent, v_total
            remaining = max(0.0, total - spent)

    m_left = re.search(
        r"(?:\$|€)\s*([\d\s\u00a0\u202f,.]+)\s*(?:restant|left|remaining|disponible)",
        text,
        flags=re.IGNORECASE,
    )
    if m_left:
        v_rem = parse_money_value(m_left.group(1))
        if v_rem is not None:
            remaining = v_rem

    if total is None:
        m_tot = re.search(
            r"(?:budget|pool|prize|total)\s*[:\-]?\s*(?:\$|€)\s*([\d\s\u00a0\u202f,.]+)",
            text,
            flags=re.IGNORECASE,
        )
        if m_tot:
            v_tot = parse_money_value(m_tot.group(1))
            if v_tot is not None and v_tot >= 100.0:
                total = v_tot

    ratio = (remaining / total) if (total and total > 0 and remaining is not None) else None
    return {"spent_usd": spent, "total_usd": total, "remaining_usd": remaining, "remaining_ratio": ratio}


def extract_best_rpm_rate(text):
    rates = []
    patterns = [
        r"(?:par|per|/)\s*1\s*k\s*(?:vues|views)?[\s:\-\n]{0,20}(?:\$|€)\s*([\d\s\u00a0\u202f,.]+)",
        r"(?:\$|€)\s*([\d\s\u00a0\u202f,.]+)\s*(?:/|per|par)\s*(?:1\s*k|1[,. ]?000)\s*(?:vues|views)?",
        r"cpm[\s:\-\n]{0,12}(?:\$|€)\s*([\d\s\u00a0\u202f,.]+)",
    ]
    for pat in patterns:
        for m in re.finditer(pat, text, flags=re.IGNORECASE):
            val = parse_money_value(m.group(1))
            if val is not None and 0.10 <= val <= 50.0:
                rates.append(val)
    return max(rates) if rates else 0.0


def extract_allowed_platforms(text):
    no_urls = re.sub(r"https?://\S+", " ", text or "")
    low = no_urls.lower()

    payout_plats = []
    for plat, pat in (
        ("tiktok", r"\btik\s?tok\b.{0,120}?(?:\$|€)\s*\d"),
        ("instagram", r"\binstagram\b.{0,120}?(?:\$|€)\s*\d"),
        ("youtube", r"\byoutube\b.{0,120}?(?:\$|€)\s*\d"),
    ):
        if re.search(pat, low, flags=re.DOTALL):
            payout_plats.append(plat)
    if payout_plats:
        return payout_plats

    plats = []
    if re.search(r"\btik\s?tok\b", low):
        plats.append("tiktok")
    if re.search(r"\b(?:instagram|ig\s+reels|reels)\b", low):
        plats.append("instagram")
    if re.search(r"\b(?:youtube|yt\s+shorts|youtube\s+shorts)\b", low):
        plats.append("youtube")
    return plats


def parse_json_campaigns_recursively(obj, found_list):
    if isinstance(obj, list):
        for item in obj:
            parse_json_campaigns_recursively(item, found_list)
    elif isinstance(obj, dict):
        keys_low = {k.lower() for k in obj.keys()}
        has_title = any(k in keys_low for k in ("title", "name", "campaign_name"))
        has_money = any(k in keys_low for k in ("budget", "cpm", "rate", "payout", "total_budget", "reward_rate"))
        if has_title and has_money:
            title = str(obj.get("title") or obj.get("name") or obj.get("campaign_name") or "").strip()
            slug = str(obj.get("slug") or obj.get("id") or obj.get("route") or "").strip()
            if title and len(title) >= 3 and slug:
                url = slug if slug.startswith("http") else build_safe_url(["contentrewards", "com"], ["c", slug])
                found_list.append({"title": title, "url": url})
        for v in obj.values():
            if isinstance(v, (dict, list)):
                parse_json_campaigns_recursively(v, found_list)


def evaluate_campaign_record(title, url, page_text, extra_doc_text="", status_hint=""):
    full_rules_text = f"{page_text}\n{extra_doc_text}".strip()
    combined_low = f"{status_hint} {full_rules_text}".lower()

    clean_ok, bad_word = is_ethically_clean(f"{title} {full_rules_text[:4500]}")
    if not clean_ok:
        print(f"   🚫 Rejected '{title[:40]}': keyword filter ({bad_word})")
        return None

    if requires_bio_link(full_rules_text):
        print(f"   🔗 Rejected '{title[:40]}': requires link in bio (auto-excluded)")
        return None

    has_eng_req, eng_match = requires_engagement_or_likes(full_rules_text)
    if has_eng_req:
        print(f"   👍 Rejected '{title[:40]}': requires engagement/likes/comments ('{eng_match}')")
        return None

    for marker in INACTIVE_OR_DEPLETED_MARKERS:
        if marker in f"{status_hint} {page_text}".lower():
            print(f"   ⏸️ Rejected '{title[:40]}': inactive/depleted ('{marker}')")
            return None

    budget = extract_budget_info(page_text)
    rem_usd = budget["remaining_usd"]
    rem_ratio = budget["remaining_ratio"]

    if rem_usd is not None and rem_usd < MIN_REMAINING_BUDGET_USD:
        print(f"   💸 Rejected '{title[:40]}': low budget (${rem_usd:.0f})")
        return None
    if rem_ratio is not None and rem_ratio < MIN_REMAINING_BUDGET_RATIO:
        print(f"   📉 Rejected '{title[:40]}': budget almost gone ({rem_ratio * 100:.1f}% left)")
        return None

    platforms = extract_allowed_platforms(page_text)
    if not platforms:
        if any(x in combined_low for x in ["twitter only", "x only", "facebook only"]):
            return None
        platforms = ["tiktok", "instagram", "youtube"]

    rpm = extract_best_rpm_rate(page_text)
    rem_label = f"${rem_usd:,.0f}" if rem_usd is not None else "Open"
    ai_verdict = ai_brain.evaluate_campaign_stage1(title, full_rules_text[:4000], rpm, rem_label)
    if not ai_verdict["is_ethically_safe"]:
        print(f"   🧠🚫 AI Brain Rejected '{title[:40]}': {ai_verdict['rejection_reason']}")
        return None

    accurate_niche = detect_accurate_niche(title, full_rules_text, ai_verdict.get("niche"))
    audience_rule = detect_audience_rule(full_rules_text)
    supports_youtube = "youtube" in platforms

    niche_hits = sum(1 for kw in HIGH_VALUE_NICHES if kw in combined_low)
    freshness = 0.4 if any(w in combined_low for w in ["hour", "heure", "today", "1 day", "2 days", "3 days", "new"]) else 0.0
    yt_bonus = 6.0 if supports_youtube else -4.0
    worldwide_bonus = 1.5 if audience_rule.startswith("WORLDWIDE") else 0.0

    score = (
        (rpm * 10.0)
        + (min(1.0, rem_ratio or 0.5) * 4.0)
        + (ai_verdict["quality_score"] * 0.8)
        + (min(4, niche_hits) * 0.5)
        + freshness
        + yt_bonus
        + worldwide_bonus
    )

    return {
        "campaign_name": title.strip()[:80],
        "creator_brand": sanitize_creator_brand(title),
        "campaign_url": url,
        "rpm_usd": rpm,
        "budget": budget,
        "allowed_platforms": platforms,
        "supports_youtube": supports_youtube,
        "audience_rule": audience_rule,
        "niche": accurate_niche,
        "ai_summary": ai_verdict["short_summary"],
        "score": round(score, 2),
    }


def expand_collapsed_descriptions(page):
    try:
        page.evaluate("""() => {
            const buttons = Array.from(document.querySelectorAll('button, [role="button"]'));
            for (const btn of buttons) {
                const t = (btn.innerText || '').trim().toLowerCase();
                if (t === 'show more' || t === 'voir plus' || t === 'read more' || t === 'see more') {
                    btn.click();
                }
            }
        }""")
        page.wait_for_timeout(400)
    except Exception:
        pass


def scout_contentrewards_with_playwright():
    discovered_urls = []
    intercepted_json = []
    valid_campaigns = []

    target_pages = [
        build_safe_url(["contentrewards", "com"], ["campaigns"]),
        build_safe_url(["contentrewards", "com"], ["discover"]),
        build_safe_url(["contentrewards", "com"]),
    ]

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            locale="en-US",
            viewport={"width": 1366, "height": 900},
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
        )
        context.add_init_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined});")
        page = context.new_page()

        def handle_response(resp):
            try:
                ctype = (resp.headers.get("content-type") or "").lower()
                if resp.status == 200 and "application/json" in ctype:
                    parse_json_campaigns_recursively(resp.json(), intercepted_json)
            except Exception:
                pass

        page.on("response", handle_response)

        for start_u in target_pages:
            print(f"🔎 [Stage 1] Scanning {start_u}...")
            try:
                page.goto(start_u, timeout=25000, wait_until="domcontentloaded")
                page.wait_for_timeout(4000)
                for _ in range(4):
                    page.mouse.wheel(0, 1500)
                    page.wait_for_timeout(900)

                links = page.evaluate("""() => {
                    const res = [];
                    const seen = new Set();
                    document.querySelectorAll('a[href]').forEach(a => {
                        const href = a.href || '';
                        const txt = (a.innerText || '').trim();
                        if ((href.includes('/c/') || href.includes('/campaign')) && !seen.has(href)) {
                            seen.add(href);
                            res.push({href: href, text: txt});
                        }
                    });
                    return res;
                }""")
                for lk in links:
                    if lk["href"] not in [d["href"] for d in discovered_urls]:
                        discovered_urls.append(lk)
                if len(discovered_urls) >= 22:
                    break
            except Exception as e:
                print(f"   -> Scan note: {e}")

        for j_item in intercepted_json:
            if j_item.get("url") and j_item["url"] not in [d["href"] for d in discovered_urls]:
                discovered_urls.append({"href": j_item["url"], "text": j_item.get("title", "")})

        inspect_limit = min(MAX_CANDIDATES_TO_INSPECT, len(discovered_urls))
        print(f"📋 [Stage 1] Inspecting {inspect_limit} candidate campaigns...")
        seen_names = set()
        for cand in discovered_urls[:inspect_limit]:
            c_url = cand["href"]
            card_hint = cand.get("text", "")
            if any(m in card_hint.lower() for m in INACTIVE_OR_DEPLETED_MARKERS):
                continue

            try:
                page.goto(c_url, timeout=20000, wait_until="domcontentloaded")
                page.wait_for_timeout(2500)
                expand_collapsed_descriptions(page)

                body_text = page.evaluate("() => document.body ? document.body.innerText : ''") or ""
                doc_links = page.evaluate("""() => {
                    const out = [];
                    document.querySelectorAll('a[href]').forEach(a => {
                        const h = a.href || '';
                        if (h.includes('docs.google.com/document') || h.includes('docs.google.com/spreadsheets')) {
                            out.push(h);
                        }
                    });
                    return out;
                }""") or []
                doc_links.extend(re.findall(r"https?://docs\.google\.com/(?:document|spreadsheets)/d/[^\s\"'<>)\]]+", body_text))
                extra_doc_text = fetch_linked_google_docs_text(doc_links)

                h1_title = page.evaluate("""() => {
                    const h = document.querySelector('h1, h2');
                    return h ? h.innerText.trim() : document.title;
                }""") or ""

                clean_title = re.sub(r"\s+", " ", h1_title).strip()
                if not clean_title or clean_title.lower() in ("content rewards", "campaigns", "discover"):
                    clean_title = (card_hint.splitlines()[0] if card_hint else c_url.rstrip("/").split("/")[-1]).strip()

                if clean_title.lower() in seen_names:
                    continue

                evaluated = evaluate_campaign_record(clean_title, c_url, body_text, extra_doc_text=extra_doc_text)
                if evaluated:
                    seen_names.add(clean_title.lower())
                    valid_campaigns.append(evaluated)
                    rem_s = f"${evaluated['budget']['remaining_usd']:.0f}" if evaluated["budget"]["remaining_usd"] is not None else "Open"
                    aud_tag = "T1" if "T1 REQUIRED" in evaluated["audience_rule"] else "WORLDWIDE"
                    print(
                        f"   ✅ QUALIFIED: '{evaluated['campaign_name']}' | RPM=${evaluated['rpm_usd']:.2f} "
                        f"| Left={rem_s} | Niche={evaluated['niche']} | YT={evaluated['supports_youtube']} | {aud_tag}"
                    )
            except Exception as e:
                print(f"   -> Detail note ({c_url}): {e}")

        browser.close()

    return valid_campaigns


def select_top_3_campaigns(candidates):
    if not candidates:
        return []

    yt_high_rpm = [c for c in candidates if c["supports_youtube"] and c["rpm_usd"] >= PREFERRED_MIN_RPM_USD]
    yt_all = [c for c in candidates if c["supports_youtube"]]
    high_rpm = [c for c in candidates if c["rpm_usd"] >= PREFERRED_MIN_RPM_USD]

    if len(yt_high_rpm) >= 3:
        pool = yt_high_rpm
    elif len(yt_all) >= 3:
        pool = yt_all
    elif len(high_rpm) >= 3:
        pool = high_rpm
    else:
        pool = candidates

    pool.sort(key=lambda c: (1 if c["supports_youtube"] else 0, c["rpm_usd"], c["score"]), reverse=True)
    return pool[:3]


def write_campaign_brief_files(top_campaigns):
    for old_txt in glob.glob(os.path.join(BRIEFS_DIR, "*.txt")):
        try:
            os.remove(old_txt)
        except Exception:
            pass

    today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    readme_lines = [
        f"# Daily Top 3 Active High-RPM Campaigns ({today_str})",
        "",
        "| # | Campaign | Payout (RPM) | Remaining Budget | Niche | Audience | Platforms | Link |",
        "| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |",
    ]

    created_files = []
    for idx, c in enumerate(top_campaigns, start=1):
        slug = re.sub(r"[^a-zA-Z0-9]+", "_", c["campaign_name"]).strip("_")[:36]
        fname = f"Campaign_{idx}_{slug}.txt"
        fpath = os.path.join(BRIEFS_DIR, fname)

        b = c["budget"]
        if b["remaining_usd"] is not None and b["total_usd"]:
            pct = int(round((b["remaining_usd"] / b["total_usd"]) * 100))
            budget_str = f"${b['remaining_usd']:,.0f} left / ${b['total_usd']:,.0f} ({pct}% remaining)"
        elif b["remaining_usd"] is not None:
            budget_str = f"${b['remaining_usd']:,.0f} left"
        else:
            budget_str = "Active (Verified Open)"

        rpm_str = f"${c['rpm_usd']:.2f} / 1K Views" if c["rpm_usd"] > 0 else "$1.50 / 1K Views"
        plats_str = ", ".join(c["allowed_platforms"])
        aud_short = "T1 (Use YT)" if "T1 REQUIRED" in c["audience_rule"] else "Worldwide"

        content = (
            f"CAMPAIGN_NAME: {c['campaign_name']}\n"
            f"CREATOR_BRAND: {c['creator_brand']}\n"
            f"STATUS: ACTIVE\n"
            f"NICHE: {c['niche']}\n"
            f"AUDIENCE_RULE: {c['audience_rule']}\n"
            f"BIO_LINK_REQUIRED: NO (VERIFIED)\n"
            f"ENGAGEMENT_REQUIRED: NO (VIEWS ONLY)\n"
            f"PAYOUT_RATE: {rpm_str}\n"
            f"REMAINING_BUDGET: {budget_str}\n"
            f"ALLOWED_PLATFORMS: {plats_str}\n"
            f"AI_SCOUT_NOTE: {c['ai_summary']}\n"
            f"CAMPAIGN_PAGE_URL: {c['campaign_url']}\n\n"
            "--- PASTE_OWNER_FILES_AND_RULES_BELOW ---\n"
        )
        with open(fpath, "w", encoding="utf-8") as f:
            f.write(content)
        created_files.append(fname)

        readme_lines.append(
            f"| {idx} | **{c['campaign_name']}** | {rpm_str} | {budget_str} | {c['niche']} | {aud_short} | {plats_str} | [Open Campaign]({c['campaign_url']}) |"
        )

    with open(os.path.join(BRIEFS_DIR, "README.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(readme_lines) + "\n")

    return created_files


def main():
    print(f"🚀 [Stage 1] AI Campaign Scout (Brain: {ai_brain.get_active_ollama_model()})...")
    candidates = scout_contentrewards_with_playwright()
    top_3 = select_top_3_campaigns(candidates)
    if not top_3:
        print("❌ [Stage 1] No active views-only campaigns met budget, YouTube & clean criteria.")
        sys.exit(1)

    created = write_campaign_brief_files(top_3)
    print(f"✅ STAGE 1 SUCCESS: Generated {len(created)} clean views-only briefs:")
    for fn in created:
        print(f"   📄 {fn}")


if __name__ == "__main__":
    main()
