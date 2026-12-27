"""The hashes of a result, by the version of the result contract that it names.

A result carries hashes of itself, so a hash cannot cover the whole document. Each version of the
contract says which fields a hash leaves out:

- Version 1 stores one hash of the result. computation_hash covers the result without run_id and
  computation_hash. The content, which no field of a version 1 result records, is that again
  without engine_version.
- Version 2 stores both. content_hash covers the result without run_id, computation_hash,
  content_hash, engine_version and producer. computation_hash covers the result without run_id,
  computation_hash and producer, so it binds the engine version and the content hash.

In both, a hash is the SHA-256 of the canonical JSON of what it covers, and run_id is "run-"
followed by the first 16 hexadecimal digits of computation_hash.

A result also records the hashes of its snapshot and of its scenario. Version 1 keeps them at the
top level, as snapshot_hash and scenario_hash. Version 2 keeps them under inputs, as
inputs.snapshot.hash and inputs.scenario.hash.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from dc_twin.canonical import sha256_json
from dc_twin.errors import ContractError

_IDENTITY = frozenset({"run_id", "computation_hash"})
# For each schema_version, the fields that the computation hash and the content hash leave out.
_NOT_HASHED: Mapping[str, tuple[frozenset[str], frozenset[str]]] = {
    "1.0.0": (_IDENTITY, _IDENTITY | {"engine_version"}),
    "2.0.0": (
        _IDENTITY | {"producer"},
        _IDENTITY | {"producer", "content_hash", "engine_version"},
    ),
}
# The versions whose results record their content hash.
_STORES_CONTENT_HASH = frozenset({"2.0.0"})
# For each schema_version, where a result keeps the hash of its snapshot and of its scenario.
_INPUT_HASHES: Mapping[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "1.0.0": (("snapshot_hash",), ("scenario_hash",)),
    "2.0.0": (("inputs", "snapshot", "hash"), ("inputs", "scenario", "hash")),
}


def _rule(result: Mapping[str, Any]) -> tuple[frozenset[str], frozenset[str]]:
    version = result.get("schema_version")
    if not isinstance(version, str) or version not in _NOT_HASHED:
        raise ContractError(
            "result.unknown_version",
            f"No hash rule is defined for a result with schema_version {version!r}.",
        )
    return _NOT_HASHED[version]


def _hash_without(result: Mapping[str, Any], names: frozenset[str]) -> str:
    return sha256_json({name: value for name, value in result.items() if name not in names})


def _at(result: Mapping[str, Any], path: tuple[str, ...]) -> Any:
    value: Any = result
    for name in path:
        value = value[name]
    return value


def computation_hash(result: Mapping[str, Any]) -> str:
    """The computation hash that the result's own version of the contract gives it."""

    return _hash_without(result, _rule(result)[0])


def content_hash(result: Mapping[str, Any]) -> str:
    """The content hash of the result: it covers neither the engine version nor the producer."""

    return _hash_without(result, _rule(result)[1])


def input_hashes(result: Mapping[str, Any]) -> tuple[str, str]:
    """The hash of the snapshot and the hash of the scenario that the result records."""

    _rule(result)
    snapshot, scenario = _INPUT_HASHES[result["schema_version"]]
    return str(_at(result, snapshot)), str(_at(result, scenario))


def run_id(computation_hash: str) -> str:
    """The run ID that a computation hash gives."""

    return f"run-{computation_hash[:16]}"


def verify_integrity(result: object) -> bool:
    """Whether the hashes and the run ID that a result records are the ones its fields give.

    A value that is not a JSON object is not verified, and neither is a result of a version that
    has no hash rule here. The answer for both is False.
    """

    if not isinstance(result, Mapping):
        return False
    try:
        computed = computation_hash(result)
        content = content_hash(result)
    except ContractError:
        return False
    if result.get("schema_version") in _STORES_CONTENT_HASH and (
        result.get("content_hash") != content
    ):
        return False
    return result.get("computation_hash") == computed and result.get("run_id") == run_id(computed)
