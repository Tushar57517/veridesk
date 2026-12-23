import os
import uuid
import psycopg
from psycopg.rows import dict_row
from fastmcp import FastMCP

DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://veridesk:veridesk@localhost:5432/veridesk")
mcp = FastMCP("pricing-mcp")


def _conn():
    return psycopg.connect(DATABASE_URL, row_factory=dict_row)


@mcp.tool()
def get_sku_catalog() -> list[dict]:
    """Return all active SKU products and their base/minimum unit prices."""
    with _conn() as conn:
        return conn.execute(
            "SELECT sku_id, name, category, description, base_unit_price::float, min_margin_price::float FROM sku_catalog WHERE active = TRUE"
        ).fetchall()


@mcp.tool()
def check_discount_policy(customer_tier: str, industry: str, seats: int) -> dict:
    """Look up the maximum approved discount percentage for a customer profile."""
    with _conn() as conn:
        row = conn.execute(
            """
            SELECT max_discount_pct::float, requires_approval
            FROM discount_rules
            WHERE customer_tier = %s AND (industry = %s OR industry = 'ALL') AND min_seats <= %s
            ORDER BY min_seats DESC, CASE WHEN industry = %s THEN 0 ELSE 1 END
            LIMIT 1
            """,
            (customer_tier, industry, seats, industry),
        ).fetchone()
    return row or {"max_discount_pct": 0.0, "requires_approval": True}


@mcp.tool()
def calculate_quote(
    job_id: str,
    sku_id: str,
    seats: int,
    customer_tier: str,
    industry: str,
    term_months: int = 12,
) -> dict:
    """Calculate an approved quote for the given term, log it to Postgres, and return the quote_id."""
    policy = check_discount_policy(customer_tier, industry, seats)
    discount_pct = policy["max_discount_pct"]
    with _conn() as conn:
        sku = conn.execute(
            "SELECT sku_id, name, base_unit_price::float, min_margin_price::float FROM sku_catalog WHERE sku_id = %s",
            (sku_id,),
        ).fetchone()
        if not sku:
            return {"error": f"SKU {sku_id} not found"}

        unit_price = round(sku["base_unit_price"] * (1 - discount_pct / 100.0), 2)
        annual_total = round(unit_price * seats, 2)
        contract_total = round(annual_total * (term_months / 12.0), 2)
        margin_ok = unit_price >= sku["min_margin_price"]
        quote_id = f"quote_{uuid.uuid4().hex[:6]}"

        conn.execute(
            """
            INSERT INTO quotes (quote_id, job_id, sku_id, seats, customer_tier, industry, applied_discount_pct, unit_price, annual_total, margin_floor_ok)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (quote_id, job_id, sku_id, seats, customer_tier, industry, discount_pct, unit_price, annual_total, margin_ok),
        )
        conn.commit()
    return {
        "quote_id": quote_id,
        "sku_id": sku_id,
        "sku_name": sku["name"],
        "seats": seats,
        "term_months": term_months,
        "applied_discount_pct": discount_pct,
        "unit_price": unit_price,
        "annual_total": annual_total,
        "contract_total": contract_total,
        "margin_floor_ok": margin_ok,
        "requires_approval": policy["requires_approval"] or not margin_ok,
    }


if __name__ == "__main__":
    mcp.run(transport="streamable-http", host="0.0.0.0", port=8001)