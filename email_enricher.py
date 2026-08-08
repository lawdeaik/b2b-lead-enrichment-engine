"""
AIKON Email Enricher — finds business owner/manager emails for leads in web_agency_leads.csv
Uses getleads.io CLI (5,000 free credits) via /api/v1/contacts/lookup/decision-makers

Setup:
  npm install -g @getleads/cli
  (API key already configured by setup script)

Run:
  python3 email_enricher.py               # enrich all leads missing email
  python3 email_enricher.py --bucket bucket1
  python3 email_enricher.py --limit 100   # stop after N lookups
  python3 email_enricher.py --dry-run     # preview without API calls
  python3 email_enricher.py --stats       # show enrichment progress
"""

import argparse
import csv
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

# Real fix 2026-08-07: this used to be its own fixed-suffix key list
# (["", "_2", "_3", "_4"]) - duplicated the same logic already fixed
# properly in getleads_sourcing.py and consolidated into getleads_keys.py
# (real dynamic env-var scan, GETLEADS_API_KEY_(\d+), no hardcoded ceiling
# on how many keys). Per Emmanuel: "should be set so any caller can use
# it not just set to a certain number." Using the shared module here too.
from getleads_keys import get_getleads_key, rotate_getleads_key, getleads_keys_available

def get_api_key() -> str:
    return get_getleads_key() or ""

def rotate_api_key() -> bool:
    return rotate_getleads_key()

API_KEY = get_getleads_key() or ""  # legacy single-key compat, used for early-exit checks below
# Real fix 2026-08-08: CACHE_FILE was still hardcoded to a Mac-only path
# (~/Desktop/Aikon Know/...) even after LEADS_CSV got a --target-csv
# override earlier this session - same class of Mac-only-path bug this
# session already audited and fixed elsewhere (getleads_sourcing.py,
# brief_agent.py, opportunity_scraper.py), just missed here. Confirmed
# live: crashed with FileNotFoundError the moment this script actually
# ran on EC2 (real path: /home/ec2-user/aikon-know/, no "Desktop", no
# space) for the first time this session. __file__-relative works on
# both machines regardless of directory name/location.
LEADS_CSV  = Path(__file__).parent / "web_agency_leads.csv"
CACHE_FILE = Path(__file__).parent / "email_enricher_cache.json"

# Titles to look for — owners/managers of small businesses
TARGET_TITLES = ["owner", "director", "manager", "founder", "proprietor", "principal"]


def load_cache() -> dict:
    if CACHE_FILE.exists():
        try:
            return json.loads(CACHE_FILE.read_text())
        except Exception:
            pass
    return {}


def save_cache(cache: dict):
    CACHE_FILE.write_text(json.dumps(cache, indent=2))


def _getleads_call(company_name: str, location: str, limit: int) -> tuple:
    """One raw call to the decision-makers endpoint. Returns (contacts, ok)."""
    body = {"company_name": company_name, "limit": limit}
    if location:
        body["location"] = location

    max_attempts = 10  # real ceiling just to bound retries, not a key-count limit
    for attempt in range(max_attempts):
        key = get_api_key()
        if not key:
            return [], False
        try:
            result = subprocess.run(
                [
                    "getleads", "call", "POST", "/api/v1/contacts/lookup/decision-makers",
                    "--api-key", key,
                    "--body", json.dumps(body),
                    "--json",
                ],
                capture_output=True, text=True, timeout=20
            )
            # Strip the "Credits — used: N" header line before JSON
            stdout = result.stdout.strip()
            json_start = stdout.find("{")
            if json_start > 0:
                stdout = stdout[json_start:]
            data = json.loads(stdout)

            remaining = data.get("creditsRemaining", 999)
            if remaining == 0 or not data.get("ok"):
                # Out of credits on this key — try next
                if not rotate_api_key():
                    print("  All getleads keys exhausted.")
                    return [], False
                continue

            return data.get("contacts", []), True
        except (subprocess.TimeoutExpired, json.JSONDecodeError, Exception):
            return [], False
    return [], False


def getleads_lookup(company_name: str, location: str = "") -> list:
    """
    Call getleads decision-makers endpoint via CLI.
    Returns list of contacts with email_address.

    Two-step to control cost: cheap limit=1 call first (1 credit). Only if
    that single candidate isn't GetLeads-confirmed VALID do we escalate to a
    bigger limit=3 lookup to find a VALID one among more candidates — so
    companies that already get a good first result never pay the extra cost.
    """
    if not API_KEY:
        return []

    contacts, ok = _getleads_call(company_name, location, limit=1)
    if not ok:
        return []
    valid = [c for c in contacts if c.get("email_status") == "VALID" and c.get("email_address")]
    if valid:
        return valid[:1]

    # First candidate missing/RISKY/INVALID — escalate, only now paying more.
    contacts, ok = _getleads_call(company_name, location, limit=3)
    if not ok:
        return []
    valid = [c for c in contacts if c.get("email_status") == "VALID" and c.get("email_address")]
    return valid[:1]  # still VALID-only — skip the company if none qualify


def pick_best_contact(contacts: list) -> dict | None:
    """Pick the most relevant contact (owner > director > manager)."""
    if not contacts:
        return None
    priority = ["owner", "founder", "director", "proprietor", "principal", "manager"]
    for title_kw in priority:
        for c in contacts:
            if title_kw in (c.get("job_title") or "").lower():
                return c
    return contacts[0]


def show_stats():
    if not LEADS_CSV.exists():
        print("No leads CSV found.")
        return
    total = with_email = without = 0
    buckets = {}
    with open(LEADS_CSV, encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            total += 1
            b = r.get("bucket", "?")
            buckets.setdefault(b, {"total": 0, "email": 0})
            buckets[b]["total"] += 1
            if r.get("email"):
                with_email += 1
                buckets[b]["email"] += 1
            else:
                without += 1
    print(f"\nEmail Enrichment Progress")
    print(f"{'='*40}")
    print(f"Total leads:    {total}")
    print(f"With email:     {with_email} ({with_email/total*100:.1f}%)")
    print(f"Missing email:  {without}")
    print()
    for b, s in sorted(buckets.items()):
        pct = s['email']/s['total']*100 if s['total'] else 0
        print(f"  {b}: {s['email']}/{s['total']} ({pct:.0f}% enriched)")
    cache = load_cache()
    print(f"\nCache entries:  {len(cache)}")
    print()


def enrich_leads(bucket_filter: str = None, limit: int = 0, dry_run: bool = False, no_website_only: bool = False, newest_n: int = 0):
    if not API_KEY and not dry_run:
        print("ERROR: GETLEADS_API_KEY not set in .env")
        sys.exit(1)

    rows = []
    with open(LEADS_CSV, encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))

    fieldnames = list(rows[0].keys()) if rows else []
    for col in ["email", "email_name", "email_title", "email_source"]:
        if col not in fieldnames:
            fieldnames.append(col)

    cache = load_cache()

    scope_rows = rows[-newest_n:] if newest_n else rows
    to_enrich = [
        r for r in scope_rows
        if not r.get("email")
        and (not bucket_filter or r.get("bucket") == bucket_filter)
        and (not no_website_only or str(r.get("no_website", "")).lower() in ("true", "yes", "1"))
    ]

    print(f"Leads to enrich: {len(to_enrich)}")
    if dry_run:
        for r in to_enrich[:10]:
            print(f"  Would look up: {r.get('business_name') or r.get('company','')} | {r.get('location','')} | {r.get('bucket','')}")
        if len(to_enrich) > 10:
            print(f"  ... and {len(to_enrich)-10} more")
        return

    found = skipped = api_calls = 0
    for i, row in enumerate(to_enrich):
        name     = row.get("business_name", "") or row.get("company", "")
        location = row.get("location", "") or row.get("country", "")
        cache_key = f"{name.lower()}_{location.lower()}"

        if cache_key in cache:
            contacts = cache[cache_key]
            print(f"[{i+1}/{len(to_enrich)}] {name} — (cached)")
        else:
            if limit and api_calls >= limit:
                print(f"\nReached API call limit of {limit}.")
                break
            print(f"[{i+1}/{len(to_enrich)}] Looking up: {name} ({location})")
            contacts = getleads_lookup(name, location)
            cache[cache_key] = contacts
            save_cache(cache)
            api_calls += 1
            time.sleep(0.4)

        contact = pick_best_contact(contacts)
        if contact:
            row["email"]        = contact.get("email_address", "")
            row["email_name"]   = f"{contact.get('first_name','')} {contact.get('last_name','')}".strip()
            row["email_title"]  = contact.get("job_title", "")
            row["email_source"] = "getleads"
            found += 1
            print(f"  ✓ {row['email']} — {row['email_name']} ({row['email_title']})")
        else:
            skipped += 1
            print(f"  ✗ not found")

    # Rewrite CSV with enriched data
    with open(LEADS_CSV, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)

    print(f"\nDone. Found {found} emails, {skipped} not found. CSV updated.")

    try:
        from aikon_os_brain import refresh_web_agency_stats, brain_log
        refresh_web_agency_stats()
        brain_log("email_enricher", f"Run complete: {found} emails found, {skipped} missed")
    except Exception:
        pass


def main():
    p = argparse.ArgumentParser(description="AIKON Email Enricher (getleads.io)")
    p.add_argument("--bucket", choices=["bucket1", "bucket2", "bucket3", "bucket4"],
                   help="Only enrich leads from this bucket")
    p.add_argument("--limit", type=int, default=0,
                   help="Max number of API lookups (0 = unlimited)")
    p.add_argument("--dry-run", action="store_true", help="Preview only, no API calls")
    p.add_argument("--stats", action="store_true", help="Show enrichment progress and exit")
    p.add_argument("--no-website-only", action="store_true", help="Only enrich leads flagged no_website")
    p.add_argument("--newest", type=int, default=0, help="Only consider the newest N rows in the CSV (most recently scraped)")
    # Real fix 2026-08-08: overnight_pipeline.py used to do this by
    # literally rewriting this file's source code (patch_enricher_csv())
    # then restoring it - fragile, real risk of leaving the file
    # corrupted if the process crashed mid-run. A real CLI flag is safe
    # regardless of how the process exits.
    p.add_argument("--target-csv", default=None, help="Enrich a different CSV instead of web_agency_leads.csv (e.g. law_firm_leads.csv, buildlead_leads.csv)")
    args = p.parse_args()

    if args.target_csv:
        global LEADS_CSV
        LEADS_CSV = Path(os.path.expanduser(args.target_csv))

    if args.stats:
        show_stats()
        return
    enrich_leads(bucket_filter=args.bucket, limit=args.limit, dry_run=args.dry_run,
                 no_website_only=args.no_website_only, newest_n=args.newest)

    # Auto-load newly enriched leads into mailer after each run
    if not args.dry_run:
        try:
            import subprocess
            setup = Path(__file__).parent / "setup_campaigns.py"
            print("\n[Enricher] Auto-loading enriched leads to mailer...")
            # Real fix 2026-08-08: bare "python3" resolves to the SYSTEM
            # interpreter (no dotenv installed), not the venv this script
            # itself is running under - crashed with the exact same
            # ModuleNotFoundError the CACHE_FILE fix above just solved,
            # just one level down in a subprocess. sys.executable is
            # always the interpreter actually running right now.
            subprocess.run([sys.executable, str(setup), "--load"], check=True)
        except Exception as e:
            print(f"[Enricher] Auto-load failed: {e} — run manually: python3 setup_campaigns.py --load")


if __name__ == "__main__":
    main()
