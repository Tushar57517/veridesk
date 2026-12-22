from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from faker import Faker
from app.db.connection import get_conn

fake = Faker()
Faker.seed(42)


def main():
    with get_conn() as conn:
        # Pricing SKUs
        skus = [
            ("ENT-CORE", "VeriDesk Enterprise Core", "platform", "Core automation platform per seat/year", 120.00, 85.00),
            ("SEC-ADDON", "Zero-Trust Compliance Pack", "compliance", "HIPAA/GDPR/SOC2 audit controls", 45.00, 30.00),
        ]
        for s in skus:
            conn.execute(
                """
                INSERT INTO sku_catalog (sku_id, name, category, description, base_unit_price, min_margin_price)
                VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (sku_id) DO NOTHING
                """,
                s,
            )

        rules = [
            ("Enterprise", "Healthcare", 50, 20.0, False),
            ("Enterprise", "ALL", 100, 15.0, False),
            ("Standard", "ALL", 1, 5.0, True),
        ]
        conn.execute("DELETE FROM discount_rules")
        for r in rules:
            conn.execute(
                "INSERT INTO discount_rules (customer_tier, industry, min_seats, max_discount_pct, requires_approval) VALUES (%s, %s, %s, %s, %s)",
                r,
            )

        # Fake CRM accounts
        industries = ["Healthcare", "FinTech", "SaaS", "Manufacturing"]
        regions = ["US", "EU", "India"]
        for i in range(5):
            cid = f"cust_{i+1:03d}"
            tier = "Enterprise" if i % 2 == 0 else "Standard"
            conn.execute(
                """
                INSERT INTO accounts (customer_id, company_name, industry, region, employee_count, tier)
                VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (customer_id) DO NOTHING
                """,
                (cid, fake.company(), industries[i % len(industries)], regions[i % len(regions)], fake.random_int(100, 5000), tier),
            )
            conn.execute(
                """
                INSERT INTO active_contracts (contract_id, customer_id, msa_signed, sla_uptime_pct, liability_cap, data_residency, renewal_date)
                VALUES (%s, %s, TRUE, 99.950, '12_months_fees', %s, %s) ON CONFLICT (contract_id) DO NOTHING
                """,
                (f"ctr_{i+1:03d}", cid, "eu-central-1" if regions[i % len(regions)] == "EU" else "us-east-1", fake.date_between(start_date="+30d", end_date="+365d")),
            )

        for i in range(4):
            conn.execute(
                """
                INSERT INTO past_rfp_outcomes (rfp_id, industry, outcome, deal_size, key_objection, closed_at)
                VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (rfp_id) DO NOTHING
                """,
                (f"rfp_{i+1:03d}", industries[i % len(industries)], "won" if i % 2 == 0 else "lost", fake.random_int(40000, 250000), fake.sentence(nb_words=6), fake.date_between(start_date="-180d", end_date="-10d")),
            )

        conn.commit()
    print("Seeded pricing and CRM tables with Faker data.")


if __name__ == "__main__":
    main()