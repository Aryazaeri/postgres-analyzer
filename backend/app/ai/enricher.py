"""AI enrichment layer — entirely optional.

If ANTHROPIC_API_KEY is unset, every function degrades gracefully: the
deterministic pipeline (EXPLAIN, parsing, flagging, verification) works
without it. The AI only adds diagnosis text and a suggested rewrite.
"""
import json
import os

OPTIMIZER_SYSTEM = """You are a PostgreSQL query optimization expert.
You receive a SQL query, its parsed EXPLAIN ANALYZE plan (flagged nodes
included), and schema hints. Respond ONLY with JSON, no markdown fences:
{
  "diagnosis": "plain-English explanation of the main bottleneck(s)",
  "rewritten_query": "an equivalent but faster SQL query, or null if no rewrite helps",
  "suggested_indexes": ["CREATE INDEX ...", ...],
  "reasoning": "why the rewrite/indexes help"
}
The rewritten query MUST return identical results. Prefer index suggestions
over exotic rewrites. If the query is already optimal, say so and return
null for rewritten_query."""


def ai_available() -> bool:
    return bool(os.environ.get("ANTHROPIC_API_KEY"))


async def suggest_optimization(
    query: str, parsed_plan_json: dict, schema_hints: str
) -> dict | None:
    """Ask Claude for a diagnosis + rewrite. Returns None if AI is unavailable."""
    if not ai_available():
        return None

    # Imported lazily so the package isn't required when AI is off.
    import anthropic

    client = anthropic.AsyncAnthropic()
    msg = await client.messages.create(
        model=os.environ.get("AI_MODEL", "claude-sonnet-4-5"),
        max_tokens=2000,
        system=OPTIMIZER_SYSTEM,
        messages=[
            {
                "role": "user",
                "content": (
                    f"Query:\n{query}\n\n"
                    f"Parsed plan:\n{json.dumps(parsed_plan_json, default=str)[:8000]}\n\n"
                    f"Schema hints:\n{schema_hints[:4000]}"
                ),
            }
        ],
    )
    text = "".join(b.text for b in msg.content if b.type == "text")
    text = text.strip().removeprefix("```json").removeprefix("```").removesuffix("```")
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return {"diagnosis": text, "rewritten_query": None, "suggested_indexes": [], "reasoning": ""}
