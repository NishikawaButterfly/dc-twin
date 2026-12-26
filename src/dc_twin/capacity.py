"""Deterministic integral capacity allocation for the v1 directed-DAG model."""

from __future__ import annotations

import copy
from collections import defaultdict, deque
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

from dc_twin.errors import InvariantError
from dc_twin.models import Availability, ComponentKind, RuntimeState, Snapshot

_TWO_N_PATH_COUNT = 2


@dataclass(frozen=True, slots=True)
class CapacityFlowSummary:
    """One instantaneous, lossless active-power allocation."""

    demand_w: int
    served_w: int
    unserved_w: int
    stranded_capacity_w: int
    redundancy_state: str
    load_service_w: dict[str, int]
    connection_flow_w: dict[str, int]
    component_flow_w: dict[str, int]
    source_power_w: dict[str, int]
    battery_source_ids: tuple[str, ...]
    stored_split_unique: bool


def initial_state(snapshot: Snapshot) -> RuntimeState:
    """Build isolated runtime state from immutable design input."""

    return RuntimeState(
        out_of_service={
            component.id: {component.initial_status} - {Availability.AVAILABLE}
            for component in snapshot.components
        },
        connection_closed={
            connection.id: connection.initial_closed for connection in snapshot.connections
        },
        generator_running=set(),
        demand_w={
            component.id: component.demand_w or 0
            for component in snapshot.components
            if component.kind is ComponentKind.LOAD
        },
        battery_energy_mj={
            component.id: component.usable_energy_mj or 0
            for component in snapshot.components
            if component.kind is ComponentKind.UPS
        },
    )


def solve_capacity(snapshot: Snapshot, state: RuntimeState) -> CapacityFlowSummary:
    """Serve the loads in allocation order, and draw on stored energy for the rest alone.

    adr/0004-lexicographic-allocation.md has the objective, and why this reaches it.
    """

    live_sources, battery_sources = _eligible_sources(snapshot, state)
    components = snapshot.component_by_id
    allocation = _allocate(snapshot, state, live_sources, battery_sources)
    demand_w = sum(state.demand_w.values())
    served_w = sum(allocation.load_service_w.values())
    unserved_w = demand_w - served_w
    available_source_capacity_w = sum(
        components[source_id].capacity_w for source_id in (*live_sources, *battery_sources)
    )
    used_source_capacity_w = sum(allocation.source_power_w.values())
    stranded_capacity_w = (
        min(unserved_w, max(0, available_source_capacity_w - used_source_capacity_w))
        if unserved_w
        else 0
    )
    redundancy_state = _redundancy_state(
        snapshot,
        state,
        non_battery_sources=live_sources,
        battery_sources=battery_sources,
        demand_w=demand_w,
        served_w=served_w,
    )
    summary = CapacityFlowSummary(
        demand_w=demand_w,
        served_w=served_w,
        unserved_w=unserved_w,
        stranded_capacity_w=stranded_capacity_w,
        redundancy_state=redundancy_state,
        load_service_w=dict(sorted(allocation.load_service_w.items())),
        connection_flow_w=dict(sorted(allocation.connection_flow_w.items())),
        component_flow_w=dict(sorted(allocation.component_flow_w.items())),
        source_power_w=dict(sorted(allocation.source_power_w.items())),
        battery_source_ids=battery_sources,
        stored_split_unique=allocation.stored_split_unique,
    )
    _assert_capacity_invariants(snapshot, state, summary, live_power_w=allocation.live_power_w)
    return summary


def stored_split_ranges(snapshot: Snapshot, state: RuntimeState) -> dict[str, tuple[int, int]]:
    """Give the least and the most power of each UPS whose share of the stored supply can vary.

    No load receives less at either end, and the live sources supply as much. The least is what
    the other UPS units cannot supply together, and the most is what the UPS can supply alone.
    """

    live_sources, battery_sources = _eligible_sources(snapshot, state)
    served = _served_power(snapshot, state, (*live_sources, *battery_sources))
    live = _Network(snapshot, state)
    for load_id, power_w in served.items():
        live.add_sink(load_id, power_w)
    live.supply_from(live_sources)
    every = live.copy()
    every.supply_from(battery_sources)
    ranges = {}
    for ups_id in battery_sources:
        least = every.copy().least_from(ups_id)
        most = live.copy().supply_from([ups_id])
        if least < most:
            ranges[ups_id] = (least, most)
    return ranges


@dataclass(slots=True)
class _Allocation:
    load_service_w: dict[str, int]
    connection_flow_w: dict[str, int]
    component_flow_w: dict[str, int]
    source_power_w: dict[str, int]
    live_power_w: int
    stored_split_unique: bool


def _allocate(
    snapshot: Snapshot,
    state: RuntimeState,
    live_sources: Sequence[str],
    battery_sources: Sequence[str] = (),
) -> _Allocation:
    """Find what each load receives, and then a routing that spares the stored energy.

    The first pass uses every source, and settles the power of each load. The second pass fixes
    those powers and routes them anew: as much as possible from the live sources, and the rest
    from the UPS units in the order of their IDs.

    Every eligible source and every connection that can carry power is reported, at 0 W too.
    """

    served = _served_power(snapshot, state, (*live_sources, *battery_sources))
    network = _Network(snapshot, state)
    for load_id, power_w in served.items():
        network.add_sink(load_id, power_w)
    live_power_w = network.supply_from(live_sources)
    for ups_id in battery_sources:
        network.supply_from([ups_id])
    if network.delivered_w() != sum(served.values()):
        raise InvariantError("engine.served_power", "The routing does not deliver what is served.")
    return _Allocation(
        load_service_w=dict.fromkeys(state.demand_w, 0) | served,
        connection_flow_w=network.flows(network.connection_edges),
        component_flow_w=network.flows(network.component_edges),
        source_power_w=network.flows(network.source_edges),
        live_power_w=live_power_w,
        stored_split_unique=network.split_is_unique(battery_sources),
    )


def _served_power(
    snapshot: Snapshot, state: RuntimeState, sources: Sequence[str]
) -> dict[str, int]:
    """Serve the loads one after the other, each as far as the earlier ones leave room for.

    Before a load gets its edge to the sink, no path to the sink is left. So each path found
    after that ends with this edge. It can route the earlier loads anew, and it cannot take
    power from them.
    """

    loads = sorted(
        (component for component in snapshot.components if component.kind is ComponentKind.LOAD),
        key=lambda item: (item.priority or 0, item.service_order or 0, item.id),
    )
    network = _Network(snapshot, state)
    for source_id in sorted(sources):
        network.add_source(source_id)
    served = {}
    for load in loads:
        if state.in_service(load.id):
            network.add_sink(load.id, state.demand_w[load.id])
            served[load.id] = network.augment()
    return served


class _Network:
    """The residual network of the components and connections that can carry power.

    Each component in service is a pair of nodes with its rating between them. The edges are in
    lists. Edge number e ^ 1 is the reverse of edge number e, and its residual capacity is the
    flow of e. The nodes and edges are added in the order of the IDs, so that the same names
    give the same paths.
    """

    SOURCE = 0
    SINK = 1

    def __init__(self, snapshot: Snapshot, state: RuntimeState) -> None:
        in_service = sorted(
            (component for component in snapshot.components if state.in_service(component.id)),
            key=lambda item: item.id,
        )
        self.input_node = {
            component.id: 2 * number for number, component in enumerate(in_service, start=1)
        }
        self.capacity_w = {component.id: component.capacity_w for component in in_service}
        self.target: list[int] = []
        self.residual_w: list[int] = []
        self.edges_of: list[list[int]] = [[] for _ in range(2 * len(in_service) + 2)]
        self.source_edges: dict[str, int] = {}
        self.sink_edges: list[int] = []
        self.connection_edges = {
            connection.id: self.add_edge(
                self.input_node[connection.from_component] + 1,
                self.input_node[connection.to_component],
                connection.capacity_w,
            )
            for connection in sorted(snapshot.connections, key=lambda item: item.id)
            if state.connection_closed[connection.id]
            and connection.from_component in self.input_node
            and connection.to_component in self.input_node
        }
        self.component_edges = {
            component_id: self.add_edge(node, node + 1, self.capacity_w[component_id])
            for component_id, node in self.input_node.items()
        }

    def copy(self) -> _Network:
        """Copy what the flow changes, and share the rest."""

        twin = copy.copy(self)
        twin.target = self.target.copy()
        twin.residual_w = self.residual_w.copy()
        twin.edges_of = [edges.copy() for edges in self.edges_of]
        twin.source_edges = self.source_edges.copy()
        return twin

    def add_edge(self, left: int, right: int, capacity_w: int) -> int:
        if capacity_w < 0:
            raise InvariantError("engine.negative_capacity", "A residual capacity became negative.")
        edge = len(self.target)
        self.target += (right, left)
        self.residual_w += (capacity_w, 0)
        self.edges_of[left].append(edge)
        self.edges_of[right].append(edge + 1)
        return edge

    def add_source(self, source_id: str) -> None:
        self.source_edges[source_id] = self.add_edge(
            self.SOURCE, self.input_node[source_id], self.capacity_w[source_id]
        )

    def add_sink(self, load_id: str, power_w: int) -> None:
        self.sink_edges.append(self.add_edge(self.input_node[load_id] + 1, self.SINK, power_w))

    def supply_from(self, sources: Iterable[str]) -> int:
        """Add sources, and give the power by which the flow grows."""

        for source_id in sources:
            self.add_source(source_id)
        return self.augment()

    def least_from(self, source_id: str) -> int:
        """Let the other sources take over what they can from one source, and give the rest."""

        edge = self.source_edges[source_id]
        power_w = self.residual_w[edge ^ 1]
        self.residual_w[edge] = 0
        self.add_edge(self.input_node[source_id], self.SINK, power_w)
        return power_w - self.augment()

    def augment(self) -> int:
        """Raise the flow to its maximum along shortest paths, and give the increase."""

        total = 0
        while path := self._shortest_path():
            increment = min(self.residual_w[edge] for edge in path)
            for edge in path:
                self.residual_w[edge] -= increment
                self.residual_w[edge ^ 1] += increment
            total += increment
        return total

    def _shortest_path(self) -> list[int]:
        reached_by = self._search(self.SOURCE, until=self.SINK)
        if self.SINK not in reached_by:
            return []
        path = []
        node = self.SINK
        while node != self.SOURCE:
            path.append(reached_by[node])
            node = self.target[path[-1] ^ 1]
        return path

    def _search(self, start: int, *, until: int | None = None) -> dict[int, int]:
        """Search breadth first without a way through the source, and give the edge to each node."""

        reached_by = {self.SOURCE: -1, start: -1}
        queue = deque([start])
        while queue:
            for edge in self.edges_of[queue.popleft()]:
                node = self.target[edge]
                if self.residual_w[edge] and node not in reached_by:
                    reached_by[node] = edge
                    if node == until:
                        return reached_by
                    queue.append(node)
        return reached_by

    def split_is_unique(self, battery_sources: Sequence[str]) -> bool:
        """Say whether no UPS can take over power that another supplies.

        One can when it has capacity left and the residual network leads from it to one that
        supplies power. The way must not pass the source: that would change the live supply.
        """

        supplying = {
            self.input_node[ups_id]
            for ups_id in battery_sources
            if self.residual_w[self.source_edges[ups_id] ^ 1]
        }
        for ups_id in battery_sources:
            node = self.input_node[ups_id]
            if self.residual_w[self.source_edges[ups_id]] and supplying - {node}:
                reached = self._search(node)
                if any(other in reached for other in supplying - {node}):
                    return False
        return True

    def delivered_w(self) -> int:
        return sum(self.residual_w[edge ^ 1] for edge in self.sink_edges)

    def flows(self, edges: Mapping[str, int]) -> dict[str, int]:
        return {name: self.residual_w[edge ^ 1] for name, edge in edges.items()}


def _eligible_sources(
    snapshot: Snapshot, state: RuntimeState
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Give the live sources, and the UPS units with energy that no live source reaches."""

    live_sources = _non_battery_sources(snapshot, state)
    energized = _reachable_components(snapshot, state, live_sources)
    battery_sources = tuple(
        sorted(
            component.id
            for component in snapshot.components
            if component.kind is ComponentKind.UPS
            and state.in_service(component.id)
            and state.battery_energy_mj[component.id] > 0
            and component.id not in energized
        )
    )
    return live_sources, battery_sources


def _non_battery_sources(snapshot: Snapshot, state: RuntimeState) -> tuple[str, ...]:
    return tuple(
        sorted(
            component.id
            for component in snapshot.components
            if state.in_service(component.id)
            and (
                component.kind is ComponentKind.UTILITY
                or (
                    component.kind is ComponentKind.GENERATOR
                    and component.id in state.generator_running
                )
            )
        )
    )


def _reachable_components(
    snapshot: Snapshot, state: RuntimeState, source_ids: tuple[str, ...]
) -> set[str]:
    adjacency: dict[str, list[str]] = defaultdict(list)
    for connection in snapshot.connections:
        if (
            state.connection_closed[connection.id]
            and state.in_service(connection.from_component)
            and state.in_service(connection.to_component)
        ):
            adjacency[connection.from_component].append(connection.to_component)
    visited = set(source_ids)
    queue = deque(sorted(source_ids))
    while queue:
        current = queue.popleft()
        for target in sorted(adjacency[current]):
            if target not in visited:
                visited.add(target)
                queue.append(target)
    return visited


def _redundancy_state(
    snapshot: Snapshot,
    state: RuntimeState,
    *,
    non_battery_sources: tuple[str, ...],
    battery_sources: tuple[str, ...],
    demand_w: int,
    served_w: int,
) -> str:
    if demand_w == 0:
        return "no_demand"
    if served_w == 0:
        return "no_path"
    if served_w < demand_w:
        return "partial_service"
    components = snapshot.component_by_id
    qualifying_paths = {
        components[source_id].path
        for source_id in non_battery_sources
        if components[source_id].path in {"A", "B"}
        and _source_path_can_serve_total(snapshot, state, source_id, demand_w)
    }
    if len(qualifying_paths) >= _TWO_N_PATH_COUNT:
        return "two_n"
    if len(qualifying_paths) == 1:
        return "single_path"
    return "battery_backed" if battery_sources else "supported"


def _source_path_can_serve_total(
    snapshot: Snapshot, state: RuntimeState, source_id: str, demand_w: int
) -> bool:
    """Test a path after permitted load-input switching, preserving upstream isolations."""

    if demand_w == 0:
        return True
    components = snapshot.component_by_id
    source_path = components[source_id].path
    candidate = state.clone()
    for connection in snapshot.connections:
        if (
            components[connection.to_component].kind is ComponentKind.LOAD
            and components[connection.from_component].path == source_path
            and state.in_service(connection.from_component)
            and state.in_service(connection.to_component)
        ):
            candidate.connection_closed[connection.id] = True
    network = _Network(snapshot, candidate)
    for load_id, power_w in candidate.demand_w.items():
        if candidate.in_service(load_id):
            network.add_sink(load_id, power_w)
    return network.supply_from([source_id]) == demand_w


def _assert_capacity_invariants(
    snapshot: Snapshot, state: RuntimeState, summary: CapacityFlowSummary, *, live_power_w: int
) -> None:
    components = snapshot.component_by_id
    connections = snapshot.connection_by_id
    if summary.demand_w != summary.served_w + summary.unserved_w:
        raise InvariantError(
            "engine.power_balance", "Demand does not equal served plus unserved power."
        )
    stored_w = sum(summary.source_power_w[ups_id] for ups_id in summary.battery_source_ids)
    if (
        sum(summary.source_power_w.values()) != summary.served_w
        or stored_w != summary.served_w - live_power_w
    ):
        raise InvariantError(
            "engine.source_balance", "The sources do not supply what the loads receive."
        )
    for load_id, served_w in summary.load_service_w.items():
        if not 0 <= served_w <= state.demand_w[load_id]:
            raise InvariantError("engine.load_service", f"Invalid served power for {load_id}.")
    for connection_id, flow_w in summary.connection_flow_w.items():
        if not 0 <= flow_w <= connections[connection_id].capacity_w:
            raise InvariantError("engine.connection_rating", f"Rating exceeded on {connection_id}.")
        if not state.connection_closed[connection_id] and flow_w:
            raise InvariantError(
                "engine.open_connection_flow", f"Open connection {connection_id} carries flow."
            )
    for component_id, flow_w in summary.component_flow_w.items():
        if not 0 <= flow_w <= components[component_id].capacity_w:
            raise InvariantError("engine.component_rating", f"Rating exceeded on {component_id}.")
        if not state.in_service(component_id) and flow_w:
            raise InvariantError(
                "engine.unavailable_component_flow", f"Unavailable {component_id} carries flow."
            )
    for ups_id in summary.battery_source_ids:
        if not 0 < state.battery_energy_mj[ups_id] <= (components[ups_id].usable_energy_mj or 0):
            raise InvariantError(
                "engine.battery_bounds", f"Battery energy outside bounds for {ups_id}."
            )
