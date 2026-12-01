#!/usr/bin/env python3
"""
Builds freelance_send_queue.html from freelance_outbound_ready.csv.
Includes 1-click Copy Email / Subject / Body, Open-in-Gmail compose button,
segment/status filters, and localStorage persistence.
"""

import csv
import json
from pathlib import Path

IN_CSV = Path(__file__).parent / "freelance_outbound_ready.csv"
OUT_HTML = Path(__file__).parent / "freelance_send_queue.html"


def main() -> None:
    with open(IN_CSV, encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))

    leads_json = json.dumps([
        {
            "id": i,
            "segment": r["segment"],
            "name": f"{r['first_name']} {r['last_name']}".strip(),
            "title": r["title"],
            "company": r["company_name"],
            "domain": r["company_domain"],
            "email": r["work_email"],
            "personal": r["personal_emails"],
            "linkedin": r["linkedin_url"],
            "employees": r["employee_count"],
            "subject": r["subject"],
            "body": r["email_1_body"],
            "followup": r["followup_body"],
        }
        for i, r in enumerate(rows)
    ])

    html_content = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>AIKON Freelance Send Queue (147 Leads)</title>
<style>
  :root {{ --bg:#0f172a; --card:#1e293b; --muted:#94a3b8; --text:#f8fafc; --accent:#38bdf8; --ok:#22c55e; --border:#334155; }}
  * {{ box-sizing:border-box; }}
  body {{ margin:0; font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif; background:var(--bg); color:var(--text); padding:24px; }}
  .wrap {{ max-width:1050px; margin:0 auto; }}
  header {{ display:flex; flex-wrap:wrap; justify-content:space-between; align-items:center; gap:12px; margin-bottom:20px; }}
  h1 {{ margin:0; font-size:22px; }}
  .stats {{ display:flex; gap:12px; font-size:14px; color:var(--muted); }}
  .pill {{ background:var(--card); border:1px solid var(--border); padding:6px 12px; border-radius:999px; }}
  .controls {{ display:flex; flex-wrap:wrap; gap:10px; margin-bottom:18px; }}
  input, select {{ background:var(--card); color:var(--text); border:1px solid var(--border); padding:8px 12px; border-radius:8px; font-size:14px; }}
  input {{ flex:1; min-width:220px; }}
  .card {{ background:var(--card); border:1px solid var(--border); border-radius:12px; padding:16px; margin-bottom:14px; transition:opacity .15s; }}
  .card.sent {{ opacity:0.48; border-color:#1e3a2f; }}
  .top {{ display:flex; justify-content:space-between; align-items:flex-start; gap:12px; flex-wrap:wrap; }}
  .meta {{ font-size:13px; color:var(--muted); margin-top:4px; }}
  .badge {{ display:inline-block; font-size:11px; padding:2px 8px; border-radius:999px; background:#0ea5e922; color:var(--accent); border:1px solid #0ea5e944; margin-right:6px; }}
  .actions {{ display:flex; flex-wrap:wrap; gap:8px; margin-top:12px; }}
  button, a.btn {{ cursor:pointer; border:1px solid var(--border); background:#0f172a; color:var(--text); padding:7px 12px; border-radius:8px; font-size:13px; text-decoration:none; display:inline-flex; align-items:center; gap:6px; }}
  button:hover, a.btn:hover {{ border-color:var(--accent); }}
  a.gmail {{ background:#0284c7; border-color:#0284c7; font-weight:600; }}
  button.done {{ background:#16a34a22; border-color:var(--ok); color:#86efac; }}
  pre.preview {{ white-space:pre-wrap; font-family:inherit; font-size:13px; color:#cbd5e1; background:#0f172a; padding:12px; border-radius:8px; border:1px solid var(--border); margin:12px 0 0; }}
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div>
      <h1>AIKON Freelance Outbound Queue</h1>
      <div class="meta">Send 20-25/day plain-text via Gmail (<code>reachemmanuelaikhorin@gmail.com</code>)</div>
    </div>
    <div class="stats">
      <div class="pill" id="stat-total">Total: 0</div>
      <div class="pill" id="stat-sent">Sent: 0</div>
      <div class="pill" id="stat-rem">Remaining: 0</div>
    </div>
  </header>

  <div class="controls">
    <input id="q" placeholder="Search company, name, email..." oninput="render()" />
    <input id="gmail-acct" value="reachemmanuelaikhorin@gmail.com" placeholder="Gmail account (authuser)" style="max-width:270px" oninput="saveAcct()" />
    <select id="seg" onchange="render()">
      <option value="all">All Segments</option>
      <option value="staffing_recruiting">Staffing & Recruiting</option>
      <option value="marketing_advertising">Marketing & Advertising</option>
      <option value="consulting_ops">Consulting & Ops</option>
    </select>
    <select id="st" onchange="render()">
      <option value="ready">Pending Only</option>
      <option value="all">Show All</option>
      <option value="sent">Sent Only</option>
    </select>
  </div>

  <div id="list"></div>
</div>

<script>
const LEADS = {leads_json};
const KEY = "aikon_freelance_sent_v1";
const sentSet = new Set(JSON.parse(localStorage.getItem(KEY) || "[]"));

const ACCT_KEY = "aikon_gmail_acct_v1";
const savedAcct = localStorage.getItem(ACCT_KEY);
if (savedAcct) document.getElementById("gmail-acct").value = savedAcct;
function saveAcct() {{ localStorage.setItem(ACCT_KEY, document.getElementById("gmail-acct").value.trim()); render(); }}

function save() {{ localStorage.setItem(KEY, JSON.stringify([...sentSet])); }}
function toggleSent(id) {{
  if (sentSet.has(id)) sentSet.delete(id); else sentSet.add(id);
  save(); render();
}}
function copyText(txt, btn) {{
  navigator.clipboard.writeText(txt);
  const old = btn.textContent;
  btn.textContent = "Copied!";
  setTimeout(() => btn.textContent = old, 1100);
}}
function gmailUrl(l) {{
  const acct = document.getElementById("gmail-acct").value.trim();
  const authParam = acct ? "authuser=" + encodeURIComponent(acct) + "&" : "";
  return "https://mail.google.com/mail/?" + authParam + "view=cm&fs=1&to=" + encodeURIComponent(l.email)
    + "&su=" + encodeURIComponent(l.subject)
    + "&body=" + encodeURIComponent(l.body);
}}
function esc(s) {{ return String(s).replace(/[&<>"']/g, m => ({{"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}}[m])); }}

function render() {{
  const q = document.getElementById("q").value.trim().toLowerCase();
  const seg = document.getElementById("seg").value;
  const st = document.getElementById("st").value;

  document.getElementById("stat-total").textContent = "Total: " + LEADS.length;
  document.getElementById("stat-sent").textContent = "Sent: " + sentSet.size;
  document.getElementById("stat-rem").textContent = "Remaining: " + (LEADS.length - sentSet.size);

  const filtered = LEADS.filter(l => {{
    const isSent = sentSet.has(l.id);
    if (st === "ready" && isSent) return false;
    if (st === "sent" && !isSent) return false;
    if (seg !== "all" && l.segment !== seg) return false;
    if (q && !(l.company + " " + l.name + " " + l.email + " " + l.title).toLowerCase().includes(q)) return false;
    return true;
  }});

  const root = document.getElementById("list");
  root.innerHTML = filtered.slice(0, 60).map(l => {{
    const isSent = sentSet.has(l.id);
    return `
      <div class="card ${{isSent ? 'sent' : ''}}">
        <div class="top">
          <div>
            <strong>${{esc(l.name)}}</strong> — ${{esc(l.title)}} @ <strong>${{esc(l.company)}}</strong>
            <div class="meta">
              <span class="badge">${{esc(l.segment)}}</span>
              <code>${{esc(l.email)}}</code> · ${{esc(l.employees || '1-50')}} emp
              ${{l.linkedin ? `· <a href="${{esc(l.linkedin)}}" target="_blank" style="color:#38bdf8">LinkedIn</a>` : ''}}
            </div>
          </div>
          <button class="done" onclick="toggleSent(${{l.id}})">${{isSent ? "✓ Sent (Undo)" : "Mark Sent"}}</button>
        </div>
        <div class="actions">
          <a class="btn gmail" href="${{gmailUrl(l)}}" target="_blank" onclick="if(!sentSet.has(${{l.id}})){{setTimeout(()=>toggleSent(${{l.id}}),400)}}">Open in Gmail ↗</a>
          <button onclick='copyText(${{JSON.stringify(l.email)}}, this)'>Copy Email</button>
          <button onclick='copyText(${{JSON.stringify(l.subject)}}, this)'>Copy Subject</button>
          <button onclick='copyText(${{JSON.stringify(l.body)}}, this)'>Copy Body</button>
        </div>
        <pre class="preview"><strong>Subject:</strong> ${{esc(l.subject)}}\n\n${{esc(l.body)}}</pre>
      </div>
    `;
  }}).join("") + (filtered.length > 60 ? `<div class="meta">Showing first 60 of ${{filtered.length}} matching leads — mark leads sent or filter to see more.</div>` : "");
}}
render();
</script>
</body>
</html>
"""
    OUT_HTML.write_text(html_content, encoding="utf-8")
    print(f"Built {OUT_HTML} with {len(rows)} leads.")


if __name__ == "__main__":
    main()
