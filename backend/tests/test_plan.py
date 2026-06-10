"""Unit tests for the EXPLAIN plan parser and optimizer validation — pure, no DB."""
from app.core.optimizer import validate_query
from app.core.plan import parse_explain_json

# A realistic EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) output:
# hash join where the inner side seq-scans a large table with a selective filter.
FIXTURE = [
    {
        "Plan": {
            "Node Type": "Hash Join",
            "Join Type": "Inner",
            "Total Cost": 11000.0,
            "Actual Total Time": 850.0,
            "Plan Rows": 50,
            "Actual Rows": 48,
            "Shared Hit Blocks": 1200,
            "Shared Read Blocks": 300,
            "Hash Cond": "(oi.order_id = o.id)",
            "Plans": [
                {
                    "Node Type": "Seq Scan",
                    "Relation Name": "order_items",
                    "Total Cost": 9500.0,
                    "Actual Total Time": 800.0,
                    "Plan Rows": 500,
                    "Actual Rows": 48,
                    "Shared Hit Blocks": 1000,
                    "Shared Read Blocks": 300,
                    "Filter": "(order_id = 4200)",
                    "Rows Removed by Filter": 499952,
                },
                {
                    "Node Type": "Index Scan",
                    "Relation Name": "orders",
                    "Index Name": "orders_pkey",
                    "Total Cost": 8.3,
                    "Actual Total Time": 0.05,
                    "Plan Rows": 1,
                    "Actual Rows": 1,
                },
            ],
        },
        "Planning Time": 0.4,
        "Execution Time": 851.0,
    }
]


def test_parse_node_count_and_tree():
    parsed = parse_explain_json(FIXTURE)
    assert len(parsed.nodes) == 3
    root, seq, idx = parsed.nodes
    assert root.node_type == "Hash Join" and root.parent_id is None
    assert seq.parent_id == root.id and seq.depth == 1
    assert idx.node_type == "Index Scan"


def test_timing_metadata():
    parsed = parse_explain_json(FIXTURE)
    assert parsed.execution_time_ms == 851.0
    assert parsed.planning_time_ms == 0.4
    assert parsed.total_cost == 11000.0


def test_expensive_seq_scan_flagged():
    parsed = parse_explain_json(FIXTURE)
    seq = parsed.nodes[1]
    assert seq.cost_share > 0.8
    assert any("expensive" in f for f in seq.flags)
    assert any("filter discards" in f for f in seq.flags)
    assert any("row misestimate" in f for f in seq.flags)
    assert seq.id in parsed.flagged_nodes


def test_cheap_index_scan_not_flagged():
    parsed = parse_explain_json(FIXTURE)
    idx = parsed.nodes[2]
    assert idx.flags == []


def test_root_not_flagged_for_cost_share():
    # the root always has 100% cost share — it must not be flagged for that
    parsed = parse_explain_json(FIXTURE)
    assert not any("expensive" in f for f in parsed.nodes[0].flags)


def test_external_sort_flagged():
    plan = [
        {
            "Plan": {
                "Node Type": "Sort",
                "Total Cost": 100.0,
                "Actual Total Time": 50.0,
                "Plan Rows": 1000,
                "Actual Rows": 1000,
                "Sort Method": "external merge",
                "Sort Key": ["created_at"],
            },
            "Execution Time": 51.0,
        }
    ]
    parsed = parse_explain_json(plan)
    assert any("work_mem" in f for f in parsed.nodes[0].flags)


# --- query validation ---------------------------------------------------


def test_select_accepted():
    assert validate_query("SELECT 1") is None
    assert validate_query("  with x as (select 1) select * from x;") is None


def test_dml_rejected():
    for bad in ("DELETE FROM users", "UPDATE users SET name='x'", "DROP TABLE users"):
        assert validate_query(bad) is not None


def test_multi_statement_rejected():
    assert validate_query("SELECT 1; SELECT 2") is not None
