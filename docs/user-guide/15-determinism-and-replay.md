# 15. Result hashes, determinism and replay

Determinism is what makes a dc-twin result quotable. It converts "believe my
table" into "run it yourself and compare sixty-four hex characters". This
chapter shows exactly what the guarantee covers and, more importantly, what it
does not.

## The three hashes

Every result carries three:

| Field | Covers |
|---|---|
| `snapshot_hash` | SHA-256 of the canonical snapshot JSON |
| `scenario_hash` | SHA-256 of the canonical scenario JSON |
| `computation_hash` | SHA-256 of the deterministic semantic result, excluding `run_id` and the hash field itself |

Canonical JSON means UTF-8, recursively sorted object keys, `,` and `:`
separators with no optional whitespace, preserved Unicode, and no non-finite
values. Two documents that differ only in key order or indentation hash
identically; two that differ in a single digit do not.

`run_id` is derived, not independent: `run-` plus the first 16 hex characters
of the computation hash. Two results with the same `run_id` are the same
computation.

You can get the input hashes without running anything:

```powershell
dc-twin validate-design guide-2n.snapshot.json
dc-twin validate-scenario guide-2n.snapshot.json feed-loss-2n.scenario.json
```

```json
{"hash": "bc70c2bd5857445d97ed979446de73bf1033c358cf7188826a3c1c075cfcdeb3", "snapshot_id": "guide-2n", "valid": true}
{"hash": "4a76fd6e5a248e862e6c0127642a4b35f8e0d465f45301db5c6665b86cb8b7ad", "scenario_id": "GUIDE-2N-FEED-LOSS", "valid": true}
```

## The guarantee

> Same canonical inputs, same released engine version, same computation hash.

Not "usually", not "on the same platform". The kernel sorts source identifiers
and adjacency lists before traversal specifically so the answer cannot depend
on dictionary order, filesystem order or database order. Energy accounting is
integer, so it cannot depend on floating-point behaviour.

The 1.0.0 engine is the exception. It changed after the 0.2.0 release and kept
its version, which is why the version now follows the rules
[below](#what-another-engine-version-means). A `-dev` version, as in this
guide, is not a release.

Run the same inputs twice into different files:

```powershell
dc-twin run guide-2n.snapshot.json feed-loss-2n.scenario.json --output results/a.json
dc-twin run guide-2n.snapshot.json feed-loss-2n.scenario.json --output results/b.json
dc-twin compare results/a.json results/b.json
```

```json
{"left_run_id": "run-2a150a3e09f5ac0e", "right_run_id": "run-2a150a3e09f5ac0e", "same_computation": true, "metric_differences": {}}
```

## Verifying a replay

`replay` recomputes from the inputs and compares against a stored result's
hash:

```powershell
dc-twin replay guide-2n.snapshot.json feed-loss-2n.scenario.json results/a.json
```

```json
{"actual_computation_hash": "2a150a3e09f5ac0e5df0956965efa8d13c1758134e911dd142c4d614db66538c", "expected_computation_hash": "2a150a3e09f5ac0e5df0956965efa8d13c1758134e911dd142c4d614db66538c", "matches": true, "replay_run_id": "run-2a150a3e09f5ac0e"}
```

Exit code 0. A mismatch exits 5 and reports both hashes:

```json
{"actual_computation_hash": "42538ad547fbb056c6e688e1c62279e8cf0c346b16f1029ff223e1640a59f78a", "expected_computation_hash": "2a150a3e09f5ac0e5df0956965efa8d13c1758134e911dd142c4d614db66538c", "matches": false, "replay_run_id": "run-42538ad547fbb056"}
```

A `matches: false` is never coerced to success. When the engine that wrote the
result has the version of the engine that replays it, and the inputs are the
same, it is evidence of semantic drift and should fail a release gate. When the
versions differ, the hashes differ too, and the mismatch says nothing more.

The API has the same operation at `POST /api/v1/runs/{run_id}/replay`, which
recomputes the bundled fixture behind a retained run without mutating the
original record.

The bundled fixtures verify identically across interfaces. Running
`REF-DC-2N-001` through the CLI and through the API both yield
`3b614f88d89e9bc3c11a0806402ed1e0154264248b504ec93e3faba4550498b7`.

## Proving the hash moves

Two experiments, both on the chapter 3 redundant pair, both changing exactly
one integer. The changed scenarios are
[`feed-loss-2n-at-60001.scenario.json`](fixtures/feed-loss-2n-at-60001.scenario.json)
and
[`feed-loss-2n-res2000.scenario.json`](fixtures/feed-loss-2n-res2000.scenario.json).

### Experiment one: change the failure time by 1 ms

Move the utility failure from 60,000 ms to 60,001 ms.

```json
{"computation_hash": "42538ad547fbb056c6e688e1c62279e8cf0c346b16f1029ff223e1640a59f78a", "run_id": "run-42538ad547fbb056"}
```

Base hash `2a150a3e…`, new hash `42538ad5…`. One millisecond, an entirely
different fingerprint. That is the collision resistance of SHA-256 doing its
job: there is no such thing as a "close" hash.

### Experiment two: change only the reporting resolution

Change `resolution_ms` from 1,000 to 2,000 and nothing else.

```json
{"computation_hash": "b62322b75bb9a21bfb2e0cf0e04c1cf33dcf5a0a39b1bd06153277dbb06d2246", "run_id": "run-b62322b75bb9a21b"}
```

Now compare:

```powershell
dc-twin compare results/2n-res1000.json results/2n-res2000.json
```

```json
{"left_run_id": "run-2a150a3e09f5ac0e", "metric_differences": {}, "right_run_id": "run-b62322b75bb9a21b", "same_computation": false}
```

**Every metric is identical and the hash is different.** This is the single most
important thing to understand about the hash.

## What the hash covers, and what that means for you

The computation hash covers the whole semantic result: metrics, every timeline
segment, every transition, every alarm, every telemetry point and every
explanation. The timeline is part of the result, and resolution changes the
timeline, so resolution changes the hash.

Three consequences follow.

**A differing hash does not mean a differing answer.** Two runs can disagree on
the hash and agree on every metric, every alarm, and the physical story. The
resolution experiment above is exactly that case. Read `same_computation:
false` as "these are not the same computation", never as "these designs behave
differently".

**A matching hash is a very strong statement.** It means the entire semantic
result is identical, down to the last telemetry point. That is what makes it
useful as a regression gate.

**Cosmetic input changes move the hash.** Because the snapshot and scenario
hashes cover the documents as written, editing a `label`, adding an
`assumptions` line, correcting a typo in `provenance.method`, or renaming a
component all change the computation hash while changing nothing physical.
Chapter 2's kind-swap experiment is the clean demonstration: swapping
`transformer` for `switchgear` moved the computation hash while leaving every
metric, every flow, every alarm and every per-segment state hash untouched.

So the hash answers "is this the same run", not "is this the same conclusion".
Those are different questions and you need both.

## What another engine version means

The computation hash covers `engine_version`. So two engine versions give two
computation hashes and two run IDs for the same inputs, even when nothing else
in the results differs. The step between the versions says what else can:

| Step | What can differ for the same inputs |
|---|---|
| MAJOR | Anything in the result: metrics, timeline, transitions, alarms, telemetry, explanations. A run that gave a result can also stop with an error |
| MINOR | Which inputs run: one that was rejected or that stopped can give a result, or another error. The other results differ only in their version and hashes |
| PATCH | The version and the hashes only |
| `-dev.N` | What the release that it leads to can change. For `2.0.0-dev.1`, that is anything in the result |

A step says what can differ, not that it does. The 1.0.0 engine gives the same
metrics, timelines and alarms for the five reference scenarios as this one. For
the feed loss of chapter 5, the 0.2.0 release discharged a UPS that this engine
leaves full. `CHANGELOG.md` says under "Changed results" which runs of the
repository moved, and why.

So compare `engine_version` before you compare hashes:

- **Same version, same input hashes, other computation hash.** With a released
  version, this is a defect. Report it.
- **Another version.** The hashes cannot match. `dc-twin compare` still
  compares the metrics. To verify the old result itself, replay it with the
  version that wrote it.

The rules follow [Semantic Versioning](https://semver.org/spec/v2.0.0.html).
[ADR 0003](../../adr/0003-engine-version.md) has them in full, with the check
that holds the engine to them.

## The per-segment state hash

Each timeline segment carries its own `state_hash`, a SHA-256 of the canonical
runtime state at `end_ms`: component statuses, connection positions, running
generators, demands, battery energies, and which alarms have latched.

These are more useful than the top-level hash for diagnosis, because they are
comparable *within* a run. A long run of identical state hashes is a stable
period; the segment where the hash changes is where something actually changed.
Transitions record the before and after state hash for exactly this reason.

Note what the state hash excludes: ratings, kinds, labels — anything that
cannot change during a run. This is why the kind-swap experiment produced an
identical sequence of state hashes across two different snapshots.

## What determinism does not give you

This is the part to hold on to.

**Determinism is not accuracy.** The engine will reproduce a wrong answer
exactly as reliably as a right one. If your UPS energy figure is off by 20%,
every run reproduces that error to the millisecond, forever, with a stable
hash and a passing replay.

**A matching hash validates nothing about equipment.** The web explorer says
this on the provenance panel and it is worth repeating: a matching hash
supports reproducibility; it does not validate real-world equipment or
operation. It proves the software computed the same thing twice. It says
nothing about whether the thing computed corresponds to a facility.

**Replay does not re-verify the inputs against reality.** It re-runs the same
JSON. If the JSON was wrong when you wrote it, replay confirms it is still
wrong in the same way.

Determinism buys you one thing, and it is worth having: it removes the tool
from the list of things that could explain a disagreement. If two engineers
get different answers from the same release of dc-twin, they have different
inputs. That is a genuinely valuable property and it is the only one on offer.

## Recording provenance with a result

When you quote a run, record all four identifiers. They fit on one line:

```text
engine 2.0.0-dev.1
snapshot_hash    bc70c2bd5857445d97ed979446de73bf1033c358cf7188826a3c1c075cfcdeb3
scenario_hash    da0c3b24bfd8e28a975b7150e925241952b7d4c15696a8e0f43add2c933aa2c3
computation_hash 8634a4bec5c50df6b0ec013e5ee36d3d8b59f90bec75fa83d8588980413d4ee6
```

With those, anyone holding the same two input files and that engine can
reproduce your result exactly, and anyone holding a *different* input file can prove it is different
without reading it.

---

Previous: [14. Stranded capacity](14-stranded-capacity.md) ·
Next: [16. Comparing two scenarios](16-comparing-scenarios.md)
