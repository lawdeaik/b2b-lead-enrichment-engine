"""Shared GetLeads multi-key rotation - real fallback, not a single
hardcoded key. Extracted 2026-08-07 from email_enricher.py's already-
proven pattern (real rotation, confirmed wired into its actual call
sites) so every script using GetLeads gets it for free instead of
duplicating or - as found in compliance_getleads_enrich.py and
getleads_sourcing.py - not having it at all (both hardcoded
GETLEADS_API_KEY_2 directly with zero fallback).

Usage:
    from getleads_keys import get_getleads_key, rotate_getleads_key

    key = get_getleads_key()
    ... real call using key ...
    if <that call failed / exhausted> :
        if not rotate_getleads_key():
            ... all keys exhausted, stop ...
        key = get_getleads_key()
        ... retry ...
"""
import os
import re

from dotenv import load_dotenv

# Real fix 2026-08-07: same import-order risk found and fixed in
# gemini_keys.py/apify_tokens.py - self-sufficient regardless of caller
# import order.
load_dotenv()

# Real fix 2026-08-07, per Emmanuel ("not just set to a certain number...
# this also helps in the future instead of resetting everytime"): scans
# every GETLEADS_API_KEY* env var that actually exists, in numeric order,
# instead of a fixed suffix list capped at _4. Drop a new
# GETLEADS_API_KEY_5 (or _12, or anything) into .env and it's picked up
# automatically next run - no code change needed here ever again.
def _load_keys() -> list:
    found = []
    for name, value in os.environ.items():
        if not value.strip():
            continue
        if name == "GETLEADS_API_KEY":
            found.append((0, value.strip()))
        else:
            m = re.fullmatch(r"GETLEADS_API_KEY_(\d+)", name)
            if m:
                found.append((int(m.group(1)), value.strip()))
    found.sort(key=lambda x: x[0])
    return [v for _, v in found]


_KEYS = _load_keys()
_key_index = 0


def get_getleads_key() -> str:
    return _KEYS[_key_index] if _key_index < len(_KEYS) else ""


def rotate_getleads_key() -> bool:
    """Advance to the next real key. Returns False once every key has
    been tried (caller should stop, not loop forever)."""
    global _key_index
    _key_index += 1
    return _key_index < len(_KEYS)


def getleads_keys_available() -> int:
    return len(_KEYS)
