#!/usr/bin/env python3
"""Upload complaint card screenshots to 6529 and post them to the Complaint Desk wave.

Workflow:
1. Take screenshots of complaint cards using screenshot_cards.py
2. Fetch all Complaint Desk drops
3. For each screenshot, find the matching text-only drop
4. Upload the screenshot PNG to 6529 via multipart media upload
5. Post a NEW drop with image AND full metadata
6. DELETE the original text-only drop (requires interactive session)
7. Skip if a card image drop already exists

Requirements: Same as screenshot_cards.py (Playwright)

Usage:
    python3 post_card_images.py [--input-dir /tmp/card_images] [--limit N] [--dry-run]
"""
import argparse
import json
import os
import re
import sys
import urllib.request
import subprocess

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from config_loader import load_config, get_token
from audit_log import log_6529_action, audited_delete_drop

config = load_config()
API_BASE = "https://api.6529.io/api"
COMPLAINT_DESK_WAVE = config["complaint_desk_wave"]
SCREENSHOT_SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "screenshot_cards.py")


def normalize_text(text):
    if not text: return ""
    return (text.replace("\u2019", "'").replace("\u2018", "'")
                .replace("\u201c", '"').replace("\u201d", '"').strip().lower())


def api_request(method, path, body=None, token=None):
    url = f"{API_BASE}/{path}"
    data = json.dumps(body).encode() if body else None
    headers = {"Accept": "application/json"}
    if token: headers["Authorization"] = f"Bearer {token}"
    if data: headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read())


def upload_media(filepath, token):
    filename = os.path.basename(filepath)
    content_type = "image/png"
    start_resp = api_request("POST", "drop-media/multipart-upload", {
        "file_name": filename, "content_type": content_type,
    }, token=token)
    upload_id = start_resp["upload_id"]
    key = start_resp["key"]
    part_resp = api_request("POST", "drop-media/multipart-upload/part", {
        "upload_id": upload_id, "key": key, "part_no": 1,
    }, token=token)
    upload_url = part_resp["upload_url"]
    with open(filepath, "rb") as f:
        file_data = f.read()
    s3_req = urllib.request.Request(upload_url, data=file_data, method="PUT",
                                    headers={"Content-Type": content_type})
    with urllib.request.urlopen(s3_req, timeout=60) as resp:
        etag = resp.headers.get("ETag", "").strip('"')
    completion_resp = api_request("POST", "drop-media/multipart-upload/completion", {
        "upload_id": upload_id, "key": key, "parts": [{"part_no": 1, "etag": etag}],
    }, token=token)
    return completion_resp.get("media_url", ""), completion_resp.get("media_upload_id")


def fetch_complaint_desk_drops():
    v2_drops = []
    url = f"https://api.6529.io/api/v2/waves/{COMPLAINT_DESK_WAVE}/drops?limit=100"
    req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read())
        v2_drops = data.get("drops", [])
    except Exception: pass

    v1_drops = []
    page = 1
    while True:
        url = f"{API_BASE}/waves/{COMPLAINT_DESK_WAVE}/drops?sort_direction=DESC&limit=50&page={page}"
        req = urllib.request.Request(url, headers={"Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read())
        drops = data.get("drops", [])
        if not drops: break
        v1_drops.extend(drops)
        if not data.get("next"): break
        page += 1

    v2_by_serial = {d.get("serial_no", 0): d for d in v2_drops}
    for d in v1_drops:
        v2 = v2_by_serial.get(d.get("serial_no", 0))
        if v2:
            d["media"] = v2.get("media", [])
        else:
            d.setdefault("media", [])
    return v1_drops


def get_meta_dict(drop):
    meta = {}
    for item in drop.get("metadata", []):
        meta[item["data_key"]] = item["data_value"]
    return meta


def extract_handle_complaint_from_content(content):
    m = re.match(r'📋 Complaint card: @(\S+)\s*[—–-]\s*(.*)', content)
    if m: return m.group(1), m.group(2).strip()
    m = re.match(r'Complaint from @\[?(\w+)\]?\s+in\s+\S+', content)
    if m: return m.group(1), ""
    return "", ""


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--input-dir", default="")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    token = get_token()

    desk_drops = fetch_complaint_desk_drops()
    text_drops = {}
    card_drops_with_images = {}
    all_serials = {}

    for drop in desk_drops:
        content = drop.get("content", "")
        serial = drop.get("serial_no", 0)
        has_media = bool(drop.get("media", []))
        meta = get_meta_dict(drop)
        handle = meta.get("handle", "").lower()
        complaint = meta.get("complaint", "")
        if not handle:
            h, c = extract_handle_complaint_from_content(content)
            handle = h.lower()
            if not complaint: complaint = c
        norm_complaint = normalize_text(complaint)
        key = (handle, norm_complaint[:80])
        all_serials[serial] = drop
        if has_media:
            card_drops_with_images[key] = drop
            continue
        if "Complaint from @" in content and meta:
            text_drops[key] = drop
        elif "📋 Complaint card:" in content and not has_media:
            text_drops[key] = drop

    needed_serials = [d.get("serial_no", 0) for d in text_drops.values() if d.get("serial_no", 0)]
    needed_serials_str = ",".join(str(s) for s in needed_serials if s)

    if args.input_dir and os.path.isdir(args.input_dir):
        manifest_path = os.path.join(args.input_dir, "manifest.json")
        if os.path.exists(manifest_path):
            with open(manifest_path) as f:
                manifest = json.load(f)
        else:
            files = sorted([f for f in os.listdir(args.input_dir) if f.endswith(".png")])
            cards = []
            for f in files:
                m = re.match(r"complaint-(.+)-(\d+)\.png", f)
                if m:
                    cards.append({"handle": m.group(1), "serial": m.group(2),
                                  "filename": f, "filepath": os.path.join(args.input_dir, f)})
                else:
                    cards.append({"filepath": os.path.join(args.input_dir, f), "filename": f})
            manifest = {"cards": cards}
    elif not needed_serials:
        print("All complaint cards already have images.", file=sys.stderr)
        return
    else:
        output_dir = "/tmp/card_images"
        cmd = [sys.executable, SCREENSHOT_SCRIPT, "--output-dir", output_dir, "--only-serials", needed_serials_str]
        if args.limit > 0: cmd.extend(["--limit", str(args.limit)])
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        if result.returncode != 0:
            print(f"Screenshot failed: {result.stderr}", file=sys.stderr)
            return
        manifest = json.loads(result.stdout)

    cards = manifest.get("cards", [])
    if not cards:
        print("No cards to process", file=sys.stderr)
        return
    if args.limit > 0: cards = cards[:args.limit]

    # Match and process
    posted = 0
    errors = 0
    deleted = 0
    matched_keys = set()

    for card in cards:
        handle = card.get("handle", "").lower()
        try: serial_no = int(card.get("serial", 0))
        except: serial_no = 0

        original_drop = all_serials.get(serial_no)
        if original_drop and bool(original_drop.get("media", [])):
            continue

        if not original_drop:
            for key, td in text_drops.items():
                if key in matched_keys: continue
                if key[0] == handle and td.get("serial_no") == serial_no:
                    original_drop = td
                    matched_keys.add(key)
                    break

        if not original_drop: continue

        orig_meta = get_meta_dict(original_drop)
        orig_handle = orig_meta.get("handle", "").lower() or handle
        orig_complaint = normalize_text(orig_meta.get("complaint", ""))
        key = (orig_handle, orig_complaint[:80])
        if key in card_drops_with_images: continue

        metadata_list = [{"data_key": item["data_key"], "data_value": item["data_value"]}
                         for item in original_drop.get("metadata", [])]
        content = f"📋 Complaint card: @{orig_meta.get('handle', handle)} — {orig_meta.get('complaint', '')[:80]}"

        if args.dry_run:
            print(f"  [DRY RUN] Would post: {card['filepath']} (@{handle})", file=sys.stderr)
            posted += 1
            continue

        try:
            media_url, media_upload_id = upload_media(card["filepath"], token)
        except Exception as e:
            print(f"  Upload failed: {e}", file=sys.stderr)
            errors += 1
            continue

        body = {
            "wave_id": COMPLAINT_DESK_WAVE,
            "drop_type": "CHAT",
            "parts": [{"content": content, "media": [{"url": media_url, "mime_type": "image/png"}]}],
            "metadata": metadata_list,
        }
        if media_upload_id:
            body["parts"][0]["media"][0]["media_upload_id"] = media_upload_id

        try:
            url = f"{API_BASE}/drops"
            payload = json.dumps(body).encode()
            req = urllib.request.Request(url, data=payload, method="POST", headers={
                "Authorization": f"Bearer {token}", "Content-Type": "application/json", "Accept": "application/json",
            })
            with urllib.request.urlopen(req, timeout=30) as resp:
                result = json.loads(resp.read())
            new_serial = result.get("serial_no") or result.get("id")
            log_6529_action("POST_DROP", wave_id=COMPLAINT_DESK_WAVE, drop_id=result.get("id"),
                            drop_serial=new_serial, source="post_card_images", success=True)
            posted += 1
        except Exception as e:
            log_6529_action("POST_DROP", wave_id=COMPLAINT_DESK_WAVE, source="post_card_images",
                            success=False, error=str(e))
            errors += 1
            continue

        # Delete original text drop (requires interactive source)
        try:
            drop_id = original_drop.get("id", "")
            if drop_id:
                audited_delete_drop(token, drop_id, source="interactive_post_card_images", wave_id=COMPLAINT_DESK_WAVE)
                deleted += 1
        except Exception as e:
            print(f"  Delete failed: {e}", file=sys.stderr)

    print(f"\nCard images: {posted} posted, {deleted} originals deleted, {errors} errors")


if __name__ == "__main__":
    main()