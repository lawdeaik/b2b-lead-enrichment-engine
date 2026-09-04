"""
AIKON GetLeads Sourcing — real, company-constrained decision-maker lookup
for ICP segment campaigns. Only called when needed (per Emmanuel, 2026-08-06)
— manually invoked against an already-qualified company list, NOT a blind
bulk job-title search and NOT run automatically on a schedule. The real
company-qualification step (is this actually a bunker trader vs. a random
Posidonia exhibitor tagged "Bunkers, Lubricants") is separate, real
investigative work — this script doesn't attempt it.

Generalizes the proven pattern from compliance_getleads_enrich.py (same
lookup() call, same decision-makers endpoint) across all 4 real ICP segments
that need it (bunker_traders, ship_agencies, pi_brokers, charterers —
NOT ship_managers/small_shipowners, which use Equasis fleet verification,
a different mechanism entirely).

Usage:
  python3 getleads_sourcing.py --segment bunker_traders --companies companies.json
  (companies.json: a JSON list of real, already-qualified company name strings)

Real fix 2026-08-07: the "getleads CLI has no EC2 install" limitation
documented here was never actually structural - getleads is a real,
installable npm package (@getleads/cli), it just had never been
installed on EC2. Installed there now (node/npm via dnf, then npm i -g
@getleads/cli), confirmed with a real live test call. This script now
runs on both machines - sourcing_agent.py calls it directly on EC2 for
real, automatic sourcing; still runnable manually on the Mac too.
"""
import argparse
import json
import os
import subprocess
import sys
import time

import requests
from dotenv import load_dotenv

load_dotenv()

# Real fix 2026-08-07, per Emmanuel ("anywhere with multiple token should
# be set that the next token is accessible if one finishes"): this used
# to hardcode GETLEADS_API_KEY_2 with zero fallback - if that specific
# key ever ran out of credits, every real call would fail with no
# rotation, even though other real keys might still have credits.
from getleads_keys import get_getleads_key, rotate_getleads_key

# Real fix 2026-08-09: this hardcoded the Mac's path only
# (~/Desktop/aikon-compliance-gtm/...) - crashed every real EC2 run that
# got far enough to call this (confirmed live: pi_brokers_channel's first
# real candidate-passing run this session died here, exit 1, no contacts
# loaded). EC2's real copy of the same file lives one level up, at
# ~/aikon-compliance-gtm/... (no Desktop/) - check both, same pattern as
# RULE 34's other cross-machine path fixes.
def _resolve_icp_profiles_file() -> str:
    for candidate in (
        os.path.expanduser("~/Desktop/aikon-compliance-gtm/icp_profiles.json"),
        os.path.expanduser("~/aikon-compliance-gtm/icp_profiles.json"),
    ):
        if os.path.exists(candidate):
            return candidate
    return os.path.expanduser("~/Desktop/aikon-compliance-gtm/icp_profiles.json")


ICP_PROFILES_FILE = _resolve_icp_profiles_file()
MAILER_API_URL = os.getenv("MAILER_API_URL", "http://localhost:8080/api/contacts/add")
                                                                 # broken localhost default
                                                                 # (RULE 17) — this runs on
                                                                 # the Mac, not EC2
LIMIT_PER_COMPANY = 3

CAMPAIGN_MAP = {
    "bunker_traders": "bunker_traders_beachhead",
    "ship_agencies":  "ship_agencies_beachhead",
    "pi_brokers":     "pi_brokers_channel",
    "charterers":     "charterers_beachhead",
}


def _load_segment_titles(segment: str) -> tuple:
    """Real titles from icp_profiles.json, not hardcoded — if that file's
    segment definitions change, this picks it up automatically."""
    profiles = json.load(open(ICP_PROFILES_FILE))
    for seg in profiles["segments"]:
        if seg.get("id") == segment:
            primary = (seg.get("primary_title") or "").lower()
            secondary = [t.lower() for t in seg.get("secondary_titles", [])]
            return primary, secondary
    raise ValueError(f"Segment '{segment}' not found in {ICP_PROFILES_FILE}")


GETLEADS_HTTP_URL = "https://app.getleads.io/api/v1/contacts/lookup/decision-makers"

def lookup(company_name: str) -> tuple:
    """Real fix 2026-08-07 & 2026-09-04: uses shared rotating key module
    (getleads_keys.py) + direct HTTP request to app.getleads.io for fast, 
    reliable lookups without CLI subprocess overhead."""
    key = get_getleads_key()
    if not key:
        return None, 0
    body = {"company_name": company_name, "limit": LIMIT_PER_COMPANY}
    headers = {"x-api-key": key, "Content-Type": "application/json"}
    try:
        res = requests.post(GETLEADS_HTTP_URL, json=body, headers=headers, timeout=10)
        if res.status_code == 200:
            data = res.json()
            credits = data.get("creditsRemaining", "?")
            if credits == 0 and rotate_getleads_key():
                print("  GetLeads key exhausted (0 credits) - rotating to next key")
                return lookup(company_name)
            return data.get("contacts", []), credits
        elif res.status_code in (401, 403, 429) and rotate_getleads_key():
            print(f"  GetLeads HTTP {res.status_code} - rotating key")
            return lookup(company_name)
        else:
            return None, 0
    except Exception as err:
        print(f"  GetLeads HTTP lookup error for '{company_name}': {err}")
        return None, 0


def push_to_mailer(contact: dict, campaign_id: str) -> bool:
    payload = {
        "email":       contact.get("email_address", ""),
        "first_name":  contact.get("first_name", ""),
        "last_name":   contact.get("last_name", ""),
        "company":     contact.get("company_name", ""),
        "title":       contact.get("job_title", ""),
        "country":     contact.get("country", ""),
        "campaign_id": campaign_id,
        "bucket_id":   "default",
    }
    if not payload["email"] or "@" not in payload["email"]:
        return False
    try:
        resp = requests.post(MAILER_API_URL, json=payload, timeout=10)
        return resp.status_code in (200, 201) and resp.json().get("ok", False)
    except Exception as e:
        print(f"  Mailer push failed: {e}")
        return False


def run_getleads_for_segment(segment: str, companies: list) -> dict:
    """Real fix 2026-08-07, per Emmanuel: extracted so sourcing_agent.py
    can call this DIRECTLY as a real capability, not just as a
    standalone CLI script a human has to remember to run manually.
    Returns real counts - callers must report these, never assume
    success from a clean return."""
    from getleads_keys import getleads_keys_available
    if not getleads_keys_available():
        return {"ok": False, "error": "No GetLeads keys configured", "pushed": 0}

    primary_title, secondary_titles = _load_segment_titles(segment)
    campaign_id = CAMPAIGN_MAP[segment]

    print(f"Segment: {segment} -> {campaign_id}")
    print(f"Primary title: {primary_title} | Secondary: {secondary_titles}")
    print(f"Companies to process: {len(companies)}\n")

    pushed, matched_no_email, no_match, errors = 0, 0, 0, 0
    remaining = "?"

    website_pushed = 0
    for i, company in enumerate(companies, 1):
        contacts, remaining = lookup(company)
        if contacts is None:
            print(f"[{i}/{len(companies)}] ERROR {company}")
            errors += 1
            time.sleep(1)
            continue
        if not contacts:
            print(f"[{i}/{len(companies)}] NO RESULT {company} (credits left: {remaining})", end="")
            no_match += 1
            if _try_website_fallback(company, campaign_id):
                website_pushed += 1
                print(" -> WEBSITE FALLBACK PUSHED")
            else:
                print()
            time.sleep(0.4)
            continue

        # Prefer a contact matching this segment's real qualifying titles
        # over just taking whatever GetLeads returns first.
        best = None
        for c in contacts:
            title = (c.get("job_title") or "").lower()
            if primary_title in title or any(s in title for s in secondary_titles):
                best = c
                break
        best = best or contacts[0]

        if push_to_mailer(best, campaign_id):
            pushed += 1
            print(f"[{i}/{len(companies)}] PUSHED {best.get('full_name','?')} ({best.get('job_title','?')}) @ {company}")
        else:
            matched_no_email += 1
            print(f"[{i}/{len(companies)}] MATCHED but no usable email — {company}", end="")
            if _try_website_fallback(company, campaign_id):
                website_pushed += 1
                print(" -> WEBSITE FALLBACK PUSHED")
            else:
                print()
        time.sleep(0.4)

    print(f"\nDone. Pushed: {pushed} | Website fallback pushed: {website_pushed} | No usable email: {matched_no_email} | No GetLeads result: {no_match} | Errors: {errors}")
    print(f"Real credits remaining: {remaining}")
    return {"ok": True, "pushed": pushed, "website_pushed": website_pushed, "matched_no_email": matched_no_email,
            "no_match": no_match, "errors": errors, "credits_remaining": remaining}


def _try_website_fallback(company: str, campaign_id: str) -> bool:
    """Real fallback, built 2026-08-09 per Emmanuel ("we got a lot of
    contact emails from the websites too"): when GetLeads has no real
    decision-maker indexed for a company, try the company's own real
    website's contact/about page instead. Pushes a generic (non-named)
    contact - real, live-verified this finds real info@/contact@
    addresses GetLeads' database simply doesn't have."""
    try:
        from website_contact_scraper import enrich_company_website
    except Exception:
        return False
    result = enrich_company_website(company)
    if not result:
        return False
    contact = {
        "email_address": result["email"],
        "first_name": "",
        "last_name": "",
        "company_name": company,
        "job_title": "General Inquiries (website contact)",
        "country": "",
    }
    return push_to_mailer(contact, campaign_id)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--segment", required=True, choices=list(CAMPAIGN_MAP.keys()))
    parser.add_argument("--companies", required=True, help="JSON file: a list of real, already-qualified company names")
    args = parser.parse_args()

    from getleads_keys import getleads_keys_available
    if not getleads_keys_available():
        print("ERROR: no GETLEADS_API_KEY* configured")
        sys.exit(1)

    companies = json.load(open(args.companies))
    if not isinstance(companies, list):
        print("ERROR: --companies file must be a JSON list of company name strings")
        sys.exit(1)

    run_getleads_for_segment(args.segment, companies)


if __name__ == "__main__":
    main()
