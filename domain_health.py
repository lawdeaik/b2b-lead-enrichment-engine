"""
AIKON Domain Health Checker — checks SPF, DKIM, DMARC, and blacklist status
for all sending domains used in the AIKON mailer.

Run:
  python3 domain_health.py          # check all domains
  python3 domain_health.py --domain buildlead.xyz

Output: table + Telegram alert if any domain is unhealthy.
"""

import argparse
import json
import os
import re
import socket
import subprocess
import sys
from datetime import datetime

import requests
from dotenv import load_dotenv

load_dotenv()

TELEGRAM_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT  = os.getenv("TELEGRAM_CHAT_ID", "")

# All sending domains — add more as you set up
SENDING_DOMAINS = [
    "aikon-global.online",
    "buildlead.xyz",
]

# Major public DNS blacklists to check
DNSBL_ZONES = [
    "zen.spamhaus.org",
    "bl.spamcop.net",
    "b.barracudacentral.org",
    "dnsbl.sorbs.net",
    "spam.dnsbl.sorbs.net",
    "cbl.abuseat.org",
]


# Real fix 2026-08-07: consolidated onto telegram_notify.py's shared,
# checked send (see that module's docstring - 7 files independently
# fire-and-forgot Telegram sends with no response check).
from telegram_notify import tg_send


def dig(name: str, record_type: str) -> list[str]:
    """Run dig and return list of answer lines."""
    try:
        result = subprocess.run(
            ["dig", "+short", record_type, name],
            capture_output=True, text=True, timeout=8
        )
        lines = [l.strip() for l in result.stdout.strip().splitlines() if l.strip()]
        return lines
    except Exception:
        return []


def check_spf(domain: str) -> dict:
    records = dig(domain, "TXT")
    spf = [r for r in records if "v=spf1" in r.lower()]
    if not spf:
        return {"status": "MISSING", "record": "", "note": "No SPF record found"}
    record = spf[0]
    if "~all" in record or "-all" in record:
        return {"status": "OK", "record": record, "note": ""}
    return {"status": "WARN", "record": record, "note": "SPF has no hard/soft fail (-all or ~all)"}


def check_dmarc(domain: str) -> dict:
    records = dig(f"_dmarc.{domain}", "TXT")
    dmarc = [r for r in records if "v=dmarc1" in r.lower()]
    if not dmarc:
        return {"status": "MISSING", "record": "", "note": "No DMARC record — critical for deliverability"}
    record = dmarc[0]
    if "p=reject" in record.lower():
        return {"status": "OK", "record": record, "note": "Policy: reject (strongest)"}
    if "p=quarantine" in record.lower():
        return {"status": "OK", "record": record, "note": "Policy: quarantine (good)"}
    if "p=none" in record.lower():
        return {"status": "WARN", "record": record, "note": "DMARC policy is 'none' — not enforced yet"}
    return {"status": "WARN", "record": record, "note": "DMARC policy unclear"}


def check_dkim(domain: str, selectors: list[str] = None) -> dict:
    """Check DKIM — tries TXT and CNAME (Brevo uses CNAME delegation)."""
    if selectors is None:
        selectors = [
            "brevo1", "brevo2", "brevo3", "brevo4",
            "mail", "dkim", "default", "s1", "s2",
            "selector1", "selector2", "google", "k1", "k2",
            "b1", "b2",
        ]
    found = []
    for sel in selectors:
        # TXT record
        records = dig(f"{sel}._domainkey.{domain}", "TXT")
        for r in records:
            if "v=dkim1" in r.lower() or "p=" in r.lower():
                found.append(f"{sel}(TXT): found")
        # CNAME record (Brevo delegates this way)
        cname = dig(f"{sel}._domainkey.{domain}", "CNAME")
        if cname:
            found.append(f"{sel}(CNAME→{cname[0][:40]})")
    if found:
        return {"status": "OK", "record": "; ".join(found[:4]), "note": f"{len(found)} selector(s) found"}
    return {"status": "MISSING", "record": "", "note": "No DKIM records found — check Brevo domain settings"}


def check_mx(domain: str) -> dict:
    records = dig(domain, "MX")
    if not records:
        return {"status": "WARN", "record": "", "note": "No MX record — domain cannot receive replies"}
    return {"status": "OK", "record": ", ".join(records[:3]), "note": ""}


def get_domain_ip(domain: str) -> str:
    """Resolve domain to IP for blacklist checks."""
    try:
        return socket.gethostbyname(domain)
    except Exception:
        return ""


def check_blacklists(domain: str) -> dict:
    """Check if domain IP is on major blacklists."""
    ip = get_domain_ip(domain)
    if not ip:
        return {"status": "UNKNOWN", "ip": "", "listed_on": [], "note": "Could not resolve IP"}

    # Reverse IP for DNSBL lookup
    reversed_ip = ".".join(reversed(ip.split(".")))
    listed = []
    for dnsbl in DNSBL_ZONES:
        query = f"{reversed_ip}.{dnsbl}"
        try:
            result = dig(query, "A")
            if result and "127.0." in result[0]:
                listed.append(dnsbl)
        except Exception:
            pass

    if listed:
        return {
            "status": "BLACKLISTED",
            "ip": ip,
            "listed_on": listed,
            "note": f"IP {ip} found on {len(listed)} blacklist(s)",
        }
    return {"status": "OK", "ip": ip, "listed_on": [], "note": f"IP {ip} is clean"}


def check_domain(domain: str) -> dict:
    """Full health check for one domain."""
    return {
        "domain": domain,
        "checked_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "spf":        check_spf(domain),
        "dkim":       check_dkim(domain),
        "dmarc":      check_dmarc(domain),
        "mx":         check_mx(domain),
        "blacklist":  check_blacklists(domain),
    }


def score(result: dict) -> str:
    """Overall health: OK / WARN / FAIL."""
    checks = [result["spf"], result["dkim"], result["dmarc"], result["mx"], result["blacklist"]]
    if any(c["status"] == "BLACKLISTED" for c in checks):
        return "FAIL"
    if any(c["status"] == "MISSING" for c in checks):
        return "WARN"
    if any(c["status"] == "WARN" for c in checks):
        return "WARN"
    return "OK"


def format_result(r: dict) -> str:
    overall = score(r)
    icon = "✅" if overall == "OK" else ("⚠️" if overall == "WARN" else "🚨")
    lines = [f"{icon} <b>{r['domain']}</b> — {overall}"]
    for check_name in ["spf", "dkim", "dmarc", "mx", "blacklist"]:
        c = r[check_name]
        st = c["status"]
        note = c.get("note", "")
        icon2 = "✓" if st == "OK" else ("⚠" if st in ("WARN", "UNKNOWN") else "✗")
        line = f"  {icon2} {check_name.upper()}: {st}"
        if note:
            line += f" — {note}"
        lines.append(line)
    if r["blacklist"].get("listed_on"):
        lines.append(f"  🚨 Listed on: {', '.join(r['blacklist']['listed_on'])}")
    return "\n".join(lines)


def run_checks(domains: list[str], alert: bool = True):
    results = []
    issues = []
    for domain in domains:
        print(f"Checking {domain}...")
        r = check_domain(domain)
        results.append(r)
        overall = score(r)
        print(format_result(r).replace("<b>", "").replace("</b>", ""))
        print()
        if overall != "OK":
            issues.append(r)

    if alert and issues and TELEGRAM_TOKEN:
        msg = "⚠️ <b>AIKON Domain Health Alert</b>\n\n"
        msg += "\n\n".join(format_result(r) for r in issues)
        tg_send(msg)
        print("Alert sent to Telegram.")

    return results


def main():
    p = argparse.ArgumentParser(description="AIKON Domain Health Checker")
    p.add_argument("--domain", help="Check a single domain")
    p.add_argument("--no-alert", action="store_true", help="Don't send Telegram alert")
    args = p.parse_args()

    domains = [args.domain] if args.domain else SENDING_DOMAINS
    run_checks(domains, alert=not args.no_alert)


if __name__ == "__main__":
    main()
