"""Query Optimizer service — EXPLAIN, parse, (optionally) ask AI, verify.

The verification loop is the differentiator: any suggested rewrite is
re-EXPLAINed against the live database and shown side by side with the
original. We never just claim an improvement — we measure it.

Safety: connections run with default_transaction_read_only=on and a
statement_timeout, so EXPLAIN ANALYZE cannot write and cannot run forever.
Only single SELECT/WITH statements are accepted.
"""
import json
import re

from pydantic import BaseModel

from app.ai import enricher
from app.core.plan import ParsedPlan, parse_explain_json

SELECT_ONLY = re.compile(r"^\s*(SELECT|WITH)\b", re.IGNORECASE)


class OptimizeRequest(BaseModel):
    query: str
    use_ai: bool = True


class PlanRun(BaseModel):
    query: str
    plan: ParsedPlan
    error: str | None = None


class OptimizeResult(BaseModel):
    original: PlanRun
    ai_available: bool
    diagnosis: str | None = None
    suggested_indexes: list[str] = []
    reasoning: str | None = None
    rewrite: PlanRun | None = None
    improvement_pct: float | None = None  # execution time delta, verified


def validate_query(query: str) -> str | None:
    """Return an error message if the query is not a single SELECT, else None."""
    if not SELECT_ONLY.match(query):
        return "Only SELECT/WITH queries are accepted."
    # crude multi-statement guard: any ';' not at the very end
    stripped = query.strip().rstrip(";")
    if ";" in stripped:
        return "Multiple statements are not allowed."
    return None


async def explain(db, query: str) -> PlanRun:
    try:
        cur = await db.execute(
            "EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + query
        )
        row = await cur.fetchone()
        raw = row[0]
        if isinstance(raw, str):
            raw = json.loads(raw)
        return PlanRun(query=query, plan=parse_explain_json(raw))
    except Exception as exc:  # surfaced to the user, not fatal
        return PlanRun(
            query=query,
            plan=ParsedPlan(nodes=[], total_cost=0.0),
            error=str(exc),
        )


async def schema_hints(db, parsed: ParsedPlan) -> str:
    """Collect column/index info for every relation in the plan (for the AI)."""
    relations = sorted({n.relation for n in parsed.nodes if n.relation})
    if not relations:
        return ""
    hints = []
    for rel in relations:
        cur = await db.execute(
            """
            SELECT string_agg(column_name || ' ' || data_type, ', ' ORDER BY ordinal_position)
            FROM information_schema.columns
            WHERE table_name = %s AND table_schema = 'public'
            """,
            (rel,),
        )
        cols = (await cur.fetchone())[0]
        cur = await db.execute(
            "SELECT string_agg(indexdef, '; ') FROM pg_indexes WHERE tablename = %s",
            (rel,),
        )
        idxs = (await cur.fetchone())[0]
        hints.append(f"Table {rel}: columns({cols}). Indexes: {idxs or 'none'}.")
    return "\n".join(hints)


async def optimize(db, req: OptimizeRequest) -> OptimizeResult:
    err = validate_query(req.query)
    if err:
        return OptimizeResult(
            original=PlanRun(
                query=req.query, plan=ParsedPlan(nodes=[], total_cost=0.0), error=err
            ),
            ai_available=enricher.ai_available(),
        )

    original = await explain(db, req.query)
    result = OptimizeResult(original=original, ai_available=enricher.ai_available())

    if original.error or not req.use_ai or not enricher.ai_available():
        return result

    hints = await schema_hints(db, original.plan)
    suggestion = await enricher.suggest_optimization(
        req.query, original.plan.model_dump(), hints
    )
    if not suggestion:
        return result

    result.diagnosis = suggestion.get("diagnosis")
    result.suggested_indexes = suggestion.get("suggested_indexes") or []
    result.reasoning = suggestion.get("reasoning")

    rewritten = suggestion.get("rewritten_query")
    if rewritten and validate_query(rewritten) is None:
        # THE VERIFICATION LOOP: measure the rewrite, don't trust it.
        rewrite_run = await explain(db, rewritten)
        result.rewrite = rewrite_run
        before = original.plan.execution_time_ms
        after = rewrite_run.plan.execution_time_ms
        if before and after and not rewrite_run.error:
            result.improvement_pct = (before - after) / before * 100
    return result
