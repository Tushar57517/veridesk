import json
from pathlib import Path
from docx import Document


def export_bid_report(job_id: str, customer_id: str, answers: list[dict], out_dir: str = "data/exports") -> tuple[str, str]:
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    docx_path = str(Path(out_dir) / f"{job_id}_bid_response.docx")
    json_path = str(Path(out_dir) / f"{job_id}_audit_log.json")

    doc = Document()
    doc.add_heading(f"VeriDesk RFP Response — {job_id}", level=0)
    doc.add_paragraph(f"Customer Account: {customer_id}")

    for item in sorted(answers, key=lambda x: x["q_id"]):
        doc.add_heading(f"{item['q_id']} ({item['category'].upper()})", level=2)
        doc.add_paragraph(f"Question: {item['text']}")
        doc.add_paragraph(f"Answer: {item.get('final_answer') or item.get('draft_answer', '')}")
        cites = ", ".join(item.get("citations", [])) or "None"
        doc.add_paragraph(f"Citations: {cites} | Audit Status: {item.get('audit_status', 'pending')}")

    doc.save(docx_path)

    with open(json_path, "w", encoding="utf-8") as f:
        json.dump({"job_id": job_id, "customer_id": customer_id, "answers": answers}, f, indent=2)

    return docx_path, json_path