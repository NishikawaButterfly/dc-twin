"""What differs between two results, from their inputs to their first moment apart."""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Iterator, Mapping, Sequence
from typing import Any

from dc_twin.errors import ContractError

# What a segment says about every millisecond of it. The battery energy is that of its end.
_STEADY = (
    "demand_w",
    "served_w",
    "unserved_w",
    "stranded_capacity_w",
    "redundancy_state",
    "load_service_w",
    "source_power_w",
    "connection_flow_w",
)


def check_result(value: Any, label: str) -> dict[str, Any]:
    """Refuse a document without the parts of a result that a comparison reads."""

    if not isinstance(value, dict):
        raise ContractError("result.invalid", f"The {label} result is not an object.")
    for part in ("metrics", "scenario"):
        if not isinstance(value.get(part), dict):
            raise ContractError("result.invalid", f"The {label} result has no {part} object.")
    for part in ("timeline", "transitions", "alarms"):
        entries = value.get(part)
        if not isinstance(entries, list) or not all(isinstance(entry, dict) for entry in entries):
            raise ContractError(
                "result.invalid", f"The {label} result has no {part} array of objects."
            )
    for segment in value["timeline"]:
        if not all(type(segment.get(name)) is int for name in ("start_ms", "end_ms")):
            raise ContractError(
                "result.invalid", f"The {label} result has a timeline segment without its times."
            )
    return value


def compare_results(left: dict[str, Any], right: dict[str, Any]) -> dict[str, Any]:
    """Name each part in which two results differ, with the details of those a reader asks for."""

    comparison = {
        "left_run_id": left.get("run_id"),
        "right_run_id": right.get("run_id"),
        "same_computation": left.get("computation_hash") == right.get("computation_hash"),
        "differs_in": [
            name for name in _by_key(left, right) if name not in {"run_id", "computation_hash"}
        ],
        "differences": _by_key(_basis(left), _basis(right)),
        "metric_differences": _by_key(left["metrics"], right["metrics"]),
        "alarm_differences": _one_sided(_alarms(left), _alarms(right)),
        "transition_differences": _one_sided(_transitions(left), _transitions(right)),
        "timeline_segments": {"left": len(left["timeline"]), "right": len(right["timeline"])},
        "first_timeline_difference": _first_difference(left["timeline"], right["timeline"]),
    }
    # The IDs of the UPS units can be the reason for a difference then.
    sides = [
        side
        for side, result in (("left", left), ("right", right))
        if isinstance(explanations := result.get("explanations"), dict)
        and "stored_split_not_unique" in explanations
    ]
    return comparison | ({"stored_split_not_unique": sides} if sides else {})


def _basis(result: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "snapshot_hash": result.get("snapshot_hash"),
        "scenario_hash": result.get("scenario_hash"),
        "engine_version": result.get("engine_version"),
        "horizon_ms": result["scenario"].get("horizon_ms"),
    }


def _by_key(left: dict[str, Any], right: dict[str, Any]) -> dict[str, Any]:
    return {
        key: {"left": left.get(key), "right": right.get(key)}
        for key in sorted(left | right)
        if left.get(key) != right.get(key)
    }


def _alarms(result: Mapping[str, Any]) -> Iterator[str]:
    for alarm in result["alarms"]:
        yield json.dumps({name: alarm.get(name) for name in ("time_ms", "code", "component_id")})


def _transitions(result: Mapping[str, Any]) -> Iterator[str]:
    for transition in result["transitions"]:
        # Two scenarios can give one event other IDs. Only a transfer has nothing else to its name.
        subject = "event_id" if transition.get("target_id") is None else "target_id"
        yield json.dumps(
            {name: transition.get(name) for name in ("time_ms", "event_kind", subject)}
        )


def _one_sided(left: Iterator[str], right: Iterator[str]) -> dict[str, list[dict[str, Any]]]:
    """List the entries that only one side has, as often as it has them more than the other."""

    of_left, of_right = Counter(left), Counter(right)
    return {
        side: [json.loads(entry) for entry in only.elements()]
        for side, only in (("left", of_left - of_right), ("right", of_right - of_left))
    }


def _first_difference(
    left: Sequence[Mapping[str, Any]], right: Sequence[Mapping[str, Any]]
) -> dict[str, Any] | None:
    """Find the first time span in which the two runs are not in the same state.

    The spans go from each boundary of either timeline to the next. So two runs that only cut the
    same story into other segments have no difference.
    """

    at_left = at_right = 0
    while at_left < len(left) and at_right < len(right):
        one, other = left[at_left], right[at_right]
        end_ms = min(one["end_ms"], other["end_ms"])
        end_together = one["end_ms"] == other["end_ms"]
        names = (*_STEADY, "battery_energy_mj") if end_together else _STEADY
        differences = {
            name: _by_key(one[name], other[name])
            if isinstance(one.get(name), dict) and isinstance(other.get(name), dict)
            else {"left": one.get(name), "right": other.get(name)}
            for name in names
            if one.get(name) != other.get(name)
        }
        if differences:
            return {
                "start_ms": max(one["start_ms"], other["start_ms"]),
                "end_ms": end_ms,
                "differences": differences,
            }
        at_left += one["end_ms"] == end_ms
        at_right += other["end_ms"] == end_ms
    return None
