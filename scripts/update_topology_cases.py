"""Record the state that the engine has at the steps of a few runs, for the tests of the page.

The page works out the state of each component from a design and a result. It has a small part of
the rules of the engine for that, and nothing else would say when the two no longer agree.
tests/web/topology-cases.json has what web/topology.js reads of each run, and beside it the state
that the engine had at the same step. tests/web/topology.test.js compares the two.

The state is taken from the engine while it runs, and the script stops when the hash of a state is
not the one that the result gives for that step. Of each run it keeps the steps at which the state,
a flow or the batteries that are empty are not those of the step before.

With --check, the script compares the file with what the engine gives now. Without it, the script
writes the file again.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any

from dc_twin import engine
from dc_twin.canonical import load_path_strict, sha256_json
from dc_twin.errors import DCTwinError
from dc_twin.validation import parse_scenario, parse_snapshot

ROOT = Path(__file__).resolve().parents[1]
CASES = "tests/web/topology-cases.json"
COMMAND = "uv run python scripts/update_topology_cases.py"
DESCRIPTION = (
    "What the engine gives at the steps of some runs, and the state that it had there, written by "
    "scripts/update_topology_cases.py. tests/web/topology.test.js reads it."
)
REFERENCE = "examples/synthetic"
GUIDE = "docs/user-guide/fixtures"
ALLOCATION = "tests/fixtures/allocation"
OVERLAP = "tests/fixtures/overlap"
# The scenarios of the repository that the cases come from, each with its design.
SCENARIOS = {
    f"{REFERENCE}/scenarios/composite-failure.scenario.json": f"{REFERENCE}/reference-2n",
    f"{REFERENCE}/scenarios/generator-success.scenario.json": f"{REFERENCE}/reference-2n",
    f"{REFERENCE}/scenarios/healthy.scenario.json": f"{REFERENCE}/reference-2n",
    f"{REFERENCE}/scenarios/n-plus-1-ups-failure.scenario.json": f"{REFERENCE}/reference-n-plus-1",
    f"{REFERENCE}/scenarios/n-utility-loss.scenario.json": f"{REFERENCE}/reference-n",
    f"{GUIDE}/feed-loss-2n.scenario.json": f"{GUIDE}/guide-2n",
    f"{GUIDE}/maint-overlap.scenario.json": f"{GUIDE}/guide-2n",
    f"{GUIDE}/priority.scenario.json": f"{GUIDE}/guide-priority",
    f"{GUIDE}/strand.scenario.json": f"{GUIDE}/guide-strand",
    f"{ALLOCATION}/stored-split.scenario.json": f"{ALLOCATION}/stored-split",
    f"{ALLOCATION}/two-feeds.scenario.json": f"{ALLOCATION}/two-feeds",
    f"{OVERLAP}/failure-in-maintenance.scenario.json": "tests/fixtures/legacy/minimal",
    f"{OVERLAP}/maintenance-in-failure.scenario.json": "tests/fixtures/legacy/minimal",
}


def _status(seconds: int, kind: str, component_id: str, status: str) -> dict[str, Any]:
    return {
        "id": f"{kind}-{seconds}",
        "time_ms": seconds * 1_000,
        "kind": kind,
        "component_id": component_id,
        "status": status,
    }


def _demand(seconds: int, load_id: str, demand_w: int) -> dict[str, Any]:
    return {
        "id": f"load_step-{seconds}",
        "time_ms": seconds * 1_000,
        "kind": "load_step",
        "component_id": load_id,
        "demand_w": demand_w,
    }


# No scenario of the repository starts a generator after a start that failed, stops one that runs,
# or changes two demands in a shortage. This one does, on the 2N reference design.
MADE_UP_DESIGN = f"{REFERENCE}/reference-2n"
MADE_UP = {
    "schema_id": "dc-twin.scenario",
    "schema_version": "1.0.0",
    "scenario_id": "MADE-UP-GENERATOR-AND-DEMANDS",
    "label": "Starts and stops of a generator, and demands that change in a shortage",
    "snapshot_id": "reference-2n",
    "horizon_ms": 120_000,
    "resolution_ms": 5_000,
    "data_classification": "synthetic",
    "events": [
        _status(10, "component_failure", "utility-a", "failed"),
        _status(25, "generator_start_failure", "generator-a", "failed"),
        _status(30, "generator_running", "generator-a", "available"),
        {
            "id": "atomic_transfer-35",
            "time_ms": 35_000,
            "kind": "atomic_transfer",
            "open_connection_ids": ["utility-a-to-ats-a"],
            "close_connection_ids": ["generator-a-to-ats-a"],
        },
        _status(40, "maintenance_start", "generator-a", "maintenance"),
        _status(45, "generator_start_failure", "generator-a", "failed"),
        _status(50, "maintenance_end", "generator-a", "available"),
        _status(55, "component_restore", "generator-a", "available"),
        _status(60, "generator_running", "generator-a", "available"),
        _status(65, "component_failure", "generator-a", "failed"),
        _status(70, "component_restore", "generator-a", "available"),
        _status(75, "generator_running", "generator-a", "available"),
        _status(80, "maintenance_start", "pdu-b", "maintenance"),
        _demand(85, "it-load-1", 600_000),
        _demand(90, "it-load-2", 0),
        _status(95, "maintenance_end", "pdu-b", "available"),
        _demand(100, "it-load-2", 300_000),
    ],
}


def _run(design: dict[str, Any], scenario: dict[str, Any]) -> tuple[dict[str, Any], list[Any]]:
    """Run a scenario, and give its result and the state that the engine had at each step."""
    states = []
    segment = engine._segment

    def recorded(**values: Any) -> dict[str, Any]:
        states.append(values["state"].canonical())
        return segment(**values)

    snapshot = parse_snapshot(design)
    engine._segment = recorded
    try:
        result = engine.simulate(snapshot, parse_scenario(scenario, snapshot))
    finally:
        engine._segment = segment
    return result, states


def _shown(step: Mapping[str, Any]) -> dict[str, Any]:
    """What a step has to have otherwise than the one before it, to be kept."""
    state = {name: value for name, value in step["state"].items() if name != "battery_energy_mj"}
    empty = [name for name, energy_mj in step["battery_energy_mj"].items() if energy_mj == 0]
    flows = {
        name: step[name]
        for name in ("source_power_w", "load_service_w", "connection_flow_w", "demand_w")
    }
    return {"state": state, "empty": empty, **flows}


def case(name: str, design_path: str, scenario: dict[str, Any]) -> dict[str, Any]:
    """Give what the page reads of one run, and the state of the engine at each step that it has."""
    path = f"{design_path}.snapshot.json"
    result, states = _run(load_path_strict(ROOT / path), scenario)
    steps: list[dict[str, Any]] = []
    before = None
    for segment, state in zip(result["timeline"], states, strict=True):
        if sha256_json(state) != segment["state_hash"]:
            raise ValueError(
                f"{name}: the state at {segment['start_ms']} ms does not have the hash of its step."
            )
        step = {
            field: segment[field]
            for field in (
                "start_ms",
                "demand_w",
                "unserved_w",
                "battery_energy_mj",
                "source_power_w",
                "load_service_w",
                "connection_flow_w",
            )
        } | {"state": state}
        shown = _shown(step)
        if shown != before:
            steps.append(step)
        before = shown
    transitions = [
        {field: transition[field] for field in ("time_ms", "event_kind", "target_id")}
        for transition in result["transitions"]
    ]
    return {"scenario": name, "snapshot": path, "transitions": transitions, "steps": steps}


def cases() -> list[dict[str, Any]]:
    found = [
        case(name, design, load_path_strict(ROOT / name)) for name, design in SCENARIOS.items()
    ]
    return [*found, case(MADE_UP["scenario_id"], MADE_UP_DESIGN, MADE_UP)]


def written(found: list[dict[str, Any]]) -> str:
    """Write the cases with a line for each transition and each step, so that a change is seen."""

    def rows(items: list[Any]) -> str:
        return ",\n".join(f"        {json.dumps(item, ensure_ascii=False)}" for item in items)

    blocks = [
        "    {\n"
        f'      "scenario": {json.dumps(item["scenario"])},\n'
        f'      "snapshot": {json.dumps(item["snapshot"])},\n'
        f'      "transitions": [\n{rows(item["transitions"])}\n      ],\n'
        f'      "steps": [\n{rows(item["steps"])}\n      ]\n'
        "    }"
        for item in found
    ]
    return (
        f'{{\n  "description": {json.dumps(DESCRIPTION)},\n'
        '  "cases": [\n' + ",\n".join(blocks) + "\n  ]\n}\n"
    )


def differences(text: str, found: list[dict[str, Any]]) -> Iterator[str]:
    """Give a line for each case in which the committed file is not what the engine gives."""
    if text == written(found):
        return
    try:
        old = {item["scenario"]: item for item in json.loads(text)["cases"]}
    except (ValueError, KeyError, TypeError):
        yield f"{CASES} does not have the form that this script writes."
        return
    new = {item["scenario"]: item for item in found}
    named = [f"{CASES} does not have {name}." for name in new if name not in old]
    named += [f"{CASES} has {name}, which the script does not run." for name in old.keys() - new]
    named += [
        f"{name} gives other steps or states."
        for name, item in new.items()
        if name in old and old[name] != item
    ]
    yield from named or [f"{CASES} has the cases in another order or form."]


def fail(heading: str, failures: list[str], advice: str = "") -> int:
    sys.stderr.write(f"{heading}:\n- " + "\n- ".join(failures) + f"\n{advice}")
    return 1


def main() -> int:
    parser = argparse.ArgumentParser(description="Record the states of the engine for the page.")
    parser.add_argument("--check", action="store_true", help="compare, and write nothing")
    check = parser.parse_args().check
    path = ROOT / CASES
    try:
        found = cases()
    except (DCTwinError, ValueError) as error:
        return fail("No case was written", [str(error)])
    if check:
        # Read as text, so a checkout with CRLF line endings is the same file.
        text = path.read_text(encoding="utf-8") if path.exists() else None
        failures = [f"There is no {CASES}."] if text is None else list(differences(text, found))
        if failures:
            heading = "The cases of the page do not match the engine"
            return fail(heading, failures, f"Write them with: {COMMAND}\n")
    else:
        with path.open("w", encoding="utf-8", newline="\n") as file:
            file.write(written(found))
    steps = sum(len(item["steps"]) for item in found)
    done = "matches" if check else "has now"
    sys.stdout.write(f"{CASES} {done} {steps} steps of {len(found)} runs.\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
