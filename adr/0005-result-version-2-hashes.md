# ADR 0005: Give each result version its own hash rule

- Status: Accepted
- Date: 2026-12-27
- Decision owners: Project maintainers

## Context

A version 1 result records one hash of itself, `computation_hash`. It covers the result without `run_id` and `computation_hash`, so it covers `engine_version`. [ADR 0003](0003-engine-version.md) defines the content of a result, which leaves `engine_version` out, and no field of a version 1 result records its hash. A reader has to compute it to tell a new engine version from a new behavior.

Version 2 of the result contract is being drafted. It adds `producer`, which names the package version and the Python version that wrote the result. These say where a result was written, and not what it is. A hash that covered them would differ between two Python versions for the same computation.

## Decision

The result contract a result names in `schema_version` decides which fields each hash leaves out. `src/dc_twin/results.py` holds the rule of each version.

| Result version | `computation_hash` leaves out | Content hash leaves out |
|---|---|---|
| 1.0.0 | `run_id`, `computation_hash` | `run_id`, `computation_hash`, `engine_version`; no field records it |
| 2.0.0 | `run_id`, `computation_hash`, `producer` | `run_id`, `computation_hash`, `content_hash`, `engine_version`, `producer`; `content_hash` records it |

In both versions a hash is the SHA-256 ([FIPS 180-4](https://csrc.nist.gov/pubs/fips/180-4/upd1/final)) of the canonical JSON of what it covers, as section 6 of the [model specification](../docs/MODEL_SPECIFICATION.md) defines it, and `run_id` is `run-` followed by the first 16 hexadecimal digits of `computation_hash`.

In version 2, `computation_hash` covers `content_hash` and `engine_version`. A result has its integrity when `content_hash`, `computation_hash` and `run_id` are the ones that its fields give. A result of a version without a rule is not verified. A value that is not a JSON object is not verified either.

The draft of the version 2 contract is `contracts/result/v2/schema.json`. It follows JSON Schema draft 2020-12, as the version 1 contracts do, and it takes no field that it does not name.

## Compatibility and migration

- The version 1 rule is the one the engine uses. Version 1 results keep their hashes and run IDs.
- The engine still writes version 1 results, and no command or route writes a version 2 result, so there is nothing to migrate.
- The draft is not released. `contracts/FROZEN.json` does not pin it, and it can change until a release freezes it.

## Consequences

### Positive

- Two version 2 results that have their integrity and record the same `content_hash` have the same content, whatever engine version and Python version wrote them.
- An edit of `engine_version` shows, because `computation_hash` covers it.

### Negative

- A reader has to know the version of a result before checking a hash.
- The hashes do not show an edit of `producer`.
