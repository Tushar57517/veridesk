CREATE EXTENSION IF NOT EXISTS vector;

-- ============================================================================
-- 1. pricing-mcp
-- ============================================================================
CREATE TABLE IF NOT EXISTS sku_catalog (
    sku_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    category TEXT NOT NULL,
    description TEXT,
    base_unit_price NUMERIC(10, 2) NOT NULL,
    min_margin_price NUMERIC(10, 2) NOT NULL,
    active BOOLEAN DEFAULT TRUE,
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS discount_rules (
    rule_id SERIAL PRIMARY KEY,
    customer_tier TEXT NOT NULL,
    industry TEXT NOT NULL,
    min_seats INT NOT NULL,
    max_discount_pct NUMERIC(5, 2) NOT NULL,
    requires_approval BOOLEAN DEFAULT FALSE
);

CREATE TABLE IF NOT EXISTS quotes (
    quote_id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL,
    sku_id TEXT REFERENCES sku_catalog(sku_id),
    seats INT NOT NULL,
    customer_tier TEXT NOT NULL,
    industry TEXT NOT NULL,
    applied_discount_pct NUMERIC(5, 2) NOT NULL,
    unit_price NUMERIC(10, 2) NOT NULL,
    annual_total NUMERIC(12, 2) NOT NULL,
    margin_floor_ok BOOLEAN NOT NULL,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

-- ============================================================================
-- 2. crm-mcp
-- ============================================================================
CREATE TABLE IF NOT EXISTS accounts (
    customer_id TEXT PRIMARY KEY,
    company_name TEXT NOT NULL,
    industry TEXT NOT NULL,
    region TEXT NOT NULL,
    employee_count INT,
    tier TEXT NOT NULL CHECK (tier IN ('Standard', 'Enterprise')),
    created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS active_contracts (
    contract_id TEXT PRIMARY KEY,
    customer_id TEXT REFERENCES accounts(customer_id) ON DELETE CASCADE,
    msa_signed BOOLEAN DEFAULT FALSE,
    sla_uptime_pct NUMERIC(5, 3),
    liability_cap TEXT,
    data_residency TEXT,
    renewal_date DATE
);

CREATE TABLE IF NOT EXISTS past_rfp_outcomes (
    rfp_id TEXT PRIMARY KEY,
    industry TEXT NOT NULL,
    outcome TEXT NOT NULL CHECK (outcome IN ('won', 'lost')),
    deal_size NUMERIC(12, 2),
    key_objection TEXT,
    closed_at DATE
);

-- ============================================================================
-- 3. ticketing-mcp
-- ============================================================================
CREATE TABLE IF NOT EXISTS review_tickets (
    ticket_id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL,
    q_id TEXT NOT NULL,
    question TEXT NOT NULL,
    draft_answer TEXT,
    reason TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'OPEN' CHECK (status IN ('OPEN', 'RESOLVED', 'REJECTED')),
    final_answer TEXT,
    reviewer_note TEXT,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    resolved_at TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_review_tickets_job_status ON review_tickets(job_id, status);

-- ============================================================================
-- 4. RAG Knowledge Base
-- ============================================================================
CREATE TABLE IF NOT EXISTS kb_documents (
    doc_id TEXT PRIMARY KEY,
    filename TEXT NOT NULL,
    doc_type TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    version INT DEFAULT 1,
    status TEXT NOT NULL DEFAULT 'INDEXING'
        CHECK (status IN ('INDEXING', 'INDEXED', 'FAILED')),
    error_message TEXT,
    embedding_model TEXT NOT NULL DEFAULT 'BAAI/bge-small-en-v1.5',
    embedding_dim INT NOT NULL DEFAULT 384,
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_kb_documents_status ON kb_documents(status);

CREATE TABLE IF NOT EXISTS kb_chunks (
    chunk_id TEXT PRIMARY KEY,
    doc_id TEXT REFERENCES kb_documents(doc_id) ON DELETE CASCADE,
    section_path TEXT,
    content TEXT NOT NULL,
    embedding vector(384),
    search_tsv tsvector GENERATED ALWAYS AS (to_tsvector('english', content)) STORED
);

CREATE INDEX IF NOT EXISTS idx_kb_chunks_embedding ON kb_chunks USING hnsw (embedding vector_cosine_ops);
CREATE INDEX IF NOT EXISTS idx_kb_chunks_tsv ON kb_chunks USING gin (search_tsv);

-- ============================================================================
-- 5. Core System Tables
-- ============================================================================
CREATE TABLE IF NOT EXISTS rfp_jobs (
    job_id TEXT PRIMARY KEY,
    customer_id TEXT REFERENCES accounts(customer_id),
    filename TEXT NOT NULL,
    raw_doc_path TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'PENDING'
        CHECK (status IN ('PENDING', 'QUEUED', 'RUNNING', 'PAUSED_HITL', 'COMPLETED', 'FAILED')),
    degraded_services TEXT[] DEFAULT '{}',
    final_report_path TEXT,
    audit_log_path TEXT,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW(),
    completed_at TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS rfp_questions (
    q_id TEXT NOT NULL,
    job_id TEXT REFERENCES rfp_jobs(job_id) ON DELETE CASCADE,
    question_text TEXT NOT NULL,
    category TEXT NOT NULL
        CHECK (category IN ('technical', 'security', 'pricing', 'legal', 'hybrid')),
    draft_answer TEXT,
    final_answer TEXT,
    citations TEXT[] DEFAULT '{}',
    audit_status TEXT NOT NULL DEFAULT 'pending'
        CHECK (audit_status IN ('pending', 'pass', 'retry', 'escalate', 'human_approved')),
    audit_feedback TEXT,
    retry_count INT DEFAULT 0,
    ticket_id TEXT REFERENCES review_tickets(ticket_id),
    updated_at TIMESTAMPTZ DEFAULT NOW(),
    PRIMARY KEY (job_id, q_id)
);

CREATE TABLE IF NOT EXISTS job_events (
    event_id BIGSERIAL PRIMARY KEY,
    job_id TEXT REFERENCES rfp_jobs(job_id) ON DELETE CASCADE,
    q_id TEXT,
    node_name TEXT NOT NULL,
    status TEXT NOT NULL,
    latency_ms INT,
    detail JSONB,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_rfp_questions_job_status ON rfp_questions(job_id, audit_status);
CREATE INDEX IF NOT EXISTS idx_job_events_job_id ON job_events(job_id, created_at);