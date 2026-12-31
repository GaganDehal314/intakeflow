"""Runs inside a throwaway IntakeFlow on the server: every tab of the dashboard, with sample documents and the real model."""
import io
import json
import os
import sqlite3
import time
import urllib.error
import urllib.request
import uuid
from http.cookiejar import CookieJar
from pathlib import Path

from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas

from intakeflow import samples

B = "http://127.0.0.1:8080"
http = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPCookieProcessor(CookieJar()))
bad = []

def call(method, path, body=None, files=None, raw=False):
    h, data = {"X-Requested-With": "intakeflow"}, None
    if files:
        b = uuid.uuid4().hex
        data = b"".join(f'--{b}\r\nContent-Disposition: form-data; name="files"; filename="{n}"\r\nContent-Type: application/octet-stream\r\n\r\n'.encode() + d + b"\r\n" for n, d in files) + f"--{b}--\r\n".encode()
        h["Content-Type"] = f"multipart/form-data; boundary={b}"
    elif body is not None:
        data, h["Content-Type"] = json.dumps(body).encode(), "application/json"
    try:
        r = http.open(urllib.request.Request(B + path, data, h, method=method), timeout=60)
        out = r.read()
        return out if raw else json.loads(out)
    except urllib.error.HTTPError as e:
        raise SystemExit(f"STOPPED {method} {path}: {e.code} {e.read()[:300]!r}") from e

def check(what, ok, seen=""):
    print(("PASS " if ok else "FAIL ") + what + (f"  [{seen}]" if seen != "" else ""), flush=True)
    if not ok:
        bad.append(what)

def plain(j):
    d = j["document"] or {"header": {}, "lines": []}
    return {k: v["value"] for k, v in d["header"].items()}, [{k: v["value"] for k, v in ln.items()} for ln in d["lines"]]

def wait(uid=None, job=None, limit=420):
    t = time.time()
    while time.time() - t < limit:
        if uid:
            u = call("GET", f"/api/uploads/{uid}")
            docs = u["documents"]
            if u["status"] in ("done", "failed") or (docs and all(d["status"] not in ("received", "processing") for d in docs)):
                return u, time.time() - t
        else:
            j = call("GET", f"/api/jobs/{job}")
            if j["status"] not in ("received", "processing"):
                return j, time.time() - t
        time.sleep(2)
    raise SystemExit("STOPPED: no result in time")

def invoice(no):
    f = io.BytesIO()
    c, y = canvas.Canvas(f, pagesize=letter), 740
    for size, text in ((18, "INVOICE"), (11, "Northfield Fasteners LLC, 12 Mill Road, Dayton OH 45402"), (11, f"Invoice No: {no}     Invoice Date: December 10, 2026"),
                       (11, "Bill To: Sample Buyer Inc, 9 Lake St, Columbus OH 43004"), (11, "Your Order: 4500123"), (11, "Terms: see agreement"), (11, ""),
                       (11, "Item        Description               Qty   Unit   Unit price   Amount"), (11, "HX-10       Hex bolt M10 x 40         200   PCS    0.45         90.00"),
                       (11, "WS-10       Flat washer M10           500   PCS    0.06         30.00"), (11, ""), (11, "Subtotal USD 120.00"), (11, "Tax USD 8.40"), (12, "Total Due USD 128.40")):
        c.setFont("Courier", size)
        c.drawString(50, y, text)
        y -= 24
    c.save()
    return f.getvalue()

for _ in range(60):
    try:
        call("GET", "/health")
        break
    except OSError:
        time.sleep(1)
call("POST", "/api/login", {"email": os.environ["INTAKEFLOW_ADMIN_EMAIL"], "password": os.environ["INTAKEFLOW_ADMIN_PASSWORD"]})
check("signed in", call("GET", "/api/session")["signed_in"])

s = call("GET", "/api/instructions")
check("two instruction files are offered", {"company-context.md", "field-rules.md"} <= {x["name"] for x in s["starters"]})
call("PUT", "/api/instructions/company-context.md", {"text": "# Who we are\n\nSample Buyer Inc buys fasteners and packaging. Documents come from suppliers and customers in the USA.\n"})
v = call("PUT", "/api/instructions/field-rules.md", {"text": "# Field rules\n\n## due_date\n\nWhen an invoice prints no due date, set it to 30 days after the invoice date.\n"})
s = call("GET", "/api/instructions")
check("both files saved, the heading due_date recognised", len(s["files"]) == 2 and "due_date" in json.dumps([f["headings"] for f in s["files"]]), f"version {v['version']}")

got = {}
sent = [("order.pdf", samples.clean_pdf(samples.MIDWEST)), ("fax.pdf", samples.fax_pdf(samples.GREAT_LAKES)), ("invoice.pdf", invoice("INV-7001"))]
ids = [(n, call("POST", "/api/upload", files=[(n, d)])["upload_id"]) for n, d in sent]
t0 = time.time()
for n, uid in ids:
    u, _ = wait(uid=uid)
    check(f"{n} read", u["status"] != "failed" and len(u["documents"]) == 1 and u["documents"][0]["status"] == "needs_review", f"{u['documents'] and u['documents'][0]['status']}, {u['error'] or ''} after {time.time()-t0:.0f} s")
    if u["documents"]:
        got[n] = u["documents"][0]["id"]

for n, po in (("order.pdf", samples.MIDWEST), ("fax.pdf", samples.GREAT_LAKES)):
    if n in got:
        h, lines = plain(call("GET", f"/api/jobs/{got[n]}"))
        check(f"{n}: number, lines and quantities right", h.get("po_number") == po["po_number"] and [float(x["quantity"]) for x in lines] == [float(x[3]) for x in po["lines"]], f"{h.get('po_number')}, {len(lines)} lines")
if "invoice.pdf" in got:
    h, lines = plain(call("GET", f"/api/jobs/{got['invoice.pdf']}"))
    check("invoice.pdf: total and lines right", float(h.get("total_due") or 0) == 128.4 and len(lines) == 2, h.get("total_due"))
    check("your field rule was followed: due date 30 days after", h.get("due_date") == "2027-01-09", h.get("due_date"))

for n, i in got.items():
    how = call("GET", f"/api/jobs/{i}").get("meta", {}).get("reading") or {}
    refused = [d for d in how.get("doubts", []) if d.startswith("error:")]
    check(f"{n}: the small models were asked", "form" in how and not refused, f"read by {how.get('by', 'the large model')}; {'; '.join(how.get('doubts', []) + how.get('differences', [])) or 'no doubts'}"[:400])

job = got.get("order.pdf")
if job:
    before = plain(call("GET", f"/api/jobs/{job}"))[1]
    call("POST", f"/api/jobs/{job}/feedback", {"points": [{"text": "On every line, write the unit BX as BOX."}], "version": call("GET", f"/api/jobs/{job}")["version"]})
    j, took = wait(job=job)
    f = j["feedback"][0]
    units = [x.get("unit") for x in plain(j)[1]]
    check("feedback answered", f["status"] == "done" and bool(f["answer"]), f"{took:.0f} s: {f['answer'] or f['error']}")
    check("the document was read again and changed", bool(f["changes"]) and "BOX" in units and "BX" not in units, f"units {[x.get('unit') for x in before]} -> {units}")
    r = call("POST", f"/api/jobs/{job}/feedback/{f['id']}/rule", {"text": "Write the unit BX as BOX.", "field": "unit"})
    check("the point was kept as a rule", r["version"] == 2)
    call("POST", f"/api/jobs/{job}/approve", {"accept_errors": True, "version": call("GET", f"/api/jobs/{job}")["version"]})
    j, _ = wait(job=job)
    check("approved and written", j["status"] == "exported", j["status"])
    x = call("GET", f"/api/jobs/{job}/output", raw=True)
    check("Excel file downloads", x[:2] == b"PK", f"{len(x)} bytes")
    check("page picture shows", call("GET", f"/api/jobs/{job}/pages/1.png", raw=True)[:4] == b"\x89PNG" )
st = call("GET", "/api/stats")
check("dashboard counts the documents", '"points": 1' in json.dumps(st), json.dumps(st.get("feedback")))
made = call("POST", "/api/tabs", {"name": "Second client", "template": "bill_of_lading"})["id"]
there = call("GET", f"/tab/{made}/api/session")
check("a tab for a client has documents of its own", there["tenant"] == "Second client" and there["document_types"] == ["bill_of_lading"] and call("GET", f"/tab/{made}/api/jobs")["total"] == 0)
for page in ("/", "/ui/app.js", "/layouts", "/ui/layouts.js"):
    check(f"page {page} loads", len(call("GET", page, raw=True)) > 200)
kinds = {call("GET", f"/api/jobs/{i}")["document_type"] for i in got.values()}
for kind in sorted(kinds):
    b = call("GET", f"/api/layouts?type={kind}")
    placed = [d for d in b["docs"] if d["layout"]]
    check(f"Layouts groups {kind} by form", bool(placed), f"{len(b['docs'])} documents, {len(placed)} placed, {len(b['state']['layouts'])} layouts")
    if placed:
        check(f"Layouts shows the page of {kind}", call("GET", f"/api/layouts/pages/{placed[0]['id']}.png", raw=True)[:4] == b"\x89PNG")
        call("PUT", f"/api/layouts/{kind}", b["state"])
        check(f"Layouts keeps what was saved for {kind}", call("GET", f"/api/layouts?type={kind}")["state"]["version"] == b["state"]["version"] + 1)
for db in Path("/tenant/data").rglob("*.db"):
    c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    if c.execute("select 1 from sqlite_master where name = 'meta'").fetchone():
        for day, usd in c.execute("select key, value from meta where key like 'spend:%'").fetchall():
            print("spent, estimated USD:", day.removeprefix("spend:"), usd)
print("RESULT", "all passed" if not bad else f"{len(bad)} failed: {bad}")
raise SystemExit(1 if bad else 0)
