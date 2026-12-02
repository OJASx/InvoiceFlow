# InvoiceFlow

Invoice processing from PDF to a reasoned decision: extract with Gemini, verify, match vendor
and purchase order, apply accounts-payable rules, then approve, send to a human, or reject.
Every step streams live and is recorded in a tamper-evident audit trail.

- `backend/`  FastAPI + Postgres (Supabase) + Gemini
- `frontend/` React + Vite

## Run locally
    cd backend && uv sync && uv run uvicorn app.main:app --reload
    cd frontend && npm install && cp .env.example .env.local && npm run dev

## Database setup (Supabase SQL editor, in order)
    backend/sql/001_schema.sql
    backend/sql/002_security.sql
    backend/sql/003_partial_approval.sql
    alter role invoiceflow_app with password '<hex>';
Then `uv run python -m scripts.seed`.
