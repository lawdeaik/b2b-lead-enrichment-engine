"""
AIKON Closer Agent
Scores leads, validates emails, assigns buckets, pushes to Mailer.

Usage:
  python3 closer.py "Company Name"
  python3 closer.py --csv leads.csv
  python3 closer.py --csv leads.csv --segment lunabloom
  python3 closer.py --csv leads.csv --segment buildlead_affiliate
  python3 closer.py --source trading_desks
"""

import sys
import re
import json
import socket
import argparse
import subprocess
from config import (
    EMAIL_TEMPLATE, SUBJECT_TEMPLATES,
    CAMPAIGN_MAP, BLOCKED_EMAILS,
    assign_bucket, get_jurisdiction, get_vessel_example,
)

# ── Buzz worker identity — posts real run summaries as "AIKON Closer Agent" ──
# The private key lives only on the Oracle box (~/.hermes/worker_identities/
# closer.key) — never copied to the Mac. `buzz` has no macOS build, so we SSH
# to the box that already has it working rather than reimplementing Nostr
# event signing locally.
BUZZ_HOST = "ubuntu@127.0.0.1"
BUZZ_SSH_KEY = "~/.ssh/aikon-oracle"
BUZZ_RELAY_URL = "http://127.0.0.1:3000"
BUZZ_CHANNELS = {
    "compliance": "13ce2fd4-fedd-4c40-893d-95f1283114ee",
    "tech":       "c1e06695-463c-405e-895e-9f0b48add2c2",
    "lifestyle":  "12316985-89fe-4b02-8540-d8a490212464",
    "energies":   "eb2ed077-8e75-46e5-a1e9-10e7032cace4",
}
SEGMENT_TO_CHANNEL = {
    "trading_desks": "compliance", "maritime_law": "compliance",
    "ship_brokers": "compliance", "pi_clubs": "compliance",
    "oil_gas": "compliance", "compliance": "compliance",
    "lunabloom": "lifestyle", "lunabloom_adhd": "lifestyle",
    "lunabloom_glp": "lifestyle", "glp_influencer": "lifestyle",
    "buildlead_affiliate": "tech", "buildlead_customer": "tech",
    "desk_f_uae": "energies", "desk_f_ksa": "energies",
    "desk_f_africa": "energies", "desk_f_other": "energies",
}

def post_to_buzz(segment: str, content: str):
    """Post a real run summary to Buzz as the Closer Agent identity.
    Best-effort — a Buzz outage should never break the actual scoring run."""
    channel = BUZZ_CHANNELS[SEGMENT_TO_CHANNEL.get(segment, "tech")]
    remote_cmd = (
        f'export BUZZ_RELAY_URL={BUZZ_RELAY_URL} && '
        f'export BUZZ_PRIVATE_KEY=$(cat ~/.hermes/worker_identities/closer.key) && '
        f'~/.local/bin/buzz messages send --channel {channel} --content {json.dumps(content)}'
    )
    try:
        subprocess.run(
            ["ssh", "-o", "ConnectTimeout=8", "-i", BUZZ_SSH_KEY, BUZZ_HOST, remote_cmd],
            capture_output=True, text=True, timeout=15,
        )
    except Exception as e:
        print(f"      (Buzz post skipped: {e})")
from web_search import (
    get_company_domain_and_info,
    find_compliance_officers_web,
    source_companies_by_category,
)
from email_finder import find_best_email, extract_domain_from_url
from llm_helper import analyze_lead_intel, extract_sourced_companies
from mailer_client import send_to_mailer
from email_templates import generate_email

# ── Email validation ──────────────────────────────────────────
EMAIL_REGEX = re.compile(r'^[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}$')
DISPOSABLE  = {
    "mailinator.com","guerrillamail.com","tempmail.com","yopmail.com",
    "trashmail.com","discard.email","maildrop.cc","fakeinbox.com",
}

def validate_email(email: str) -> tuple:
    """Returns (is_valid: bool, status: str)"""
    if not email or not EMAIL_REGEX.match(email.strip()):
        return False, "invalid_format"
    domain = email.split("@")[1].lower()
    if domain in DISPOSABLE:
        return False, "disposable"
    if email.lower() in BLOCKED_EMAILS:
        return False, "blocked"
    try:
        socket.setdefaulttimeout(4.0)
        socket.getaddrinfo(domain, None)
        return True, "ok"
    except socket.gaierror:
        return False, "domain_not_found"
    except Exception:
        return True, "check_skipped"


# ── Single company mode ───────────────────────────────────────
def get_domain_from_results(results: list) -> str:
    for res in results:
        link = res.get("link", "")
        if not any(x in link for x in ["linkedin.com","wikipedia.org","twitter.com"]):
            domain = extract_domain_from_url(link)
            if domain:
                return domain
    return ""


def process_lead(company_name: str) -> dict:
    print(f"\n{'='*46}")
    print(f"Processing: {company_name}")
    print(f"{'='*46}\n")

    print("[1/5] Researching domain...")
    domain_results = get_company_domain_and_info(company_name)
    domain = get_domain_from_results(domain_results) or \
             f"{company_name.lower().replace(' ','')}.com"
    print(f"      Domain: {domain}")

    print("[2/5] Finding compliance contacts...")
    contact_results = find_compliance_officers_web(company_name)

    print("[3/5] Analysing lead...")
    lead_analysis = analyze_lead_intel(company_name, domain_results + contact_results)

    first_name = lead_analysis.get("first_name", "there").strip().capitalize()
    contact_name = lead_analysis.get("contact_name", "Unknown")
    segment    = lead_analysis.get("segment", "trading_desks")
    score      = lead_analysis.get("lead_score", 3)
    title      = lead_analysis.get("title", "")
    country    = lead_analysis.get("country", "")
    reasoning  = lead_analysis.get("reasoning", "")

    print(f"      Contact: {contact_name} | Segment: {segment} | Score: {score}/10")

    print("[4/5] Finding + validating email...")
    email, method = find_best_email(contact_name, domain)
    valid, status = validate_email(email)
    print(f"      {email} ({status})")

    print("[5/5] Generating email...")
    bucket = assign_bucket(title)
    result = generate_email(
        first_name=first_name, company=company_name,
        segment=segment, bucket=bucket, step=1,
        title=title, country=country,
    )

    lead = {
        "company": company_name, "contact_name": contact_name,
        "email": email, "email_status": status,
        "segment": segment, "bucket": bucket,
        "lead_score": score, "reasoning": reasoning,
        "email_subject": result["email_subject"],
        "email_body": result["email_body"],
        "title": title, "country": country,
    }

    print(json.dumps(lead, indent=2))

    if score >= 7 and segment != "unknown" and valid:
        print("→ Qualified. Sending to Mailer...")
        send_to_mailer(lead)
    else:
        reason = f"score={score}" if score < 7 else f"email={status}"
        print(f"→ Skipped ({reason})")

    return lead


# ── CSV mode ──────────────────────────────────────────────────
def process_csv(csv_path: str, segment_override: str = None):
    import os, csv
    from datetime import datetime

    if not os.path.exists(csv_path):
        print(f"Error: file not found: {csv_path}")
        sys.exit(1)

    rows = []
    fieldnames = []
    with open(csv_path, encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        fieldnames = list(reader.fieldnames or [])
        rows = list(reader)

    total = len(rows)
    results = []
    sent = skipped = invalid_email = 0

    print(f"\n{'='*46}")
    print(f"CSV: {csv_path}  ({total} rows)")
    if segment_override:
        print(f"Segment override: {segment_override}")
    print(f"{'='*46}\n")

    for idx, row in enumerate(rows):
        first_name = row.get("first_name", "").strip()
        last_name  = row.get("last_name",  "").strip()
        email      = row.get("email",      "").strip().lower()
        company    = row.get("company",    "").strip()
        title      = row.get("title",      "").strip()
        industry   = row.get("industry",   row.get("companyIndustry/0","")).strip()
        country    = row.get("country",    "").strip()
        city       = row.get("city",       "").strip()
        segment    = segment_override or row.get("segment", "trading_desks").strip()
        platform   = row.get("network",    "Instagram").strip()
        niche      = row.get("keyword",    "wellness").strip()

        contact_name = f"{first_name} {last_name}".strip() or "there"
        print(f"[{idx+1}/{total}] {contact_name} ({company})")

        # ── Blocked check ──
        if email.lower() in BLOCKED_EMAILS:
            print(f"      ✗ Blocked email — skipping")
            skipped += 1
            continue

        # ── Email validation ──
        valid, status = validate_email(email)
        if not valid:
            print(f"      ✗ Email invalid ({status}): {email}")
            invalid_email += 1
            row_out = dict(row)
            row_out.update({"lead_score":0,"reasoning":f"email:{status}",
                            "email_status":status,"mailer_status":f"skipped:{status}"})
            results.append(row_out)
            continue
        print(f"      ✓ Email ok")

        # ── Bucket assignment ──
        bucket = assign_bucket(title, industry)

        # ── Scoring ──
        score = 0
        reasoning = ""
        try:
            from lead_scorer import _heuristic_score
            sr = _heuristic_score(
                {"company": company, "segment": segment, "country": country, "industry": industry},
                {"first_name": first_name, "last_name": last_name, "title": title, "email": email},
            )
            score     = int(sr.get("lead_score") or sr.get("score") or 0)
            reasoning = sr.get("reasoning", "")
        except Exception as e:
            reasoning = f"scoring error: {e}"
            score = 5

        # Boost: valid segment + compliance title → always qualifies
        valid_segments = {"trading_desks","maritime_law","ship_brokers","pi_clubs","oil_gas",
                          "lunabloom","glp_influencer","buildlead_affiliate","buildlead_customer",
                          "desk_f_uae","desk_f_ksa","desk_f_africa","desk_f_other"}
        compliance_titles = ["compliance","risk","sanctions","aml","kyc","legal","counsel",
                             "officer","director","manager","head of","chief","partner",
                             "underwriter","broker","trader"]
        if segment in valid_segments and score < 7:
            if any(t in title.lower() for t in compliance_titles):
                score = 7
                reasoning = f"Boosted: {title} in {segment}"
        if segment in ("lunabloom","lunabloom_adhd","lunabloom_glp","glp_influencer","buildlead_affiliate","buildlead_customer","web_agency","reactivation") and score < 7:
            score = 7
            reasoning = f"{segment} segment — auto-qualified"

        # ── Generate email ──
        email_result = generate_email(
            first_name=first_name, company=company,
            segment=segment, bucket=bucket, step=1,
            title=title, industry=industry,
            country=country, city=city,
            platform=platform, niche=niche,
        )
        email_subject = email_result.get("email_subject","")
        email_body    = email_result.get("email_body","")

        # ── Send to Mailer ──
        mailer_status = "skipped"
        if score >= 7 and segment:
            payload = {
                "company": company, "contact_name": contact_name,
                "email": email, "first_name": first_name,
                "last_name": last_name, "title": title,
                "industry": industry, "country": country,
                "segment": segment, "bucket": bucket,
                "lead_score": score, "reasoning": reasoning,
                "email_subject": email_subject, "email_body": email_body,
            }
            try:
                send_to_mailer(payload)
                mailer_status = "sent"
                sent += 1
                print(f"      → Sent to Mailer [{bucket}] score={score}")
            except Exception as e:
                mailer_status = f"error:{e}"
                print(f"      ✗ Mailer error: {e}")
        else:
            skipped += 1
            print(f"      → Skipped (score={score}, segment={segment})")

        row_out = dict(row)
        row_out.update({
            "lead_score":    score,
            "reasoning":     reasoning,
            "bucket":        bucket,
            "email_status":  status,
            "email_subject": email_subject,
            "mailer_status": mailer_status,
        })
        results.append(row_out)

    # ── Summary ──
    print(f"\n{'='*46}")
    print(f"Total:         {total}")
    print(f"Sent to Mailer:{sent}")
    print(f"Invalid emails:{invalid_email}")
    print(f"Skipped:       {skipped}")
    print(f"{'='*46}\n")

    real_segment = segment_override or (results[0].get("segment", "") if results else "")
    post_to_buzz(
        real_segment,
        f"Closer run on {csv_path}: {total} leads scored, {sent} routed to Mailer, "
        f"{invalid_email} invalid emails, {skipped} skipped (below threshold).",
    )

    # ── Save results CSV ──
    date_str = __import__("datetime").datetime.now().strftime("%Y-%m-%d_%H%M")
    out_file = f"closer_results_{date_str}.csv"
    try:
        out_fields = fieldnames + [f for f in
            ["lead_score","reasoning","bucket","email_status","email_subject","mailer_status"]
            if f not in fieldnames]
        with open(out_file, "w", newline="", encoding="utf-8") as f:
            writer = __import__("csv").DictWriter(f, fieldnames=out_fields, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(results)
        print(f"Results saved: {out_file}")
    except Exception as e:
        print(f"Could not save results: {e}")


# ── Source mode ───────────────────────────────────────────────
def process_source(category: str):
    valid = ["pi_clubs","maritime_law","trading_desks","ship_brokers","oil_gas"]
    if category not in valid:
        print(f"Invalid category. Choose: {', '.join(valid)}")
        sys.exit(1)

    print(f"\nSourcing: {category}...")
    search_results = source_companies_by_category(category)
    companies = extract_sourced_companies(search_results, category)
    print(f"Found {len(companies)} companies")

    for company in companies:
        process_lead(company)


# ── Main ──────────────────────────────────────────────────────
def main():
    parser = argparse.ArgumentParser(description="AIKON Closer Agent")
    parser.add_argument("target", nargs="?",
                        help='Company name or --csv / --source')
    parser.add_argument("--csv",     metavar="FILE",
                        help="Process leads from a CSV file")
    parser.add_argument("--segment", metavar="SEGMENT",
                        help="Override segment for all contacts in CSV "
                             "(trading_desks, lunabloom, buildlead_affiliate, etc.)")
    parser.add_argument("--source",  metavar="CATEGORY",
                        help="Source companies by category")

    args = parser.parse_args()

    if args.csv:
        process_csv(args.csv, segment_override=args.segment)
    elif args.source:
        process_source(args.source)
    elif args.target:
        process_lead(args.target)
    else:
        parser.print_help()
        print("\nExamples:")
        print('  python3 closer.py "Goldman Sachs"')
        print('  python3 closer.py --csv compliance_leads.csv')
        print('  python3 closer.py --csv luna_leads.csv --segment lunabloom')
        print('  python3 closer.py --csv buildlead.csv --segment buildlead_affiliate')
        print('  python3 closer.py --source trading_desks')

if __name__ == "__main__":
    main()
