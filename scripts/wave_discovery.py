#!/usr/bin/env python3
"""Wave discovery — finds the most active waves for complaint monitoring.

Fetches ALL public waves (paginated), excludes configured waves,
ranks by recent drop activity, and saves the top N to discovered_waves.json.

The complaint pre-check reads this file to know which waves to scan for:
- Subscriber complaints → eligible for complaint cards
- Non-subscriber complaints → tracked for Karen Army recruitment

Output: discovered_waves.json in data dir. Prints summary to stdout.

Cron schedule: every 6 hours
    0 */6 * * * cd /path/to/6529-complaint-desk && python3 scripts/wave_discovery.py
"""

import json
import urllib.request
import sys
import os
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from config_loader import load_config

config = load_config()
API_BASE = "https://api.6529.io/api"
LOOKBACK_MS = config["wave_lookback_hours"] * 60 * 60 * 1000
TOP_N_WAVES = config["top_n_waves"]
OUTPUT_FILE = config["discovered_waves_file"]

# Waves excluded from discovery — add your own bot feeds and automated waves
EXCLUDED_WAVES = set()

def fetch_all_waves():
    """Fetch ALL public waves using v2 API with pagination."""
    all_waves = []
    page = 1
    while True:
        url = f"{API_BASE}/v2/waves?view=SEARCH&page={page}&page_size=50"
        req = urllib.request.Request(url, headers={
            "User-Agent": "Mozilla/5.0",
            "Accept": "application/json"
        })
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                data = json.loads(resp.read())
            waves = data.get("data", [])
            has_next = data.get("next", False)
            all_waves.extend(waves)
            if not has_next or not waves:
                break
            page += 1
            time.sleep(0.3)
        except Exception as e:
            print(f"Error fetching waves page {page}: {e}", file=sys.stderr)
            break
    return all_waves


def fetch_recent_drop_count(wave_id, cutoff_ms, limit=50):
    """Count recent drops and unique posters in the lookback window."""
    url = f"{API_BASE}/waves/{wave_id}/drops?sort_direction=DESC&limit={limit}"
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0",
        "Accept": "application/json"
    })
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read())
    except Exception:
        return 0, 0, []

    drops = data.get("drops", [])
    recent_count = 0
    authors = set()
    sample_texts = []

    for d in drops:
        created = d.get("created_at", 0)
        if created < cutoff_ms:
            break
        author = d.get("author", {})
        handle = author.get("handle", "unknown") if isinstance(author, dict) else "unknown"
        parts = d.get("parts", [])
        content = " ".join((p.get("content") or "") for p in parts if isinstance(p, dict))[:200]
        recent_count += 1
        authors.add(handle)
        if len(sample_texts) < 2 and content.strip():
            sample_texts.append(content.strip())

    return recent_count, len(authors), sample_texts


def main():
    now_ms = int(time.time() * 1000)
    cutoff_ms = now_ms - LOOKBACK_MS

    all_waves = fetch_all_waves()
    if not all_waves:
        print("No waves fetched.")
        return

    # Filter candidates
    karen_wave = config["karen_army_wave"]
    candidates = []
    for w in all_waves:
        wid = w.get("id", "")
        name = w.get("name", "Unknown")
        if wid in EXCLUDED_WAVES or wid == karen_wave:
            continue
        if w.get("identity_wave", False):
            continue
        score_data = w.get("wave_score", {})
        vis_tier = score_data.get("visibility_tier", "")
        if vis_tier in ("SUPPRESSED", "DEMOTED"):
            continue
        last_drop = w.get("last_drop_time", 0)
        if last_drop < cutoff_ms:
            continue
        candidates.append({
            "id": wid,
            "wave_id": wid,
            "wave_name": name,
            "name": name,
            "last_drop_time": last_drop,
            "total_drops": w.get("metrics", {}).get("drops_count", 0),
            "subscribers": w.get("metrics", {}).get("subscribers_count", 0),
        })

    candidates.sort(key=lambda x: x["last_drop_time"], reverse=True)

    if not candidates:
        os.makedirs(os.path.dirname(OUTPUT_FILE), exist_ok=True)
        with open(OUTPUT_FILE, "w") as f:
            json.dump({"discovered_at": int(time.time()), "total_waves_scanned": len(all_waves), "waves": []}, f, indent=2)
        print(f"Scanned {len(all_waves)} waves. No active waves found in last {config['wave_lookback_hours']}h.")
        return

    # Score by actual recent activity
    scored = []
    for c in candidates:
        recent_count, poster_count, samples = fetch_recent_drop_count(c["id"], cutoff_ms)
        if recent_count == 0:
            continue
        c["recent_drops"] = recent_count
        c["unique_posters"] = poster_count
        c["sample_texts"] = samples
        scored.append(c)
        time.sleep(0.2)

    scored.sort(key=lambda x: x["recent_drops"], reverse=True)
    discovered = scored[:TOP_N_WAVES]

    os.makedirs(os.path.dirname(OUTPUT_FILE), exist_ok=True)
    with open(OUTPUT_FILE, "w") as f:
        json.dump({
            "discovered_at": int(time.time()),
            "lookback_hours": config["wave_lookback_hours"],
            "total_waves_scanned": len(all_waves),
            "candidates_checked": len(candidates),
            "total_discovered": len(discovered),
            "waves": discovered,
        }, f, indent=2)

    lines = [f"Wave Discovery — scanned {len(all_waves)} waves, top {len(discovered)} most active:\n"]
    for i, w in enumerate(discovered, 1):
        lines.append(f"{i}. {w['name']}: {w['recent_drops']} drops, {w['unique_posters']} posters, {w['subscribers']} subs")
        if w.get("sample_texts"):
            lines.append(f'   Sample: "{w["sample_texts"][0][:80]}..."')
        lines.append("")
    print("\n".join(lines))


if __name__ == "__main__":
    main()