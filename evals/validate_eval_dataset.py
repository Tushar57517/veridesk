import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.db.connection import get_conn

EVALS_DIR = Path(__file__).resolve().parent.parent / "evals"


def main():
    rfps = json.loads((EVALS_DIR / "golden_rfps.json").read_text(encoding="utf-8"))
    questions = json.loads((EVALS_DIR / "golden_questions.json").read_text(encoding="utf-8"))

    with get_conn() as conn:
        valid_customers = {r["customer_id"] for r in conn.execute("SELECT customer_id FROM accounts").fetchall()}
        valid_skus = {r["sku_id"] for r in conn.execute("SELECT sku_id FROM sku_catalog").fetchall()}
        valid_docs = {r["doc_id"] for r in conn.execute("SELECT doc_id FROM kb_documents WHERE status = 'INDEXED'").fetchall()}
        valid_chunks = {r["chunk_id"] for r in conn.execute("SELECT chunk_id FROM kb_chunks").fetchall()}

    errors = []

    for rfp in rfps:
        if rfp["customer_id"] not in valid_customers:
            errors.append(f"RFP {rfp['rfp_id']}: missing customer_id '{rfp['customer_id']}' in accounts")
        sku_hint = rfp["expected_commercial_params"].get("sku_hint")
        if sku_hint and sku_hint not in valid_skus:
            errors.append(f"RFP {rfp['rfp_id']}: missing sku_hint '{sku_hint}' in sku_catalog")

    rfp_ids = {r["rfp_id"] for r in rfps}
    for q in questions:
        if q["rfp_id"] not in rfp_ids:
            errors.append(f"{q['rfp_id']}/{q['q_id']}: unknown rfp_id")
        for doc_id in q["expected_doc_ids"]:
            if doc_id not in valid_docs:
                errors.append(f"{q['rfp_id']}/{q['q_id']}: missing/unindexed doc_id '{doc_id}'")
        for chunk_id in q["expected_chunk_ids"]:
            if chunk_id not in valid_chunks:
                errors.append(f"{q['rfp_id']}/{q['q_id']}: missing chunk_id '{chunk_id}'")

    if errors:
        print(f"VALIDATION FAILED ({len(errors)} errors):")
        for e in errors:
            print(f"  - {e}")
        sys.exit(1)

    print(f"OK: {len(rfps)} RFPs and {len(questions)} questions validated against Postgres.")


if __name__ == "__main__":
    main()