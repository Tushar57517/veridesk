import json
import re
import time
import httpx
from langchain_groq import ChatGroq
from pydantic import BaseModel
from tenacity import retry, stop_after_attempt, wait_exponential
from fastmcp import Client
from langfuse import observe

from app.config import settings
from app.db.repositories import log_event, upsert_question
from app.rag.retriever import retrieve_hybrid
from app.utils.docx_parser import parse_docx_to_markdown
from app.utils.docx_exporter import export_bid_report
from app.utils.resilience import (
    crm_breaker,
    invoke_llm_with_backoff,
    pricing_breaker,
    ticketing_breaker,
)
import asyncio

_MAX_CONCURRENT_QUESTIONS = getattr(settings, "max_concurrent_questions", 3)
_semaphores: dict[int, asyncio.Semaphore] = {}


def _get_question_semaphore() -> asyncio.Semaphore:
    loop_id = id(asyncio.get_running_loop())
    sem = _semaphores.get(loop_id)
    if sem is None:
        sem = asyncio.Semaphore(_MAX_CONCURRENT_QUESTIONS)
        _semaphores[loop_id] = sem
    return sem


async def _with_breaker(breaker, fn, *args, **kwargs):
    if await breaker.is_open():
        raise RuntimeError(f"Circuit breaker {breaker.name} is open")

    try:
        res = await fn(*args, **kwargs)
        await breaker.record_success()
        return res
    except Exception:
        await breaker.record_failure()
        raise


def _fast_llm() -> ChatGroq:
    return ChatGroq(model=settings.groq_fast_model, api_key=settings.groq_api_key, temperature=0)


def _strong_llm() -> ChatGroq:
    return ChatGroq(model=settings.groq_strong_model, api_key=settings.groq_api_key, temperature=0)


class CommercialParams(BaseModel):
    seats: int | None = None
    term_months: int | None = None
    region: str | None = None
    sku_hint: str | None = None


class ExtractedQuestion(BaseModel):
    q_id: str
    text: str
    category: str


class ExtractedList(BaseModel):
    questions: list[ExtractedQuestion]
    commercial_params: CommercialParams = CommercialParams()


def ingest_node(state: dict) -> dict:
    t0 = time.time()
    text = parse_docx_to_markdown(state["raw_doc_path"])
    log_event(state["job_id"], "ingest", "completed", latency_ms=int((time.time() - t0) * 1000))
    return {"sanitized_text": text}


def deconstructor_node(state: dict) -> dict:
    t0 = time.time()
    llm = _strong_llm().with_structured_output(ExtractedList, method="json_mode")
    prompt = (
        "Extract every distinct RFP/security/pricing/legal question AND any commercial parameters "
        "from the document below. Return ONLY valid JSON with two top-level keys:\n"
        "1. 'questions': list of objects with 'q_id' (Q01, Q02, ...), 'text', and 'category' "
        "(strictly one of: technical, security, pricing, legal, hybrid).\n"
        "2. 'commercial_params': object with 'seats' (integer or null), 'term_months' (integer or null, "
        "e.g. 12, 24, 36), 'region' (string like 'US', 'EU', 'APAC' or null), and 'sku_hint' "
        "(requested product/tier keyword or null).\n"
        "Do NOT escape single quotes inside JSON strings. Do NOT invent values not present in the document.\n\n"
        f"{state['sanitized_text'][:12000]}"
    )
    res = invoke_llm_with_backoff(
        llm,
        prompt,
        job_id=state["job_id"],
        node_name="deconstructor",
    )
    questions = []
    for q in res.questions:
        cat = q.category.lower() if q.category.lower() in {"technical", "security", "pricing", "legal", "hybrid"} else "technical"
        item = {"q_id": q.q_id, "text": q.text, "category": cat, "audit_status": "pending", "retry_count": 0}
        upsert_question(state["job_id"], item)
        questions.append(item)

    commercial = res.commercial_params.model_dump()
    log_event(
        state["job_id"],
        "deconstructor",
        "completed",
        latency_ms=int((time.time() - t0) * 1000),
        detail={"count": len(questions), "commercial_params": commercial},
    )
    return {"questions": questions, "commercial_params": commercial}

@observe(name="mcp_tool_call", as_type="tool")
@retry(stop=stop_after_attempt(2), wait=wait_exponential(min=0.5, max=2))
async def _call_mcp_tool(server_url: str, server_name: str, tool_name: str, args: dict):
    async with Client(server_url) as client:
        result = await client.call_tool(tool_name, args)
        return result.data

async def process_question_node(state: dict) -> dict:
    """Runs RAG + MCP (with circuit breakers) + Drafter + Auditor for a single question."""
    async with _get_question_semaphore():
        return await _process_question_impl(state)

async def _process_question_impl(state: dict) -> dict:
    job_id = state["job_id"]
    customer_id = state["customer_id"]
    q = dict(state["question"])
    q_id = q["q_id"]
    degraded: list[str] = []

    # 1. Hybrid RAG retrieval
    t0 = time.time()
    chunks = retrieve_hybrid(q["text"], top_k=8)
    q["rag_chunks"] = chunks
    log_event(job_id, "rag_retriever", "completed", q_id=q_id, latency_ms=int((time.time() - t0) * 1000), detail={"hits": len(chunks)})

    # 2. MCP tool lookups based on category
    mcp_results: dict = {}
    if q["category"] in {"pricing", "legal", "hybrid"}:
        try:
            profile = await _with_breaker(crm_breaker, _call_mcp_tool, settings.crm_mcp_url, "crm", "get_account_profile", {"customer_id": customer_id})
            contracts = await _with_breaker(crm_breaker, _call_mcp_tool, settings.crm_mcp_url, "crm", "get_active_contracts", {"customer_id": customer_id})
            mcp_results["crm_profile"] = profile
            mcp_results["crm_contracts"] = contracts
        except Exception as e:
            degraded.append("crm_mcp")
            log_event(job_id, "mcp_operator", "failed", q_id=q_id, detail={"server": "crm_mcp", "error": str(e)})

    if q["category"] in {"pricing", "hybrid"}:
        try:
            catalog = await _with_breaker(pricing_breaker, _call_mcp_tool, settings.pricing_mcp_url, "pricing", "get_sku_catalog", {})
            mcp_results["sku_catalog"] = catalog
            if isinstance(catalog, list) and catalog and isinstance(mcp_results.get("crm_profile"), dict):
                prof = mcp_results["crm_profile"]
                if "tier" in prof and "industry" in prof:
                    params = state.get("commercial_params") or {}
                    seats = params.get("seats") or 100
                    term_months = params.get("term_months") or 12
                    sku_hint = (params.get("sku_hint") or "").lower()

                    selected_sku = catalog[0]
                    if sku_hint:
                        for item in catalog:
                            haystack = f"{item.get('sku_id', '')} {item.get('name', '')} {item.get('category', '')}".lower()
                            if sku_hint in haystack:
                                selected_sku = item
                                break

                    quote = await _with_breaker(
                        pricing_breaker,
                        _call_mcp_tool,
                        settings.pricing_mcp_url,
                        "pricing",
                        "calculate_quote",
                        {
                            "job_id": job_id,
                            "sku_id": selected_sku["sku_id"],
                            "seats": int(seats),
                            "customer_tier": prof["tier"],
                            "industry": prof["industry"],
                            "term_months": int(term_months),
                        },
                    )
                    mcp_results["quote"] = quote
        except Exception as e:
            degraded.append("pricing_mcp")
            log_event(job_id, "mcp_operator", "failed", q_id=q_id, detail={"server": "pricing_mcp", "error": str(e)})
    q["mcp_results"] = mcp_results

    # 3. Confidence gate -> escalate immediately if no evidence at all
    if not chunks and not mcp_results:
        reason = "CIRCUIT_OPEN" if degraded else "INSUFFICIENT_CONTEXT"
        try:
            tkt = await _with_breaker(
                ticketing_breaker,
                _call_mcp_tool,
                settings.ticketing_mcp_url,
                "ticketing",
                "create_review_ticket",
                {"job_id": job_id, "q_id": q_id, "question": q["text"], "draft_answer": "", "reason": reason},
            )
            q["ticket_id"] = tkt["ticket_id"] if isinstance(tkt, dict) else None
        except Exception as e:
            degraded.append("ticketing_mcp")
            log_event(job_id, "mcp_operator", "failed", q_id=q_id, detail={"server": "ticketing_mcp", "error": str(e)})
        q["audit_status"] = "escalate"
        q["audit_feedback"] = f"Escalated due to {reason}"
        upsert_question(job_id, q)
        log_event(job_id, "hitl", "escalated", q_id=q_id, detail={"reason": reason, "ticket_id": q.get("ticket_id")})
        return {"completed_answers": [q], "degraded_services": degraded}

    # 4. Drafter + Auditor loop (max 2 retries)
    valid_chunk_ids = {c["chunk_id"] for c in chunks}
    valid_mcp_ids = set()
    if isinstance(mcp_results.get("quote"), dict) and mcp_results["quote"].get("quote_id"):
        valid_mcp_ids.add(mcp_results["quote"]["quote_id"])

    ctx_lines = [f"[chunk:{c['chunk_id']}]\n{c['content']}" for c in chunks]
    if mcp_results:
        ctx_lines.append(f"[mcp_data]\n{json.dumps(mcp_results, default=str)}")
    context_str = "\n\n".join(ctx_lines)

    escalation_phrases = (
        "must be escalated",
        "escalated for review",
        "route the request",
        "authorized human reviewer",
    )

    feedback = ""
    for attempt in range(3):
        t_d = time.time()
        draft_prompt = (
            "Answer the RFP question strictly using ONLY the provided context. "
            "Cite sources inline using [chunk:<chunk_id>] or [mcp:<quote_id>]. "
            "Do not invent facts or IDs.\n\n"
            f"Question: {q['text']}\n\nContext:\n{context_str}"
        )
        if feedback:
            draft_prompt += f"\n\nFix this audit issue from previous attempt: {feedback}"

        draft = invoke_llm_with_backoff(
                _strong_llm(),
                draft_prompt,
                job_id=job_id,
                q_id=q_id,
                node_name="drafter",
            ).content
        # Normalize full-width brackets to ASCII before extracting citations
        draft = draft.replace("【", "[").replace("】", "]")
        q["draft_answer"] = draft
        found_cites = re.findall(r"\[((?:chunk|mcp):[^\]]+)\]", draft)
        q["citations"] = sorted(set(found_cites))
        log_event(job_id, "drafter", "completed", q_id=q_id, latency_ms=int((time.time() - t_d) * 1000), detail={"attempt": attempt + 1})

        # Deterministic citation ID audit
        bad_ids = []
        for cid in q["citations"]:
            if cid.startswith("chunk:") and cid.replace("chunk:", "") not in valid_chunk_ids:
                bad_ids.append(cid)
            elif cid.startswith("mcp:") and cid.replace("mcp:", "") not in valid_mcp_ids:
                bad_ids.append(cid)

        # Route to HITL if the drafter itself flagged an escalation
        if any(phrase in draft.lower() for phrase in escalation_phrases):
            q["audit_feedback"] = "Drafter flagged for human review"
            log_event(job_id, "auditor", "escalated", q_id=q_id, detail={"status": "drafter_requested_hitl"})
            break

        if not bad_ids and q["citations"]:
            q["audit_status"] = "pass"
            q["final_answer"] = draft
            q["audit_feedback"] = "Verified"
            log_event(job_id, "auditor", "completed", q_id=q_id, detail={"status": "pass"})
            break

        feedback = f"Invalid or missing citations: {bad_ids or 'none provided'}. Only use exact IDs from context."
        q["retry_count"] = attempt + 1
        q["audit_feedback"] = feedback
        log_event(job_id, "auditor", "retried", q_id=q_id, detail={"feedback": feedback})

    if q["audit_status"] != "pass":
        q["audit_status"] = "escalate"
        try:
            tkt = await _with_breaker(
                ticketing_breaker,
                _call_mcp_tool,
                settings.ticketing_mcp_url,
                "ticketing",
                "create_review_ticket",
                {"job_id": job_id, "q_id": q_id, "question": q["text"], "draft_answer": q.get("draft_answer", ""), "reason": "AUDIT_FAIL"},
            )
            q["ticket_id"] = tkt["ticket_id"] if isinstance(tkt, dict) else None
        except Exception as e:
            degraded.append("ticketing_mcp")
            log_event(job_id, "mcp_operator", "failed", q_id=q_id, detail={"server": "ticketing_mcp", "error": str(e)})
        log_event(job_id, "hitl", "escalated", q_id=q_id, detail={"reason": "AUDIT_FAIL", "ticket_id": q.get("ticket_id")})

    upsert_question(job_id, q)
    return {"completed_answers": [q], "degraded_services": degraded}


def assembler_node(state: dict) -> dict:
    docx_path, json_path = export_bid_report(
        state["job_id"], state["customer_id"], state.get("completed_answers", [])
    )
    log_event(state["job_id"], "assembler", "completed")
    return {"final_report_path": docx_path, "audit_log_path": json_path}