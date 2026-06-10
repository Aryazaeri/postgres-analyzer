"""Slow Query analyzer (requires pg_stat_statements).

Findings:
- Top queries by total execution time
- Queries with high timing variance (inconsistent performance)
- Queries with low cache hit ratio (heavy disk reads)
"""
from app.analyzers.base import Analyzer
from app.core.models import Finding

STATEMENTS_SQL = """
SELECT
    queryid::text                          AS query_id,
    left(query, 500)                       AS query,
    calls,
    total_exec_time                        AS total_ms,
    mean_exec_time                         AS mean_ms,
    stddev_exec_time                       AS stddev_ms,
    rows,
    shared_blks_hit,
    shared_blks_read
FROM pg_stat_statements
WHERE queryid IS NOT NULL
  AND query NOT ILIKE '%pg_stat_statements%'
  AND query NOT ILIKE 'EXPLAIN%'
ORDER BY total_exec_time DESC
LIMIT 50
"""


def _rows_to_dicts(cur_description, rows) -> list[dict]:
    cols = [d.name for d in cur_description]
    return [dict(zip(cols, r)) for r in rows]


class SlowQueryAnalyzer(Analyzer):
    id = "slow_queries"
    name = "Slow Query Analysis"
    requires = ["pg_stat_statements"]

    TOP_N = 5
    MIN_TOTAL_MS = 100.0          # ignore trivially cheap queries
    VARIANCE_RATIO = 1.0          # stddev >= mean -> inconsistent
    MIN_CALLS_FOR_VARIANCE = 10
    CACHE_HIT_FLOOR = 0.90

    async def collect(self, db) -> dict:
        cur = await db.execute(STATEMENTS_SQL)
        return {"statements": _rows_to_dicts(cur.description, await cur.fetchall())}

    def analyze(self, raw: dict) -> list[Finding]:
        stmts = raw.get("statements", [])
        findings: list[Finding] = []
        findings += self._top_by_total_time(stmts)
        findings += self._high_variance(stmts)
        findings += self._poor_cache(stmts)
        return findings

    # --- checks -------------------------------------------------------------

    def _top_by_total_time(self, stmts: list[dict]) -> list[Finding]:
        out = []
        candidates = [s for s in stmts if (s.get("total_ms") or 0) >= self.MIN_TOTAL_MS]
        for rank, s in enumerate(candidates[: self.TOP_N], start=1):
            out.append(
                Finding(
                    severity="warning" if rank <= 2 else "info",
                    title=f"#{rank} by total time: {s['total_ms']:.0f} ms across {s['calls']:,} calls",
                    description=(
                        f"Mean {s['mean_ms']:.1f} ms/call. "
                        f"Query: {s['query'][:200]}"
                    ),
                    affected_object=f"queryid={s['query_id']}",
                    suggested_fix="Submit this query to the Query Optimizer module.",
                    estimated_impact=f"Up to {s['total_ms']:.0f} ms of cumulative time at stake",
                    raw_data=s,
                )
            )
        return out

    def _high_variance(self, stmts: list[dict]) -> list[Finding]:
        out = []
        for s in stmts:
            mean = s.get("mean_ms") or 0
            stddev = s.get("stddev_ms") or 0
            calls = s.get("calls") or 0
            if (
                calls >= self.MIN_CALLS_FOR_VARIANCE
                and mean > 1.0
                and stddev >= mean * self.VARIANCE_RATIO
            ):
                out.append(
                    Finding(
                        severity="warning",
                        title=f"Inconsistent performance (stddev {stddev:.1f} ms vs mean {mean:.1f} ms)",
                        description=(
                            f"Across {calls:,} calls this query's timing varies wildly — "
                            f"a sign of plan instability, lock contention, or parameter-"
                            f"dependent plans. Query: {s['query'][:200]}"
                        ),
                        affected_object=f"queryid={s['query_id']}",
                        suggested_fix="Check for parameter-sensitive plans; consider extended statistics.",
                        raw_data=s,
                    )
                )
        return out

    def _poor_cache(self, stmts: list[dict]) -> list[Finding]:
        out = []
        for s in stmts:
            hit = s.get("shared_blks_hit") or 0
            read = s.get("shared_blks_read") or 0
            total = hit + read
            if total < 1000:
                continue
            ratio = hit / total
            if ratio < self.CACHE_HIT_FLOOR:
                out.append(
                    Finding(
                        severity="warning",
                        title=f"Heavy disk reads: {ratio:.0%} cache hit ratio",
                        description=(
                            f"This query read {read:,} blocks from disk vs {hit:,} from "
                            f"cache. Query: {s['query'][:200]}"
                        ),
                        affected_object=f"queryid={s['query_id']}",
                        suggested_fix="Add a covering index or increase shared_buffers.",
                        raw_data=s,
                    )
                )
        return out
