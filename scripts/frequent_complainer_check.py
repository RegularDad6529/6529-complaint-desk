#!/usr/bin/env python3
"""Check complaint frequency tracker for Karen Army recruitment candidates.

The complaint pre-check records non-subscriber complaints from discovered
waves into complaint_frequency.json. This script checks that file for handles
that have crossed the complaint threshold (default: 3 in 30 days) and haven't
been recruited yet.

When a new recruit is found, posts a tag in Karen Army suggesting they join.

Output:
- No new recruits → silent
- New recruit found → posts tag, outputs RECRUIT_POSTED:{json}

Cron schedule: daily
    0 10 * * * cd /path/to/6529-complaint-desk && python3 scripts/frequent_complainer_check.py
"""

import json
import os
import sys
import time as _time
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from config_loader import load_config, get_token
from audit_log import audited_post_drop

config = load_config()
FREQUENCY_FILE = config["frequency_file"]
RECRUITED_FILE = config["recruited_file"]
SUBSCRIBERS_CACHE_FILE = config["subscribers_cache_file"]
KAREN_ARMY_WAVE = config["karen_army_wave"]
COMPLAINT_THRESHOLD = config["complaint_threshold"]
ROLLING_WINDOW_DAYS = config["rolling_window_days"]
IGNORE_HANDLES = set(h.lower() for h in config["ignore_handles"])


def load_subscribers():
    try:
        with open(SUBSCRIBERS_CACHE_FILE) as f:
            data = json.load(f)
        return set(h.lower() for h in data.get("subscribers", []))
    except (FileNotFoundError, json.JSONDecodeError):
        return set()

def load_frequency():
    try:
        with open(FREQUENCY_FILE) as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {"handles": {}}

def save_frequency(data):
    os.makedirs(os.path.dirname(FREQUENCY_FILE), exist_ok=True)
    with open(FREQUENCY_FILE, "w") as f:
        json.dump(data, f, indent=2)

def load_recruited():
    try:
        with open(RECRUITED_FILE) as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {"recruited": []}

def save_recruited(data):
    os.makedirs(os.path.dirname(RECRUITED_FILE), exist_ok=True)
    with open(RECRUITED_FILE, "w") as f:
        json.dump(data, f, indent=2)

def get_profile_id(handle):
    """Fetch profile UUID and correct handle casing."""
    token = get_token()
    try:
        import urllib.request
        url = f"https://api.6529.io/api/identities/{handle}"
        req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
        resp = urllib.request.urlopen(req, timeout=10)
        data = json.loads(resp.read())
        return data.get("id", ""), data.get("handle", handle)
    except Exception:
        return "", handle

def post_recruitment_tag(handle, complaint_count):
    """Post a recruitment tag in Karen Army."""
    token = get_token()
    profile_id, correct_handle = get_profile_id(handle)
    message = (
        f"@[{correct_handle}] I noticed you complaining {complaint_count} times within 6529. "
        f"You would be an excellent addition to the Karen Army. "
        f"Join us by following this Wave."
    )
    body = {
        "wave_id": KAREN_ARMY_WAVE,
        "drop_type": "CHAT",
        "parts": [{"content": message}],
    }
    if profile_id:
        body["mentioned_users"] = [{
            "mentioned_profile_id": profile_id,
            "handle_in_content": correct_handle
        }]
    success, result, error = audited_post_drop(token, KAREN_ARMY_WAVE, body, source="frequent_complainer_check")
    if success:
        return result.get("id", "")
    print(f"Error posting recruitment tag: {error}", file=sys.stderr)
    return False


def main():
    subscribers = load_subscribers()
    freq_data = load_frequency()
    recruited_data = load_recruited()
    recruited_handles = set(r["handle"].lower() for r in recruited_data.get("recruited", []))

    # Prune entries older than rolling window
    cutoff = _time.time() - (ROLLING_WINDOW_DAYS * 86400)
    for handle in list(freq_data.get("handles", {}).keys()):
        freq_data["handles"][handle] = [
            e for e in freq_data["handles"][handle]
            if e.get("timestamp", 0) > cutoff
        ]
        if not freq_data["handles"][handle]:
            del freq_data["handles"][handle]
    save_frequency(freq_data)

    new_recruits = []
    for handle, complaints in freq_data.get("handles", {}).items():
        if handle.lower() in IGNORE_HANDLES:
            continue
        if handle in recruited_handles:
            continue
        if handle in subscribers:
            continue
        if len(complaints) < COMPLAINT_THRESHOLD:
            continue

        drop_id = post_recruitment_tag(handle, len(complaints))
        recent_complaints = [
            {"snippet": c["snippet"][:100], "date": datetime.fromtimestamp(c["timestamp"], tz=timezone.utc).strftime("%Y-%m-%d")}
            for c in complaints
        ]
        new_recruits.append({
            "handle": handle,
            "complaint_count": len(complaints),
            "tag_drop_id": drop_id if drop_id else "FAILED",
            "recent_complaints": recent_complaints,
        })
        recruited_data.setdefault("recruited", []).append({
            "handle": handle,
            "recruited_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "complaint_count": len(complaints),
            "tag_drop_id": drop_id if drop_id else "FAILED",
        })

    save_recruited(recruited_data)
    if not new_recruits:
        return
    print(f"RECRUIT_POSTED:{json.dumps({'recruits': new_recruits})}")


if __name__ == "__main__":
    main()