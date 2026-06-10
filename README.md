# Postgres Analyzer

A web-based PostgreSQL health analyzer — like Lighthouse for your database.
Modular plugin architecture: every analyzer is one self-contained file that
emits standardized findings.

## Quick start

```bash
docker compose up --build
```

Then:

```bash
curl http://localhost:8000/health
curl http://localhost:8000/analyzers
curl -X POST http://localhost:8000/analyzers/index_health/run | python3 -m json.tool
curl -X POST http://localhost:8000/scan | python3 -m json.tool

# Query optimizer (works without an API key; AI rewrite needs ANTHROPIC_API_KEY)
curl -X POST http://localhost:8000/optimize \
  -H 'Content-Type: application/json' \
  -d '{"query": "SELECT * FROM order_items WHERE order_id = 4200"}' | python3 -m json.tool
```

Interactive API docs: http://localhost:8000/docs

The demo database is deliberately seeded with problems (duplicate indexes,
an unused index, a large table with no index on its join column), so the
index health analyzer immediately returns real findings.

## Run tests (no database needed)

```bash
cd backend
pip install -e ".[dev]"
pytest
```

The `analyze()` step of every analyzer is a pure function over raw data,
so it's unit-tested with fixtures — no Postgres or API key required.

## Architecture

- `backend/app/core/` — connection pool (read-only enforced), registry, Finding model
- `backend/app/analyzers/` — one file per analyzer, auto-discovered at startup
- `demo/init.sql` — seeded e-commerce schema with intentional issues

Read-only safety: every pooled connection sets
`default_transaction_read_only=on` and `statement_timeout=15s`.

## Status / roadmap

- [x] Stage 1: core, registry, index health analyzer, Docker demo, tests
- [x] Stage 2: overview dashboard + slow query analyzer (pg_stat_statements)
- [x] Stage 3: query optimizer with EXPLAIN verification loop + AI
- [ ] Stage 4: schema explorer (react-flow ER diagram)
- [ ] Stage 5: bloat & vacuum health
- [ ] Stage 6: AI summary report + PDF export
