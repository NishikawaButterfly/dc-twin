"""Independent fixture readers and small valid contract builders."""

from __future__ import annotations

import copy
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
