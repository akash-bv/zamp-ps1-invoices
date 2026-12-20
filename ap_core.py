"""Accounts-payable invoice pipeline: PDF in, reasoned decision out.

One module so the whole process is readable in one sitting:

    extract_invoice(path)   -> fields pulled out of the PDF
    decide(extraction, ledger) -> APPROVE / HOLD / REJECT plus the trail behind it
    build_sample_invoices(dir) -> the six demo invoices, including the edge cases

Rules, in order: text layer -> required fields -> approved vendor -> duplicate -> PO match ->
amount against what is LEFT on the PO, within that PO's tolerance. Anything uncertain is a
HOLD: a human decides, not the script.
"""
import re
import subprocess
from pathlib import Path

# ---------------------------------------------------------------- reference data
VENDORS = [
    {"vendor_id": "V-001", "vendor_name": "Northwind Traders", "status": "approved"},
    {"vendor_id": "V-002", "vendor_name": "Acme Industrial Supplies", "status": "approved"},
    {"vendor_id": "V-003", "vendor_name": "Bluepeak Logistics Pvt Ltd", "status": "approved"},
    {"vendor_id": "V-004", "vendor_name": "Sundara Packaging", "status": "approved"},
    {"vendor_id": "V-005", "vendor_name": "Quickfix Facility Services", "status": "blocked"},
]

PO_MASTER = [
    {"po_number": "PO-4471", "vendor_name": "Northwind Traders", "po_amount": 48250.00,
     "currency": "USD", "tolerance_pct": 2.0, "status": "open"},
    {"po_number": "PO-5002", "vendor_name": "Acme Industrial Supplies", "po_amount": 120000.00,
     "currency": "INR", "tolerance_pct": 2.0, "status": "open"},
    {"po_number": "PO-5510", "vendor_name": "Bluepeak Logistics Pvt Ltd", "po_amount": 75000.00,
     "currency": "INR", "tolerance_pct": 1.0, "status": "open"},
    {"po_number": "PO-6104", "vendor_name": "Sundara Packaging", "po_amount": 40000.00,
     "currency": "INR", "tolerance_pct": 2.0, "status": "open"},
]

ESCALATION_PCT = 5.0     # outside the PO tolerance but inside this band -> HOLD for approval
STOPWORDS = {"pvt", "ltd", "limited", "inc", "llc", "co", "company", "traders", "and"}
MONEY = r"[-+]?\d[\d,]*\.?\d{0,2}"

# ---------------------------------------------------------------- extraction
def raw_text(pdf_path) -> str:
    """pdftotext when poppler is available, pypdf otherwise."""
    try:
        out = subprocess.run(["pdftotext", "-layout", str(pdf_path), "-"],
                             capture_output=True, text=True)
        if out.returncode == 0:
            return out.stdout
    except FileNotFoundError:
        pass
    try:
        from pypdf import PdfReader
        return "\n".join((p.extract_text() or "") for p in PdfReader(str(pdf_path)).pages)
    except Exception:
        return ""


def _money(s):
    return float(s.replace(",", "")) if s else None


def parse(text: str) -> dict:
    f = {"invoice_no": None, "invoice_date": None, "vendor_name": None, "po_number": None,
         "currency": None, "subtotal": None, "tax": None, "total": None, "line_items": []}

    m = re.search(r"Invoice\s*(?:No\.?|Number|#)\s*[:#]?\s*([A-Z0-9][A-Z0-9\-/]+)", text, re.I)
    if m:
        f["invoice_no"] = m.group(1).strip()
    m = re.search(r"(?:Invoice\s*)?Date\s*[:\-]?\s*(\d{1,2}[\s\-/][A-Za-z]{3,9}[\s\-/]\d{2,4}|\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/\d{2,4})", text, re.I)
    if m:
        f["invoice_date"] = m.group(1).strip()
    m = re.search(r"(?:Vendor|Supplier|From|Bill\s*from)\s*[:\-]?\s*([A-Za-z0-9&.,' ]{3,60})", text, re.I)
    if m:
        f["vendor_name"] = re.split(r"\s{2,}|\n", m.group(1))[0].strip(" .:-")
    m = re.search(r"\bPO\s*(?:No\.?|Number|#)?\s*[:\-]?\s*([A-Z]{2,4}-?\d{3,8})", text, re.I) or \
        re.search(r"\b(PO-?\d{3,8})\b", text, re.I)
    if m:
        f["po_number"] = m.group(1).upper().replace(" ", "")
    if re.search(r"\bUSD\b|\$", text):
        f["currency"] = "USD"
    elif re.search(r"\bINR\b|₹", text):
        f["currency"] = "INR"
    m = re.search(r"Sub[\s\-]?total\s*[:\-]?\s*[A-Z]{0,3}\s*\$?\s*(" + MONEY + ")", text, re.I)
    if m:
        f["subtotal"] = _money(m.group(1))
    m = re.search(r"(?:Tax|GST|VAT)\s*(?:\([^)]*\))?\s*[:\-]?\s*[A-Z]{0,3}\s*\$?\s*(" + MONEY + ")", text, re.I)
    if m:
        f["tax"] = _money(m.group(1))
    m = re.search(r"(?:Amount\s*(?:Due|Payable)|Total\s*(?:Due)?|Grand\s*Total)\s*[:\-]?\s*[A-Z]{0,3}\s*\$?\s*(" + MONEY + ")", text, re.I)
    if m:
        f["total"] = _money(m.group(1))
    for line in text.splitlines():
        m = re.match(r"\s*(.{3,40}?)\s{2,}(\d+(?:\.\d+)?)\s+(" + MONEY + r")\s+(" + MONEY + r")\s*$", line)
        if m:
            f["line_items"].append({"description": m.group(1).strip(), "qty": float(m.group(2)),
                                    "unit_price": _money(m.group(3)), "amount": _money(m.group(4))})
    return f


def extract_invoice(pdf_path) -> dict:
    text = raw_text(pdf_path)
    result = {"file": Path(pdf_path).name, "text_layer": bool(text.strip()),
              "text_chars": len(text.strip()), "fields": None}
    if result["text_layer"]:
        result["fields"] = parse(text)
    return result

# ---------------------------------------------------------------- decision rules
def _norm(name: str) -> str:
    if not name:
        return ""
    return " ".join(w for w in name.lower().replace(".", " ").replace(",", " ").split()
                    if w not in STOPWORDS)


def _step(name, outcome, detail):
    return {"step": name, "outcome": outcome, "detail": detail}


def decide(extraction: dict, ledger=None) -> dict:
    ledger = ledger or []
    trail, f = [], extraction.get("fields") or {}

    if not extraction.get("text_layer"):
        trail.append(_step("read document", "hold",
                           f"no machine-readable text layer ({extraction.get('text_chars', 0)} chars); "
                           "a scanned image needs OCR or manual keying before any money moves"))
        return {"file": extraction["file"], "decision": "HOLD",
                "reason": "No text layer - needs OCR/manual review", "trail": trail, "fields": f}

    missing = [k for k in ("invoice_no", "vendor_name", "total") if not f.get(k)]
    if missing:
        trail.append(_step("required fields", "hold", f"missing {', '.join(missing)}"))
        return {"file": extraction["file"], "decision": "HOLD",
                "reason": f"Missing critical field(s): {', '.join(missing)}", "trail": trail, "fields": f}
    trail.append(_step("required fields", "pass",
                       f"invoice {f['invoice_no']}, vendor '{f['vendor_name']}', total {f['total']:.2f}"))

    vendor = next((v for v in VENDORS if _norm(v["vendor_name"]) == _norm(f["vendor_name"])), None)
    if not vendor:
        near = [v["vendor_name"] for v in VENDORS if _norm(v["vendor_name"])[:6] == _norm(f["vendor_name"])[:6]]
        trail.append(_step("vendor check", "reject", f"'{f['vendor_name']}' is not on the approved vendor list"
                           + (f" (close match: {near[0]} - name does not match exactly)" if near else "")))
        return {"file": extraction["file"], "decision": "REJECT", "reason": "Vendor not approved",
                "trail": trail, "fields": f}
    if vendor["status"] != "approved":
        trail.append(_step("vendor check", "reject", f"vendor {vendor['vendor_id']} is {vendor['status']}"))
        return {"file": extraction["file"], "decision": "REJECT", "reason": f"Vendor status {vendor['status']}",
                "trail": trail, "fields": f}
    trail.append(_step("vendor check", "pass", f"matched approved vendor {vendor['vendor_id']} ({vendor['vendor_name']})"))

    dup = [r for r in ledger if r["invoice_no"].lower() == f["invoice_no"].lower()
           and _norm(r["vendor_name"]) == _norm(f["vendor_name"])]
    if dup:
        trail.append(_step("duplicate check", "reject",
                           f"invoice {f['invoice_no']} already processed ({dup[0].get('decided_at', 'earlier')})"))
        return {"file": extraction["file"], "decision": "REJECT", "reason": "Duplicate invoice",
                "trail": trail, "fields": f}
    trail.append(_step("duplicate check", "pass", "no earlier invoice with this number from this vendor"))

    if not f.get("po_number"):
        trail.append(_step("PO match", "hold", "no PO reference on the invoice"))
        return {"file": extraction["file"], "decision": "HOLD", "reason": "No PO reference",
                "trail": trail, "fields": f}
    po = next((p for p in PO_MASTER if p["po_number"] == f["po_number"]), None)
    if not po:
        trail.append(_step("PO match", "hold", f"PO {f['po_number']} not found in the PO master"))
        return {"file": extraction["file"], "decision": "HOLD", "reason": f"Unknown PO {f['po_number']}",
                "trail": trail, "fields": f}
    if _norm(po["vendor_name"]) != _norm(f["vendor_name"]):
        trail.append(_step("PO match", "reject",
                           f"PO {po['po_number']} belongs to {po['vendor_name']}, invoice is from {f['vendor_name']}"))
        return {"file": extraction["file"], "decision": "REJECT", "reason": "Vendor does not match the PO",
                "trail": trail, "fields": f}
    if po["status"] != "open":
        trail.append(_step("PO match", "reject", f"PO {po['po_number']} is {po['status']}"))
        return {"file": extraction["file"], "decision": "REJECT", "reason": f"PO {po['status']}",
                "trail": trail, "fields": f}
    trail.append(_step("PO match", "pass", f"PO {po['po_number']} found, open, vendor matches"))

    already = sum(float(r["amount"]) for r in ledger if r["po_number"] == po["po_number"]
                  and r["decision"] in ("APPROVE", "HOLD"))
    remaining = po["po_amount"] - already
    total = float(f["total"])
    over_pct = ((total - remaining) / remaining * 100) if remaining else 100.0
    trail.append(_step("amount check", "info",
                       f"PO {po['po_amount']:,.2f}, already invoiced {already:,.2f}, remaining {remaining:,.2f}; "
                       f"this invoice {total:,.2f} ({over_pct:+.2f}% vs remaining, tolerance {po['tolerance_pct']:.1f}%)"))

    if total <= remaining * (1 + po["tolerance_pct"] / 100):
        note = "partial invoice against the PO" if total < remaining * 0.999 else "matches the remaining PO value"
        trail.append(_step("amount check", "pass", f"within tolerance - {note}"))
        decision, reason = "APPROVE", f"Within PO tolerance ({note})"
    elif over_pct <= ESCALATION_PCT:
        trail.append(_step("amount check", "hold",
                           f"{over_pct:.2f}% over remaining, outside the {po['tolerance_pct']:.1f}% tolerance but "
                           f"inside the {ESCALATION_PCT:.0f}% escalation band - needs a human approval"))
        decision, reason = "HOLD", f"{over_pct:.2f}% over PO tolerance - needs approval"
    else:
        trail.append(_step("amount check", "reject",
                           f"{over_pct:.2f}% over remaining, past the {ESCALATION_PCT:.0f}% escalation band"))
        decision, reason = "REJECT", f"{over_pct:.2f}% over PO - beyond escalation band"

    if decision == "APPROVE" and abs(total - remaining) < 0.01:
        trail.append(_step("PO closure", "info", f"PO {po['po_number']} fully invoiced after this invoice"))
    return {"file": extraction["file"], "decision": decision, "reason": reason, "trail": trail, "fields": f,
            "po": {"po_number": po["po_number"], "po_amount": po["po_amount"],
                   "already_invoiced": already, "remaining": remaining}}


def run_all(paths, ledger=None):
    """Process invoices in order, updating the ledger so split POs and duplicates behave."""
    ledger = list(ledger or [])
    results = []
    for p in paths:
        result = decide(extract_invoice(p), ledger)
        results.append(result)
        if result["decision"] in ("APPROVE", "HOLD") and result["fields"]:
            f = result["fields"]
            ledger.append({"invoice_no": f["invoice_no"], "vendor_name": f["vendor_name"],
                           "po_number": f.get("po_number") or "", "amount": f["total"],
                           "decision": result["decision"], "decided_at": "this run"})
    return results

# ---------------------------------------------------------------- sample invoices
def build_sample_invoices(out_dir) -> list:
    """The six demo invoices, generated with reportlab so the repo carries no binaries."""
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)

    def invoice(name, vendor, inv_no, date, po, currency, lines, subtotal, tax, total):
        c = canvas.Canvas(str(out / name), pagesize=A4)
        y = 800
        c.setFont("Helvetica-Bold", 16); c.drawString(50, y, "INVOICE"); y -= 30
        c.setFont("Helvetica", 11)
        for line in (f"Vendor: {vendor}", f"Invoice No: {inv_no}", f"Invoice Date: {date}",
                     f"PO Number: {po}", f"Currency: {currency}"):
            c.drawString(50, y, line); y -= 18
        y -= 12
        c.setFont("Helvetica-Bold", 11)
        c.drawString(50, y, "Description"); c.drawString(300, y, "Qty")
        c.drawString(360, y, "Unit"); c.drawString(440, y, "Amount")
        y -= 16; c.setFont("Helvetica", 11)
        for d, q, u, a in lines:
            c.drawString(50, y, d); c.drawString(300, y, str(q))
            c.drawString(360, y, f"{u:,.2f}"); c.drawString(440, y, f"{a:,.2f}"); y -= 16
        y -= 10
        c.drawString(360, y, "Subtotal"); c.drawString(440, y, f"{subtotal:,.2f}"); y -= 16
        c.drawString(360, y, "Tax"); c.drawString(440, y, f"{tax:,.2f}"); y -= 16
        c.setFont("Helvetica-Bold", 11)
        c.drawString(360, y, "Total Due"); c.drawString(440, y, f"{total:,.2f}")
        c.save()

    def scanned(name, vendor, inv_no, po, total):
        from PIL import Image, ImageDraw
        from reportlab.lib.utils import ImageReader
        img = Image.new("RGB", (1240, 1754), "white")
        d = ImageDraw.Draw(img)
        for i, line in enumerate([f"Vendor: {vendor}", f"Invoice No: {inv_no}",
                                  f"PO Number: {po}", f"Total Due: {total}"]):
            d.text((80, 160 + i * 40), line, fill="black")
        tmp = out / "_scan.png"; img.save(tmp)
        c = canvas.Canvas(str(out / name), pagesize=A4)
        c.drawImage(ImageReader(str(tmp)), 0, 0, width=A4[0], height=A4[1]); c.save()
        tmp.unlink()

    invoice("01-northwind-clean.pdf", "Northwind Traders", "INV-20831", "14 Aug 2026", "PO-4471", "USD",
            [("Widget assembly", 100, 400.00, 40000.00), ("Freight", 1, 5000.00, 5000.00)],
            45000.00, 2500.00, 47500.00)
    invoice("02-acme-over-tolerance.pdf", "Acme Industrial Supplies", "INV-77120", "16 Aug 2026", "PO-5002", "INR",
            [("Industrial fasteners", 500, 210.00, 105000.00), ("Handling", 1, 18000.00, 18000.00)],
            123000.00, 0.00, 123000.00)
    scanned("03-bluepeak-scanned.pdf", "Bluepeak Logistics Pvt Ltd", "BL-9912", "PO-5510", "INR 74,200.00")
    invoice("04-sundara-split-a.pdf", "Sundara Packaging", "SP-4401", "17 Aug 2026", "PO-6104", "INR",
            [("Corrugated boxes", 400, 50.00, 20000.00)], 20000.00, 0.00, 20000.00)
    invoice("05-sundara-split-b.pdf", "Sundara Packaging", "SP-4402", "18 Aug 2026", "PO-6104", "INR",
            [("Corrugated boxes", 400, 50.00, 20000.00)], 20000.00, 0.00, 20000.00)
    invoice("06-unknown-vendor.pdf", "Shady Supplies Co", "SS-1001", "18 Aug 2026", "PO-4471", "USD",
            [("Consumables", 10, 100.00, 1000.00)], 1000.00, 0.00, 1000.00)
    return sorted(str(p) for p in out.glob("*.pdf"))
