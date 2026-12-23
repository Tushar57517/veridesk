import asyncio
from langfuse.langchain import CallbackHandler

from app.db.repositories import log_event, update_job_status
from app.graph.builder import build_graph
from app.workers.celery_app import celery_app

_graph = None


def _get_graph():
    global _graph
    if _graph is None:
        _graph = build_graph()
    return _graph


async def _execute_rfp_job(job_id: str, customer_id: str, raw_doc_path: str) -> None:
    graph = _get_graph()
    langfuse_handler = CallbackHandler()
    try:
        result = await graph.ainvoke(
            {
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
            },
        )
        escalated = any(
            q.get("audit_status") == "escalate"
            for q in result.get("completed_answers", [])
        )
        status = "PAUSED_HITL" if escalated else "COMPLETED"
        update_job_status(
            job_id,
            status=status,
            degraded_services=sorted(set(result.get("degraded_services", []))),
            final_report_path=result.get("final_report_path"),
            audit_log_path=result.get("audit_log_path"),
        )
    except Exception as exc:
        log_event(job_id, "workflow", "failed", detail={"error": str(exc)})
        update_job_status(job_id, status="FAILED")
        raise


@celery_app.task(
    name="app.workers.rfp_tasks.run_rfp_job",
    queue="rfp_jobs",
    acks_late=True,
    reject_on_worker_lost=True,
    max_retries=1,
    default_retry_delay=10,
)
def run_rfp_job(job_id: str, customer_id: str, raw_doc_path: str) -> dict:
    """Execute an RFP LangGraph workflow inside a Celery worker."""
    update_job_status(job_id, status="RUNNING")
    asyncio.run(_execute_rfp_job(job_id, customer_id, raw_doc_path))
    return {"job_id": job_id, "status": "DONE"}