# Invoice processing: PDF to a reasoned decision (Zamp PS-1)

An invoice PDF comes in. The pipeline reads it, matches it against the PO master, the
approved vendor list and what has already been invoiced, and returns **APPROVE**, **HOLD**
or **REJECT** - with a step-by-step trail showing why.

## Run it

```bash
python3 make_invoices.py          # builds the six sample invoices (incl. the edge cases)
python3 pipeline/run.py           # batch mode: prints decisions, writes out/decisions.json + out/report.html
python3 pipeline/server.py        # live UI on http://127.0.0.1:8000 - upload a PDF, see the decision
```

Requires Python 3.9+, `pdftotext` (poppler) and `reportlab` for the samples. No other packages.

## How a decision is made

| # | Rule | If it fails |
|---|------|-------------|
| 0 | Does the PDF have a machine-readable text layer? | HOLD - scanned image needs OCR or manual keying. Never guessed. |
| 1 | Are invoice number, vendor and total present? | HOLD - names the missing field |
| 2 | Is the vendor on the approved list (normalised name match)? | REJECT - and it shows the near-miss name if there is one |
| 3 | Has this invoice number from this vendor already been processed? | REJECT - duplicate |
| 4 | Does the invoice carry a PO, does the PO exist, match the vendor and stay open? | HOLD / REJECT with the specific mismatch |
| 5 | Is the invoice within the PO's tolerance of what is *left* on the PO? | APPROVE inside tolerance; HOLD up to a 5% escalation band; REJECT beyond it |

Rule 5 works against the remaining PO value, not the original amount, which is what makes
split invoices behave correctly: two half-invoices against one PO both approve, and the
second one closes the PO.

## Edge cases built in

1. **Scanned invoice, no text layer** (`03-bluepeak-scanned.pdf`) - held, not guessed.
2. **Amount just outside tolerance** (`02-acme-over-tolerance.pdf`, 2.5% over a 2% PO) - held for approval with the exact percentage in the trail.
3. **One PO split across two invoices** (`04-sundara-split-a.pdf`, `05-sundara-split-b.pdf`) - both approve, the second closes the PO.

Plus two more the process has to survive: an unapproved vendor (`06-unknown-vendor.pdf`, rejected)
and a clean happy path (`01-northwind-clean.pdf`, approved).

## Design choices worth defending

- **Hold is a first-class outcome.** The default for anything uncertain is a human, not a payment.
- **The trail is the product.** Every rule writes what it saw and what it concluded, so an AP clerk can defend the decision to an auditor.
- **Extraction is deliberately dumb and visible.** Regex over `pdftotext` output; if a field is missing it says so instead of inventing it.
- **The ledger is the state.** Approvals and holds are appended to `data/processed_ledger.csv`, which is what duplicate detection and split-PO accumulation read.

## What is not built yet

- OCR for scanned invoices (the hook is there: `text_layer` false -> HOLD).
- Line-item level matching against PO lines (currently header-level amount matching).
- A real database; the ledger is a CSV so the demo stays inspectable.

## Run it as a web app

```bash
pip install -r requirements.txt
streamlit run streamlit_app.py
```

That opens a page with an upload box, the six sample invoices one tick away, the decision
counts, a card per invoice with the reason and an expandable trail, and the PO master and
vendor list as reference tables.

### Deploy it to Streamlit Community Cloud (free, gives a public link)

1. Push this folder to a **public** GitHub repository (see below).
2. Go to share.streamlit.io, sign in with GitHub, click **Create app** -> **Deploy a public app from GitHub**.
3. Repository: your repo. Branch: `main`. Main file path: `streamlit_app.py`. Click **Deploy**.
4. First build takes 2-4 minutes. The URL it gives you is the live link.

`requirements.txt` installs streamlit, reportlab and pypdf; `packages.txt` installs
`poppler-utils` so `pdftotext` works on the host (the extractor falls back to pypdf if poppler
is missing, so it still runs either way).

## The decision report

`docs/Zamp_PS1_decisions.pdf` is the report from one run: six invoices, each with its
decision, the reason, the PO context and the full trail. Regenerate it with:

```bash
python3 pipeline/run.py
python3 make_report_pdf.py out/decisions.json out/Zamp_PS1_decisions.pdf
```

## Publish it so the link is live

Any of these gives a public, runnable link:

- **GitHub Pages** - not enough on its own, this is a Python process, not a static site.
- **Streamlit Community Cloud** - add a two-line `streamlit_app.py` wrapper and point it at this repo.
- **Render / Railway / Fly.io** - start command `python3 pipeline/server.py 8000`; set the service port to 8000 and it will bind correctly once the host's `$PORT` is used.

The server uses only the Python standard library, so any small container works.
