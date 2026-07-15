#!/usr/bin/env python3
"""Configuration loader for 6529 Complaint Desk.

All scripts read from config/config.json. Copy config.json.example to
config.json and fill in your values.

Config keys:
  token_file: Path to your 6529 JWT token JSON file
  complaint_desk_wave: Wave ID for the Complaint Desk wave
  karen_army_wave: Wave ID for the Karen Army wave
  karen_contract: Karen NFT contract address (for PFP resolution)
  karen_token_map: Path to Karen token map JSON (optional)
  alchemy_key: Alchemy API key for NFT metadata (optional, "demo" works with limits)
  data_dir: Directory for seen files, frequency tracking, etc.
  audit_log: Path to audit log JSONL file
  wave_allowlist: List of wave IDs that automated scripts can post to
  ignore_handles: Set of handles to skip (bots, wave owners, etc.)
  mention_handles: Handles to watch for @mentions
"""
import json
import os

CONFIG_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_FILE = os.path.join(CONFIG_DIR, "config.json")

_defaults = {
    "token_file": "config/6529_token.json",
    "complaint_desk_wave": "",
    "karen_army_wave": "",
    "karen_contract": "0x8B9EFFAb5A396d58DF06893D63f8735E466aD0fc",
    "karen_token_map": "config/karen_token_map.json",
    "alchemy_key": "demo",
    "data_dir": "data",
    "audit_log": "data/audit_log.jsonl",
    "wave_allowlist": [],
    "ignore_handles": ["mirror", "gray", "karen_intern", "anon_wave_bot"],
    "mention_handles": [],
    # Wave discovery
    "discovered_waves_file": "data/discovered_waves.json",
    "wave_lookback_hours": 6,
    "top_n_waves": 6,
    # Complaint pre-check
    "complaint_seen_file": "data/complaint_precheck_seen.json",
    "karen_daily_seen_file": "data/karen_army_daily_seen.json",
    "karen_daily_interval_hours": 20,
    # Frequent complainer
    "frequency_file": "data/complaint_frequency.json",
    "recruited_file": "data/complaint_recruited.json",
    "subscribers_cache_file": "data/karen_army_subscribers.json",
    "complaint_threshold": 3,
    "rolling_window_days": 30,
}

_cache = None

def load_config():
    """Load config from config.json, merged with defaults."""
    global _cache
    if _cache is not None:
        return _cache

    config = dict(_defaults)

    try:
        with open(CONFIG_FILE) as f:
            user_config = json.load(f)
        config.update(user_config)
    except (FileNotFoundError, json.JSONDecodeError):
        pass

    # Resolve relative paths relative to the repo root
    repo_root = os.path.dirname(CONFIG_DIR)
    for key in ("token_file", "karen_token_map", "data_dir", "audit_log",
                "discovered_waves_file", "complaint_seen_file",
                "karen_daily_seen_file", "frequency_file",
                "recruited_file", "subscribers_cache_file"):
        if not os.path.isabs(config[key]):
            config[key] = os.path.join(repo_root, config[key])

    _cache = config
    return config

def get_token():
    """Read JWT token from token file."""
    config = load_config()
    with open(config["token_file"]) as f:
        return json.load(f).get("token", "")