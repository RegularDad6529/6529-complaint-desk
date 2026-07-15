#!/usr/bin/env python3
"""Dedup check for Complaint Desk.

Reads the latest 50 drops from the Complaint Desk wave and extracts
handle + complaint pairs. Used to prevent duplicate complaint posts.

Content extraction strategy:
  1. PRIMARY: Parse parts[0]['content']
  2. FALLBACK: Check metadata for data_key='complaint'

Usage:
    python3 dedup_check.py [--input /path/to/existing.json]
"""

import json
import sys
import os
import subprocess
import argparse
import re
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from config_loader import load_config

config = load_config()
WAVE_ID = config["complaint_desk_wave"]
API_URL = f"https://api.6529.io/api/waves/{WAVE_ID}/drops?sort_direction=DESC&limit=50"

def fetch_existing():
    result = subprocess.run(
        ["curl", "-s", API_URL, "-o", "/tmp/complaint_desk_existing.json"],
        capture_output=True, text=True
    )
    with open("/tmp/complaint_desk_existing.json", "r") as f:
        return json.load(f)

def normalize_text(text):
    if not text:
        return ""
    text = text.replace("\u2018", "'").replace("\u2019", "'")
    text = text.replace("\u201c", '"').replace("\u201d", '"')
    return text.lower().strip()

def extract_from_parts(drop):
    parts = drop.get("parts", [])
    if isinstance(parts, str):
        try: parts = json.loads(parts)
        except: parts = []
    if not isinstance(parts, list) or not parts:
        return None, None
    first_part = parts[0]
    if not isinstance(first_part, dict):
        return None, None
    content = first_part.get("content", "")
    if not content:
        return None, None
    m = re.match(r'.*Complaint card:\s*@\S+\s*[—–-]\s*(.*)', content)
    if m:
        handle_match = re.match(r'.*Complaint card:\s*@(\S+)', content)
        return handle_match.group(1) if handle_match else None, m.group(1).strip()
    m = re.match(r'.*Complaint from\s*@\[?(\w+)\]?\s+in\s+', content)
    if m:
        return m.group(1), content
    if content.strip():
        author = drop.get("author", {})
        handle = author.get("handle", "") if isinstance(author, dict) else ""
        return handle, content
    return None, None

def extract_from_metadata(drop):
    handle = ""
    complaint_text = ""
    metadata = drop.get("metadata", [])
    if isinstance(metadata, list):
        for m in metadata:
            if not isinstance(m, dict): continue
            key = m.get("data_key", m.get("key", ""))
            val = m.get("data_value", m.get("value", ""))
            if key == "handle": handle = val
            elif key == "complaint": complaint_text = val
    return handle if handle else None, complaint_text if complaint_text else None

def extract_complaints(data):
    complaints = []
    drops = data.get("drops", data.get("data", {}).get("drops", [])) if isinstance(data, dict) else data
    for drop in drops:
        handle, complaint_text = extract_from_parts(drop)
        if not handle or not complaint_text:
            meta_handle, meta_complaint = extract_from_metadata(drop)
            handle = handle or meta_handle
            complaint_text = complaint_text or meta_complaint
        if handle and complaint_text:
            complaints.append({
                "handle": handle,
                "complaint": complaint_text,
                "normalized_handle": normalize_text(handle),
                "normalized_complaint": normalize_text(complaint_text)[:80]
            })
    return complaints

def is_duplicate(handle, complaint_text, existing_complaints):
    norm_handle = normalize_text(handle)
    norm_complaint = normalize_text(complaint_text)[:80]
    for ec in existing_complaints:
        if ec["normalized_handle"] == norm_handle and ec["normalized_complaint"] == norm_complaint:
            return True
    return False

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", help="Path to existing drops JSON")
    args = parser.parse_args()
    if args.input:
        with open(args.input, "r") as f:
            data = json.load(f)
    else:
        data = fetch_existing()
    existing = extract_complaints(data)
    print(f"Existing complaints found: {len(existing)}")
    for ec in existing:
        print(f"  @{ec['handle']}: {ec['complaint'][:100]}")
    with open("/tmp/complaint_desk_dedup_summary.json", "w") as f:
        json.dump(existing, f, indent=2)
    print(f"\nDedup summary written to /tmp/complaint_desk_dedup_summary.json")

if __name__ == "__main__":
    main()