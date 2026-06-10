"""Unit tests for the Slow Query analyzer's pure analyze() logic."""
from app.analyzers.slow_queries import SlowQueryAnalyzer

analyzer = SlowQueryAnalyzer()


def _stmt(**overrides):
    s = {
        "query_id": "123",
        "query": "SELECT * FROM orders WHERE user_id = $1",
        "calls": 100,
        "total_ms": 5000.0,
        "mean_ms": 50.0,
        "stddev_ms": 5.0,
        "rows": 100,
        "shared_blks_hit": 100_000,
        "shared_blks_read": 100,
    }
    s.update(overrides)
    return s


def test_top_queries_ranked():
    raw = {"statements": [_stmt(query_id=str(i), total_ms=1000.0 * (10 - i)) for i in range(8)]}
    findings = analyzer.analyze(raw)
    ranked = [f for f in findings if f.title.startswith("#")]
    assert len(ranked) == analyzer.TOP_N
    assert ranked[0].title.startswith("#1")
    assert ranked[0].severity == "warning"
    assert ranked[4].severity == "info"


def test_cheap_queries_ignored():
    raw = {"statements": [_stmt(total_ms=5.0)]}
    assert [f for f in analyzer.analyze(raw) if f.title.startswith("#")] == []


def test_high_variance_flagged():
    raw = {"statements": [_stmt(mean_ms=50.0, stddev_ms=120.0)]}
    findings = analyzer.analyze(raw)
    assert any("Inconsistent performance" in f.title for f in findings)


def test_low_call_count_variance_ignored():
    raw = {"statements": [_stmt(calls=3, mean_ms=50.0, stddev_ms=120.0)]}
    assert not any("Inconsistent" in f.title for f in analyzer.analyze(raw))


def test_poor_cache_hit_flagged():
    raw = {"statements": [_stmt(shared_blks_hit=1_000, shared_blks_read=9_000)]}
    findings = analyzer.analyze(raw)
    assert any("Heavy disk reads" in f.title for f in findings)


def test_requires_extension():
    assert analyzer.requires == ["pg_stat_statements"]


def test_empty_statements():
    assert analyzer.analyze({"statements": []}) == []
