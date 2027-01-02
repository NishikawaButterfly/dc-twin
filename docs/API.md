# API Reference

## Scope

The API runs only the allowlisted synthetic fixtures shipped with the application. It does not accept arbitrary facility topologies, ingest telemetry, or expose an equipment-control route. All modeled results are deterministic active-power capacity results, not AC power-flow, protection, safety, control, or certification outputs.

The OpenAPI document is served at `/api/v1/openapi.json` and interactive documentation at `/api/docs`.

## Conventions

- JSON requests and responses use UTF-8 and snake_case field names.
- Normative values use integer watts, millijoules, milliseconds, and parts per million.
- Successful JSON responses use `application/json`.
- Errors use `application/problem+json` in the RFC 9457 Problem Details shape.
- Every response carries `X-Request-ID`. A valid client-supplied `X-Request-ID` is echoed; otherwise the server creates one.
- A `HEAD` request to a path that takes `GET` gets the status and the header fields of the `GET`, and no body. That holds for errors too. `Content-Length`, where the `GET` has it, is the length of the body of the `GET`. The server does the same work for both. The `Allow` header of a `405` lists `HEAD` wherever it lists `GET`, and a path that takes only `POST` refuses `HEAD`.
- `run_id` is content-addressed as `run-` plus the first 16 hexadecimal characters of the computation hash.
- `engine_version` is the version of the simulation engine. The version of the dc-twin package is `info.version` in the OpenAPI document. The two move separately. [ADR 0003](../adr/0003-engine-version.md) says what another engine version means for a result.

## Reference-scenario catalog

### `GET /api/v1/reference-scenarios`

Returns the allowlisted synthetic scenarios available in this engine build, and the designs that they run on.

Response: `200 OK`. In this example, `designs` is cut short where it has an ellipsis:

```json
{
  "engine_version": "2.0.0-dev.5",
  "data_classification": "synthetic",
  "disclaimer": "Deterministic active-power capacity simulation; not AC power flow, protection, safety, control, or certification.",
  "scenarios": [
    {
      "scenario_id": "REF-DC-2N-001",
      "label": "PDU B maintenance, utility A loss, generator failure, and path B restoration",
      "description": "Composite maintenance, utility loss, generator-start failure, UPS depletion, and service restoration.",
      "modeled_redundancy": "event_dependent",
      "horizon_ms": 600000,
      "event_count": 6,
      "data_classification": "synthetic"
    },
    {
      "scenario_id": "REF-DC-2N-GEN-SUCCESS",
      "label": "PDU B maintenance with utility A loss and successful generator A transfer",
      "description": "Planned path maintenance followed by utility loss, UPS bridge, and successful generator start.",
      "modeled_redundancy": "event_dependent",
      "horizon_ms": 600000,
      "event_count": 5,
      "data_classification": "synthetic"
    },
    {
      "scenario_id": "REF-DC-2N-HEALTHY",
      "label": "Healthy 2N reference operation",
      "description": "Healthy two-path reference operation with no injected events.",
      "modeled_redundancy": "two_n",
      "horizon_ms": 600000,
      "event_count": 0,
      "data_classification": "synthetic"
    },
    {
      "scenario_id": "REF-DC-N-001",
      "label": "Utility N loss, UPS ride-through to depletion, and utility restoration",
      "description": "Single-path utility loss, UPS ride-through to depletion, and utility restoration.",
      "modeled_redundancy": "event_dependent",
      "horizon_ms": 600000,
      "event_count": 2,
      "data_classification": "synthetic"
    },
    {
      "scenario_id": "REF-DC-NP1-001",
      "label": "UPS R2 failure with immediate reserve pickup and delayed reserve input closure",
      "description": "Single UPS failure absorbed by the reserve UPS with a bounded battery bridge.",
      "modeled_redundancy": "event_dependent",
      "horizon_ms": 600000,
      "event_count": 3,
      "data_classification": "synthetic"
    }
  ],
  "designs": {
    "56b8365e147fafdc4834152664f19af00bbc381a593ebbde06ed533d6283e27f": {
      "schema_id": "dc-twin.electrical-design-snapshot",
      "schema_version": "1.0.0",
      "snapshot_id": "reference-2n",
      ...
    },
    ...
  }
}
```

Catalog metadata is descriptive. `modeled_redundancy` is not a Tier, code, or engineering-compliance classification.

`designs` has one entry for each reference design, in the order of their `snapshot_id`. Several scenarios can run on one design. The key of an entry is the snapshot hash of the design, which is the `snapshot_hash` of every result made from it. The value is the whole [Electrical Design Snapshot v1](../contracts/electrical-design-snapshot/v1/schema.json) document. To check an entry, compare its key with the SHA-256 of the [canonical JSON](MODEL_SPECIFICATION.md#6-canonicalization-and-replay) of its value.

## Create or retrieve a deterministic run

### `POST /api/v1/reference-scenarios/{scenario_id}/runs`

Runs the named allowlisted fixture. The request has no body. The same fixture and engine version produce the same computation hash and content-addressed run ID.

Response: `200 OK` with a complete [`SimulationResult` v1](../contracts/result/v1/schema.json).

| Top-level field | Meaning |
|---|---|
| `schema_id`, `schema_version`, `engine_version` | Exact interpretation boundary |
| `run_id` | Content-addressed run locator |
| `snapshot_hash`, `scenario_hash`, `computation_hash` | Canonical provenance and replay evidence |
| `scenario` | Scenario identity, label, and horizon |
| `metrics` | Exact integrated energy, service, interruption, extrema, stranded capacity, and worst modeled state |
| `timeline` | Half-open constant-state segments with flows, battery energy, causal events, and state hashes |
| `transitions`, `alarms` | External and derived state evidence |
| `telemetry` | Deterministically derived points, each marked synthetic |
| `explanations` | Formula, input, event, and interpretation links for key metrics, `stored_split_not_unique` when the IDs of the UPS units decided how they share the load, and, in every completed result, `end_of_study`: what the state at the end of the study would serve and what each UPS still holds, in [a fixed form](MODEL_SPECIFICATION.md#57-the-end-of-the-study) |

Errors:

- `404 reference.scenario_not_found` when the identifier is not allowlisted.
- `413` for a bounded-resource violation discovered during execution.
- `422` for a contract, topology, or invariant rejection.
- `500 storage.run_id_collision` when another computation already holds the run ID. A run ID has the first 16 of the 64 characters of the computation hash. Nothing is saved, and the ID keeps giving the earlier result.

A run of a computation that is already retained returns the retained document.

## Retrieve a retained run

### `GET /api/v1/runs/{run_id}`

Returns the exact retained result payload.

Responses:

- `200 OK` with a complete `SimulationResult` v1.
- `404 run.not_found` when the identifier is invalid, unknown, evicted from the memory adapter, or absent from the configured PostgreSQL store.

Run IDs are locators, not authorization credentials. The reference API has no user authorization and must not be exposed to an untrusted network.

## Verify deterministic replay

### `POST /api/v1/runs/{run_id}/replay`

Runs the bundled snapshot and scenario of the retained run again and says whether they give the retained result, or why not. The request has no body. Replay does not mutate the original record or insert a replacement.

Response: `200 OK`

```json
{
  "run_id": "run-0123456789abcdef",
  "verdict": "reproduced",
  "matches": true,
  "content_identical": true,
  "differences": {},
  "expected_computation_hash": "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
  "actual_computation_hash": "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
  "replay_run_id": "run-0123456789abcdef"
}
```

`verdict` is the first of these that applies:

| `verdict` | Meaning |
|---|---|
| `integrity_failure` | The retained result is not the one that its computation hash and run ID were made from. Something changed it after the run |
| `inputs_changed` | The bundled snapshot or scenario is not the one of the run |
| `engine_version_differs` | Another engine version wrote the retained result. The computation hash covers the version, so the hashes cannot match |
| `determinism_defect` | The same engine version gives another result for the same inputs. Fail the release or the operational verification, and report it |
| `reproduced` | The run gives the retained result again. `matches` is `true` for this verdict only |

`differences` has the `snapshot_hash`, the `scenario_hash` and the `engine_version` that differ, each with its `expected` value, of the retained result, and its `actual` value. `content_identical` says whether the two results are the same apart from the run ID, the computation hash and the engine version.

Responses:

- `404 run.not_found` when the original run is not retained.
- `409 replay.input_unavailable` when the run exists but its immutable reference fixture is unavailable in the current engine build.

## Export synthetic telemetry

### `GET /api/v1/runs/{run_id}/telemetry.csv`

Returns deterministic telemetry derived from the retained timeline.

Response: `200 OK`, `text/csv; charset=utf-8`, with attachment name `{run_id}-telemetry.csv`.

The header is stable:

```csv
sequence,time_ms,component_id,metric,value,unit,quality,state_hash
```

Every row has `quality=synthetic`. The point series is SCADA-style but protocol-neutral; it is not a Modbus capture or live measurement. A string beginning with a spreadsheet formula-control character is prefixed with an apostrophe during CSV serialization. The JSON result remains the authoritative typed representation.

Returns `404 run.not_found` when the run is not retained.

## Health endpoints

### `GET /health/live`

Process-level health. It does not test PostgreSQL.

```json
{"status":"live","engine_version":"2.0.0-dev.5"}
```

### `GET /health/ready`

Dependency readiness. The memory adapter is immediately ready; the PostgreSQL adapter executes a minimal database query.

- `200 OK`: `{"status":"ready","engine_version":"2.0.0-dev.5"}`
- `503 Service Unavailable`: `{"status":"not_ready"}`

## Problem Details

Every error has this shape, also when no route takes the request: `404 api.route_not_found` for an unknown path, and `405 api.method_not_allowed`, with an `Allow` header, for a method that the path does not take. The exceptions are the `503` of `/health/ready` and a `500` that nothing foresaw.


```json
{
  "type": "https://github.com/NishikawaButterfly/dc-twin/blob/main/docs/API.md#problem-details",
  "title": "Simulation run not found",
  "status": 404,
  "detail": "The requested run is not retained by this instance.",
  "instance": "/api/v1/runs/run-0000000000000000",
  "error_code": "run.not_found",
  "request_id": "f58a7c06-7b30-4cf4-b67b-8c6b77157e91"
}
```

Validation errors may add:

```json
{
  "invalid_params": [
    {"name": "path.to.field", "reason": "must be a positive integer"}
  ]
}
```

Stable public error-code families are:

| Family | Meaning |
|---|---|
| `api.*` | HTTP request validation |
| `contract.*` | JSON shape, unit, version, identifier, or resource-limit rejection |
| `topology.*` | Unsupported or impossible graph structure |
| `scenario.*` | Invalid event target, state, reference, or limit |
| `engine.*` | Internal invariant failure |
| `reference.*` | Allowlisted fixture lookup failure |
| `run.*` | Retained-run lookup failure |
| `replay.*` | Replay precondition failure |

Clients should branch on `status` and `error_code`, log `request_id`, and display `detail` as untrusted text. They must not parse human wording as a protocol.

## Result contracts

- [Electrical Design Snapshot v1](../contracts/electrical-design-snapshot/v1/schema.json)
- [Scenario v1](../contracts/scenario/v1/schema.json)
- [Simulation Result v1](../contracts/result/v1/schema.json)
- [Simulation Result v2](../contracts/result/v2/schema.json), a draft that the API does not serve
- [Where the version 1 parser and schemas differ](../contracts/ERRATA.md)
- [Model semantics and limitations](MODEL_SPECIFICATION.md)
