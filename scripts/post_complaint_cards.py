#!/usr/bin/env python3
"""Post complaint cards to the Complaint Desk wave on 6529.io — NO LLM REQUIRED.

Reads complaint data from stdin (JSON), enriches each complaint with:
- PFP: Karen NFT image URL if complainer has a Karen token, else 6529 profile PFP
- Response: Uses static templates based on keyword confidence (no LLM needed)
Then posts each complaint as an individual drop with metadata.

Input: COMPLAINTS_FOUND:{json} from complaint_precheck.py
Output: Summary of posted drops

Usage:
    python3 complaint_precheck.py | python3 post_complaint_cards.py
"""

import json
import urllib.request
import sys
import os
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from config_loader import load_config, get_token
from audit_log import log_6529_action

config = load_config()
COMPLAINT_DESK_WAVE = config["complaint_desk_wave"]
KAREN_CONTRACT = config["karen_contract"]
KAREN_TOKEN_MAP = config["karen_token_map"]
ALCHEMY_KEY = config["alchemy_key"]

_karen_image_cache = {}
_profile_pfp_cache = {}

# --- Static response templates (replace LLM severity/response classification) ---
# These provide reasonable defaults without any API calls.

RESPONSE_TEMPLATES = {
    "high": "This complaint has been flagged as high priority. The Complaint Desk is reviewing.",
    "medium": "Your complaint has been received and logged. We'll look into it.",
    "low": "Complaint filed. The Complaint Desk has noted your concern.",
}

SEVERITY_MAP = {
    "high": "High",
    "medium": "Medium",
    "low": "Low",
}


def load_karen_token_map():
    try:
        with open(KAREN_TOKEN_MAP) as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def get_karen_nft_image(token_id):
    """Fetch Karen NFT image URL from Alchemy, with Arweave fallback."""
    if str(token_id) in _karen_image_cache:
        return _karen_image_cache[str(token_id)]

    url = f"https://eth-mainnet.g.alchemy.com/nft/v2/{ALCHEMY_KEY}/getNFTMetadata?contractAddress={KAREN_CONTRACT}&tokenId={token_id}"
    try:
        req = urllib.request.Request(url, headers={"Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read())
        media = data.get("media", [{}])
        image_url = media[0].get("gateway", "") if media else ""
        if image_url:
            _karen_image_cache[str(token_id)] = image_url
            return image_url
    except Exception:
        pass

    # Fallback: fetch tokenUri, then Arweave metadata
    try:
        req = urllib.request.Request(url, headers={"Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read())
        token_uri = data.get("tokenUri", {}).get("gateway", "")
        if token_uri:
            req2 = urllib.request.Request(token_uri, headers={"Accept": "application/json"})
            with urllib.request.urlopen(req2, timeout=15) as resp2:
                meta = json.loads(resp2.read())
            image_url = meta.get("image", meta.get("image_url", ""))
            if image_url:
                _karen_image_cache[str(token_id)] = image_url
                return image_url
    except Exception:
        pass

    _karen_image_cache[str(token_id)] = ""
    return ""


def get_profile_pfp(handle, drop_author_pfp=None):
    if handle in _profile_pfp_cache:
        return _profile_pfp_cache[handle]
    if drop_author_pfp:
        if drop_author_pfp.startswith("ipfs://"):
            drop_author_pfp = "https://media.6529.io/ipfs/" + drop_author_pfp[7:]
        _profile_pfp_cache[handle] = drop_author_pfp
        return drop_author_pfp
    _profile_pfp_cache[handle] = ""
    return ""


def resolve_pfp_with_token(handle, karen_map, drop_author=None):
    entry = karen_map.get(handle, {})
    if not entry:
        for k, v in karen_map.items():
            if k.lower() == handle.lower():
                entry = v
                break
    tokens = entry.get("tokens", [])
    if tokens:
        token_id = tokens[0]
        karen_img = get_karen_nft_image(str(token_id))
        if karen_img:
            return karen_img, str(token_id)

    author_pfp = drop_author.get("pfp") if drop_author else None
    return get_profile_pfp(handle, author_pfp), ""


def check_duplicate(token, handle, complaint):
    """Check if same handle + complaint text already exists on the wave."""
    url = f"https://api.6529.io/api/waves/{COMPLAINT_DESK_WAVE}/drops?sort_direction=DESC&limit=50"
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read())
    except Exception:
        return False

    drops = data if isinstance(data, list) else data.get("drops", [])
    norm_complaint = complaint.replace("\u2019", "'").replace("\u2018", "'").replace("\u201c", '"').replace("\u201d", '"').strip().lower()[:80]
    norm_handle = handle.lower().lstrip("@")

    for d in drops:
        meta = {}
        for m in d.get("metadata", []):
            meta[m.get("data_key", "")] = m.get("data_value", "")
        existing_handle = meta.get("handle", "").lower()
        existing_complaint = meta.get("complaint", "").replace("\u2019", "'").replace("\u2018", "'").replace("\u201c", '"').replace("\u201d", '"').strip().lower()[:80]
        if existing_handle == norm_handle and existing_complaint == norm_complaint:
            return True
    return False


def post_complaint_drop(token, handle, pfp, complaint, source_wave, response,
                        severity="Low", status="Filed", tag="other",
                        karen_token_id="", profile_id="", wave_id="",
                        card_number="", date_filed=""):
    content = f"Complaint from @[{handle}] in {source_wave}"
    if not date_filed:
        date_filed = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    metadata = [
        {"data_key": "handle", "data_value": handle},
        {"data_key": "pfp", "data_value": pfp or "none"},
        {"data_key": "complaint", "data_value": complaint[:5000]},
        {"data_key": "source_wave", "data_value": source_wave},
        {"data_key": "response", "data_value": response[:5000]},
        {"data_key": "severity", "data_value": severity},
        {"data_key": "status", "data_value": status},
        {"data_key": "tag", "data_value": tag},
        {"data_key": "date_filed", "data_value": date_filed},
        {"data_key": "mint_requested", "data_value": "false"},
    ]
    if karen_token_id:
        metadata.append({"data_key": "karen_token_id", "data_value": str(karen_token_id)})
    if wave_id:
        metadata.append({"data_key": "wave_id", "data_value": wave_id})
    if card_number:
        metadata.append({"data_key": "card_number", "data_value": str(card_number)})

    body = {
        "wave_id": COMPLAINT_DESK_WAVE,
        "parts": [{"content": content}],
        "metadata": metadata,
    }
    if profile_id:
        body["mentioned_users"] = [{
            "mentioned_profile_id": profile_id,
            "handle_in_content": handle
        }]

    payload = json.dumps(body).encode()
    url = "https://api.6529.io/api/drops"
    req = urllib.request.Request(url, data=payload, headers={
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    })

    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read())
            serial = data.get("serial_no")
            log_6529_action("POST_DROP", wave_id=COMPLAINT_DESK_WAVE, drop_id=data.get("id"),
                            drop_serial=serial, source="post_complaint_cards", success=True)
            return serial, None
    except Exception as e:
        status = getattr(e, "code", "?")
        body = ""
        if hasattr(e, "read"):
            body = e.read().decode("utf-8", errors="ignore")[:200]
        error_msg = f"{status} - {body}"
        log_6529_action("POST_DROP", wave_id=COMPLAINT_DESK_WAVE, source="post_complaint_cards",
                        success=False, error=error_msg)
        return None, error_msg


def main():
    raw = sys.stdin.read().strip()
    if not raw:
        print("No input received")
        return

    if raw.startswith("COMPLAINTS_FOUND:"):
        raw = raw[len("COMPLAINTS_FOUND:"):]

    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        print("Failed to parse input as JSON")
        return

    complaints_by_wave = data.get("complaints", {})
    if not complaints_by_wave:
        print("No complaints to post")
        return

    token = get_token()
    karen_map = load_karen_token_map()
    posted = 0
    errors = 0

    for wave_name, drops in complaints_by_wave.items():
        for drop in drops:
            handle = drop.get("author", "unknown")
            content = drop.get("content", "")
            source_wave_id = drop.get("wave_id", "")
            author_pfp = drop.get("author_pfp", "")
            drop_author = {"pfp": author_pfp} if author_pfp else None
            pfp, karen_token_id = resolve_pfp_with_token(handle, karen_map, drop_author)

            # Use confidence-based static response (no LLM needed)
            confidence = drop.get("confidence", "low")
            response = RESPONSE_TEMPLATES.get(confidence, RESPONSE_TEMPLATES["low"])
            severity = SEVERITY_MAP.get(confidence, "Low")

            profile_id = drop.get("author_profile_id", "")

            if check_duplicate(token, handle, content):
                print(f"  SKIP @{handle}: duplicate complaint already on wave")
                continue

            serial, error = post_complaint_drop(
                token, handle, pfp, content, wave_name, response,
                severity=severity, status="Filed", tag="other",
                karen_token_id=karen_token_id, profile_id=profile_id,
                wave_id=source_wave_id, date_filed=""
            )

            if serial:
                posted += 1
                print(f"  Posted #{serial}: @{handle} from {wave_name}")
            else:
                errors += 1
                print(f"  ERROR @{handle}: {error}")

    print(f"\nComplaint Desk: {posted} drops posted, {errors} errors")


if __name__ == "__main__":
    main()