#!/usr/bin/env python3
"""Pre-check script for 6529 Complaint Desk — NO LLM REQUIRED.

Two modes:
1. Karen Army wave: checked DAILY — all new drops are treated as complaints
2. Other monitored waves: checked on a schedule — only trigger on keyword
   matches or @mentions of configured handles

Output:
- No complaints → silent (empty output)
- Complaints found → outputs COMPLAINTS_FOUND:{json}

The output can be piped directly into post_complaint_cards.py, or fed
to an LLM for severity/response classification (optional, not required).

Usage:
    python3 complaint_precheck.py
    python3 complaint_precheck.py | python3 post_complaint_cards.py

Cron schedule example (every 4 hours):
    0 */4 * * * cd /path/to/6529-complaint-desk && python3 scripts/complaint_precheck.py | python3 scripts/post_complaint_cards.py
"""

import json
import urllib.request
import os
import re
import sys
from datetime import datetime, timezone

# Add parent dir to path for config
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from config_loader import load_config

config = load_config()

# --- Keywords ---

# Tight keyword set for discovered waves — only unambiguous complaint/drama words.
# The full COMPLAINT_KEYWORDS list is too broad for unknown waves.
DISCOVERED_TIGHT_KEYWORDS = [
    "complain", "complaint", "ngmi", "ngm1", "scam", "unfair", "bullshit",
    "voting decay", "vote decay", "rigged", "manipulat", "corrupt",
    "robbed", "stolen", "cheated", "fraud", "sybil", "sock puppet",
    "complaint department", "file a complaint", "formal complaint",
    "cabal", "exit liquidity", "bagholder", "grifter", "grift", "shill", "rug",
    "not fair", "unfair", "preferential", "nepotism",
    "insider", "front run", "collusion",
    "banned", "censored", "silenced",
    "witch hunt", "pile on", "pile-on",
    "cult", "hivemind", "echo chamber",
]

# Broader keyword set — use for waves you control (e.g., Karen Army)
COMPLAINT_KEYWORDS = [
    "complain", "complaint", "ngmi", "ngm1", "scam", "unfair", "bullshit",
    "voting decay", "vote decay", "rigged", "manipulat", "corrupt",
    "trash", "garbage", "awful", "terrible", "horrible", "worst",
    "overrated", "underrated", "robbed", "stolen", "cheated",
    "sucks", "hate", "stupid", "idiotic", "ridiculous", "absurd",
    "downvote", "brigade", "whale", "dumping",
    "dead", "dying", "killed", "destroyed", "ruined",
    "why does", "why is", "why can't", "why won't", "how come",
    "fix this", "this is wrong", "something needs to be done",
    "enough", "tired of", "sick of", "done with",
    "fraud", "fake", "bot", "sybil", "sock puppet",
    "complaint department", "file a complaint", "formal complaint",
    "cabal", "exit liquidity", "bagholder", "dump", "pump",
    "larp", "grifter", "grift", "shill", "rug",
    "harass", "harassed", "harassing",
    "not fair", "unfair", "preferential", "nepotism",
    "cult", "hivemind", "echo chamber",
    "overprice", "overpriced", "mint price", "floor price",
    "insider", "front run", "collusion",
    "banned", "censored", "silenced", "deleted",
    "mob", "witch hunt", "pile on", "pile-on",
    "cringe", "embarrassing", "pathetic", "desperate",
    "sell out", "sold out", "sellout",
    "lame", "boring", "mid", "copy paste", "copy-paste",
    "low effort", "zero effort", "no effort",
]

IGNORE_HANDLES = set(h.lower() for h in config["ignore_handles"])
MENTION_HANDLES = config["mention_handles"]

KAREN_ARMY_WAVE = config["karen_army_wave"]
COMPLAINT_SEEN = config["complaint_seen_file"]
KA_DAILY_SEEN = config["karen_daily_seen_file"]


# --- State management ---

def load_seen(path):
    try:
        with open(path) as f:
            return set(json.load(f).get("seen", []))
    except (FileNotFoundError, json.JSONDecodeError):
        return set()

def save_seen(path, seen_set):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        json.dump({"seen": list(seen_set)}, f)


# --- API helpers ---

def fetch_wave_drops(wave_id, limit=50):
    url = f"https://api.6529.io/api/waves/{wave_id}/drops?sort_direction=DESC&limit={limit}"
    try:
        req = urllib.request.Request(url, headers={"Accept": "application/json"})
        resp = urllib.request.urlopen(req, timeout=15)
        data = json.loads(resp.read())
        return data.get("drops", [])
    except Exception:
        return []

def fetch_drop(drop_id):
    url = f"https://api.6529.io/api/drops/{drop_id}"
    try:
        req = urllib.request.Request(url, headers={"Accept": "application/json"})
        resp = urllib.request.urlopen(req, timeout=10)
        return json.loads(resp.read())
    except Exception:
        return None


# --- Content analysis ---

def get_content(drop):
    parts = drop.get("parts", [])
    return "".join(p.get("content", "") for p in parts)

def strip_urls(text):
    return re.sub(r'https?://\S+', '', text)

def is_complaint(content):
    content_lower = content.lower()
    return any(kw in content_lower for kw in COMPLAINT_KEYWORDS)

def is_complaint_tight(content):
    content_lower = content.lower()
    return any(kw in content_lower for kw in DISCOVERED_TIGHT_KEYWORDS)

def complaint_confidence(content):
    content_lower = content.lower()
    matches = sum(1 for kw in COMPLAINT_KEYWORDS if kw in content_lower)
    if matches >= 3:
        return "high"
    elif matches == 2:
        return "medium"
    return "low"

def has_mention(content):
    for handle in MENTION_HANDLES:
        if f"@[{handle}]" in content or f"@{handle}" in content:
            return True
    return False

def is_tagged_to_us(drop):
    mentioned = drop.get("mentioned_users", []) or []
    for m in mentioned:
        if isinstance(m, dict) and m.get("handle", "").lower() in [h.lower() for h in MENTION_HANDLES]:
            return True
        if isinstance(m, str) and m.lower() in [h.lower() for h in MENTION_HANDLES]:
            return True
    content = get_content(drop).strip()
    for handle in MENTION_HANDLES:
        if content.startswith(f"@[{handle}]") or content.startswith(f"@{handle}"):
            return True
    return False


# --- Karen Army daily check ---

def is_karen_army_daily_due():
    try:
        with open(KA_DAILY_SEEN) as f:
            last_run = json.load(f).get("last_run", 0)
        now = datetime.now(timezone.utc).timestamp()
        return (now - last_run) >= config["karen_daily_interval_hours"] * 3600
    except (FileNotFoundError, json.JSONDecodeError):
        return True

def mark_karen_army_run():
    now = datetime.now(timezone.utc).timestamp()
    os.makedirs(os.path.dirname(KA_DAILY_SEEN), exist_ok=True)
    with open(KA_DAILY_SEEN, "w") as f:
        json.dump({"last_run": now}, f)


# --- Main ---

def load_discovered_waves():
    try:
        with open(config["discovered_waves_file"]) as f:
            data = json.load(f)
        return {w["wave_name"]: w["wave_id"] for w in data.get("waves", [])}
    except (FileNotFoundError, json.JSONDecodeError, KeyError):
        return {}

def make_complaint_entry(drop, wave_name, trigger, confidence="low"):
    author = drop.get("author", {})
    return {
        "drop_id": drop.get("id", ""),
        "author": author.get("handle", ""),
        "author_profile_id": author.get("id", ""),
        "content": get_content(drop)[:500],
        "created_at": drop.get("created_at", 0),
        "wave": wave_name,
        "trigger": trigger,
        "confidence": confidence,
        "author_pfp": author.get("pfp", "")
    }

def main():
    seen = load_seen(COMPLAINT_SEEN)
    new_complaints = {}
    all_new_ids = []

    # 1. Karen Army wave (daily mode)
    ka_due = is_karen_army_daily_due()
    ka_drops = fetch_wave_drops(KAREN_ARMY_WAVE, limit=50)
    ka_new = []
    for drop in ka_drops:
        drop_id = drop.get("id", "")
        if not drop_id or drop_id in seen:
            continue
        author = drop.get("author", {}).get("handle", "")
        if author.lower() in IGNORE_HANDLES:
            continue
        if is_tagged_to_us(drop):
            continue
        all_new_ids.append(drop_id)
        ka_new.append({
            "drop_id": drop_id,
            "author": author,
            "content": get_content(drop)[:500],
            "created_at": drop.get("created_at", 0),
            "wave": "Karen Army",
            "author_pfp": drop.get("author", {}).get("pfp", "")
        })

    if ka_due and ka_new:
        new_complaints["karen_army"] = ka_new
        mark_karen_army_run()
    elif ka_due:
        mark_karen_army_run()

    # 2. Other monitored waves (keyword/mention mode)
    monitored_waves = load_discovered_waves()
    for wave_name, wave_id in monitored_waves.items():
        drops = fetch_wave_drops(wave_id, limit=20)
        wave_complaints = []
        for drop in drops:
            drop_id = drop.get("id", "")
            if not drop_id or drop_id in seen:
                continue
            author = drop.get("author", {}).get("handle", "")
            if author.lower() in IGNORE_HANDLES:
                continue
            if author in MENTION_HANDLES:
                all_new_ids.append(drop_id)
                continue

            tagged = is_tagged_to_us(drop)
            content = get_content(drop)
            content_no_urls = strip_urls(content)
            word_count = len(content_no_urls.split())

            if tagged:
                all_new_ids.append(drop_id)
                found_complaint = False
                if is_complaint_tight(content_no_urls) and word_count >= 5:
                    conf = complaint_confidence(content_no_urls)
                    wave_complaints.append(make_complaint_entry(drop, wave_name, "tagged+keyword", conf))
                    found_complaint = True

                reply_to_id = drop.get("reply_to")
                if reply_to_id:
                    parent = fetch_drop(reply_to_id)
                    if parent:
                        parent_content = get_content(parent)
                        parent_content_no_urls = strip_urls(parent_content)
                        parent_author = parent.get("author", {}).get("handle", "")
                        if parent_author.lower() not in IGNORE_HANDLES:
                            if (is_complaint_tight(parent_content_no_urls) or has_mention(parent_content)) and len(parent_content_no_urls.split()) >= 5:
                                parent_id = parent.get("id", "")
                                if parent_id and parent_id not in seen and parent_id not in all_new_ids:
                                    all_new_ids.append(parent_id)
                                    conf = complaint_confidence(parent_content_no_urls)
                                    wave_complaints.append(make_complaint_entry(parent, wave_name, "parent_of_tag", conf))
                                    found_complaint = True

                if not found_complaint:
                    wave_complaints.append(make_complaint_entry(drop, wave_name, "tagged", "low"))

            elif word_count >= 5 and (is_complaint_tight(content_no_urls) or has_mention(content)):
                all_new_ids.append(drop_id)
                if is_complaint_tight(content_no_urls):
                    conf = complaint_confidence(content_no_urls)
                    wave_complaints.append(make_complaint_entry(drop, wave_name, "keyword", conf))
                else:
                    wave_complaints.append(make_complaint_entry(drop, wave_name, "mention", "low"))

        if wave_complaints:
            new_complaints[wave_name] = wave_complaints

    # Mark all fetched drops as seen
    all_fetched_ids = set()
    for wave_name, wave_id in monitored_waves.items():
        drops_w = fetch_wave_drops(wave_id, limit=30)
        for d in drops_w:
            did = d.get("id", "")
            if did:
                all_fetched_ids.add(did)

    if not new_complaints:
        seen.update(all_fetched_ids)
        save_seen(COMPLAINT_SEEN, seen)
        return
    else:
        seen.update(all_fetched_ids)
        save_seen(COMPLAINT_SEEN, seen)
        output = {"karen_army_daily": ka_due, "complaints": new_complaints}
        print(f"COMPLAINTS_FOUND:{json.dumps(output)}")


if __name__ == "__main__":
    main()