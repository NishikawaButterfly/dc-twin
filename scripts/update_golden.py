"""Pin what the engine computes for each scenario in the repository.

examples/synthetic/expected/golden-computations.json has the hashes of the inputs, the content and
the computation of each run, for one engine version. The content is the result without run_id,
computation_hash and engine_version, so a new version alone does not move its hash. These hashes
say what the engine gives, not that it is right: expected/reference-metrics.json has the values
that were calculated by hand.

With --check, the script compares that file with what the engine gives now. Without it, the script
writes the file again, unless the engine version does not allow what changed. The rules are in
adr/0003-engine-version.md.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any

import dc_twin
from dc_twin.canonical import load_path_strict, sha256_json
from dc_twin.errors import DCTwinError
from dc_twin.validation import parse_scenario, parse_snapshot

ROOT = Path(__file__).resolve().parents[1]
CORPUS = "examples/synthetic/expected/golden-computations.json"
COMMAND = "uv run python scripts/update_golden.py"
DESCRIPTION = (
    "What the engine gives for each scenario in the repository, written by "
    "scripts/update_golden.py. content_hash covers the result without run_id, computation_hash and "
    "engine_version. A run that stops has its error_code instead. These are not expected values."
)
INPUTS = ("docs", "examples", "tests")
IDENTITY = frozenset({"run_id", "computation_hash", "engine_version"})
VERSION = re.compile(r"(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-dev\.([1-9]\d*))?")
# How far one version is from another: what can change between them.
EARLIER, NOTHING, ACCEPTED_INPUTS, CONTENT = range(4)

type Computation = dict[str, str]


def files(kind: str) -> Iterator[tuple[str, dict[str, Any]]]:
    for folder in INPUTS:
        for path in sorted((ROOT / folder).rglob(f"*.{kind}.json")):
            yield path.relative_to(ROOT).as_posix(), load_path_strict(path)


def outcome(design: dict[str, Any], scenario: dict[str, Any]) -> Computation:
    """Run a scenario, and return the hashes of its result or what stopped it."""
    try:
        snapshot = parse_snapshot(design)
        result = dc_twin.simulate(snapshot, parse_scenario(scenario, snapshot))
    except DCTwinError as error:
        return {"error_code": error.code}
    content = {name: value for name, value in result.items() if name not in IDENTITY}
    return {"content_hash": sha256_json(content), "computation_hash": result["computation_hash"]}


def computations() -> dict[str, Computation]:
    """Run each scenario on the design that it names."""
    designs: dict[str, tuple[str, dict[str, Any]]] = {}
    for name, design in files("snapshot"):
        first, _design = designs.setdefault(design["snapshot_id"], (name, design))
        if first != name:
            raise ValueError(f"{first} and {name} have the same snapshot_id.")
    found = {}
    for name, scenario in files("scenario"):
        path, design = designs[scenario["snapshot_id"]]
        inputs = {
            "snapshot": path,
            "snapshot_hash": sha256_json(design),
            "scenario_hash": sha256_json(scenario),
        }
        found[name] = inputs | outcome(design, scenario)
    return found


def same_inputs(old: Computation, new: Computation) -> bool:
    return all(old[name] == new[name] for name in ("snapshot_hash", "scenario_hash"))


def given(computation: Computation) -> str:
    """The content of a run, or what stopped it."""
    name = "error_code" if "error_code" in computation else "content_hash"
    return f"{name} {computation[name]}"


def differences(old: Mapping[str, Any], new: Mapping[str, Any]) -> Iterator[str]:
    """Give a line for each thing in which the committed corpus is not the one of this engine."""
    versions = old["engine_version"], new["engine_version"]
    if versions[0] != versions[1]:
        yield f"{CORPUS} has engine {versions[0]}, not {versions[1]}."
    pinned, computed = old["computations"], new["computations"]
    for name in computed:
        if name not in pinned:
            yield f"{CORPUS} does not have {name}."
        elif not same_inputs(pinned[name], computed[name]):
            yield f"The inputs of {name} changed."
        elif given(pinned[name]) != given(computed[name]):
            yield (
                f"{name} gives other content: {given(computed[name])}, not {given(pinned[name])}."
            )
        elif versions[0] == versions[1] and pinned[name] != computed[name]:
            yield f"{name} gives another computation hash for the same content."
    for name in pinned:
        if name not in computed:
            yield f"{CORPUS} has {name}, which is not in the repository."


def parts(version: str) -> tuple[int, int, int, float]:
    """The numbers of a version, to compare it. Its .dev versions come before a release."""
    match = VERSION.fullmatch(version)
    if match is None:
        raise ValueError(f"{version} is not MAJOR.MINOR.PATCH, with or without -dev.N.")
    major, minor, patch, development = match.groups()
    return int(major), int(minor), int(patch), int(development or 0) or float("inf")


def step(old: str, new: str) -> int:
    """What can change from one engine version to another.

    A new development number allows what the release that it leads to does.
    """
    before, after = parts(old), parts(new)
    if after <= before:
        return NOTHING if after == before else EARLIER
    developed = before[:3] == after[:3] and after[3] != float("inf")
    if after[0] > before[0] or (developed and after[1:3] == (0, 0)):
        return CONTENT
    if after[1] > before[1] or (developed and after[2] == 0):
        return ACCEPTED_INPUTS
    return NOTHING


def refusals(old: Mapping[str, Any], new: Mapping[str, Any]) -> Iterator[str]:
    """Give a line for each change that the engine version does not allow."""
    versions = old["engine_version"], new["engine_version"]
    allowed = step(*versions)
    if allowed == EARLIER:
        yield f"Engine {versions[1]} does not follow {versions[0]}."
        return
    for name, after in new["computations"].items():
        before = old["computations"].get(name)
        if before is None or not same_inputs(before, after) or given(before) == given(after):
            continue
        stopped = before.get("error_code")
        if allowed < (ACCEPTED_INPUTS if stopped else CONTENT):
            what = f"no longer stops with {stopped}" if stopped else "gives other content"
            yield f"{name} {what}. From {versions[0]} to {versions[1]} it cannot."


def fail(heading: str, failures: list[str], advice: str = "") -> int:
    sys.stderr.write(f"{heading}:\n- " + "\n- ".join(failures) + f"\n{advice}")
    return 1


def main() -> int:
    parser = argparse.ArgumentParser(description="Pin what the engine computes.")
    parser.add_argument("--check", action="store_true", help="compare, and write nothing")
    check = parser.parse_args().check
    path = ROOT / CORPUS
    old = load_path_strict(path) if path.exists() else None
    try:
        new = {
            "description": DESCRIPTION,
            "engine_version": dc_twin.ENGINE_VERSION,
            "computations": computations(),
        }
        parts(dc_twin.ENGINE_VERSION)
        failures = list(refusals(old, new)) if old and not check else []
    except ValueError as error:
        failures = [str(error)]
    if failures:
        return fail("No computation was written", failures)
    if check:
        failures = list(differences(old, new)) if old else [f"There is no {CORPUS}."]
        if failures:
            heading = "The golden computations do not match"
            return fail(heading, failures, f"Write it with: {COMMAND}\n")
    else:
        with path.open("w", encoding="utf-8", newline="\n") as file:
            file.write(json.dumps(new, ensure_ascii=False, indent=2) + "\n")
    done = "matches" if check else "has now"
    sys.stdout.write(
        f"{CORPUS} {done} {len(new['computations'])} computations of engine "
        f"{dc_twin.ENGINE_VERSION}.\n"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
