"""Unit tests for the Index Health analyzer's pure analyze() logic."""
from app.analyzers.index_health import IndexHealthAnalyzer

analyzer = IndexHealthAnalyzer()


def test_unused_index_flagged():
    raw = {
        "unused": [
            {
                "schemaname": "public",
                "table_name": "orders",
                "index_name": "idx_orders_legacy",
                "idx_scan": 0,
                "index_size_bytes": 50_000_000,
                "index_size": "48 MB",
            }
        ],
        "all_indexes": [],
        "seq_scans": [],
    }
    findings = analyzer.analyze(raw)
    assert len(findings) == 1
    f = findings[0]
    assert f.severity == "warning"
    assert "idx_orders_legacy" in f.title
    assert "DROP INDEX CONCURRENTLY" in f.suggested_fix


def test_duplicate_indexes_grouped():
    base = {
        "schemaname": "public",
        "table_name": "users",
        "column_keys": "2",
        "index_size_bytes": 10_000_000,
        "index_size": "10 MB",
        "index_def": "CREATE INDEX ... ON users (email)",
    }
    raw = {
        "unused": [],
        "all_indexes": [
            {**base, "index_name": "idx_users_email"},
            {**base, "index_name": "idx_users_email_dup"},
        ],
        "seq_scans": [],
    }
    findings = analyzer.analyze(raw)
    assert len(findings) == 1
    f = findings[0]
    assert "Duplicate indexes" in f.title
    assert "idx_users_email_dup" in f.suggested_fix
    # the kept index must not be dropped
    assert "DROP INDEX CONCURRENTLY public.idx_users_email;" not in f.suggested_fix


def test_missing_index_on_seq_scan_heavy_table():
    raw = {
        "unused": [],
        "all_indexes": [],
        "seq_scans": [
            {
                "schemaname": "public",
                "table_name": "order_items",
                "seq_scan": 5000,
                "idx_scan": 10,
                "n_live_tup": 5_000_000,
                "table_size": "1.2 GB",
            }
        ],
    }
    findings = analyzer.analyze(raw)
    assert len(findings) == 1
    assert findings[0].severity == "critical"


def test_small_table_seq_scans_not_flagged():
    raw = {
        "unused": [],
        "all_indexes": [],
        "seq_scans": [
            {
                "schemaname": "public",
                "table_name": "countries",
                "seq_scan": 99999,
                "idx_scan": 0,
                "n_live_tup": 200,  # below MIN_ROWS_FOR_MISSING_IDX
                "table_size": "64 kB",
            }
        ],
    }
    assert analyzer.analyze(raw) == []


def test_indexed_table_not_flagged():
    raw = {
        "unused": [],
        "all_indexes": [],
        "seq_scans": [
            {
                "schemaname": "public",
                "table_name": "orders",
                "seq_scan": 100,
                "idx_scan": 100_000,  # index dominates
                "n_live_tup": 2_000_000,
                "table_size": "800 MB",
            }
        ],
    }
    assert analyzer.analyze(raw) == []


def test_empty_raw_data():
    assert analyzer.analyze({}) == []
