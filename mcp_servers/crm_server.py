import os
import psycopg
from psycopg.rows import dict_row
from fastmcp import FastMCP

DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://veridesk:veridesk@localhost:5432/veridesk")
mcp = FastMCP("crm-mcp")


def _conn():
    return psycopg.connect(DATABASE_URL, row_factory=dict_row)


@mcp.tool()
def get_account_profile(customer_id: str) -> dict:
    """Fetch company profile, industry, region, and tier for a customer_id."""
    with _conn() as conn:
        row = conn.execute(
            "SELECT customer_id, company_name, industry, region, employee_count, tier FROM accounts WHERE customer_id = %s",
            (customer_id,),
        ).fetchone()
    return row or {"error": f"Account {customer_id} not found"}


@mcp.tool()
def get_active_contracts(customer_id: str) -> list[dict]:
    """Fetch active MSA, SLA uptime, liability cap, and data residency terms."""
    with _conn() as conn:
        rows = conn.execute(
            "SELECT contract_id, msa_signed, sla_uptime_pct::float, liability_cap, data_residency, renewal_date::text FROM active_contracts WHERE customer_id = %s",
            (customer_id,),
        ).fetchall()
    return rows


@mcp.tool()
def get_past_rfp_outcomes(industry: str) -> list[dict]:
    """Return past won/lost RFP outcomes and objections in the given industry."""
    with _conn() as conn:
        rows = conn.execute(
            "SELECT rfp_id, industry, outcome, deal_size::float, key_objection, closed_at::text FROM past_rfp_outcomes WHERE industry = %s ORDER BY closed_at DESC LIMIT 5",
            (industry,),
        ).fetchall()
    return rows


if __name__ == "__main__":
    mcp.run(transport="streamable-http", host="0.0.0.0", port=8002)