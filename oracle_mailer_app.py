#!/usr/bin/env python3
"""
AIKON Mailer (Oracle Edition) — lightweight, zero-dependency Python web UI +
scheduler + Brevo plain-text sender designed for Oracle Always-Free VMs (954MB RAM).
"""

import csv
import hashlib
import html
import json
import os
import random
import secrets
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

BASE_DIR = Path(__file__).parent
DATA_FILE = BASE_DIR / "data.json"
ENV_FILE = BASE_DIR / ".env"


def load_env(path: Path) -> None:
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


load_env(ENV_FILE)

BREVO_API_KEY = os.getenv("BREVO_API_KEY", "").strip()
MAILER_API_KEY = os.getenv("MAILER_API_KEY", "").strip()
DASHBOARD_PASSWORD = os.getenv("MAILER_DASHBOARD_PASSWORD", "")
PORT = int(os.getenv("MAILER_PORT", "8080"))

DB_LOCK = threading.Lock()
SESSIONS: set[str] = set()


def load_db() -> dict:
    if DATA_FILE.exists():
        return json.loads(DATA_FILE.read_text(encoding="utf-8"))
    return {"campaigns": {}, "suppressed": [], "send_log": []}


def save_db(db: dict) -> None:
    tmp = DATA_FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(db, indent=2), encoding="utf-8")
    tmp.replace(DATA_FILE)


def send_brevo_plain(to_email: str, to_name: str, subject: str, body: str, from_email: str, from_name: str) -> dict:
    if not BREVO_API_KEY:
        raise RuntimeError("BREVO_API_KEY not configured")
    payload = {
        "sender": {"name": from_name, "email": from_email},
        "to": [{"email": to_email, "name": to_name}],
        "subject": subject,
        "textContent": body,
    }
    req = urllib.request.Request(
        "https://api.brevo.com/v3/smtp/email",
        data=json.dumps(payload).encode("utf-8"),
        headers={"api-key": BREVO_API_KEY, "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return json.loads(resp.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as err:
        raise RuntimeError(f"Brevo HTTP {err.code}: {err.read().decode()[:200]}")


def send_campaign_batch(cid: str, limit: int = 25, min_delay: int = 45, max_delay: int = 75) -> dict:
    """Send up to `limit` pending Email 1 contacts for campaign `cid`."""
    with DB_LOCK:
        db = load_db()
        camp = db["campaigns"].get(cid)
        if not camp:
            return {"ok": False, "error": f"Unknown campaign {cid}"}
        suppressed = set(e.lower() for e in db.get("suppressed", []))
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        sent_today = sum(
            1 for log in db.get("send_log", [])
            if log.get("campaign_id") == cid and log.get("date") == today
        )
        cap = int(camp.get("max_per_day", 25))
        remaining_cap = max(0, cap - sent_today)
        batch_limit = min(limit, remaining_cap)
        if batch_limit <= 0:
            return {"ok": True, "sent": 0, "message": f"Daily cap ({cap}) already reached for {today}"}

        queue_emails = [
            c["email"] for c in camp.get("contacts", [])
            if c.get("status") == "ready" and c["email"].lower() not in suppressed
        ][:batch_limit]
        from_email = camp.get("from_email", "emmanuel@aikon-global.online")
        from_name = camp.get("from_name", "Emmanuel Aikhorin")

    sent = 0
    errors = []
    for idx, email in enumerate(queue_emails):
        with DB_LOCK:
            db = load_db()
            camp = db["campaigns"][cid]
            contact = next((c for c in camp["contacts"] if c["email"] == email and c.get("status") == "ready"), None)
            if not contact:
                continue
            to_name = f"{contact.get('first_name', '')} {contact.get('last_name', '')}".strip()
            subj = contact["subject"]
            body = contact["email_1_body"]

        try:
            send_brevo_plain(email, to_name, subj, body, from_email, from_name)
            now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            with DB_LOCK:
                db = load_db()
                c_ref = next(c for c in db["campaigns"][cid]["contacts"] if c["email"] == email)
                c_ref["status"] = "sent_email1"
                c_ref["sent_at"] = now_iso
                db.setdefault("send_log", []).append({
                    "campaign_id": cid,
                    "email": email,
                    "date": now_iso[:10],
                    "sent_at": now_iso,
                    "from_email": from_email,
                })
                save_db(db)
            sent += 1
            if idx + 1 < len(queue_emails):
                time.sleep(random.randint(min_delay, max_delay))
        except Exception as exc:
            errors.append({"email": email, "error": str(exc)})
            break

    return {"ok": len(errors) == 0, "sent": sent, "errors": errors}


def scheduler_loop() -> None:
    """Background loop: Mon-Fri at configured UTC send_hour, sends active campaigns."""
    while True:
        try:
            now = datetime.now(timezone.utc)
            weekday = now.strftime("%a")
            hhmm = now.strftime("%H:%M")
            with DB_LOCK:
                db = load_db()
                active_cids = [
                    cid for cid, c in db.get("campaigns", {}).items()
                    if c.get("active", False)
                    and weekday in c.get("send_days", ["Mon", "Tue", "Wed", "Thu", "Fri"])
                    and hhmm == c.get("send_time", "14:00")
                ]
            for cid in active_cids:
                send_campaign_batch(cid)
        except Exception:
            pass
        time.sleep(55)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args) -> None:
        return

    def _is_authed_api(self) -> bool:
        api_key = self.headers.get("X-API-Key", "") or self.headers.get("x-api-key", "")
        if MAILER_API_KEY and secrets.compare_digest(api_key, MAILER_API_KEY):
            return True
        return self._is_authed_session()

    def _is_authed_session(self) -> bool:
        raw_cookie = self.headers.get("Cookie", "")
        c = cookies.SimpleCookie(raw_cookie)
        morsel = c.get("aikon_session")
        return bool(morsel and morsel.value in SESSIONS)

    def _send_json(self, code: int, obj: dict) -> None:
        body = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_html(self, code: int, html_str: str) -> None:
        body = html_str.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/health":
            return self._send_json(200, {"ok": True, "service": "aikon-mailer-oracle"})

        if parsed.path == "/login":
            return self._send_html(200, (
                "<!doctype html><html><body style='font-family:sans-serif;max-width:360px;margin:80px auto'>"
                "<h2>AIKON Mailer</h2><form method='post' action='/login'>"
                "<input type='password' name='password' placeholder='Password' style='width:100%;padding:8px'><br><br>"
                "<button type='submit' style='padding:8px 16px'>Login</button></form></body></html>"
            ))

        if parsed.path == "/api/campaigns":
            if not self._is_authed_api():
                return self._send_json(401, {"ok": False, "error": "Unauthorized"})
            with DB_LOCK:
                db = load_db()
                summary = {
                    cid: {
                        "name": c.get("name"),
                        "active": c.get("active", False),
                        "from_email": c.get("from_email"),
                        "max_per_day": c.get("max_per_day", 25),
                        "total": len(c.get("contacts", [])),
                        "ready": sum(1 for x in c.get("contacts", []) if x.get("status") == "ready"),
                        "sent": sum(1 for x in c.get("contacts", []) if x.get("status") != "ready"),
                    }
                    for cid, c in db.get("campaigns", {}).items()
                }
            return self._send_json(200, {"ok": True, "campaigns": summary})

        if parsed.path == "/":
            if not self._is_authed_session():
                self.send_response(302)
                self.send_header("Location", "/login")
                self.end_headers()
                return
            with DB_LOCK:
                db = load_db()
                rows_html = []
                for cid, c in db.get("campaigns", {}).items():
                    total = len(c.get("contacts", []))
                    ready = sum(1 for x in c.get("contacts", []) if x.get("status") == "ready")
                    sent = total - ready
                    rows_html.append(
                        f"<tr><td>{html.escape(cid)}</td><td>{html.escape(c.get('from_email',''))}</td>"
                        f"<td>{'ACTIVE' if c.get('active') else 'PAUSED'}</td>"
                        f"<td>{ready} ready / {sent} sent ({total} total)</td>"
                        f"<td><form method='post' action='/ui/toggle/{html.escape(cid)}' style='display:inline'>"
                        f"<button type='submit'>Toggle</button></form> "
                        f"<form method='post' action='/ui/send/{html.escape(cid)}' style='display:inline'>"
                        f"<button type='submit'>Send 25 Now</button></form></td></tr>"
                    )
            page = (
                "<!doctype html><html><body style='font-family:sans-serif;max-width:900px;margin:40px auto'>"
                "<h1>AIKON Mailer (Oracle)</h1>"
                "<table border='1' cellpadding='8' cellspacing='0' style='border-collapse:collapse;width:100%'>"
                "<tr><th>Campaign</th><th>Sender</th><th>Status</th><th>Contacts</th><th>Actions</th></tr>"
                + "".join(rows_html)
                + "</table></body></html>"
            )
            return self._send_html(200, page)

        self._send_json(404, {"ok": False, "error": "Not found"})

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        length = int(self.headers.get("Content-Length", "0") or "0")
        raw = self.rfile.read(length).decode("utf-8") if length > 0 else ""

        if parsed.path == "/login":
            form = parse_qs(raw)
            pw = (form.get("password") or [""])[0]
            if secrets.compare_digest(pw, DASHBOARD_PASSWORD):
                tok = secrets.token_hex(24)
                SESSIONS.add(tok)
                self.send_response(302)
                self.send_header("Set-Cookie", f"aikon_session={tok}; HttpOnly; Path=/")
                self.send_header("Location", "/")
                self.end_headers()
                return
            return self._send_html(401, "<h3>Invalid password</h3><a href='/login'>Back</a>")

        if parsed.path.startswith("/ui/toggle/") and self._is_authed_session():
            cid = parsed.path.split("/ui/toggle/", 1)[1]
            with DB_LOCK:
                db = load_db()
                if cid in db["campaigns"]:
                    db["campaigns"][cid]["active"] = not db["campaigns"][cid].get("active", False)
                    save_db(db)
            self.send_response(302)
            self.send_header("Location", "/")
            self.end_headers()
            return

        if parsed.path.startswith("/ui/send/") and self._is_authed_session():
            cid = parsed.path.split("/ui/send/", 1)[1]
            threading.Thread(target=send_campaign_batch, args=(cid, 25), daemon=True).start()
            self.send_response(302)
            self.send_header("Location", "/")
            self.end_headers()
            return

        if not self._is_authed_api():
            return self._send_json(401, {"ok": False, "error": "Unauthorized"})

        data = json.loads(raw) if raw else {}

        if parsed.path.startswith("/api/campaign/") and parsed.path.endswith("/toggle"):
            cid = parsed.path[len("/api/campaign/"):-len("/toggle")]
            with DB_LOCK:
                db = load_db()
                if cid not in db["campaigns"]:
                    return self._send_json(404, {"ok": False, "error": "Campaign not found"})
                new_state = not db["campaigns"][cid].get("active", False)
                db["campaigns"][cid]["active"] = new_state
                save_db(db)
            return self._send_json(200, {"ok": True, "campaign_id": cid, "active": new_state})

        if parsed.path.startswith("/api/campaign/") and parsed.path.endswith("/send-batch"):
            cid = parsed.path[len("/api/campaign/"):-len("/send-batch")]
            limit = int(data.get("limit", 25))
            threading.Thread(target=send_campaign_batch, args=(cid, limit), daemon=True).start()
            return self._send_json(202, {"ok": True, "campaign_id": cid, "queued_limit": limit})

        if parsed.path == "/api/contacts/add":
            cid = data.get("campaign_id", "")
            email = (data.get("email") or "").strip().lower()
            if not cid or "@" not in email:
                return self._send_json(400, {"ok": False, "error": "campaign_id and valid email required"})
            with DB_LOCK:
                db = load_db()
                if cid not in db["campaigns"]:
                    return self._send_json(404, {"ok": False, "error": "Campaign not found"})
                contacts = db["campaigns"][cid].setdefault("contacts", [])
                if any(c["email"].lower() == email for c in contacts):
                    return self._send_json(200, {"ok": True, "added": 0, "duplicate": True})
                contacts.append({
                    "email": email,
                    "first_name": data.get("first_name", ""),
                    "last_name": data.get("last_name", ""),
                    "company_name": data.get("company", ""),
                    "subject": data.get("subject", ""),
                    "email_1_body": data.get("body", ""),
                    "status": "ready",
                    "sent_at": "",
                })
                save_db(db)
            return self._send_json(200, {"ok": True, "added": 1})

        self._send_json(404, {"ok": False, "error": "Not found"})


if __name__ == "__main__":
    threading.Thread(target=scheduler_loop, daemon=True).start()
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    print(f"AIKON Mailer listening on 0.0.0.0:{PORT}", flush=True)
    server.serve_forever()
