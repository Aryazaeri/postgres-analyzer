"""Tests for the analyzer registry auto-discovery."""
from app.core import registry


def test_index_health_discovered():
    analyzers = registry.discover()
    assert "index_health" in analyzers
    assert analyzers["index_health"].name == "Index Health"


def test_get_unknown_returns_none():
    assert registry.get("does_not_exist") is None
