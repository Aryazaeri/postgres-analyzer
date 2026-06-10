"""Abstract base class every analyzer module implements."""
import time
from abc import ABC, abstractmethod

from app.core.models import AnalyzerResult, Finding


class Analyzer(ABC):
    id: str
    name: str
    requires: list[str] = []  # extension names, e.g. ["pg_stat_statements"]

    @abstractmethod
    async def collect(self, db) -> dict:
        """Run read-only queries against the connection, return raw data."""

    @abstractmethod
    def analyze(self, raw: dict) -> list[Finding]:
        """Pure function: raw data -> findings. No I/O, no AI. Unit-testable."""

    async def run(self, db, capabilities: set[str]) -> AnalyzerResult:
        missing = [ext for ext in self.requires if ext not in capabilities]
        if missing:
            return AnalyzerResult(
                analyzer_id=self.id,
                analyzer_name=self.name,
                available=False,
                unavailable_reason=(
                    f"Missing extension(s): {', '.join(missing)}. "
                    f"Enable with: CREATE EXTENSION {missing[0]};"
                ),
            )
        start = time.perf_counter()
        raw = await self.collect(db)
        findings = self.analyze(raw)
        return AnalyzerResult(
            analyzer_id=self.id,
            analyzer_name=self.name,
            available=True,
            findings=findings,
            duration_ms=(time.perf_counter() - start) * 1000,
        )
