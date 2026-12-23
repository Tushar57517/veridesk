import asyncio
import hashlib
import json
import re
import uuid
from pathlib import Path
import httpx
from fastapi import FastAPI, File, Form, HTTPException, UploadFile, status
from app.workers.kb_tasks import ingest_kb_document
from app.workers.rfp_tasks import run_rfp_job
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sse_starlette.sse import EventSourceResponse

from app.config import settings
from app.db.connection import get_conn
from app.db.repositories import create_job, log_event, update_job_status
from app.graph.builder import build_graph

from langfuse.langchain import CallbackHandler

app = FastAPI(title="VeriDesk API")
graph = build_graph()


class ResolveTicketPayload(BaseModel):
    final_answer: str
    reviewer_note: str = ""


async def _run_job(job_id: str, customer_id: str, raw_doc_path: str):
    langfuse_handler = CallbackHandler()
    try:
        result = await graph.ainvoke({
            "job_id": job_id,
            "customer_id": customer_id,
            "raw_doc_path": raw_doc_path,
            "sanitized_text": "",
            "questions": [],
            "completed_answers": [],
            "degraded_services": [],
            "final_report_path": None,
            "audit_log_path": None,
        },
        config={
                "callbacks": [langfuse_handler],
                "metadata": {
                    "langfuse_session_id": job_id,
                    "langfuse_user_id": customer_id,
                },
            })
        escalated = any(q.get("audit_status") == "escalate" for q in result.get("completed_answers", []))
        status = "PAUSED_HITL" if escalated else "COMPLETED"
        update_job_status(
            job_id,
            status=status,
            degraded_services=sorted(set(result.get("degraded_services", []))),
            final_report_path=result.get("final_report_path"),
            audit_log_path=result.get("audit_log_path"),
        )
    except Exception as e:
        log_event(job_id, "workflow", "failed", detail={"error": str(e)})
        update_job_status(job_id, status="FAILED")


@app.get("/api/health")
async def health():
    db_ok = False
    try:
        with get_conn() as conn:
            conn.execute("SELECT 1")
            db_ok = True
    except Exception:
        pass
    return {"api": "ok", "postgres": "ok" if db_ok else "down"}


@app.get("/api/customers")
def list_customers():
    with get_conn() as conn:
        return conn.execute("SELECT customer_id, company_name, industry, region, tier FROM accounts ORDER BY company_name").fetchall()


@app.post("/api/jobs", status_code=status.HTTP_202_ACCEPTED)
async def create_rfp_job(
    file: UploadFile = File(...),
    customer_id: str = Form(...),
):
    job_id = f"job_{uuid.uuid4().hex[:8]}"
    Path("data/uploads").mkdir(parents=True, exist_ok=True)
    dest = Path("data/uploads") / f"{job_id}_{file.filename}"
    dest.write_bytes(await file.read())
    create_job(job_id, customer_id, file.filename, str(dest))
    update_job_status(job_id, status="QUEUED")

    task = run_rfp_job.delay(job_id, customer_id, str(dest))
    return {"job_id": job_id, "status": "QUEUED", "task_id": task.id}

@app.get("/api/jobs")
def list_jobs():
    with get_conn() as conn:
        return conn.execute("SELECT * FROM rfp_jobs ORDER BY created_at DESC").fetchall()


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str):
    with get_conn() as conn:
        job = conn.execute("SELECT * FROM rfp_jobs WHERE job_id = %s", (job_id,)).fetchone()
        if not job:
            raise HTTPException(404, "Job not found")
        questions = conn.execute("SELECT * FROM rfp_questions WHERE job_id = %s ORDER BY q_id", (job_id,)).fetchall()
    return {"job": job, "questions": questions}


@app.get("/api/jobs/{job_id}/stream")
async def stream_job_events(job_id: str):
    async def event_gen():
        last_id = 0
        while True:
            with get_conn() as conn:
                events = conn.execute(
                    "SELECT event_id, q_id, node_name, status, latency_ms, detail FROM job_events WHERE job_id = %s AND event_id > %s ORDER BY event_id",
                    (job_id, last_id),
                ).fetchall()
                job = conn.execute("SELECT status FROM rfp_jobs WHERE job_id = %s", (job_id,)).fetchone()
            for ev in events:
                last_id = ev["event_id"]
                yield {"data": json.dumps(ev, default=str)}
            if job and job["status"] in {"COMPLETED", "PAUSED_HITL", "FAILED"} and not events:
                yield {"event": "done", "data": job["status"]}
                break
            await asyncio.sleep(1)

    return EventSourceResponse(event_gen())


@app.get("/api/jobs/{job_id}/export/docx")
def export_docx(job_id: str):
    with get_conn() as conn:
        job = conn.execute("SELECT final_report_path FROM rfp_jobs WHERE job_id = %s", (job_id,)).fetchone()
    if not job or not job["final_report_path"] or not Path(job["final_report_path"]).exists():
        raise HTTPException(404, "Report not ready")
    return FileResponse(job["final_report_path"], filename=f"{job_id}_bid_response.docx")


@app.get("/api/jobs/{job_id}/export/audit")
def export_audit(job_id: str):
    with get_conn() as conn:
        job = conn.execute("SELECT audit_log_path FROM rfp_jobs WHERE job_id = %s", (job_id,)).fetchone()
    if not job or not job["audit_log_path"] or not Path(job["audit_log_path"]).exists():
        raise HTTPException(404, "Audit log not ready")
    return FileResponse(job["audit_log_path"], filename=f"{job_id}_audit_log.json")


@app.get("/api/tickets")
def list_tickets(status: str | None = None, job_id: str | None = None):
    clauses, params = [], []
    if status:
        clauses.append("status = %s")
        params.append(status)
    if job_id:
        clauses.append("job_id = %s")
        params.append(job_id)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    with get_conn() as conn:
        return conn.execute(f"SELECT * FROM review_tickets {where} ORDER BY created_at DESC", params).fetchall()


@app.post("/api/tickets/{ticket_id}/resolve")
def resolve_ticket(ticket_id: str, payload: ResolveTicketPayload):
    with get_conn() as conn:
        tkt = conn.execute(
            """
            UPDATE review_tickets
            SET status = 'RESOLVED', final_answer = %s, reviewer_note = %s, resolved_at = NOW()
            WHERE ticket_id = %s
            RETURNING *
            """,
            (payload.final_answer, payload.reviewer_note, ticket_id),
        ).fetchone()
        if not tkt:
            raise HTTPException(404, "Ticket not found")
        conn.execute(
            """
            UPDATE rfp_questions
            SET final_answer = %s, audit_status = 'human_approved', updated_at = NOW()
            WHERE job_id = %s AND q_id = %s
            """,
            (payload.final_answer, tkt["job_id"], tkt["q_id"]),
        )
        remaining = conn.execute(
            "SELECT COUNT(*) AS cnt FROM review_tickets WHERE job_id = %s AND status = 'OPEN'",
            (tkt["job_id"],),
        ).fetchone()["cnt"]
        if remaining == 0:
            conn.execute("UPDATE rfp_jobs SET status = 'COMPLETED', updated_at = NOW(), completed_at = NOW() WHERE job_id = %s", (tkt["job_id"],))
        conn.commit()
    return {"ticket": tkt, "remaining_open": remaining}


@app.get("/api/kb/documents")
def list_kb_docs():
    with get_conn() as conn:
        return conn.execute(
            """
            SELECT d.doc_id, d.filename, d.doc_type, d.version, d.status, d.error_message,
                   d.embedding_model, d.embedding_dim,
                   (d.embedding_model != %s OR d.embedding_dim != %s) AS vector_drift,
                   d.updated_at, COUNT(c.chunk_id) AS chunk_count
            FROM kb_documents d
            LEFT JOIN kb_chunks c ON c.doc_id = d.doc_id
            GROUP BY d.doc_id
            ORDER BY d.updated_at DESC
            """,
            (settings.EMBEDDING_MODEL, settings.EMBEDDING_DIM),
        ).fetchall()


@app.post("/api/kb/upload", status_code=status.HTTP_202_ACCEPTED)
async def upload_kb_doc(file: UploadFile = File(...), doc_type: str = Form(...)):
    raw = await file.read()
    content_hash = hashlib.sha256(raw).hexdigest()
    doc_slug = re.sub(r"[^a-z0-9]+", "_", Path(file.filename).stem.lower()).strip("_")

    with get_conn() as conn:
        existing = conn.execute(
            """
            SELECT doc_id, content_hash, version, status, embedding_model, embedding_dim
            FROM kb_documents
            WHERE doc_id = %s
            """,
            (doc_slug,),
        ).fetchone()

        model_matches = (
            existing
            and existing["embedding_model"] == settings.EMBEDDING_MODEL
            and existing["embedding_dim"] == settings.EMBEDDING_DIM
        )
        if (
            existing
            and existing["content_hash"] == content_hash
            and existing["status"] == "INDEXED"
            and model_matches
        ):
            return {"status": "unchanged", "doc_id": doc_slug}

        version = (existing["version"] + 1) if existing else 1

        conn.execute(
            """
            INSERT INTO kb_documents (
                doc_id, filename, doc_type, content_hash, version,
                status, error_message, embedding_model, embedding_dim, updated_at
            )
            VALUES (%s, %s, %s, %s, %s, 'INDEXING', NULL, %s, %s, NOW())
            ON CONFLICT (doc_id) DO UPDATE SET
                content_hash = EXCLUDED.content_hash,
                version = EXCLUDED.version,
                status = 'INDEXING',
                error_message = NULL,
                embedding_model = EXCLUDED.embedding_model,
                embedding_dim = EXCLUDED.embedding_dim,
                updated_at = NOW()
            """,
            (
                doc_slug,
                file.filename,
                doc_type,
                content_hash,
                version,
                settings.EMBEDDING_MODEL,
                settings.EMBEDDING_DIM,
            ),
        )
        conn.commit()

    Path("data/kb").mkdir(parents=True, exist_ok=True)
    tmp_path = Path("data/kb") / file.filename
    tmp_path.write_bytes(raw)

    task = ingest_kb_document.delay(
        doc_id=doc_slug,
        file_path=str(tmp_path),
        filename=file.filename,
        doc_type=doc_type,
        content_hash=content_hash,
        version=version,
    )

    return {
        "status": "INDEXING",
        "doc_id": doc_slug,
        "version": version,
        "embedding_model": settings.EMBEDDING_MODEL,
        "embedding_dim": settings.EMBEDDING_DIM,
        "task_id": task.id,
    }


@app.delete("/api/kb/documents/{doc_id}")
def delete_kb_doc(doc_id: str):
    with get_conn() as conn:
        conn.execute("DELETE FROM kb_documents WHERE doc_id = %s", (doc_id,))
        conn.commit()
    return {"deleted": doc_id}