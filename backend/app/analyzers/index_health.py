"""Index Health analyzer.

Detects:
- Unused indexes (zero scans, not enforcing a constraint)
- Duplicate indexes (identical column definitions on the same table)
- Probable missing indexes (large tables dominated by sequential scans)
"""
from collections import defaultdict

from app.analyzers.base import Analyzer
from app.core.models import Finding

UNUSED_INDEXES_SQL = """
SELECT
    s.schemaname,
    s.relname AS table_name,
    s.indexrelname AS index_name,
    s.idx_scan,
    pg_relation_size(s.indexrelid) AS index_size_bytes,
    pg_size_pretty(pg_relation_size(s.indexrelid)) AS index_size
FROM pg_stat_user_indexes s
JOIN pg_index i ON i.indexrelid = s.indexrelid
WHERE s.idx_scan = 0
  AND NOT i.indisunique
  AND NOT i.indisprimary
ORDER BY pg_relation_size(s.indexrelid) DESC
"""

DUPLICATE_INDEXES_SQL = """
SELECT
    n.nspname AS schemaname,
    t.relname AS table_name,
    c.relname AS index_name,
    pg_get_indexdef(i.indexrelid) AS index_def,
    i.indkey::text AS column_keys,
    pg_relation_size(i.indexrelid) AS index_size_bytes,
    pg_size_pretty(pg_relation_size(i.indexrelid)) AS index_size
FROM pg_index i
JOIN pg_class c ON c.oid = i.indexrelid
JOIN pg_class t ON t.oid = i.indrelid
JOIN pg_namespace n ON n.oid = t.relnamespace
WHERE n.nspname NOT IN ('pg_catalog', 'pg_toast', 'information_schema')
ORDER BY t.relname
"""

SEQ_SCAN_SQL = """
SELECT
    schemaname,
    relname AS table_name,
    seq_scan,
    COALESCE(idx_scan, 0) AS idx_scan,
    n_live_tup,
    pg_size_pretty(pg_relation_size(relid)) AS table_size
FROM pg_stat_user_tables
WHERE n_live_tup > 10000
ORDER BY seq_scan DESC
"""


def _rows_to_dicts(cur_description, rows) -> list[dict]:
    cols = [d.name for d in cur_description]
    return [dict(zip(cols, r)) for r in rows]


class IndexHealthAnalyzer(Analyzer):
    id = "index_health"
    name = "Index Health"
    requires: list[str] = []

    # Tunable thresholds
    SEQ_SCAN_THRESHOLD = 50          # seq scans before we suspect a missing index
    SEQ_TO_IDX_RATIO = 5.0           # seq_scan must dominate idx_scan by this factor
    MIN_ROWS_FOR_MISSING_IDX = 10000

    async def collect(self, db) -> dict:
        raw: dict = {}
        for key, sql in (
            ("unused", UNUSED_INDEXES_SQL),
            ("all_indexes", DUPLICATE_INDEXES_SQL),
            ("seq_scans", SEQ_SCAN_SQL),
        ):
            cur = await db.execute(sql)
            raw[key] = _rows_to_dicts(cur.description, await cur.fetchall())
        return raw

    def analyze(self, raw: dict) -> list[Finding]:
        findings: list[Finding] = []
        findings += self._unused(raw.get("unused", []))
        findings += self._duplicates(raw.get("all_indexes", []))
        findings += self._missing(raw.get("seq_scans", []))
        return findings

    # --- individual checks -------------------------------------------------

    def _unused(self, rows: list[dict]) -> list[Finding]:
        out = []
        for r in rows:
            out.append(
                Finding(
                    severity="warning",
                    title=f"Unused index: {r['index_name']}",
                    description=(
                        f"Index {r['index_name']} on {r['schemaname']}.{r['table_name']} "
                        f"has never been scanned since the last stats reset, but still "
                        f"consumes {r['index_size']} and slows down every write."
                    ),
                    affected_object=f"{r['schemaname']}.{r['table_name']}.{r['index_name']}",
                    suggested_fix=f"DROP INDEX CONCURRENTLY {r['schemaname']}.{r['index_name']};",
                    estimated_impact=f"Reclaim {r['index_size']}, faster writes on {r['table_name']}",
                    raw_data=r,
                )
            )
        return out

    def _duplicates(self, rows: list[dict]) -> list[Finding]:
        groups: dict[tuple, list[dict]] = defaultdict(list)
        for r in rows:
            groups[(r["schemaname"], r["table_name"], r["column_keys"])].append(r)

        out = []
        for (_, table, _), idxs in groups.items():
            if len(idxs) < 2:
                continue
            names = [i["index_name"] for i in idxs]
            # keep the first, suggest dropping the rest
            redundant = idxs[1:]
            total = sum(i["index_size_bytes"] for i in redundant)
            out.append(
                Finding(
                    severity="warning",
                    title=f"Duplicate indexes on {table}: {', '.join(names)}",
                    description=(
                        f"These {len(idxs)} indexes cover the same column set on {table}. "
                        f"Only one is needed."
                    ),
                    affected_object=table,
                    suggested_fix="; ".join(
                        f"DROP INDEX CONCURRENTLY {i['schemaname']}.{i['index_name']}"
                        for i in redundant
                    )
                    + ";",
                    estimated_impact=f"Reclaim ~{total // (1024 * 1024)} MB, faster writes",
                    raw_data={"indexes": idxs},
                )
            )
        return out

    def _missing(self, rows: list[dict]) -> list[Finding]:
        out = []
        for r in rows:
            seq, idx = r["seq_scan"], r["idx_scan"]
            if (
                r["n_live_tup"] >= self.MIN_ROWS_FOR_MISSING_IDX
                and seq >= self.SEQ_SCAN_THRESHOLD
                and (idx == 0 or seq / max(idx, 1) >= self.SEQ_TO_IDX_RATIO)
            ):
                out.append(
                    Finding(
                        severity="critical",
                        title=f"Probable missing index on {r['table_name']}",
                        description=(
                            f"{r['schemaname']}.{r['table_name']} ({r['table_size']}, "
                            f"~{r['n_live_tup']:,} rows) was sequentially scanned "
                            f"{seq:,} times vs {idx:,} index scans. Frequent full-table "
                            f"reads on a table this size usually indicate a missing index."
                        ),
                        affected_object=f"{r['schemaname']}.{r['table_name']}",
                        suggested_fix=(
                            "Inspect frequent WHERE/JOIN columns on this table and add "
                            "an index (use the Query Optimizer module to confirm)."
                        ),
                        estimated_impact="Potentially large read-latency reduction",
                        raw_data=r,
                    )
                )
        return out
