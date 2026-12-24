from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from faker import Faker
from app.db.connection import get_conn

fake = Faker()
Faker.seed(42)


def main():
    with get_conn() as conn:
        # ------------------------------------------------------------------
        # 1. SKU Catalog (6 SKUs matching CloudVault AI KB + RFP hints)
        # ------------------------------------------------------------------
        skus = [
            (
                "ENT-CORE",
                "Enterprise Core",
                "platform",
                "Full workflow automation, document compliance engine, SSO, RBAC, and dedicated CSM",
                120.00,
                85.00,
            ),
            (
                "STD-PRO",
                "Standard Pro",
                "platform",
                "Core workflow automation and compliance engine for mid-market teams",
                65.00,
                45.00,
            ),
            (
                "ANL-ADDON",
                "Analytics Add-on",
                "addon",
                "Advanced compliance analytics, reporting dashboards, and webhook telemetry",
                35.00,
                22.00,
            ),
            (
                "SEC-ADDON",
                "Zero-Trust Compliance Pack",
                "compliance",
                "CMK, HIPAA BAA controls, extended audit logs, and dedicated VPC add-on",
                45.00,
                30.00,
            ),
            (
                "API-SCALE",
                "High-Volume API Pack",
                "integration",
                "Expanded REST API rate limits and priority webhook throughput",
                25.00,
                15.00,
            ),
            (
                "IMP-ENT",
                "Enterprise Onboarding Package",
                "services",
                "Guided 6-8 week implementation, SSO/SCIM setup, and admin certification",
                5000.00,
                3500.00,
            ),
        ]
        for s in skus:
            conn.execute(
                """
                INSERT INTO sku_catalog (sku_id, name, category, description, base_unit_price, min_margin_price, active)
                VALUES (%s, %s, %s, %s, %s, %s, TRUE)
                ON CONFLICT (sku_id) DO UPDATE SET
                    name = EXCLUDED.name,
                    category = EXCLUDED.category,
                    description = EXCLUDED.description,
                    base_unit_price = EXCLUDED.base_unit_price,
                    min_margin_price = EXCLUDED.min_margin_price,
                    active = TRUE
                """,
                s,
            )

        # ------------------------------------------------------------------
        # 2. Discount Rules (aligned with pricing_policy.docx >20% VP rule)
        # ------------------------------------------------------------------
        rules = [
            # Enterprise tier rules
            ("Enterprise", "FinTech", 250, 15.00, False),
            ("Enterprise", "FinTech", 500, 20.00, False),
            ("Enterprise", "Healthcare", 200, 18.00, False),
            ("Enterprise", "Healthcare", 400, 20.00, False),
            ("Enterprise", "SaaS", 100, 15.00, False),
            ("Enterprise", "SaaS", 250, 20.00, False),
            ("Enterprise", "Retail", 500, 20.00, False),
            ("Enterprise", "Retail", 2000, 30.00, True),  # triggers VP approval on 5000-seat RFP
            ("Enterprise", "ALL", 100, 12.00, False),
            ("Enterprise", "ALL", 1000, 25.00, True),
            # Standard tier rules
            ("Standard", "Healthcare", 50, 5.00, False),
            ("Standard", "SaaS", 50, 5.00, False),
            ("Standard", "Retail", 1, 5.00, False),
            ("Standard", "ALL", 1, 5.00, True),
        ]
        conn.execute("DELETE FROM discount_rules")
        for r in rules:
            conn.execute(
                """
                INSERT INTO discount_rules (customer_tier, industry, min_seats, max_discount_pct, requires_approval)
                VALUES (%s, %s, %s, %s, %s)
                """,
                r,
            )

        # ------------------------------------------------------------------
        # 3. Accounts (8 exact RFP buyers + 12 Faker background accounts)
        # ------------------------------------------------------------------
        rfp_accounts = [
            ("cust_rfp_01", "Nordbank Digital AG", "FinTech", "EU", 2400, "Enterprise"),
            ("cust_rfp_02", "ClearPath Community Clinics", "Healthcare", "US", 320, "Standard"),
            ("cust_rfp_03", "Kestrel Cloud Systems Pte. Ltd.", "SaaS", "APAC", 680, "Enterprise"),
            ("cust_rfp_04", "Summit Retail Group Inc.", "Retail", "US", 18500, "Enterprise"),
            ("cust_rfp_05", "Meridian Defense Logistics", "SaaS", "US", 210, "Standard"),
            ("cust_rfp_06", "Veridian Private Bank AG", "FinTech", "EU", 1450, "Enterprise"),
            ("cust_rfp_07", "Harborview Outfitters", "Retail", "US", 180, "Standard"),
            ("cust_rfp_08", "Helios Diagnostics GmbH", "Healthcare", "EU", 1200, "Enterprise"),
        ]

        residency_map = {
            "EU": "eu-central-1",
            "US": "us-east-1",
            "APAC": "ap-southeast-1",
        }

        for acc in rfp_accounts:
            conn.execute(
                """
                INSERT INTO accounts (customer_id, company_name, industry, region, employee_count, tier)
                VALUES (%s, %s, %s, %s, %s, %s)
                ON CONFLICT (customer_id) DO UPDATE SET
                    company_name = EXCLUDED.company_name,
                    industry = EXCLUDED.industry,
                    region = EXCLUDED.region,
                    employee_count = EXCLUDED.employee_count,
                    tier = EXCLUDED.tier
                """,
                acc,
            )

        # 12 background accounts for realistic CRM distribution
        industries = ["FinTech", "Healthcare", "SaaS", "Retail"]
        regions = ["US", "EU", "APAC"]
        for i in range(1, 13):
            cid = f"cust_{i:03d}"
            ind = industries[(i - 1) % len(industries)]
            reg = regions[(i - 1) % len(regions)]
            tier = "Enterprise" if i % 2 == 0 else "Standard"
            conn.execute(
                """
                INSERT INTO accounts (customer_id, company_name, industry, region, employee_count, tier)
                VALUES (%s, %s, %s, %s, %s, %s)
                ON CONFLICT (customer_id) DO NOTHING
                """,
                (cid, fake.company(), ind, reg, fake.random_int(120, 8000), tier),
            )

        # ------------------------------------------------------------------
        # 4. Active Contracts (for existing Enterprise/Standard accounts)
        # ------------------------------------------------------------------
        # Seed contracts for select RFP accounts + 8 background accounts
        contracts = [
            ("ctr_rfp_01", "cust_rfp_01", True, 99.950, "12_months_fees", "eu-central-1"),
            ("ctr_rfp_04", "cust_rfp_04", True, 99.950, "12_months_fees", "us-east-1"),
            ("ctr_rfp_06", "cust_rfp_06", True, 99.950, "12_months_fees", "eu-central-1"),
            ("ctr_rfp_08", "cust_rfp_08", True, 99.950, "12_months_fees", "eu-central-1"),
        ]
        for ctr_id, cid, msa, sla, cap, residency in contracts:
            conn.execute(
                """
                INSERT INTO active_contracts (contract_id, customer_id, msa_signed, sla_uptime_pct, liability_cap, data_residency, renewal_date)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (contract_id) DO UPDATE SET
                    msa_signed = EXCLUDED.msa_signed,
                    sla_uptime_pct = EXCLUDED.sla_uptime_pct,
                    liability_cap = EXCLUDED.liability_cap,
                    data_residency = EXCLUDED.data_residency
                """,
                (ctr_id, cid, msa, sla, cap, residency, fake.date_between(start_date="+45d", end_date="+365d")),
            )

        for i in range(1, 9):
            cid = f"cust_{i:03d}"
            reg = regions[(i - 1) % len(regions)]
            sla = 99.950 if i % 2 == 0 else 99.900
            conn.execute(
                """
                INSERT INTO active_contracts (contract_id, customer_id, msa_signed, sla_uptime_pct, liability_cap, data_residency, renewal_date)
                VALUES (%s, %s, TRUE, %s, '12_months_fees', %s, %s)
                ON CONFLICT (contract_id) DO NOTHING
                """,
                (f"ctr_{i:03d}", cid, sla, residency_map[reg], fake.date_between(start_date="+30d", end_date="+365d")),
            )

        # ------------------------------------------------------------------
        # 5. Past RFP Outcomes (20 realistic won/lost deals)
        # ------------------------------------------------------------------
        objections = [
            "Requested air-gapped on-premises hardware deployment",
            "Required FedRAMP High authorization",
            "Requested 10x annual contract value liability cap",
            "Budget constraints on multi-year upfront billing",
            "Needed custom legacy mainframe connector",
            "Smooth SOC 2 Type II and EU residency verification",
            "Strong volume discount within margin floor",
            "Fast 2-week Standard onboarding timeline",
        ]
        for i in range(1, 21):
            ind = industries[(i - 1) % len(industries)]
            outcome = "won" if i % 3 != 0 else "lost"
            deal_size = fake.random_int(35000, 480000)
            objection = objections[(i - 1) % len(objections)]
            conn.execute(
                """
                INSERT INTO past_rfp_outcomes (rfp_id, industry, outcome, deal_size, key_objection, closed_at)
                VALUES (%s, %s, %s, %s, %s, %s)
                ON CONFLICT (rfp_id) DO NOTHING
                """,
                (
                    f"past_rfp_{i:03d}",
                    ind,
                    outcome,
                    deal_size,
                    objection,
                    fake.date_between(start_date="-300d", end_date="-10d"),
                ),
            )

        conn.commit()
    print(
        "Seeded 6 SKUs, 14 discount rules, 20 accounts (8 RFP + 12 Faker), "
        "12 active contracts, and 20 past RFP outcomes."
    )


if __name__ == "__main__":
    main()