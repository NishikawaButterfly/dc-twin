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
dc-twin validate-scenario guide-2n.snapshot.json feed-loss-2n.scenario.json --static-only
```

```json
{"hash": "bc70c2bd5857445d97ed979446de73bf1033c358cf7188826a3c1c075cfcdeb3", "snapshot_id": "guide-2n", "valid": true}
{"dry_run": null, "hash": "4a76fd6e5a248e862e6c0127642a4b35f8e0d465f45301db5c6665b86cb8b7ad", "scenario_id": "GUIDE-2N-FEED-LOSS", "valid": true}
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
{"left_run_id": "run-73de9a610e43d24f", "right_run_id": "run-73de9a610e43d24f", "same_computation": true, "metric_differences": {}}
```

## Verifying a replay

`replay` runs the inputs again and compares the outcome with a stored result:

```powershell
dc-twin replay guide-2n.snapshot.json feed-loss-2n.scenario.json results/a.json
```

```json
{"actual_computation_hash": "73de9a610e43d24ff98512104f4a948be773a2bec3bd46d15145fd775452fc1e", "content_identical": true, "differences": {}, "expected_computation_hash": "73de9a610e43d24ff98512104f4a948be773a2bec3bd46d15145fd775452fc1e", "matches": true, "replay_run_id": "run-73de9a610e43d24f", "verdict": "reproduced"}
```

Exit code 0. When the stored result is not reproduced, the verdict says why.
Here the same result is replayed with `feed-loss-2n-at-60001.scenario.json`,
where the feed is lost one millisecond later:

```json
{"actual_computation_hash": "f34ab8da64ce08b0ddb400b71d6f46e55cf87b12ebf73bbc06ceffc59cfcd5d6", "content_identical": false, "differences": {"scenario_hash": {"actual": "2bb6ceabba53d9acba1017260387aa490ae30b11616ce650084a8788da2e345d", "expected": "4a76fd6e5a248e862e6c0127642a4b35f8e0d465f45301db5c6665b86cb8b7ad"}}, "expected_computation_hash": "73de9a610e43d24ff98512104f4a948be773a2bec3bd46d15145fd775452fc1e", "matches": false, "replay_run_id": "run-f34ab8da64ce08b0", "verdict": "inputs_changed"}
```

The verdict is the first of these that applies:

| `verdict` | Meaning | Exit code |
|---|---|---:|
| `integrity_failure` | The stored result is not the one that its hash and run ID were made from: it was edited after its run | 5 |
| `inputs_changed` | The design or the scenario is not the one of the stored result | 6 |
| `engine_version_differs` | Another engine version wrote the stored result, so the hashes cannot match | 6 |
| `determinism_defect` | The same engine gives another result for the same inputs. This should fail a release gate | 5 |
| `reproduced` | The run gives the stored result again. Only here is `matches` true | 0 |

`differences` gives the stored and the present value of each input hash and of
the engine version, when they differ. `content_identical` says whether the two
results are the same apart from the run ID, the computation hash and the engine
version. So it tells you whether another engine version moved this result.

The integrity check finds a result that was changed by accident. It does not
prove who wrote it: anyone can edit a result and compute its hash again.

The API has the same operation at `POST /api/v1/runs/{run_id}/replay`, which
recomputes the bundled fixture behind a retained run without mutating the
original record.

The bundled fixtures verify identically across interfaces. Running
`REF-DC-2N-001` through the CLI and through the API both yield
`d4566d6664b4ecfda981065f00b90c81f48f93238aee20d254b4d2fca02e3912`.

## Proving the hash moves

Two experiments, both on the chapter 3 redundant pair, both changing exactly
one integer. The changed scenarios are
[`feed-loss-2n-at-60001.scenario.json`](fixtures/feed-loss-2n-at-60001.scenario.json)
and
[`feed-loss-2n-res2000.scenario.json`](fixtures/feed-loss-2n-res2000.scenario.json).

### Experiment one: change the failure time by 1 ms

Move the utility failure from 60,000 ms to 60,001 ms.

```json
{"computation_hash": "f34ab8da64ce08b0ddb400b71d6f46e55cf87b12ebf73bbc06ceffc59cfcd5d6", "run_id": "run-f34ab8da64ce08b0"}
```

Base hash `73de9a61…`, new hash `f34ab8da…`. One millisecond, an entirely
different fingerprint. That is the collision resistance of SHA-256 doing its
job: there is no such thing as a "close" hash.

### Experiment two: change only the reporting resolution

Change `resolution_ms` from 1,000 to 2,000 and nothing else.

```json
{"computation_hash": "a351571bc96cea6cb201fdc3ba4b63ddd57e7d6eabbed479b999a21ba088ed6c", "run_id": "run-a351571bc96cea6c"}
```

Now compare:

```powershell
dc-twin compare results/2n-res1000.json results/2n-res2000.json
```

```json
{"alarm_differences": {"left": [], "right": []}, "differences": {"scenario_hash": {"left": "4a76fd6e5a248e862e6c0127642a4b35f8e0d465f45301db5c6665b86cb8b7ad", "right": "c7093b0d6c5f4cc3f5a3da9d32d35cf34d84aed7f89ef44aa5e0bf7493a16751"}}, "differs_in": ["scenario_hash", "telemetry", "timeline"], "first_timeline_difference": null, "left_run_id": "run-73de9a610e43d24f", "metric_differences": {}, "right_run_id": "run-a351571bc96cea6c", "same_computation": false, "timeline_segments": {"left": 600, "right": 300}, "transition_differences": {"left": [], "right": []}}
```

**Every metric is identical and the hash is different.** This is the single most
important thing to understand about the hash. The rest of the answer says why:
the timeline has 300 segments and not 600, and no state differs
([chapter 16](16-comparing-scenarios.md#two-runs-that-agree-on-every-metric)).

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
`assumptions` line, or correcting a typo in `provenance.method` all change the
computation hash while changing nothing physical.
Chapter 2's kind-swap experiment is the clean demonstration: swapping
`transformer` for `switchgear` moved the computation hash while leaving every
metric, every flow, every alarm and every per-segment state hash untouched.

So the hash answers "is this the same run", not "is this the same conclusion".
Those are different questions and you need both.

## What a new name can change

Renaming components, connections or events moves the hash too. It does not change
what any load receives, at any time of the run, with two exceptions:

- **Two loads have the same `priority` and the same `service_order`.** The one
  whose ID sorts first is served first. This is the one place where a name decides
  who is served. Give the loads different `service_order` values, and no name
  decides it.
- **The result has the entry `stored_split_not_unique` in its `explanations`.**
  Two or more UPS units could then share their supply in more than one way, and
  their IDs decided the split. With other IDs, a battery can empty at another
  time, and a load can receive other energy after that. Chapter 6 has an example.
  `dc-twin compare` says which of its two results have the entry.

A name can also decide whether a run stops with an error, and a run that stops
has no result to compare. That can happen with two transfers at one time that
switch the inputs of one ATS or STS: put both changes into one transfer. It can
also happen when UPS units share their supply, because a battery has to reach its
threshold and its end on a whole millisecond.

What a name can change without any effect on a load is the routing: which of two
utilities supplies a watt, and over which cord. So compare `load_service_w` and
the metrics between two runs with other names, and not `source_power_w` or
`connection_flow_w`.

## What another engine version means

The computation hash covers `engine_version`. So two engine versions give two
computation hashes and two run IDs for the same inputs, even when nothing else
in the results differs. The step between the versions says what else can:

| Step | What can differ for the same inputs |
|---|---|
| MAJOR | Anything in the result: metrics, timeline, transitions, alarms, telemetry, explanations. A run that gave a result can also stop with an error |
| MINOR | Which inputs run: one that was rejected or that stopped can give a result, or another error. The other results differ only in their version and hashes |
| PATCH | The version and the hashes only |
| `-dev.N` | What the release that it leads to can change. For `2.0.0-dev.2`, that is anything in the result |

A step says what can differ, not that it does. The 1.0.0 engine gives the same
metrics, timelines and alarms for the five reference scenarios as this one. For
the feed loss of chapter 5, the 0.2.0 release discharged a UPS that this engine
leaves full. `CHANGELOG.md` says under "Changed results" which runs of the
repository moved, and why.

So compare `engine_version` before you compare hashes. `replay` does:

- **Same version, same input hashes, other computation hash.** The verdict is
  `determinism_defect`. With a released version, this is a defect. Report it.
- **Another version.** The verdict is `engine_version_differs`, and
  `content_identical` says whether anything else moved. `dc-twin compare` says
  what. To verify the old result itself, replay it with the version that wrote
  it.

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
engine 2.0.0-dev.5
snapshot_hash    bc70c2bd5857445d97ed979446de73bf1033c358cf7188826a3c1c075cfcdeb3
scenario_hash    da0c3b24bfd8e28a975b7150e925241952b7d4c15696a8e0f43add2c933aa2c3
computation_hash 91ae233cb677abfef347688c66fd0f5838548c94278847c33c5ea8464bfe1792
```

With those, anyone holding the same two input files and that engine can
reproduce your result exactly, and anyone holding a *different* input file can prove it is different
without reading it.

---

Previous: [14. Stranded capacity](14-stranded-capacity.md) ·
Next: [16. Comparing two scenarios](16-comparing-scenarios.md)
