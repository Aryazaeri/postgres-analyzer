"""Core data models shared by all analyzers."""
from typing import Literal

from pydantic import BaseModel

Severity = Literal["critical", "warning", "info"]


class Finding(BaseModel):
    """A single, standardized finding emitted by any analyzer."""

    severity: Severity
    title: str
    description: str
    affected_object: str | None = None
    suggested_fix: str | None = None
    estimated_impact: str | None = None
    raw_data: dict | None = None


class AnalyzerResult(BaseModel):
    """Result envelope returned by running one analyzer."""

    analyzer_id: str
    analyzer_name: str
    available: bool
    unavailable_reason: str | None = None
    findings: list[Finding] = []
    duration_ms: float | None = None


class AnalyzerInfo(BaseModel):
    """Metadata about a registered analyzer, for GET /analyzers."""

    id: str
    name: str
    requires: list[str]
    available: bool
    unavailable_reason: str | None = None
