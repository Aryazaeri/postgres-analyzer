"""Overview Dashboard analyzer.

Surfaces database-level health metrics from pg_stat_database, pg_stat_activity
and connection settings: cache hit ratio, connection usage, transaction
throughput, dead tuple accumulation, database size.
"""
from app.analyzers.base import Analyzer
from app.core.models import Finding

DB_STATS_SQL = """
SELECT
    d.datname,
    pg_database_size(d.datname)                       AS db_size_bytes,
    pg_size_pretty(pg_database_size(d.datname))       AS db_size,
    s.blks_hit,
    s.blks_read,
    CASE WHEN s.blks_hit + s.blks_read = 0 THEN 1.0
         ELSE s.blks_hit::float / (s.blks_hit + s.blks_read)
    END                                               AS cache_hit_ratio,
    s.xact_commit,
    s.xact_rollback,
    s.deadlocks,
    s.temp_files,
    pg_size_pretty(s.temp_bytes)                      AS temp_size
FROM pg_database d
JOIN pg_stat_database s ON s.datname = d.datname
WHERE d.datname = current_database()
"""

CONNECTIONS_SQL = """
SELECT
    (SELECT setting::int FROM pg_settings WHERE name = 'max_connections') AS max_connections,
    count(*)                                          AS total,
    count(*) FILTER (WHERE state = 'active')          AS active,
    count(*) FILTER (WHERE state = 'idle')            AS idle,
    count(*) FILTER (WHERE state = 'idle in transaction') AS idle_in_tx,
    count(*) FILTER (WHERE wait_event_type = 'Lock')  AS waiting_on_locks
FROM pg_stat_activity
WHERE backend_type = 'client backend'
"""

DEAD_TUPLES_SQL = """
SELECT
    sum(n_dead_tup)                                   AS total_dead_tuples,
    sum(n_live_tup)                                   AS total_live_tuples
FROM pg_stat_user_tables
"""


def _row_to_dict(cur_description, row) -> dict:
    if row is None:
        return {}
    cols = [d.name for d in cur_description]
    return dict(zip(cols, row))


class OverviewAnalyzer(Analyzer):
    id = "overview"
    name = "Overview Dashboard"
    requires: list[str] = []

    # Thresholds
    CACHE_HIT_WARNING = 0.99
    CACHE_HIT_CRITICAL = 0.90
    CONN_USAGE_WARNING = 0.70
    CONN_USAGE_CRITICAL = 0.90
    DEAD_RATIO_WARNING = 0.10
    IDLE_IN_TX_WARNING = 5

    async def collect(self, db) -> dict:
        raw: dict = {}
        for key, sql in (
            ("db", DB_STATS_SQL),
            ("connections", CONNECTIONS_SQL),
            ("tuples", DEAD_TUPLES_SQL),
        ):
            cur = await db.execute(sql)
            raw[key] = _row_to_dict(cur.description, await cur.fetchone())
        return raw

    def analyze(self, raw: dict) -> list[Finding]:
        findings: list[Finding] = []
        db = raw.get("db", {})
        conns = raw.get("connections", {})
        tuples = raw.get("tuples", {})

        # Always emit one info finding carrying the KPI snapshot for the UI
        findings.append(
            Finding(
                severity="info",
                title="Database metrics snapshot",
                description=(
                    f"Size: {db.get('db_size', '?')}. "
                    f"Cache hit ratio: {db.get('cache_hit_ratio', 0):.2%}. "
                    f"Connections: {conns.get('total', 0)}/{conns.get('max_connections', '?')}."
                ),
                raw_data={"db": db, "connections": conns, "tuples": tuples},
            )
        )

        findings += self._cache_hit(db)
        findings += self._connections(conns)
        findings += self._dead_tuples(tuples)
        findings += self._rollbacks(db)
        return findings

    # --- checks -------------------------------------------------------------

    def _cache_hit(self, db: dict) -> list[Finding]:
        ratio = db.get("cache_hit_ratio")
        if ratio is None:
            return []
        if ratio < self.CACHE_HIT_CRITICAL:
            sev, label = "critical", "well below"
        elif ratio < self.CACHE_HIT_WARNING:
            sev, label = "warning", "below"
        else:
            return []
        return [
            Finding(
                severity=sev,
                title=f"Cache hit ratio {ratio:.1%} — {label} the 99% target",
                description=(
                    f"Only {ratio:.1%} of block reads are served from shared_buffers. "
                    "Frequent disk reads indicate the working set doesn't fit in memory."
                ),
                affected_object=db.get("datname"),
                suggested_fix=(
                    "Increase shared_buffers, or reduce the working set "
                    "(drop unused indexes, archive cold data)."
                ),
                estimated_impact="Lower read latency across all queries",
                raw_data=db,
            )
        ]

    def _connections(self, conns: dict) -> list[Finding]:
        out = []
        total, maxc = conns.get("total"), conns.get("max_connections")
        if total is not None and maxc:
            usage = total / maxc
            if usage >= self.CONN_USAGE_CRITICAL:
                sev = "critical"
            elif usage >= self.CONN_USAGE_WARNING:
                sev = "warning"
            else:
                sev = None
            if sev:
                out.append(
                    Finding(
                        severity=sev,
                        title=f"Connection usage at {usage:.0%} ({total}/{maxc})",
                        description=(
                            "Approaching max_connections. New clients will be "
                            "rejected when the limit is hit."
                        ),
                        suggested_fix="Add a connection pooler (pgbouncer) or raise max_connections.",
                        raw_data=conns,
                    )
                )
        idle_tx = conns.get("idle_in_tx", 0) or 0
        if idle_tx >= self.IDLE_IN_TX_WARNING:
            out.append(
                Finding(
                    severity="warning",
                    title=f"{idle_tx} connections idle in transaction",
                    description=(
                        "Idle-in-transaction sessions hold locks and block vacuum "
                        "from cleaning dead tuples."
                    ),
                    suggested_fix="Set idle_in_transaction_session_timeout; fix app code that forgets to commit.",
                    raw_data=conns,
                )
            )
        return out

    def _dead_tuples(self, tuples: dict) -> list[Finding]:
        dead = tuples.get("total_dead_tuples") or 0
        live = tuples.get("total_live_tuples") or 0
        if live == 0:
            return []
        ratio = dead / (dead + live)
        if ratio < self.DEAD_RATIO_WARNING:
            return []
        return [
            Finding(
                severity="warning",
                title=f"Dead tuples are {ratio:.0%} of total rows",
                description=(
                    f"{dead:,} dead tuples vs {live:,} live. Autovacuum may be "
                    "lagging — bloat grows and scans slow down."
                ),
                suggested_fix="Check the Bloat & Vacuum module; consider tuning autovacuum settings.",
                raw_data=tuples,
            )
        ]

    def _rollbacks(self, db: dict) -> list[Finding]:
        commits = db.get("xact_commit") or 0
        rollbacks = db.get("xact_rollback") or 0
        total = commits + rollbacks
        if total == 0 or rollbacks / total < 0.10:
            return []
        return [
            Finding(
                severity="warning",
                title=f"High rollback rate: {rollbacks / total:.0%} of transactions",
                description=(
                    f"{rollbacks:,} of {total:,} transactions rolled back. Usually "
                    "indicates application errors or constraint violations."
                ),
                suggested_fix="Inspect application logs for failing transactions.",
                raw_data=db,
            )
        ]
