#!/usr/bin/env python3
"""
6529 API audit logger — wraps all write operations and logs them.

Every POST, DELETE, or media upload to api.6529.io gets recorded with:
- timestamp (ISO 8601)
- action (POST_DROP, DELETE_DROP, UPLOAD_MEDIA, etc.)
- wave_id
- drop_id (if available)
- drop_serial (if available)
- source (which script/cron triggered it)
- success (true/false)
- error (if failed)

Each line in the log file is a self-contained JSON object — safe to append
concurrently on Linux (O_APPEND is atomic for small writes).

Usage in scripts:
    from audit_log import log_6529_action, audited_post_drop
    log_6529_action("POST_DROP", wave_id="...", source="complaint_precheck")
    success, result, error = audited_post_drop(token, wave_id, body, source="...")
"""

import json
import os
import re
import datetime
import urllib.request
import urllib.error

# Import config
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from config_loader import load_config

API_BASE = "https://api.6529.io/api"

# Actions that are NEVER allowed for automated crons
BLOCKED_ACTIONS = {"DELETE_DROP"}


def log_6529_action(action, wave_id=None, drop_id=None, drop_serial=None,
                    source="unknown", success=True, error=None, extra=None):
    """Append a single audit entry to the JSONL log file."""
    config = load_config()
    log_file = config["audit_log"]

    entry = {
        "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "action": action,
        "wave_id": wave_id,
        "drop_id": drop_id,
        "drop_serial": drop_serial,
        "source": source,
        "success": success,
        "error": error,
    }
    if extra:
        entry["extra"] = extra

    os.makedirs(os.path.dirname(log_file), exist_ok=True)
    with open(log_file, "a") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")

    return entry


def check_wave_allowed(wave_id):
    """Check if a wave ID is in the allowlist."""
    config = load_config()
    if wave_id not in set(config["wave_allowlist"]):
        return False, f"Wave {wave_id} not in allowlist."
    return True, None


def check_action_allowed(action):
    """Check if an action is permitted for automated crons."""
    if action in BLOCKED_ACTIONS:
        return False, f"Action {action} is blocked for automated crons."
    return True, None


# Patterns that should NEVER appear in outgoing wave posts
SENSITIVE_PATTERNS = [
    (re.compile(r"eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"), "JWT token detected"),
    (re.compile(r"\b(?:0x)?[0-9a-fA-F]{64}\b"), "Private key detected"),
    (re.compile(r"(?:API_KEY|SECRET|PRIVATE_KEY|PASSWORD|TOKEN)\s*[=:]\s*[A-Za-z0-9+/=_.-]{16,}", re.IGNORECASE), "Credential string detected"),
    (re.compile(r"\b[0-9a-f]{40,}\b"), "Possible API key detected"),
]


def scan_outgoing_content(body):
    """Scan POST body for sensitive data. Returns (is_safe, violations)."""
    text_parts = []
    for part in body.get("parts", []):
        if isinstance(part, dict):
            text_parts.append(str(part.get("content", "")))
        elif isinstance(part, str):
            text_parts.append(part)
    for field in ("content", "title", "description"):
        if field in body and isinstance(body[field], str):
            text_parts.append(body[field])

    full_text = " ".join(text_parts)
    violations = []

    for pattern, description in SENSITIVE_PATTERNS:
        matches = pattern.findall(full_text)
        if matches:
            if "Possible API key" in description:
                real_matches = [m for m in matches if len(m) >= 40]
                if not real_matches:
                    continue
            violations.append(description + f" (matched: {matches[0][:20]}...)")

    return len(violations) == 0, violations


def audited_post_drop(token, wave_id, body, source="unknown"):
    """POST a drop with full audit logging, wave allowlist, and content scanning.
    Returns (success: bool, response_data: dict or None, error: str or None)"""
    allowed, reason = check_wave_allowed(wave_id)
    if not allowed:
        log_6529_action("POST_DROP", wave_id=wave_id, source=source,
                        success=False, error=f"BLOCKED: {reason}")
        return False, None, reason

    allowed, reason = check_action_allowed("POST_DROP")
    if not allowed:
        log_6529_action("POST_DROP", wave_id=wave_id, source=source,
                        success=False, error=f"BLOCKED: {reason}")
        return False, None, reason

    is_safe, violations = scan_outgoing_content(body)
    if not is_safe:
        violation_str = "; ".join(violations)
        log_6529_action("POST_DROP", wave_id=wave_id, source=source,
                        success=False, error=f"BLOCKED: {violation_str}")
        return False, None, f"Post blocked — sensitive data detected: {violation_str}"

    try:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            f"{API_BASE}/drops",
            data=data,
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            result = json.loads(resp.read().decode("utf-8"))
            log_6529_action("POST_DROP", wave_id=wave_id, drop_id=result.get("id"),
                            drop_serial=result.get("serial_no"), source=source, success=True)
            return True, result, None
    except urllib.error.HTTPError as e:
        error_msg = f"HTTP {e.code}: {e.read().decode('utf-8', errors='replace')[:200]}"
        log_6529_action("POST_DROP", wave_id=wave_id, source=source,
                        success=False, error=error_msg)
        return False, None, error_msg
    except Exception as e:
        error_msg = str(e)
        log_6529_action("POST_DROP", wave_id=wave_id, source=source,
                        success=False, error=error_msg)
        return False, None, error_msg


def audited_delete_drop(token, drop_id, source="unknown", wave_id=None):
    """DELETE a drop. BLOCKED for automated crons — only interactive sessions can delete."""
    if not source.startswith("interactive"):
        log_6529_action("DELETE_DROP", drop_id=drop_id, wave_id=wave_id, source=source,
                        success=False, error="BLOCKED: Automated crons cannot delete drops.")
        return False, None, "Automated crons cannot delete drops. Only interactive sessions can delete."

    try:
        req = urllib.request.Request(
            f"{API_BASE}/drops/{drop_id}",
            headers={"Authorization": f"Bearer {token}"},
            method="DELETE",
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            log_6529_action("DELETE_DROP", drop_id=drop_id, wave_id=wave_id, source=source, success=True)
            return True, None, None
    except Exception as e:
        error_msg = str(e)
        log_6529_action("DELETE_DROP", drop_id=drop_id, wave_id=wave_id, source=source,
                        success=False, error=error_msg)
        return False, None, error_msg