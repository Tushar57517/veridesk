import os
import httpx
import streamlit as st

API = os.getenv("API_BASE_URL", "http://localhost:8000/api")
PUBLIC_API = os.getenv("PUBLIC_API_URL", "http://localhost:8000/api")
st.set_page_config(page_title="VeriDesk RFP Automation", layout="wide")
st.title("VeriDesk — B2B RFP Automation")

tab1, tab2, tab3, tab4 = st.tabs(["Upload RFP", "Jobs & Results", "HITL Review Queue", "Knowledge Base"])

with tab1:
    st.subheader("Start New RFP Run")
    try:
        customers = httpx.get(f"{API}/customers", timeout=5).json()
        cust_map = {f"{c['company_name']} ({c['industry']}, {c['tier']})": c["customer_id"] for c in customers}
    except Exception:
        cust_map = {}
        st.warning("API or database is not reachable yet.")

    if cust_map:
        selected = st.selectbox("Customer Account", list(cust_map.keys()))
        rfp_file = st.file_uploader("Upload RFP (.docx)", type=["docx"])
        if st.button("Run VeriDesk Pipeline", disabled=not rfp_file):
            files = {"file": (rfp_file.name, rfp_file.getvalue(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document")}
            res = httpx.post(f"{API}/jobs", data={"customer_id": cust_map[selected]}, files=files, timeout=30)
            st.success(f"Job started: {res.json()['job_id']}")

with tab2:
    st.subheader("RFP Jobs")
    if st.button("Refresh Jobs"):
        st.rerun()
    try:
        jobs = httpx.get(f"{API}/jobs", timeout=5).json()
        for j in jobs:
            with st.expander(f"{j['job_id']} | {j['filename']} | Status: {j['status']}"):
                detail = httpx.get(f"{API}/jobs/{j['job_id']}", timeout=5).json()
                for q in detail["questions"]:
                    st.markdown(f"**{q['q_id']}** ({q['category']}) — `{q['audit_status']}`")
                    st.write(f"*Q:* {q['question_text']}")
                    st.write(f"*A:* {q['final_answer'] or q['draft_answer'] or '(pending)'}")
                    if q["citations"]:
                        st.caption(f"Citations: {', '.join(q['citations'])}")
                col1, col2 = st.columns(2)
                if j["final_report_path"]:
                    col1.link_button("Download .docx Report", f"{PUBLIC_API}/jobs/{j['job_id']}/export/docx")
                if j["audit_log_path"]:
                    col2.link_button("Download JSON Audit", f"{PUBLIC_API}/jobs/{j['job_id']}/export/audit")
    except Exception as e:
        st.error(f"Could not load jobs: {e}")

with tab3:
    st.subheader("Open Human-in-the-Loop Tickets")
    try:
        tickets = httpx.get(f"{API}/tickets", params={"status": "OPEN"}, timeout=5).json()
        if not tickets:
            st.info("No open tickets.")
        for t in tickets:
            with st.expander(f"{t['ticket_id']} | {t['job_id']} - {t['q_id']} | Reason: {t['reason']}"):
                st.write(t["question"])
                ans = st.text_area("Approved Final Answer", value=t["draft_answer"] or "", key=f"ans_{t['ticket_id']}")
                note = st.text_input("Reviewer Note", key=f"note_{t['ticket_id']}")
                if st.button("Approve & Resolve", key=f"btn_{t['ticket_id']}"):
                    httpx.post(f"{API}/tickets/{t['ticket_id']}/resolve", json={"final_answer": ans, "reviewer_note": note}, timeout=10)
                    st.success("Resolved!")
                    st.rerun()
    except Exception as e:
        st.error(f"Could not load tickets: {e}")

with tab4:
    st.subheader("Knowledge Base Manager (.docx)")
    kb_file = st.file_uploader("Upload Source-of-Truth Document", type=["docx"], key="kb_up")
    doc_type = st.selectbox("Document Type", ["policy", "spec", "legal", "past_rfp"])
    if st.button("Index Document", disabled=not kb_file):
        files = {"file": (kb_file.name, kb_file.getvalue(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document")}
        res = httpx.post(f"{API}/kb/upload", data={"doc_type": doc_type}, files=files, timeout=120)
        st.json(res.json())

    try:
        docs = httpx.get(f"{API}/kb/documents", timeout=5).json()
        if docs:
            st.dataframe(docs, use_container_width=True)
    except Exception:
        pass