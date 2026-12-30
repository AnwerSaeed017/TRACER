"""Which node currently stands for each of these ids (following merges)."""

from collections.abc import Collection

from tracer.modules.knowledge.application.graph_ports import GraphNodeRepository
from tracer.modules.knowledge.domain.identity import GraphNodeId
from tracer.modules.knowledge.domain.nodes import MAX_MERGE_DEPTH
from tracer.shared.errors import BusinessRuleError, NotFoundError
from tracer.shared.identifiers import TenantId


async def canonical_ids(
    nodes: GraphNodeRepository, tenant_id: TenantId, node_ids: Collection[GraphNodeId]
) -> dict[GraphNodeId, GraphNodeId]:
    """Each id's canonical id. One pointer query per merge level for all ids together, so
    the cost depends on chain depth, not on how many ids are resolved."""
    position = {node_id: node_id for node_id in node_ids}
    visited = {node_id: {node_id} for node_id in node_ids}
    pending = set(node_ids)
    for _ in range(MAX_MERGE_DEPTH + 1):
        if not pending:
            return position
        pointers = await nodes.merge_targets(tenant_id, {position[i] for i in pending})
        moved = set()
        for start in pending:
            current = position[start]
            if current not in pointers:
                raise NotFoundError(f"graph node {current} does not exist")
            target = pointers[current]
            if target is None:
                continue
            if target in visited[start]:
                raise BusinessRuleError(
                    f"the merge chain from node {start} is cyclic; it needs repair by hand"
                )
            visited[start].add(target)
            position[start] = target
            moved.add(start)
        pending = moved
    if not pending:  # the last hop allowed reached a canonical node
        return position
    raise BusinessRuleError(
        f"the merge chain from node {next(iter(pending))} is longer than {MAX_MERGE_DEPTH}; "
        "it needs repair by hand"
    )
