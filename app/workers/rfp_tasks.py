import asyncio
from langfuse.langchain import CallbackHandler
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

from app.config import settings
from app.db.connection import get_conn
from app.db.repositories import log_event, update_job_status
from app.graph.builder import build_graph
from app.graph.nodes.pipeline import assembler_node
from app.workers.celery_app import celery_app


async def _execute_rfp_job(job_id: str, customer_id: str, raw_doc_path: str) -> None:
    langfuse_handler = CallbackHandler()
    config = {
        "configurable": {"thread_id": job_id},
        "callbacks": [langfuse_handler],
        "metadata": {
            "langfuse_session_id": job_id,
            "langfuse_user_id": customer_id,
        },
    }

    try:
        async with AsyncPostgresSaver.from_conn_string(settings.database_url) as checkpointer:
            await checkpointer.setup()
            graph = build_graph(checkpointer=checkpointer)

            result = await graph.ainvoke(
                {
                    "job_id": job_id,
                    "customer_id": customer_id,
                    "raw_doc_path": raw_doc_path,
                    "sanitized_text": "",
                    "questions": [],
                    "commercial_params": {},
                    "completed_answers": [],
                    "degraded_services": [],
                    "final_report_path": None,
                    "audit_log_path": None,
                },
                config=config,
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


async def _resume_rfp_job(job_id: str) -> None:
    config = {"configurable": {"thread_id": job_id}}
    try:
        with get_conn() as conn:
            approved_rows = conn.execute(
                """
                SELECT q_id, final_answer, audit_status
                FROM rfp_questions
                WHERE job_id = %s AND audit_status = 'human_approved'
                """,
                (job_id,),
            ).fetchall()
        approved_map = {r["q_id"]: r["final_answer"] for r in approved_rows}

        async with AsyncPostgresSaver.from_conn_string(settings.database_url) as checkpointer:
            await checkpointer.setup()
            graph = build_graph(checkpointer=checkpointer)
            snapshot = await graph.aget_state(config)
            state = dict(snapshot.values)

            # Merge human-approved answers into checkpointed state
            merged_answers = []
            for q in state.get("completed_answers", []):
                q_copy = dict(q)
                if q_copy.get("q_id") in approved_map:
                    q_copy["final_answer"] = approved_map[q_copy["q_id"]]
                    q_copy["audit_status"] = "human_approved"
                merged_answers.append(q_copy)

            state["completed_answers"] = merged_answers
            out = assembler_node(state)
            await graph.aupdate_state(
                config,
                {
                    "completed_answers": merged_answers,
                    "final_report_path": out["final_report_path"],
                    "audit_log_path": out["audit_log_path"],
                },
            )

        update_job_status(
            job_id,
            status="COMPLETED",
            final_report_path=out["final_report_path"],
            audit_log_path=out["audit_log_path"],
        )
    except Exception as exc:
        log_event(job_id, "workflow", "resume_failed", detail={"error": str(exc)})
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
    update_job_status(job_id, status="RUNNING")
    asyncio.run(_execute_rfp_job(job_id, customer_id, raw_doc_path))
    return {"job_id": job_id, "status": "DONE"}


@celery_app.task(
    name="app.workers.rfp_tasks.resume_rfp_job",
    queue="rfp_jobs",
    acks_late=True,
    reject_on_worker_lost=True,
    max_retries=1,
    default_retry_delay=10,
)
def resume_rfp_job(job_id: str) -> dict:
    asyncio.run(_resume_rfp_job(job_id))
    return {"job_id": job_id, "status": "RESUMED"}