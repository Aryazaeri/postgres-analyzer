"""FastAPI application entry point."""
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware

from app.core import db, optimizer, registry
from app.core.models import AnalyzerInfo, AnalyzerResult


@asynccontextmanager
async def lifespan(app: FastAPI):
    await db.init_pool()
    registry.discover()
    yield
    await db.close_pool()


app = FastAPI(title="Postgres Analyzer", version="0.1.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.get("/analyzers", response_model=list[AnalyzerInfo])
async def list_analyzers():
    caps = await db.detect_capabilities()
    out = []
    for a in registry.all_analyzers():
        missing = [ext for ext in a.requires if ext not in caps]
        out.append(
            AnalyzerInfo(
                id=a.id,
                name=a.name,
                requires=a.requires,
                available=not missing,
                unavailable_reason=(
                    f"Missing extension(s): {', '.join(missing)}" if missing else None
                ),
            )
        )
    return out


@app.post("/analyzers/{analyzer_id}/run", response_model=AnalyzerResult)
async def run_analyzer(analyzer_id: str):
    analyzer = registry.get(analyzer_id)
    if analyzer is None:
        raise HTTPException(404, f"Unknown analyzer: {analyzer_id}")
    caps = await db.detect_capabilities()
    async with db.connection() as conn:
        return await analyzer.run(conn, caps)


@app.post("/optimize", response_model=optimizer.OptimizeResult)
async def optimize_query(req: optimizer.OptimizeRequest):
    """EXPLAIN a query, flag expensive nodes, optionally get an AI rewrite
    that is then re-EXPLAINed for verified before/after numbers."""
    async with db.connection() as conn:
        return await optimizer.optimize(conn, req)


@app.post("/scan", response_model=list[AnalyzerResult])
async def full_scan():
    caps = await db.detect_capabilities()
    results = []
    for analyzer in registry.all_analyzers():
        async with db.connection() as conn:
            results.append(await analyzer.run(conn, caps))
    return results
