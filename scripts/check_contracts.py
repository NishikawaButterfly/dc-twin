"""Check the committed contracts and documents, deterministic replay, and web safety sinks."""

from __future__ import annotations

import json
import re
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator, SchemaError, ValidationError

from dc_twin.canonical import load_path_strict
from dc_twin.engine import simulate
from dc_twin.errors import DCTwinError
from dc_twin.reference import ReferenceCatalog

ROOT = Path(__file__).resolve().parents[1]
MINIMUM_CONTRACT_FILES = 3
# Every JSON file in these directories is a document that must validate against the contract its
# schema_id and schema_version name, unless it is listed below because no contract governs it.
DOCUMENT_DIRECTORIES = ("docs", "examples", "tests")
NOT_DOCUMENTS = frozenset(
    {
        # The reasons for the hashes that no run gives, which scripts/check_docs.py reads.
        "docs/hash-allowlist.json",
        # The runs that the documents quote, with their hashes.
        "docs/user-guide/fixtures/manifest.json",
        # What the engine gives for each scenario, which scripts/update_golden.py writes.
        "examples/synthetic/expected/golden-computations.json",
        # The hand-calculated values that scripts/check_reference_results.py reads.
        "examples/synthetic/expected/reference-metrics.json",
        # The command that wrote each legacy result, and the SHA-256 of the result.
        "tests/fixtures/legacy/manifest.json",
        # The states of the engine that the tests of the page compare with, which
        # scripts/update_topology_cases.py writes.
        "tests/web/topology-cases.json",
        # The layouts of four designs that the tests of the page compare with, which
        # tests/web/update-topology-layouts.js writes.
        "tests/web/topology-layouts.json",
    }
)
MAXIMUM_ERRORS_SHOWN = 5
MAXIMUM_MESSAGE_LENGTH = 200


def closest(error: ValidationError | SchemaError) -> ValidationError | SchemaError:
    """For a value that matches none of several alternatives, an error of the closest one.

    The closest is the one with the fewest errors. A component or an event says in its kind
    which alternative it is meant to be, so one of another kind is no candidate. When every
    alternative is of another kind, the error stays the one about the whole value.
    """
    alternatives: dict[Any, list[ValidationError]] = {}
    for inner in error.context or ():
        alternatives.setdefault(inner.schema_path[0], []).append(inner)
    candidates = [
        found
        for found in alternatives.values()
        if not any(tuple(inner.path) == ("kind",) for inner in found)
    ]
    return closest(min(candidates, key=len)[0]) if candidates else error


def describe(error: ValidationError | SchemaError) -> str:
    """Say where in a document an error is, what is wrong there, and the rule that says so.

    The message quotes the whole value, so the middle of a long one is left out.
    """
    error = closest(error)
    message = error.message
    if len(message) > MAXIMUM_MESSAGE_LENGTH:
        kept = MAXIMUM_MESSAGE_LENGTH // 2
        message = f"{message[:kept]} [...] {message[-kept:]}"
    limit = f" {error.validator_value}" if type(error.validator_value) is int else ""
    return f"{error.json_path}: {message} ({error.validator}{limit})"


def required_value(schema: dict[str, Any], field: str) -> Any:
    """The const of a field in a schema, or None without one or when the field is optional."""
    rule = schema.get("properties", {}).get(field)
    if not isinstance(rule, dict) or field not in schema.get("required", ()):
        return None
    return rule.get("const")


def load_contracts() -> tuple[dict[tuple[str, str], Draft202012Validator], list[str]]:
    """Read the committed JSON Schemas.

    Return a validator for each one that documents can name, under the schema_id and
    schema_version that it requires, and a line for each one that cannot be used.
    """
    contracts: dict[tuple[str, str], Draft202012Validator] = {}
    names: dict[tuple[str, str], str] = {}
    failures: list[str] = []
    paths = sorted(
        path
        for path in (ROOT / "contracts").rglob("*.json")
        # The generated OpenAPI document is an OpenAPI 3.x file, not a JSON Schema, and
        # FROZEN.json lists the hashes of the version 1 contracts.
        if "openapi" not in path.parts and path.name != "FROZEN.json"
    )
    if len(paths) < MINIMUM_CONTRACT_FILES:
        failures.append("Expected at least three committed JSON contract files.")
    for path in paths:
        name = path.relative_to(ROOT).as_posix()
        try:
            schema = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            failures.append(f"{name} is invalid JSON: {exc}")
            continue
        if (
            not isinstance(schema, dict)
            or schema.get("$schema") != "https://json-schema.org/draft/2020-12/schema"
        ):
            failures.append(f"{name} is not declared as JSON Schema 2020-12.")
            continue
        try:
            Draft202012Validator.check_schema(schema)
        except SchemaError as exc:
            failures.append(f"{name} is not a valid JSON Schema: {describe(exc)}")
            continue
        schema_id = required_value(schema, "schema_id")
        schema_version = required_value(schema, "schema_version")
        if not isinstance(schema_id, str) or not isinstance(schema_version, str):
            failures.append(
                f"{name} does not require a schema_id and a schema_version with a const string"
                " each. A document names its contract by these two."
            )
            continue
        key = (schema_id, schema_version)
        if key in names:
            failures.append(f"{name} governs the same documents as {names[key]}.")
            continue
        names[key] = name
        contracts[key] = Draft202012Validator(schema)
    return contracts, failures


def committed_documents() -> tuple[dict[str, Any], list[str]]:
    """Read the documents in DOCUMENT_DIRECTORIES, by path, and say which ones cannot be read."""
    documents: dict[str, Any] = {}
    failures: list[str] = []
    for directory in DOCUMENT_DIRECTORIES:
        for path in sorted((ROOT / directory).rglob("*.json")):
            name = path.relative_to(ROOT).as_posix()
            if name in NOT_DOCUMENTS:
                continue
            try:
                # Of any size: a result is often over the 1 MiB that this reads by default.
                documents[name] = load_path_strict(path, max_bytes=sys.maxsize)
            except DCTwinError as exc:
                failures.append(f"{name}: {exc.message}")
    return documents, failures


def validate_documents(documents: Mapping[str, Any]) -> list[str]:
    """Validate each document against the committed contract that it names.

    Return a line for each document that names none, and for each error in the others. For a
    document with more than MAXIMUM_ERRORS_SHOWN errors, the last line counts the rest.
    """
    contracts, _failures = load_contracts()
    failures: list[str] = []
    for name, document in documents.items():
        fields = document if isinstance(document, dict) else {}
        schema_id, schema_version = fields.get("schema_id"), fields.get("schema_version")
        if not isinstance(schema_id, str) or not isinstance(schema_version, str):
            failures.append(
                f"{name}: it has no schema_id and schema_version to name its contract. If none"
                " governs it, add it to NOT_DOCUMENTS in scripts/check_contracts.py."
            )
            continue
        contract = contracts.get((schema_id, schema_version))
        if contract is None:
            failures.append(
                f"{name}: no contract has schema_id {schema_id!r} and schema_version"
                f" {schema_version!r}."
            )
            continue
        errors = [f"{name}: {describe(error)}" for error in contract.iter_errors(document)]
        failures.extend(errors[:MAXIMUM_ERRORS_SHOWN])
        if len(errors) > MAXIMUM_ERRORS_SHOWN:
            failures.append(f"{name}: {len(errors) - MAXIMUM_ERRORS_SHOWN} more errors.")
    return failures


def main() -> int:
    contracts, failures = load_contracts()
    documents, unreadable = committed_documents()
    failures.extend(unreadable)
    committed = len(documents)
    try:
        catalog = ReferenceCatalog.load()
        for reference in catalog.scenarios.values():
            snapshot = catalog.snapshot_for(reference.scenario).snapshot
            first = simulate(snapshot, reference.scenario)
            second = simulate(snapshot, reference.scenario)
            if first["computation_hash"] != second["computation_hash"]:
                failures.append(f"Replay drift for {reference.scenario.scenario_id}.")
            documents[f"the result of {reference.scenario.scenario_id}"] = first
    except Exception as exc:
        failures.append(f"Reference contract validation failed: {exc}")
    failures.extend(validate_documents(documents))
    failures.extend(
        f"Unsafe web sink matched in web/{path.name}: {pattern}"
        for path in sorted((ROOT / "web").glob("*.js"))
        for pattern in (r"\.innerHTML\b", r"\beval\s*\(", r"new\s+Function\s*\(")
        if re.search(pattern, path.read_text(encoding="utf-8"))
    )
    if failures:
        sys.stderr.write("Contract checks failed:\n- " + "\n- ".join(failures) + "\n")
        return 1
    sys.stdout.write(
        f"Validated {len(contracts)} contracts, {committed} committed documents, and the results"
        f" of {len(catalog.scenarios)} reference scenarios.\n"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
