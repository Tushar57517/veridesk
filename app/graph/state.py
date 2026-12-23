from typing import Annotated, Any, Literal, TypedDict
import operator
from pydantic import BaseModel, Field


class CitedChunk(BaseModel):
    chunk_id: str
    doc_id: str
    source_doc: str
    section_path: str
    content: str
    score: float


class QuestionItem(BaseModel):
    q_id: str
    text: str
    category: Literal["technical", "security", "pricing", "legal", "hybrid"]
    rag_chunks: list[CitedChunk] = Field(default_factory=list)
    mcp_results: dict[str, Any] = Field(default_factory=dict)
    draft_answer: str = ""
    citations: list[str] = Field(default_factory=list)
    audit_status: Literal["pending", "pass", "retry", "escalate", "human_approved"] = "pending"
    audit_feedback: str = ""
    retry_count: int = 0
    ticket_id: str | None = None
    final_answer: str = ""


class VeriDeskState(TypedDict):
    job_id: str
    customer_id: str
    raw_doc_path: str
    sanitized_text: str
    questions: list[dict]
    commercial_params: dict[str, Any]
    completed_answers: Annotated[list[dict], operator.add]
    degraded_services: Annotated[list[str], operator.add]
    final_report_path: str | None
    audit_log_path: str | None