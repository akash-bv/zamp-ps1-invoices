# Invoice processing: PDF to a reasoned decision

A vendor invoice PDF comes in. The process reads it, matches it against the PO master and the
approved vendor list, and returns **APPROVE**, **HOLD** or **REJECT** - with a step-by-step
trail showing why.

Built for the Zamp AI Solutions Analyst case study (PS-1: invoice processing, from PDF to decision).

## The live app

`streamlit_app.py` is the whole process behind a public page: upload invoices, or tick the box to
run six sample invoices that are generated on the fly (a clean one, one just outside tolerance,
a scanned one with no text layer, one PO split across two invoices, and an unapproved vendor).

## How a decision is made

| # | Rule | If it fails |
|---|------|-------------|
| 0 | Does the PDF have a machine-readable text layer? | HOLD - a scanned image needs OCR or manual keying. Never guessed. |
| 1 | Are the invoice number, vendor and total present? | HOLD - names the missing field |
| 2 | Is the vendor on the approved list (normalised name match)? | REJECT - shows the near-miss name if there is one |
| 3 | Has this invoice number from this vendor been processed already? | REJECT - duplicate |
| 4 | Does the invoice carry a PO, does that PO exist, match the vendor and stay open? | HOLD or REJECT with the specific mismatch |
| 5 | Is the invoice within the PO's tolerance of what is **left** on the PO? | APPROVE inside tolerance; HOLD up to a 5% escalation band; REJECT beyond it |

Rule 5 works against the remaining PO value, not the original amount. That is what makes split
invoices behave: two half-invoices against one PO both approve, and the second one closes the PO.

## Run it locally

```bash
pip install -r requirements.txt
streamlit run streamlit_app.py
```

Batch mode, no UI:

```python
from ap_core import build_sample_invoices, run_all
for r in run_all(build_sample_invoices("samples")):
    print(r["file"], r["decision"], "-", r["reason"])
```

## Design choices worth defending

- **HOLD is a first-class outcome.** The default for anything uncertain is a human, not a payment.
- **The trail is the product.** Every rule writes what it saw and what it concluded, so an AP clerk can defend the decision to an auditor.
- **Extraction says when it is unsure.** Missing fields are reported, not invented.
- **The ledger is the state.** Approvals and holds update it, which is what makes duplicate detection and split-PO accumulation work.

## What is not built yet

- OCR for scanned invoices (the hook is there: no text layer -> HOLD).
- Line-item level matching against PO lines (currently header-level amount matching).
- A database; the ledger is in-memory per run so the demo stays inspectable.
