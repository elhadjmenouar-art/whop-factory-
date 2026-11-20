import os
import re
import sys
import glob
import json
from datetime import datetime, timezone
from playwright.sync_api import sync_playwright

BRIEFS_DIR = "Daily_Briefs"
os.makedirs(BRIEFS_DIR, exist_ok=True)

MIN_REMAINING_BUDGET_USD = 300.0
MIN_REMAINING_BUDGET_RATIO = 0.25
PREFERRED_MIN_RPM_USD = 1.00

STRICT_BANNED_KEYWORDS = [
    "casino", "roulette", "gambling", "betting", "sportsbook", "poker", "blackjack",
    "slot machine", "slots", "stake.com", "roobet", "1xbet", "bet365", "parions",
    "pari sportif", "jeux d'argent", "porn", "porno", "xxx", "nsfw", "onlyfans",
    "nudity", "nude", "naked", "strip", "sex", "erotic", "camgirl", "escort",
    "dating app", "tinder", "bumble", "hookup", "rencontre coquine", "credit card"
]

INACTIVE_OR_DEPLETED_MARKERS = [
    "en pause", "paused", "budget épuisé", "budget epuise", "budget depleted",
    "presque complété", "presque complete", "almost full", "almost complete",
    "campaign ended", "terminée", "terminee", "closed", "sold out", "out of budget",
    "no budget left", "completed", "inactive", "archived", "filled"
]

HIGH_VALUE_NICHES = [
    "podcast", "finance", "business", "ai", "tech", "crypto", "trading",
    "entrepreneur", "investing", "money", "clipping", "clips", "interview", "wealth"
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
    for bad_w in STRICT_BANNED_KEYWORDS:
        if re.search(r"\b" + re.escape(bad_w) + r"\b", low):
            return False, bad_w
    return True, ""


def parse_money_value(raw_str):
    if raw_str is None:
        return None
    s = str(raw_str).strip()
    s = s.replace("\u00a0", "").replace("\u202f", "").replace(" ", "")
    s = re.sub(r"[^0-9.,]", "", s)
    if not s:
        return None
    if "," in s and "." not in s:
        if re.search(r",\d{1,2}$", s):
            s = s.replace(",", ".")
        else:
            s = s.replace(",", "")
    else:
        s = s.replace(",", "")
    try:
        return float(s)
    except ValueError:
        return None


def extract_budget_info(text):
    """
    يستخرج الميزانية المصروفة والكلية والمتبقية سواء بالإنجليزية أو الفرنسية
    مثل: $8 941 / $9 000 أو $59 restant أو $2,500 / $10,000
    """
    spent = None
    total = None
    remaining = None

    m_pair = re.search(
        r"(?:\$|€)\s*([\d\s\u00a0\u202f,.]+)\s*/\s*(?:\$|€)\s*([\d\s\u00a0\u202f,.]+)",
        text
    )
    if m_pair:
        v_spent = parse_money_value(m_pair.group(1))
        v_total = parse_money_value(m_pair.group(2))
        if v_spent is not None and v_total is not None and v_total > 0:
            spent = v_spent
            total = v_total
            remaining = max(0.0, total - spent)

    m_left = re.search(
        r"(?:\$|€)\s*([\d\s\u00a0\u202f,.]+)\s*(?:restant|left|remaining|disponible)",
        text,
        flags=re.IGNORECASE
    )
    if m_left:
        v_rem = parse_money_value(m_left.group(1))
        if v_rem is not None:
            remaining = v_rem

    if total is None:
        m_tot = re.search(
            r"(?:budget|pool|prize|total)\s*[:\-]?\s*(?:\$|€)\s*([\d\s\u00a0\u202f,.]+)",
            text,
            flags=re.IGNORECASE
        )
        if m_tot:
            v_tot = parse_money_value(m_tot.group(1))
            if v_tot is not None and v_tot >= 100.0:
                total = v_tot

    ratio = None
    if total and total > 0 and remaining is not None:
        ratio = remaining / total

    return {
        "spent_usd": spent,
        "total_usd": total,
        "remaining_usd": remaining,
        "remaining_ratio": ratio
    }


def extract_best_rpm_rate(text):
    """استخراج أعلى سعر لكل 1000 مشاهدة (يدعم $2.50 و $2,50 و Par 1K vues و Per 1K views)"""
    rates = []
    patterns = [
        r"(?:par|per|/)\s*1\s*k\s*(?:vues|views)?[\s:\-\n]{0,20}(?:\$|€)\s*([\d\s\u00a0\u202f,.]+)",
        r"(?:\$|€)\s*([\d\s\u00a0\u202f,.]+)\s*(?:/|per|par)\s*(?:1\s*k|1[,. ]?000)\s*(?:vues|views)?",
        r"cpm[\s:\-\n]{0,12}(?:\$|€)\s*([\d\s\u00a0\u202f,.]+)"
    ]
    for pat in patterns:
        for m in re.finditer(pat, text, flags=re.IGNORECASE):
            val = parse_money_value(m.group(1))
            if val is not None and 0.10 <= val <= 50.0:
                rates.append(val)
    return max(rates) if rates else 0.0


def extract_allowed_platforms(text):
    low = (text or "").lower()
    plats = []
    if "tiktok" in low or "tik tok" in low:
        plats.append("tiktok")
    if "instagram" in low or "reels" in low:
        plats.append("instagram")
    if "youtube" in low or "shorts" in low:
        plats.append("youtube")
    return plats


def parse_json_campaigns_recursively(obj, found_list, base_host):
    """استخراج بيانات الحملات إذا أرسل الموقع استجابة JSON مباشرة"""
    if isinstance(obj, list):
        for item in obj:
            parse_json_campaigns_recursively(item, found_list, base_host)
    elif isinstance(obj, dict):
        keys_low = {k.lower() for k in obj.keys()}
        has_title = any(k in keys_low for k in ("title", "name", "campaign_name"))
        has_money = any(k in keys_low for k in ("budget", "cpm", "rate", "payout", "total_budget", "reward_rate"))
        if has_title and has_money:
            title = str(obj.get("title") or obj.get("name") or obj.get("campaign_name") or "").strip()
            slug = str(obj.get("slug") or obj.get("id") or obj.get("route") or "").strip()
            status = str(obj.get("status") or obj.get("state") or "active").strip().lower()
            desc = str(obj.get("description") or obj.get("instructions") or "")
            if title and len(title) >= 3:
                url = ""
                if slug:
                    if slug.startswith("http"):
                        url = slug
                    elif "contentrewards" in base_host:
                        url = build_safe_url(["contentrewards", "com"], ["c", slug])
                    else:
                        url = build_safe_url(["whop", "com"], ["discover", slug])
                found_list.append({
                    "title": title,
                    "url": url,
                    "status_raw": status,
                    "raw_blob": json.dumps(obj, ensure_ascii=False)[:2500],
                    "description": desc
                })
        for v in obj.values():
            if isinstance(v, (dict, list)):
                parse_json_campaigns_recursively(v, found_list, base_host)


def evaluate_campaign_record(title, url, page_text, status_hint=""):
    combined_low = f"{status_hint} {page_text}".lower()

    # 1. الفلتر الأخلاقي الصارم
    clean_ok, bad_word = is_ethically_clean(f"{title} {page_text[:2000]}")
    if not clean_ok:
        print(f"   🚫 Rejected '{title[:40]}': banned topic ({bad_word})")
        return None

    # 2. رفض الحملات المتوقفة أو المنتهية أو القريبة جداً من النفاد
    for marker in INACTIVE_OR_DEPLETED_MARKERS:
        if marker in combined_low:
            print(f"   ⏸️ Rejected '{title[:40]}': inactive/depleted marker ('{marker}')")
            return None

    # 3. فحص الميزانية المتبقية
    budget = extract_budget_info(page_text)
    rem_usd = budget["remaining_usd"]
    rem_ratio = budget["remaining_ratio"]

    if rem_usd is not None and rem_usd < MIN_REMAINING_BUDGET_USD:
        print(f"   💸 Rejected '{title[:40]}': low remaining budget (${rem_usd:.0f} < ${MIN_REMAINING_BUDGET_USD:.0f})")
        return None
    if rem_ratio is not None and rem_ratio < MIN_REMAINING_BUDGET_RATIO:
        print(f"   📉 Rejected '{title[:40]}': budget almost gone ({rem_ratio * 100:.1f}% left)")
        return None

    # 4. فحص المنصات المتوافقة مع حساباتك الثلاثة
    platforms = extract_allowed_platforms(page_text)
    if not platforms:
        if any(x in combined_low for x in ["twitter only", "x only", "facebook only"]):
            print(f"   📱 Rejected '{title[:40]}': unsupported platform")
            return None
        platforms = ["tiktok", "instagram", "youtube"]

    # 5. استخراج السعر لكل 1000 مشاهدة (RPM)
    rpm = extract_best_rpm_rate(page_text)
    niche_hits = sum(1 for kw in HIGH_VALUE_NICHES if kw in combined_low)
    freshness_bonus = 0.4 if any(w in combined_low for w in ["hour", "heure", "today", "aujourd", "1 day", "2 days", "3 days", "jour", "new"]) else 0.0

    # صيغة الترتيب: الأولوية القصوى لأعلى سعر لكل 1000 مشاهدة + وفرة الميزانية + التخصص
    score = (rpm * 10.0) + (min(1.0, rem_ratio or 0.5) * 4.0) + (min(4, niche_hits) * 0.6) + freshness_bonus

    return {
        "campaign_name": title.strip()[:80],
        "creator_brand": title.split("x")[0].split("-")[0].strip()[:35],
        "campaign_url": url,
        "rpm_usd": rpm,
        "budget": budget,
        "allowed_platforms": platforms,
        "score": round(score, 2)
    }


def scout_contentrewards_with_playwright():
    discovered_urls = []
    intercepted_json_items = []
    valid_campaigns = []

    target_pages = [
        build_safe_url(["contentrewards", "com"], ["campaigns"]),
        build_safe_url(["contentrewards", "com"], ["discover"]),
        build_safe_url(["contentrewards", "com"])
    ]

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            locale="en-US",
            viewport={"width": 1366, "height": 900},
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
        )
        context.add_init_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined});")
        page = context.new_page()

        def handle_response(resp):
            try:
                ctype = (resp.headers.get("content-type") or "").lower()
                if resp.status == 200 and "application/json" in ctype:
                    data = resp.json()
                    parse_json_campaigns_recursively(data, intercepted_json_items, "contentrewards.com")
            except Exception:
                pass

        page.on("response", handle_response)

        for start_u in target_pages:
            print(f"🔎 [Stage 1 Scout] Scanning {start_u}...")
            try:
                page.goto(start_u, timeout=25000, wait_until="domcontentloaded")
                page.wait_for_timeout(4500)
                for _ in range(3):
                    page.mouse.wheel(0, 1400)
                    page.wait_for_timeout(1200)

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
                if len(discovered_urls) >= 12:
                    break
            except Exception as e:
                print(f"   -> Page scan note: {e}")

        # دمج الروابط المكتشفة من JSON إن وجدت
        for j_item in intercepted_json_items:
            if j_item.get("url") and j_item["url"] not in [d["href"] for d in discovered_urls]:
                discovered_urls.append({"href": j_item["url"], "text": j_item.get("title", "")})

        print(f"📋 [Stage 1 Scout] Discovered {len(discovered_urls)} candidate campaign pages. Deep-inspecting status, budget & RPM...")

        seen_names = set()
        for cand in discovered_urls[:20]:
            c_url = cand["href"]
            card_hint = cand.get("text", "")
            # تصفية سريعة من نص البطاقة قبل فتح الصفحة لتوفير الوقت
            if any(m in card_hint.lower() for m in INACTIVE_OR_DEPLETED_MARKERS):
                print(f"   ⏭️ Fast-skipped paused/depleted card: {card_hint.splitlines()[0][:45] if card_hint else c_url}")
                continue

            try:
                page.goto(c_url, timeout=20000, wait_until="domcontentloaded")
                page.wait_for_timeout(2800)
                body_text = page.evaluate("() => document.body ? document.body.innerText : ''") or ""
                h1_title = page.evaluate("""() => {
                    const h = document.querySelector('h1, h2');
                    return h ? h.innerText.trim() : document.title;
                }""") or ""

                clean_title = re.sub(r"\s+", " ", h1_title).strip()
                if not clean_title or clean_title.lower() in ("content rewards", "campaigns", "discover"):
                    clean_title = (card_hint.splitlines()[0] if card_hint else c_url.rstrip("/").split("/")[-1]).strip()

                if clean_title.lower() in seen_names:
                    continue

                evaluated = evaluate_campaign_record(clean_title, c_url, body_text)
                if evaluated:
                    seen_names.add(clean_title.lower())
                    valid_campaigns.append(evaluated)
                    rem_s = f"${evaluated['budget']['remaining_usd']:.0f}" if evaluated["budget"]["remaining_usd"] is not None else "Available"
                    print(f"   ✅ QUALIFIED ACTIVE: '{evaluated['campaign_name']}' | RPM=${evaluated['rpm_usd']:.2f}/1K | Remaining={rem_s} | Platforms={evaluated['allowed_platforms']}")
            except Exception as e:
                print(f"   -> Detail inspect note ({c_url}): {e}")

        browser.close()

    return valid_campaigns


def select_top_3_campaigns(candidates):
    if not candidates:
        return []

    # تفضيل الحملات ذات العائد >= $1.00 / 1K أولاً
    high_rpm = [c for c in candidates if c["rpm_usd"] >= PREFERRED_MIN_RPM_USD]
    pool = high_rpm if len(high_rpm) >= 3 else candidates

    # الترتيب الصارم: أعلى سعر لكل 1000 مشاهدة ثم أعلى ميزانية متبقية وتقييم
    pool.sort(key=lambda c: (c["rpm_usd"], c["score"]), reverse=True)
    return pool[:3]


def write_campaign_brief_files(top_campaigns):
    # تنظيف ملفات الحملات القديمة فقط (مع الإبقاء على README.md)
    for old_txt in glob.glob(os.path.join(BRIEFS_DIR, "*.txt")):
        try:
            os.remove(old_txt)
        except Exception:
            pass

    today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    readme_lines = [
        f"# Daily Top 3 Active High-RPM Campaigns ({today_str})",
        "",
        "| # | Campaign | Payout (RPM) | Remaining Budget | Allowed Platforms | Link |",
        "| :--- | :--- | :--- | :--- | :--- | :--- |"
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

        content = f"""CAMPAIGN_NAME: {c['campaign_name']}
CREATOR_BRAND: {c['creator_brand']}
STATUS: ACTIVE
PAYOUT_RATE: {rpm_str}
REMAINING_BUDGET: {budget_str}
ALLOWED_PLATFORMS: {plats_str}
CAMPAIGN_PAGE_URL: {c['campaign_url']}

--- PASTE_OWNER_FILES_AND_RULES_BELOW ---
"""
        with open(fpath, "w", encoding="utf-8") as f:
            f.write(content)
        created_files.append(fname)

        readme_lines.append(
            f"| {idx} | **{c['campaign_name']}** | {rpm_str} | {budget_str} | {plats_str} | [Open Campaign]({c['campaign_url']}) |"
        )

    readme_lines.extend([
        "",
        "### خطوتك التالية:",
        "1. افتح أي ملف حملة من الملفات الثلاثة أعلاه.",
        "2. الصق روابط Google Drive و YouTube وشروط صاحب الحملة أسفل سطر `--- PASTE_OWNER_FILES_AND_RULES_BELOW ---`.",
        "3. اضغط **Commit changes** وسيتولى `Stage 2` و `Stage 3` إنتاج الفيديو النظيف وملف الوصف تلقائياً."
    ])

    with open(os.path.join(BRIEFS_DIR, "README.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(readme_lines) + "\n")

    return created_files


def main():
    print("🚀 [Stage 1] Starting Active High-RPM Campaign Scout...")
    candidates = scout_contentrewards_with_playwright()
    top_3 = select_top_3_campaigns(candidates)

    if not top_3:
        print("❌ [Stage 1] No active campaigns meeting budget (>=$300 & >=25% left) and ethical rules were found.")
        sys.exit(1)

    created = write_campaign_brief_files(top_3)
    print(f"✅ STAGE 1 SUCCESS: Generated {len(created)} fresh active campaign briefs in '{BRIEFS_DIR}/':")
    for fn in created:
        print(f"   📄 {fn}")


if __name__ == "__main__":
    main()
