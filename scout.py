import json

PUBLISHED_HISTORY_DIR = "Published_History"
DAILY_LEDGER_PATH = os.path.join("Harvested_Pool", "daily_campaigns_ledger.json")
TOP_CAMPAIGNS_LIMIT = 5


def get_previously_seen_campaigns():
    """يجمع أسماء وروابط الحملات المسجّلة مسبقاً في السجل أو مجلد Published_History لمنع إعادة اقتراحها."""
    seen_names = set()
    seen_urls = set()

    if os.path.exists(DAILY_LEDGER_PATH):
        try:
            with open(DAILY_LEDGER_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                for item in data.get("completed_today", []):
                    if isinstance(item, str) and item.strip():
                        seen_names.add(item.strip().lower())
                for item in data.get("campaigns", []):
                    if isinstance(item, dict):
                        nm = str(item.get("campaign_name") or "").strip().lower()
                        ur = str(item.get("campaign_url") or "").strip().lower()
                        if nm:
                            seen_names.add(nm)
                        if ur:
                            seen_urls.add(ur)
        except Exception:
            pass

    if os.path.isdir(PUBLISHED_HISTORY_DIR):
        for root_dir, _, files in os.walk(PUBLISHED_HISTORY_DIR):
            for fn in files:
                low_fn = fn.lower()
                if low_fn.endswith(".json"):
                    fp = os.path.join(root_dir, fn)
                    try:
                        with open(fp, "r", encoding="utf-8") as f:
                            jdata = json.load(f)
                        if isinstance(jdata, dict):
                            nm = str(jdata.get("campaign_name") or "").strip().lower()
                            ur = str(jdata.get("campaign_url") or "").strip().lower()
                            if nm:
                                seen_names.add(nm)
                            if ur:
                                seen_urls.add(ur)
                    except Exception:
                        pass
                elif low_fn.endswith((".txt", ".md")):
                    fp = os.path.join(root_dir, fn)
                    try:
                        with open(fp, "r", encoding="utf-8", errors="ignore") as f:
                            txt = f.read()
                        for m_nm in re.findall(r"(?im)^CAMPAIGN_NAME:\s*(.+)$", txt):
                            seen_names.add(m_nm.strip().lower())
                        for m_ur in re.findall(r"(?im)^CAMPAIGN_PAGE_URL:\s*(.+)$", txt):
                            seen_urls.add(m_ur.strip().lower())
                    except Exception:
                        pass
                base_slug = re.sub(r"[_\-.]+", " ", os.path.splitext(fn)[0]).strip().lower()
                if len(base_slug) >= 4:
                    seen_names.add(base_slug)

    return seen_names, seen_urls


def select_top_5_campaigns(candidates, limit=TOP_CAMPAIGNS_LIMIT):
    if not candidates:
        return []

    seen_names, seen_urls = get_previously_seen_campaigns()
    filtered = []
    for c in candidates:
        c_name_low = str(c.get("campaign_name") or "").strip().lower()
        c_url_low = str(c.get("campaign_url") or "").strip().lower()
        if (c_name_low and c_name_low in seen_names) or (c_url_low and c_url_low in seen_urls):
            print(f"   ⏭️ Skipped previously seen/published campaign: '{c.get('campaign_name')}'")
            continue
        filtered.append(c)

    pool = filtered if filtered else candidates

    ww_yt_high = [c for c in pool if c.get("is_worldwide") and c["supports_youtube"] and c["rpm_usd"] >= PREFERRED_MIN_RPM_USD]
    ww_all = [c for c in pool if c.get("is_worldwide")]
    yt_all = [c for c in pool if c["supports_youtube"]]

    if len(ww_yt_high) >= limit:
        ranked = ww_yt_high
    elif len(ww_all) >= limit:
        ranked = ww_all
    elif len(yt_all) >= limit:
        ranked = yt_all
    else:
        ranked = pool

    ranked.sort(
        key=lambda c: (
            1 if c.get("is_worldwide") else 0,
            1 if c["supports_youtube"] else 0,
            c["rpm_usd"],
            c["score"],
        ),
        reverse=True,
    )
    return ranked[:limit]


def write_campaign_brief_files(top_campaigns):
    for old_txt in glob.glob(os.path.join(BRIEFS_DIR, "*.txt")):
        try:
            os.remove(old_txt)
        except Exception:
            pass

    today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    count = len(top_campaigns)
    readme_lines = [
        f"# Daily Top {count} Active High-RPM Gaming Campaigns ({today_str})",
        "",
        "| # | Campaign | Payout (RPM) | Remaining Budget | Archetype & Framing | Audience | Platforms | Link |",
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
        aud_short = "Worldwide" if c.get("is_worldwide") else "T1 (Use YT)"
        bp = c["blueprint"]

        hashtags_str = " ".join(bp["required_hashtags"]) if bp["required_hashtags"] else "NONE"
        mentions_str = " ".join(bp["required_mentions"]) if bp["required_mentions"] else "NONE"

        rules_block = ""
        if bp["extracted_rules"]:
            rules_block = "EXTRACTED_CAMPAIGN_RULES:\n" + "\n".join(f"- {r}" for r in bp["extracted_rules"]) + "\n"

        assets_block = ""
        if c["detected_assets"]:
            assets_block = "DETECTED_ASSET_LINKS:\n" + "\n".join(f"- {u}" for u in c["detected_assets"]) + "\n"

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
            "=== SMART_PRODUCTION_BLUEPRINT ===\n"
            f"CONTENT_ARCHETYPE: {bp['archetype']}\n"
            f"RECOMMENDED_LAYOUT: {bp['recommended_layout']}\n"
            f"FRAMING_AND_ANGLE_MODE: {bp['framing_angle_mode']}\n"
            f"MAX_SAFE_ZOOM: {bp['max_safe_zoom']}\n"
            f"SPLIT_SCREEN_POLICY: {bp['split_screen_policy']}\n"
            f"AUDIO_POLICY: {bp['audio_policy']}\n"
            f"SUBTITLE_POLICY: {bp['subtitle_policy']}\n"
            f"TARGET_DURATION_RANGE: {bp['duration_range']}\n"
            f"CAMERA_FRAMING_NOTE: {bp['camera_framing_note']}\n"
            f"SCANNER_STRICT_PROFILE: {bp['scanner_profile']}\n"
            f"REQUIRED_HASHTAGS: {hashtags_str}\n"
            f"REQUIRED_MENTIONS: {mentions_str}\n"
            f"{rules_block}"
            f"{assets_block}\n"
            "--- PASTE_OWNER_FILES_AND_RULES_BELOW ---\n"
        )
        with open(fpath, "w", encoding="utf-8") as f:
            f.write(content)
        created_files.append(fname)

        readme_lines.append(
            f"| {idx} | **{c['campaign_name']}** | {rpm_str} | {budget_str} | "
            f"`{bp['archetype']}` / `{bp['framing_angle_mode']}` | {aud_short} | {plats_str} | [Open Campaign]({c['campaign_url']}) |"
        )

    with open(os.path.join(BRIEFS_DIR, "README.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(readme_lines) + "\n")

    return created_files


def main():
    print(f"🚀 [Stage 1] AI Campaign Scout (Brain: {ai_brain.get_active_ollama_model()})...")
    candidates = scout_contentrewards_with_playwright()
    top_campaigns = select_top_5_campaigns(candidates, limit=TOP_CAMPAIGNS_LIMIT)
    if not top_campaigns:
        print("❌ [Stage 1] No active views-only gaming campaigns met budget & clean criteria.")
        sys.exit(1)

    created = write_campaign_brief_files(top_campaigns)
    print(f"✅ STAGE 1 SUCCESS: Generated {len(created)} smart gaming campaign briefs:")
    for fn in created:
        print(f"   📄 {fn}")


if __name__ == "__main__":
    main()
