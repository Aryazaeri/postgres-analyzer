"""Async Postgres connection management.

The pool enforces read-only transactions for every session, so no analyzer
can ever mutate the target database.
"""
import os
from contextlib import asynccontextmanager

from psycopg_pool import AsyncConnectionPool

_pool: AsyncConnectionPool | None = None


def get_dsn() -> str:
    return os.environ.get(
        "DATABASE_URL",
        "postgresql://analyzer:analyzer@localhost:5432/demo",
    )


async def init_pool(dsn: str | None = None) -> AsyncConnectionPool:
    global _pool
    if _pool is not None:
        await _pool.close()
    _pool = AsyncConnectionPool(
        dsn or get_dsn(),
        min_size=1,
        max_size=5,
        open=False,
        kwargs={"options": "-c default_transaction_read_only=on -c statement_timeout=15000"},
    )
    await _pool.open()
    return _pool


async def close_pool() -> None:
    global _pool
    if _pool is not None:
        await _pool.close()
        _pool = None


@asynccontextmanager
async def connection():
    if _pool is None:
        raise RuntimeError("Connection pool not initialized; call init_pool() first")
    async with _pool.connection() as conn:
        yield conn


async def detect_capabilities() -> set[str]:
    """Return the set of installed extensions (used for `requires` checks)."""
    async with connection() as conn:
        cur = await conn.execute("SELECT extname FROM pg_extension")
        rows = await cur.fetchall()
    return {r[0] for r in rows}
