"""Unit tests for the Overview analyzer's pure analyze() logic."""
from app.analyzers.overview import OverviewAnalyzer

analyzer = OverviewAnalyzer()


def _base_raw(**overrides):
    raw = {
        "db": {
            "datname": "demo",
            "db_size": "120 MB",
            "db_size_bytes": 125_000_000,
            "cache_hit_ratio": 0.999,
            "xact_commit": 10_000,
            "xact_rollback": 10,
            "deadlocks": 0,
        },
        "connections": {
            "max_connections": 100,
            "total": 10,
            "active": 2,
            "idle": 8,
            "idle_in_tx": 0,
            "waiting_on_locks": 0,
        },
        "tuples": {"total_dead_tuples": 100, "total_live_tuples": 1_000_000},
    }
    for key, value in overrides.items():
        raw[key].update(value)
    return raw


def test_healthy_db_emits_only_snapshot():
    findings = analyzer.analyze(_base_raw())
    assert len(findings) == 1
    assert findings[0].severity == "info"
    assert "snapshot" in findings[0].title


def test_low_cache_hit_warning():
    findings = analyzer.analyze(_base_raw(db={"cache_hit_ratio": 0.95}))
    sev = [f.severity for f in findings if "Cache hit" in f.title]
    assert sev == ["warning"]


def test_very_low_cache_hit_critical():
    findings = analyzer.analyze(_base_raw(db={"cache_hit_ratio": 0.50}))
    sev = [f.severity for f in findings if "Cache hit" in f.title]
    assert sev == ["critical"]


def test_connection_saturation():
    findings = analyzer.analyze(_base_raw(connections={"total": 95}))
    assert any(f.severity == "critical" and "Connection usage" in f.title for f in findings)


def test_idle_in_transaction_flagged():
    findings = analyzer.analyze(_base_raw(connections={"idle_in_tx": 7}))
    assert any("idle in transaction" in f.title for f in findings)


def test_dead_tuple_ratio_flagged():
    findings = analyzer.analyze(
        _base_raw(tuples={"total_dead_tuples": 300_000, "total_live_tuples": 1_000_000})
    )
    assert any("Dead tuples" in f.title for f in findings)


def test_high_rollback_rate_flagged():
    findings = analyzer.analyze(_base_raw(db={"xact_rollback": 5_000}))
    assert any("rollback rate" in f.title for f in findings)


def test_empty_raw():
    findings = analyzer.analyze({})
    # still emits the snapshot info finding, nothing else
    assert len(findings) == 1
    assert findings[0].severity == "info"
