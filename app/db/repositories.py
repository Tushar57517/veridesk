import json
from typing import Any
from app.db.connection import get_conn


def log_event(
    job_id: str,
    node_name: str,
    status: str,
    q_id: str | None = None,
    latency_ms: int | None = None,
    detail: dict[str, Any] | None = None,
) -> None:
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO job_events (job_id, q_id, node_name, status, latency_ms, detail)
            VALUES (%s, %s, %s, %s, %s, %s)
            """,
            (job_id, q_id, node_name, status, latency_ms, json.dumps(detail or {})),
        )
        conn.commit()


def create_job(job_id: str, customer_id: str, filename: str, raw_doc_path: str) -> None:
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO rfp_jobs (job_id, customer_id, filename, raw_doc_path, status)
            VALUES (%s, %s, %s, %s, 'RUNNING')
            """,
            (job_id, customer_id, filename, raw_doc_path),
        )
        conn.commit()


def update_job_status(
    job_id: str,
    status: str,
    degraded_services: list[str] | None = None,
    final_report_path: str | None = None,
    audit_log_path: str | None = None,
) -> None:
    with get_conn() as conn:
        conn.execute(
            """
            UPDATE rfp_jobs
            SET status = %s,
                degraded_services = COALESCE(%s, degraded_services),
                final_report_path = COALESCE(%s, final_report_path),
                audit_log_path = COALESCE(%s, audit_log_path),
                updated_at = NOW(),
                completed_at = CASE WHEN %s = 'COMPLETED' THEN NOW() ELSE completed_at END
            WHERE job_id = %s
            """,
            (status, degraded_services, final_report_path, audit_log_path, status, job_id),
        )
        conn.commit()


def upsert_question(job_id: str, q: dict[str, Any]) -> None:
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO rfp_questions (
                q_id, job_id, question_text, category, draft_answer, final_answer,
                citations, audit_status, audit_feedback, retry_count, ticket_id, updated_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NOW())
            ON CONFLICT (job_id, q_id) DO UPDATE SET
                draft_answer = EXCLUDED.draft_answer,
                final_answer = EXCLUDED.final_answer,
                citations = EXCLUDED.citations,
                audit_status = EXCLUDED.audit_status,
                audit_feedback = EXCLUDED.audit_feedback,
                retry_count = EXCLUDED.retry_count,
                ticket_id = EXCLUDED.ticket_id,
                updated_at = NOW()
            """,
            (
                q["q_id"], job_id, q["text"], q["category"],
                q.get("draft_answer", ""), q.get("final_answer", ""),
                q.get("citations", []), q.get("audit_status", "pending"),
                q.get("audit_feedback", ""), q.get("retry_count", 0),
                q.get("ticket_id"),
            ),
        )
        conn.commit()