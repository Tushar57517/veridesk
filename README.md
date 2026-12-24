# VeriDesk

Enterprise RFP compliance and proposal generation pipeline built with LangGraph, FastAPI, Celery, PostgreSQL (`pgvector`), Redis, and FastMCP.

## Overview
VeriDesk automates answering complex B2B Request for Proposal (RFP) questionnaires by combining hybrid retrieval over internal knowledge base documents, tool-augmented drafting via Model Context Protocol (MCP) servers, deterministic citation auditing, and durable human-in-the-loop (HITL) review workflows.

## Key Features
- **Hybrid RAG Pipeline:** Combines dense vector search (`pgvector`) and sparse full-text search (`tsvector`) using Reciprocal Rank Fusion (RRF), followed by cross-encoder reranking (`ms-marco-MiniLM-L-6-v2` with sigmoid score normalization).
- **Agentic Orchestration:** Multi-stage LangGraph workflow (`ingest`, `deconstructor`, `process_question`, `assembler`) backed by `AsyncPostgresSaver` for durable pause/resume HITL checkpoints.
- **MCP Tool Integration:** Modular FastMCP servers providing structured access to CRM, pricing, and ticketing workflows.
- **Async Execution & Resilience:** FastAPI backend with SSE progress streaming, Celery background workers, concurrency caps, and DOCX/JSON proposal export.
- **Citation Auditing:** Deterministic verification linking drafted claims back to retrieved source chunks.
- **Observability:** Local Langfuse tracing wired into graph execution for end-to-end waterfall visibility.

## Architecture & Project Structure
```text
app/
├── api/            # FastAPI routes, job lifecycle, and SSE streaming
├── db/             # PostgreSQL schema, connections, and repositories
├── graph/          # LangGraph state, nodes, and pipeline builder
├── rag/            # Chunker, embedder, and hybrid retriever
├── utils/          # DOCX parser/exporter and resilience helpers
└── workers/        # Celery app and async KB/RFP task workers
mcp_servers/        # FastMCP servers (CRM, pricing, ticketing)
evals/              # Golden dataset validator and retrieval evaluation scripts
scripts/            # Database initialization and seed scripts
tests/              # Unit tests
ui/                 # Streamlit interface
```

## Quick Start

1. **Configure environment variables:**
   ```bash
   cp .env.example .env
   ```

2. **Start the containerized stack:**
   ```bash
   docker compose up -d
   ```

3. **Initialize and seed the database:**
   ```bash
   docker compose exec api uv run python scripts/init_db.py
   docker compose exec api uv run python scripts/seed_data.py
   ```

4. **Validate the eval dataset and run retrieval evaluation:**
   ```bash
   docker compose exec api uv run python evals/validate_eval_dataset.py
   docker compose exec api uv run python evals/eval_retrieval.py
   ```

## Local Development
- Python dependencies are managed with `uv` (`pyproject.toml` / `uv.lock`).
- Backing services (PostgreSQL, Redis, API, workers, Langfuse) run via Docker Compose.
- Update `.env` locally for API keys and runtime configuration; never commit `.env` to version control.