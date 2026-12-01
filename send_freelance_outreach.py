#!/usr/bin/env python3
"""
Safe plain-text cold outreach sender for freelance_outbound_ready.csv.
Defaults to --dry-run. Supports Gmail SMTP (App Password) or Brevo REST API.
Updates CSV state after every single send to guarantee zero duplicate sends.

Usage:
  python3 send_freelance_outreach.py --mode gmail --limit 25            # dry-run preview
  python3 send_freelance_outreach.py --mode gmail --limit 25 --send     # live send via Gmail
  python3 send_freelance_outreach.py --mode brevo --from-email you@domain.com --limit 25 --send
"""

import argparse
import csv
import json
import os
import random
import smtplib
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from email.message import EmailMessage
from pathlib import Path


def _load_env(env_path: Path) -> None:
    if not env_path.exists():
        return
    for raw in env_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_env(Path(__file__).parent / ".env")

CSV_PATH = Path(__file__).parent / "freelance_outbound_ready.csv"


def load_rows() -> tuple[list[str], list[dict]]:
    with open(CSV_PATH, encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        return list(reader.fieldnames or []), list(reader)


def save_rows(fieldnames: list[str], rows: list[dict]) -> None:
    with open(CSV_PATH, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames)
        w.writeheader()
        w.writerows(rows)


def send_via_gmail(to_email: str, subject: str, body: str, gmail_user: str, app_pw: str, from_name: str) -> None:
    msg = EmailMessage()
    msg["From"] = f"{from_name} <{gmail_user}>"
    msg["To"] = to_email
    msg["Subject"] = subject
    msg.set_content(body)
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=20) as smtp:
        smtp.login(gmail_user, app_pw)
        smtp.send_message(msg)


def send_via_brevo(to_email: str, to_name: str, subject: str, body: str, from_email: str, from_name: str, api_key: str) -> None:
    payload = {
        "sender": {"name": from_name, "email": from_email},
        "to": [{"email": to_email, "name": to_name}],
        "subject": subject,
        "textContent": body,
    }
    req = urllib.request.Request(
        "https://api.brevo.com/v3/smtp/email",
        data=json.dumps(payload).encode("utf-8"),
        headers={"api-key": api_key, "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            if resp.status not in (200, 201, 202):
                raise RuntimeError(f"Brevo HTTP {resp.status}: {resp.read().decode()[:200]}")
    except urllib.error.HTTPError as err:
        raise RuntimeError(f"Brevo HTTP {err.code}: {err.read().decode()[:200]}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Send Email 1 batch from freelance_outbound_ready.csv")
    parser.add_argument("--mode", choices=["gmail", "brevo"], default="gmail")
    parser.add_argument("--from-email", default=os.getenv("GMAIL_USER", "reachemmanuelaikhorin@gmail.com"))
    parser.add_argument("--from-name", default="Emmanuel Aikhorin")
    parser.add_argument("--segment", default="all", help="Optional segment filter")
    parser.add_argument("--limit", type=int, default=25)
    parser.add_argument("--min-delay", type=int, default=45)
    parser.add_argument("--max-delay", type=int, default=75)
    parser.add_argument("--send", action="store_true", help="Actually send emails (omit for dry-run)")
    args = parser.parse_args()

    fieldnames, rows = load_rows()
    candidates = [
        r for r in rows
        if r.get("status") == "ready"
        and (args.segment == "all" or r.get("segment") == args.segment)
    ][:args.limit]

    print(f"Mode={args.mode} | LiveSend={args.send} | Queued={len(candidates)} (of {sum(1 for r in rows if r.get('status') == 'ready')} ready)")
    if not candidates:
        return

    gmail_pw = os.getenv("GMAIL_APP_PASSWORD", "").replace(" ", "").strip()
    brevo_key = os.getenv("BREVO_API_KEY", "").strip()

    if args.send and args.mode == "gmail" and not gmail_pw:
        raise SystemExit("ERROR: GMAIL_APP_PASSWORD missing in .env. Add a Google App Password for reachemmanuelaikhorin@gmail.com first.")
    if args.send and args.mode == "brevo" and not brevo_key:
        raise SystemExit("ERROR: BREVO_API_KEY missing in .env.")

    sent_count = 0
    for idx, row in enumerate(candidates, 1):
        to_email = row["work_email"]
        to_name = f"{row['first_name']} {row['last_name']}".strip()
        subj = row["subject"]
        body = row["email_1_body"]

        if not args.send:
            print(f"[DRY-RUN {idx}/{len(candidates)}] To: {to_name} <{to_email}> ({row['company_name']}) | Subj: {subj}")
            continue

        try:
            if args.mode == "gmail":
                send_via_gmail(to_email, subj, body, args.from_email, gmail_pw, args.from_name)
            else:
                send_via_brevo(to_email, to_name, subj, body, args.from_email, args.from_name, brevo_key)

            row["status"] = "sent_email1"
            row["sent_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            row["sender_used"] = f"{args.mode}:{args.from_email}"
            save_rows(fieldnames, rows)
            sent_count += 1
            print(f"[SENT {idx}/{len(candidates)}] {to_email} ({row['company_name']})")

            if idx < len(candidates):
                wait_s = random.randint(args.min_delay, args.max_delay)
                time.sleep(wait_s)
        except Exception as err:
            print(f"[ERROR {idx}/{len(candidates)}] {to_email}: {err}")
            break

    if args.send:
        print(f"Finished. Sent {sent_count} emails.")


if __name__ == "__main__":
    main()
