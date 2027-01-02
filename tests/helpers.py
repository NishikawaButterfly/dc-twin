"""Independent fixture readers and small valid contract builders."""

from __future__ import annotations

import copy
import itertools
import random
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from dc_twin.canonical import load_path_strict

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples" / "synthetic"


def reference_snapshot_data(filename: str = "reference-2n.snapshot.json") -> dict[str, Any]:
    value = load_path_strict(EXAMPLES / filename)
    assert isinstance(value, dict)
    return copy.deepcopy(value)


def reference_scenario_data(filename: str) -> dict[str, Any]:
    value = load_path_strict(EXAMPLES / "scenarios" / filename)
    assert isinstance(value, dict)
    return copy.deepcopy(value)


def minimal_snapshot_data() -> dict[str, Any]:
    return {
        "schema_id": "dc-twin.electrical-design-snapshot",
        "schema_version": "1.0.0",
        "snapshot_id": "minimal",
        "design_revision": "1",
        "data_classification": "synthetic",
        "provenance": {
            "title": "Synthetic minimal topology",
            "created_by": "test suite",
            "method": "Hand-authored test fixture",
        },
        "units": {"power": "W", "energy": "mJ", "time": "ms"},
        "assumptions": ["Lossless active-power capacity."],
        "components": [
            {
                "id": "source",
                "label": "Synthetic source",
                "kind": "utility",
                "path": "A",
                "capacity_w": 100,
                "initial_status": "available",
            },
            {
                "id": "bus",
                "label": "Synthetic bus",
                "kind": "switchgear",
                "path": "A",
                "capacity_w": 100,
                "initial_status": "available",
            },
            {
                "id": "load",
                "label": "Synthetic load",
                "kind": "load",
                "path": "shared",
                "capacity_w": 100,
                "initial_status": "available",
                "demand_w": 80,
                "priority": 1,
                "service_order": 1,
            },
        ],
        "connections": [
            {
                "id": "source-bus",
                "from_component": "source",
                "to_component": "bus",
                "capacity_w": 100,
                "initial_closed": True,
            },
            {
                "id": "bus-load",
                "from_component": "bus",
                "to_component": "load",
                "capacity_w": 100,
                "initial_closed": True,
            },
        ],
        "redundancy_groups": [{"id": "n", "mode": "N", "members": ["source"]}],
    }


def minimal_scenario_data(*, events: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    return {
        "schema_id": "dc-twin.scenario",
        "schema_version": "1.0.0",
        "scenario_id": "minimal-scenario",
        "label": "Synthetic minimal scenario",
        "snapshot_id": "minimal",
        "horizon_ms": 1_000,
        "resolution_ms": 100,
        "data_classification": "synthetic",
        "events": events or [],
    }


EVENT_STATUS = {
    "component_failure": "failed",
    "component_restore": "available",
    "maintenance_start": "maintenance",
    "maintenance_end": "available",
    "generator_running": "available",
    "generator_start_failure": "failed",
}


def status_event(time_ms: int, kind: str, component_id: str) -> dict[str, Any]:
    """Build an event that has a status. Its ID says what it does and when."""
    return {
        "id": f"{kind}-{time_ms}",
        "time_ms": time_ms,
        "kind": kind,
        "component_id": component_id,
        "status": EVENT_STATUS[kind],
    }


def generator_snapshot_data(*, initial_status: str = "available") -> dict[str, Any]:
    """Build the minimal topology with a generator that can also feed its bus."""
    data = minimal_snapshot_data()
    data["components"].append(
        {
            "id": "generator",
            "label": "Synthetic generator",
            "kind": "generator",
            "path": "A",
            "capacity_w": 100,
            "initial_status": initial_status,
            "start_delay_ms": 0,
        }
    )
    data["connections"].append(
        {
            "id": "generator-bus",
            "from_component": "generator",
            "to_component": "bus",
            "capacity_w": 100,
            "initial_closed": True,
        }
    )
    return data


def loss_of_utility_a(time_ms: int) -> dict[str, Any]:
    """Build a run of the 2N reference design that loses utility A. It ends at 600,000 ms.

    UPS A carries its half of the load for 540,000 ms. So the loss at 60,000 ms empties it at the
    instant at which the study ends.
    """
    scenario = reference_scenario_data("healthy.scenario.json")
    scenario["scenario_id"] = f"loss-of-utility-a-at-{time_ms}"
    scenario["events"] = [status_event(time_ms, "component_failure", "utility-a")]
    return scenario


def active_alarms(result: dict[str, Any]) -> dict[int, list[tuple[str, str | None]]]:
    """Give the code and component of each alarm that is active after the events of each time."""
    alarms = {alarm["id"]: (alarm["code"], alarm["component_id"]) for alarm in result["alarms"]}
    active: set[str] = set()
    found = {}
    for transition in result["transitions"]:
        active |= set(transition["alarms_raised"])
        active -= set(transition["alarms_cleared"])
        found[transition["time_ms"]] = sorted(
            (alarms[alarm_id] for alarm_id in active), key=lambda alarm: (alarm[0], alarm[1] or "")
        )
    return found


def served_at(result: dict[str, Any]) -> dict[int, int]:
    """Give the power served from the start of each segment."""
    return {segment["start_ms"]: segment["served_w"] for segment in result["timeline"]}


def seeded(seed: int) -> random.Random:
    """Give the same made-up networks each time."""
    return random.Random(seed)  # noqa: S311


def network_data(
    components: Sequence[tuple[str, str, int] | tuple[str, str, int, dict[str, Any]]],
    connections: Sequence[tuple[str, str, int]],
) -> dict[str, Any]:
    """Build a design from (id, kind, capacity_w[, fields]) and (from, to, capacity_w).

    A load asks for its capacity, and the loads have the priorities 1, 2, 3 and so on, as listed.
    A UPS holds 1,000,000 mJ. The fields given for a component replace these.
    """
    data = minimal_snapshot_data()
    data["components"] = []
    loads = 0
    for component_id, kind, capacity_w, *fields in components:
        component = {
            "id": component_id,
            "label": "Synthetic component",
            "kind": kind,
            "path": "shared",
            "capacity_w": capacity_w,
            "initial_status": "available",
        }
        if kind == "load":
            loads += 1
            component |= {"demand_w": capacity_w, "priority": loads, "service_order": 1}
        if kind == "ups":
            component |= {"usable_energy_mj": 1_000_000, "low_energy_threshold_pct": 10}
        data["components"].append(component | (fields[0] if fields else {}))
    data["connections"] = [
        {
            "id": f"{left}-to-{right}",
            "from_component": left,
            "to_component": right,
            "capacity_w": capacity_w,
            "initial_closed": True,
        }
        for left, right, capacity_w in connections
    ]
    data["redundancy_groups"] = []
    return data


def renamed(document: dict[str, Any], names: Mapping[str, str]) -> dict[str, Any]:
    """Give a design or a scenario other names for its components, connections and events."""

    def rename(value: Any, key: str = "") -> Any:
        if isinstance(value, dict):
            return {name: rename(item, name) for name, item in value.items()}
        if isinstance(value, list):
            return [rename(item, key) for item in value]
        return names.get(value, value) if key in _NAME_FIELDS else value

    return {name: rename(value, name) for name, value in document.items()}


_NAME_FIELDS = frozenset(
    {
        "id",
        "from_component",
        "to_component",
        "members",
        "component_id",
        "open_connection_ids",
        "close_connection_ids",
    }
)


def shuffled_names(rng: random.Random, *documents: dict[str, Any]) -> dict[str, str]:
    """Give each component, connection and event of the documents a new name, in random order."""
    names = {}
    for key in ("components", "connections", "events"):
        ids = [item["id"] for document in documents for item in document.get(key, [])]
        new = [f"{key[:-1]}-{number:02}" for number in range(len(ids))]
        rng.shuffle(new)
        names |= dict(zip(ids, new, strict=True))
    return names


def random_network(rng: random.Random) -> dict[str, Any]:
    """Build a small design with unequal ratings, which loads and sources share."""
    tiers = [
        [(f"u{number}", "utility") for number in range(rng.randint(1, 3))],
        [(f"s{number}", "ups") for number in range(rng.randint(0, 4))],
        [(f"b{number}", "switchgear") for number in range(rng.randint(1, 3))],
        [(f"l{number}", "load") for number in range(rng.randint(2, 4))],
    ]

    def watts() -> int:
        return 10 * rng.randint(1, 12)

    components: list[tuple[str, str, int, dict[str, Any]]] = []
    connections = []
    for index, tier in enumerate(tiers):
        for name, kind in tier:
            out_of_service = kind != "load" and rng.random() < (0.5 if kind == "utility" else 0.1)
            status = "failed" if out_of_service else "available"
            components.append((name, kind, watts(), {"initial_status": status}))
            earlier = [other for before in tiers[:index] for other, _kind in before]
            # A UPS that nothing feeds is a source of stored energy from the start.
            count = rng.randint(0, 1) if kind == "ups" else rng.randint(1, 3)
            feeds = rng.sample(earlier, min(count, len(earlier)))
            connections += [(other, name, watts()) for other in feeds]
    return network_data(components, connections)


type FlowNetwork = dict[str, dict[str, int]]


def max_flow(network: FlowNetwork, source: str, sink: str) -> int:
    """Dinic's algorithm, to check the engine with code that it does not share."""
    residual: FlowNetwork = {}
    for left, targets in network.items():
        for right, capacity in targets.items():
            residual.setdefault(left, {}).setdefault(right, 0)
            residual.setdefault(right, {}).setdefault(left, 0)
            residual[left][right] += capacity
    level: dict[str, int] = {}

    def push(node: str, limit: int) -> int:
        if node == sink:
            return limit
        sent = 0
        for target, capacity in residual[node].items():
            if capacity and level.get(target) == level[node] + 1 and sent < limit:
                moved = push(target, min(limit - sent, capacity))
                residual[node][target] -= moved
                residual[target][node] += moved
                sent += moved
        return sent

    total = 0
    while source in residual:
        level = {source: 0}
        layer = [source]
        while layer:
            following = []
            for node in layer:
                for target, capacity in residual[node].items():
                    if capacity and target not in level:
                        level[target] = level[node] + 1
                        following.append(target)
            layer = following
        if sink not in level:
            break
        total += push(source, sum(residual[source].values()))
    return total


@dataclass(frozen=True)
class ExpectedPower:
    """What the rules of the model specification give for a design at the start of a run."""

    load_service_w: dict[str, int]
    live_w: int
    stored_w: int
    stored_power_w: dict[str, int]
    stored_ranges_w: dict[str, tuple[int, int]]


def expected_power(data: dict[str, Any]) -> ExpectedPower:
    """Work out what each load receives from prefix maximum flows, from the design as written."""
    components = {
        component["id"]: component
        for component in data["components"]
        if component["initial_status"] == "available"
    }
    connections = [
        connection
        for connection in data["connections"]
        if connection["initial_closed"]
        and connection["from_component"] in components
        and connection["to_component"] in components
    ]
    live = {name for name, component in components.items() if component["kind"] == "utility"}
    energized = set(live)
    for _ in components:
        energized |= {
            connection["to_component"]
            for connection in connections
            if connection["from_component"] in energized
        }
    stored = {
        name
        for name, component in components.items()
        if component["kind"] == "ups" and name not in energized
    }

    def flow(sources: set[str], sinks: dict[str, int]) -> int:
        network: FlowNetwork = {"source": {f"in {name}": 10**9 for name in sources}}
        for name, component in components.items():
            network[f"in {name}"] = {f"out {name}": component["capacity_w"]}
            network[f"out {name}"] = {"sink": sinks[name]} if name in sinks else {}
        for connection in connections:
            targets = network[f"out {connection['from_component']}"]
            target = f"in {connection['to_component']}"
            targets[target] = targets.get(target, 0) + connection["capacity_w"]
        return max_flow(network, "source", "sink")

    loads = sorted(
        (component for component in data["components"] if component["kind"] == "load"),
        key=lambda load: (load["priority"], load["service_order"], load["id"]),
    )
    sinks: dict[str, int] = {}
    service = {}
    total = 0
    for load in loads:
        sinks[load["id"]] = load["demand_w"]
        served = flow(live | stored, sinks)
        service[load["id"]] = served - total
        total = served
    live_w = flow(live, service)
    # The UPS units go by ID, and each supplies what the ones before it left.
    power = {}
    supply = live_w
    for name in sorted(stored):
        with_it = flow(live | {other for other in stored if other <= name}, service)
        power[name] = with_it - supply
        supply = with_it
    ranges = {
        name: (
            total - flow((live | stored) - {name}, service),
            flow(live | {name}, service) - live_w,
        )
        for name in stored
    }
    return ExpectedPower(
        load_service_w=service,
        live_w=live_w,
        stored_w=total - live_w,
        stored_power_w=power,
        stored_ranges_w={name: (low, high) for name, (low, high) in ranges.items() if low < high},
    )


def three_by_three(cells: Sequence[int], names: Sequence[int]) -> dict[str, Any]:
    """Build three feeds and three loads. A cell with a 1 connects the bus of its row to a load."""
    feeds = [(f"utility-{name}", f"bus-{name}") for name in names]
    return network_data(
        [(utility, "utility", 100) for utility, _bus in feeds]
        + [(bus, "switchgear", 100) for _utility, bus in feeds]
        + [(f"load-{column}", "load", 100) for column in range(3)],
        [(utility, bus, 100) for utility, bus in feeds]
        + [
            (feeds[row][1], f"load-{column}", 100)
            for row in range(3)
            for column in range(3)
            if cells[3 * row + column]
        ],
    )


def best_assignment(cells: Sequence[int]) -> list[int]:
    """Try each way to give a load one feed or none, and keep the best in allocation order."""
    best = [0, 0, 0]
    for feeds in itertools.product((None, 0, 1, 2), repeat=3):
        used = [feed for feed in feeds if feed is not None]
        connected = all(
            feed is None or cells[3 * feed + column] for column, feed in enumerate(feeds)
        )
        if connected and len(set(used)) == len(used):
            best = max(best, [0 if feed is None else 100 for feed in feeds])
    return best


def three_feeds() -> dict[str, Any]:
    """Build three 1 MW paths and three 600 kW loads, each fed from two of the paths."""
    paths = ("a", "b", "c")
    return network_data(
        [(f"utility-{path}", "utility", 1_000_000) for path in paths]
        + [(f"pdu-{path}", "pdu", 1_000_000) for path in paths]
        + [(f"load-{number}", "load", 600_000) for number in (1, 2, 3)],
        [(f"utility-{path}", f"pdu-{path}", 1_000_000) for path in paths]
        + [
            (f"pdu-{path}", f"load-{number}", 1_000_000)
            for number, pair in ((1, "ab"), (2, "bc"), (3, "ca"))
            for path in pair
        ],
    )
