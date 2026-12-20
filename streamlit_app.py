"""Streamlit front end for the invoice pipeline - this is what the public link runs.

    streamlit run streamlit_app.py

Upload invoice PDFs, or tick the box to run the six sample invoices (generated on the fly).
Each card shows the decision, the reason, the PO context and the full trail.
"""
import tempfile
from pathlib import Path

import streamlit as st

from ap_core import build_sample_invoices, extract_invoice, decide, run_all, PO_MASTER, VENDORS

BADGE = {"APPROVE": ":green[**APPROVE**]", "HOLD": ":orange[**HOLD**]", "REJECT": ":red[**REJECT**]"}

st.set_page_config(page_title="Invoice processing - PDF to decision", layout="wide")
st.title("Invoice processing: PDF to approve / hold / reject")
st.caption("Reads the invoice, matches it against the PO master and the approved vendor list, and shows the "
           "trail behind every decision. Anything uncertain goes to a human, not to a payment.")

with st.sidebar:
    st.subheader("Inputs")
    uploads = st.file_uploader("Invoice PDFs", type=["pdf"], accept_multiple_files=True)
    use_samples = st.checkbox("Run the six sample invoices", value=not uploads)
    st.divider()
    st.caption("Rules, in order: text layer -> required fields -> approved vendor -> duplicate -> PO match -> "
               "amount against what is left on the PO, within that PO's tolerance.")

paths = []
if uploads:
    tmpdir = Path(tempfile.mkdtemp())
    for up in uploads:
        p = tmpdir / up.name
        p.write_bytes(up.getbuffer())
        paths.append(str(p))
elif use_samples:
    paths = build_sample_invoices(Path(tempfile.mkdtemp()) / "samples")

if not paths:
    st.info("Upload an invoice PDF, or tick the box to run the samples.")
    st.stop()

results = run_all(paths)

counts = {k: sum(1 for r in results if r["decision"] == k) for k in ("APPROVE", "HOLD", "REJECT")}
c1, c2, c3 = st.columns(3)
c1.metric("Approved", counts["APPROVE"])
c2.metric("Held for a human", counts["HOLD"])
c3.metric("Rejected", counts["REJECT"])

st.subheader("Decisions")
for r in results:
    with st.container(border=True):
        left, right = st.columns([3, 2])
        with left:
            st.markdown(f"**{r['file']}**  \n{BADGE[r['decision']]} - {r['reason']}")
        with right:
            po = r.get("po")
            if po:
                st.caption(f"PO {po['po_number']}: value {po['po_amount']:,.2f} | "
                           f"already invoiced {po['already_invoiced']:,.2f} | "
                           f"remaining before this invoice {po['remaining']:,.2f}")
        with st.expander("Show the trail"):
            for s in r["trail"]:
                st.markdown(f"- **{s['step']}** ({s['outcome']}) - {s['detail']}")

st.subheader("Reference data")
t1, t2 = st.tabs(["PO master", "Approved vendors"])
with t1:
    st.dataframe(PO_MASTER, width="stretch", hide_index=True)
with t2:
    st.dataframe(VENDORS, width="stretch", hide_index=True)
