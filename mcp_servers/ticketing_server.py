import os
import uuid
import psycopg
from psycopg.rows import dict_row
from fastmcp import FastMCP

DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://veridesk:veridesk@localhost:5432/veridesk")
mcp = FastMCP("ticketing-mcp")


def _conn():
    return psycopg.connect(DATABASE_URL, row_factory=dict_row)


@mcp.tool()
def create_review_ticket(job_id: str, q_id: str, question: str, draft_answer: str, reason: str) -> dict:
    """Create a Human-in-the-Loop review ticket for a flagged RFP question."""
    ticket_id = f"tkt_{uuid.uuid4().hex[:6]}"
    with _conn() as conn:
        conn.execute(
            """
            INSERT INTO review_tickets (ticket_id, job_id, q_id, question, draft_answer, reason, status)
            VALUES (%s, %s, %s, %s, %s, %s, 'OPEN')
            """,
            (ticket_id, job_id, q_id, question, draft_answer, reason),
        )
        conn.commit()
    return {"ticket_id": ticket_id, "status": "OPEN"}


@mcp.tool()
def get_ticket_status(ticket_id: str) -> dict:
    """Fetch the current status and resolution of a review ticket."""
    with _conn() as conn:
        row = conn.execute("SELECT * FROM review_tickets WHERE ticket_id = %s", (ticket_id,)).fetchone()
    return row or {"error": f"Ticket {ticket_id} not found"}


@mcp.tool()
def resolve_review_ticket(ticket_id: str, final_answer: str, reviewer_note: str = "") -> dict:
    """Mark a review ticket RESOLVED with the human-approved final answer."""
    with _conn() as conn:
        row = conn.execute(
            """
            UPDATE review_tickets
            SET status = 'RESOLVED', final_answer = %s, reviewer_note = %s, resolved_at = NOW()
            WHERE ticket_id = %s
            RETURNING ticket_id, job_id, q_id, status, final_answer
            """,
            (final_answer, reviewer_note, ticket_id),
        ).fetchone()
        conn.commit()
    return row or {"error": f"Ticket {ticket_id} not found"}


if __name__ == "__main__":
    mcp.run(transport="streamable-http", host="0.0.0.0", port=8003)