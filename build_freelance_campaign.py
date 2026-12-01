#!/usr/bin/env python3
"""
Builds freelance_outbound_ready.csv from freelance_outbound_150.csv.
Cleans generic inboxes and domain formatting, and attaches tailored
Email 1 + Day-4 Follow-up plain-text copy per segment.
"""

import csv
from pathlib import Path

IN_CSV = Path(__file__).parent / "freelance_outbound_150.csv"
OUT_CSV = Path(__file__).parent / "freelance_outbound_ready.csv"

GENERIC_PREFIXES = {
    "info", "contact", "contracts", "support", "hello", "sales",
    "admin", "team", "office", "hr", "careers",
}


def build_copy(segment: str, first_name: str, company: str) -> tuple[str, str, str]:
    """Return (subject, email_1_body, followup_body) tailored to segment."""
    if segment == "staffing_recruiting":
        subject = f"Hiring-signal lead lists for {company}"
        body = (
            f"Hi {first_name},\n\n"
            f"I build custom B2B scraping and enrichment pipelines that pull companies showing active hiring/growth signals along with verified decision-maker emails and LinkedIn profiles.\n\n"
            f"To show how clean the data is, can I send over a free 20-row CSV tailored to {company}'s target niche—ready to drop straight into your outreach?\n\n"
            f'If not relevant, just reply "no" and I won\'t follow up.\n\n'
            f"Emmanuel Aikhorin"
        )
    elif segment == "marketing_advertising":
        subject = f"Custom B2B lead lists for {company}"
        body = (
            f"Hi {first_name},\n\n"
            f"I help agencies save prospecting hours by building clean, verified B2B lead lists (decision-maker work/personal emails, LinkedIn URLs, and live funding or growth signals) plus automated outbound setup.\n\n"
            f"Want me to send over a free 20-lead sample CSV matched to {company}'s ideal client profile so you can check the data quality?\n\n"
            f'If it\'s not a priority right now, reply "no" and I won\'t follow up.\n\n'
            f"Emmanuel Aikhorin"
        )
    else:
        subject = f"Outbound lead pipeline for {company}"
        body = (
            f"Hi {first_name},\n\n"
            f"I build targeted B2B scraping, email enrichment, and cold outreach pipelines for consulting firms—delivering verified founder/executive contacts paired with live funding and growth triggers.\n\n"
            f"Can I send you a free 20-contact sample CSV built around {company}'s target client segment so you can test the accuracy firsthand?\n\n"
            f'If not relevant, reply "no" and I won\'t email again.\n\n'
            f"Emmanuel Aikhorin"
        )

    followup = (
        f"Hi {first_name}, quick follow-up in case this got buried. "
        f"Happy to pull that free 20-lead verified sample CSV for {company} if you'd like to test the data quality—worth a look?"
    )
    return subject, body, followup


def main() -> None:
    with open(IN_CSV, encoding="utf-8-sig") as f:
        raw_rows = list(csv.DictReader(f))

    ready_rows = []
    skipped = 0
    for r in raw_rows:
        email = (r.get("work_email") or "").strip().lower()
        prefix = email.split("@")[0] if "@" in email else ""
        first_name = (r.get("first_name") or "").strip()
        company = (r.get("company_name") or "").strip()
        domain = (r.get("company_domain") or "").strip().lstrip(".")

        if not email or "@" not in email or prefix in GENERIC_PREFIXES or not first_name or not company:
            skipped += 1
            continue

        subject, body, followup = build_copy(r.get("segment", ""), first_name, company)
        ready_rows.append({
            "status": "ready",
            "segment": r.get("segment", ""),
            "first_name": first_name,
            "last_name": (r.get("last_name") or "").strip(),
            "title": (r.get("current_title") or "").strip(),
            "company_name": company,
            "company_domain": domain,
            "work_email": email,
            "personal_emails": (r.get("personal_emails") or "").strip(),
            "linkedin_url": (r.get("linkedin_url") or "").strip(),
            "employee_count": (r.get("employee_count_range") or "").strip(),
            "subject": subject,
            "email_1_body": body,
            "followup_body": followup,
            "sent_at": "",
            "sender_used": "",
        })

    fields = [
        "status", "segment", "first_name", "last_name", "title",
        "company_name", "company_domain", "work_email", "personal_emails",
        "linkedin_url", "employee_count", "subject", "email_1_body",
        "followup_body", "sent_at", "sender_used",
    ]
    with open(OUT_CSV, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(ready_rows)

    print(f"Built {len(ready_rows)} ready leads (skipped {skipped}) -> {OUT_CSV}")


if __name__ == "__main__":
    main()
