"""EXPLAIN plan parsing — pure functions, fully unit-testable.

Takes the JSON output of EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) and produces
a flat, scored node list plus per-node issue flags.
"""
from pydantic import BaseModel


class PlanNode(BaseModel):
    id: int
    parent_id: int | None
    depth: int
    node_type: str
    relation: str | None = None
    index_name: str | None = None
    total_cost: float = 0.0
    actual_time_ms: float | None = None
    plan_rows: int = 0
    actual_rows: int | None = None
    shared_hit_blocks: int = 0
    shared_read_blocks: int = 0
    cost_share: float = 0.0       # fraction of root total cost
    time_share: float = 0.0       # fraction of total execution time (self time)
    flags: list[str] = []
    extra: dict = {}


class ParsedPlan(BaseModel):
    nodes: list[PlanNode]
    planning_time_ms: float | None = None
    execution_time_ms: float | None = None
    total_cost: float = 0.0
    flagged_nodes: list[int] = []  # ids of nodes with at least one flag


# Thresholds
COST_SHARE_FLAG = 0.30
ROW_ESTIMATE_RATIO_FLAG = 10.0
SEQ_SCAN_MIN_ROWS = 10_000


def parse_explain_json(explain_output: list | dict) -> ParsedPlan:
    """Parse the structure returned by EXPLAIN (FORMAT JSON).

    psycopg returns it as a Python list: [{"Plan": {...}, "Execution Time": ...}]
    """
    if isinstance(explain_output, list):
        root_obj = explain_output[0]
    else:
        root_obj = explain_output

    root_plan = root_obj["Plan"]
    nodes: list[PlanNode] = []

    def walk(plan: dict, parent_id: int | None, depth: int) -> None:
        node_id = len(nodes)
        node = PlanNode(
            id=node_id,
            parent_id=parent_id,
            depth=depth,
            node_type=plan.get("Node Type", "Unknown"),
            relation=plan.get("Relation Name"),
            index_name=plan.get("Index Name"),
            total_cost=plan.get("Total Cost", 0.0),
            actual_time_ms=plan.get("Actual Total Time"),
            plan_rows=plan.get("Plan Rows", 0),
            actual_rows=plan.get("Actual Rows"),
            shared_hit_blocks=plan.get("Shared Hit Blocks", 0),
            shared_read_blocks=plan.get("Shared Read Blocks", 0),
            extra={
                k: v
                for k, v in plan.items()
                if k
                in (
                    "Filter",
                    "Index Cond",
                    "Hash Cond",
                    "Join Type",
                    "Sort Method",
                    "Sort Key",
                    "Rows Removed by Filter",
                )
            },
        )
        nodes.append(node)
        for child in plan.get("Plans", []):
            walk(child, node_id, depth + 1)

    walk(root_plan, None, 0)

    total_cost = nodes[0].total_cost or 1.0
    exec_time = root_obj.get("Execution Time")

    # self time = node actual time - sum(children actual time), floored at 0
    children_time: dict[int, float] = {}
    for n in nodes:
        if n.parent_id is not None and n.actual_time_ms is not None:
            children_time[n.parent_id] = children_time.get(n.parent_id, 0.0) + n.actual_time_ms

    flagged: list[int] = []
    for n in nodes:
        n.cost_share = (n.total_cost or 0.0) / total_cost
        if n.actual_time_ms is not None and exec_time:
            self_time = max(n.actual_time_ms - children_time.get(n.id, 0.0), 0.0)
            n.time_share = self_time / exec_time

        n.flags = _flag_node(n)
        if n.flags:
            flagged.append(n.id)

    return ParsedPlan(
        nodes=nodes,
        planning_time_ms=root_obj.get("Planning Time"),
        execution_time_ms=exec_time,
        total_cost=total_cost,
        flagged_nodes=flagged,
    )


def _flag_node(n: PlanNode) -> list[str]:
    flags: list[str] = []

    if n.cost_share >= COST_SHARE_FLAG and n.parent_id is not None:
        flags.append(f"expensive: {n.cost_share:.0%} of total cost")

    if (
        n.node_type == "Seq Scan"
        and (n.actual_rows or n.plan_rows) >= SEQ_SCAN_MIN_ROWS
    ):
        flags.append("seq scan over large relation")

    if n.actual_rows is not None and n.plan_rows > 0:
        ratio = max(n.actual_rows, 1) / n.plan_rows
        inv = n.plan_rows / max(n.actual_rows, 1)
        if max(ratio, inv) >= ROW_ESTIMATE_RATIO_FLAG:
            flags.append(
                f"row misestimate: planned {n.plan_rows:,}, got {n.actual_rows:,}"
            )

    if n.extra.get("Sort Method", "").startswith("external"):
        flags.append("sort spilled to disk (increase work_mem)")

    removed = n.extra.get("Rows Removed by Filter")
    if removed and n.actual_rows is not None and removed > 10 * max(n.actual_rows, 1):
        flags.append(f"filter discards {removed:,} rows — candidate for an index")

    return flags
