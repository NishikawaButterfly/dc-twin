# 16. Comparing two scenarios

Comparison is where most real analysis happens: this design against that one,
this maintenance window against a different one, this battery size against a
larger one. dc-twin supports it partially. This chapter states plainly what it
does, what it does not, and what you have to do by hand.

## What exists

Three routes, none of them complete.

| Route | Compares | Works on |
|---|---|---|
| `dc-twin compare` | inputs, engine version, horizon, metrics, alarms, events and the first moment at which the runs differ | any two result files |
| Web explorer *Compare runs* | five metrics plus a milestone table | the five bundled fixtures only |
| The API | nothing — there is no comparison route | — |

## The CLI: `dc-twin compare`

Take the feed loss of chapter 5 and the same feed loss during the maintenance of
chapter 7:

```powershell
dc-twin compare results/2n-feedloss.json results/2n-maint.json
```

The answer is one line of JSON. Here it is with line breaks:

```json
{
  "same_computation": false,
  "differs_in": ["alarms", "explanations", "metrics", "scenario", "scenario_hash", "telemetry", "timeline", "transitions"],
  "differences": {
    "scenario_hash": {
      "left": "4a76fd6e5a248e862e6c0127642a4b35f8e0d465f45301db5c6665b86cb8b7ad",
      "right": "da0c3b24bfd8e28a975b7150e925241952b7d4c15696a8e0f43add2c933aa2c3"
    }
  },
  "metric_differences": {
    "interruption_count": {"left": 0, "right": 1},
    "interruption_duration_ms": {"left": 0, "right": 72000},
    "minimum_served_w": {"left": 1000000, "right": 0},
    "modeled_redundancy_state": {"left": "single_path", "right": "no_path"},
    "peak_stranded_capacity_w": {"left": 0, "right": 1000000},
    "served_energy_mj": {"left": 600000000000, "right": 528000000000},
    "service_ratio_ppm": {"left": 1000000, "right": 880000},
    "unserved_energy_mj": {"left": 0, "right": 72000000000}
  },
  "alarm_differences": {
    "left": [],
    "right": [
      {"time_ms": 30000, "code": "maintenance_active", "component_id": "pdu-b"},
      {"time_ms": 141000, "code": "ups_low_energy", "component_id": "ups-a"},
      {"time_ms": 168000, "code": "ups_energy_depleted", "component_id": "ups-a"},
      {"time_ms": 168000, "code": "load_unserved", "component_id": null}
    ]
  },
  "transition_differences": {
    "left": [],
    "right": [
      {"time_ms": 30000, "event_kind": "maintenance_start", "target_id": "pdu-b"},
      {"time_ms": 141000, "event_kind": "ups_low_energy", "target_id": "ups-a"},
      {"time_ms": 168000, "event_kind": "ups_depleted", "target_id": "ups-a"},
      {"time_ms": 240000, "event_kind": "maintenance_end", "target_id": "pdu-b"}
    ]
  },
  "timeline_segments": {"left": 600, "right": 600},
  "first_timeline_difference": {
    "start_ms": 30000,
    "end_ms": 31000,
    "differences": {
      "connection_flow_w": {
        "pdu-b-to-load-1": {"left": 0, "right": null},
        "ups-b-to-pdu-b": {"left": 0, "right": null}
      },
      "redundancy_state": {"left": "two_n", "right": "single_path"}
    }
  },
  "left_run_id": "run-eec3f5e4a5345b79",
  "right_run_id": "run-b92bbdfef063c9e3"
}
```

It reads as a story. The maintenance of `pdu-b` starts at 30 s and takes the
second path away. The feed is lost at 60 s in both runs, so that event is not in
the list. In the second run `ups-a` then carries the load alone, and it is empty
at 168 s. The load stays without service until the maintenance ends at 240 s:
72 s, or 72,000,000,000 mJ.

| Key | What it has |
|---|---|
| `same_computation` | Whether the two computation hashes are equal |
| `differs_in` | Each part of the result that is not equal. It is empty when the two results have the same content |
| `differences` | The `snapshot_hash`, `scenario_hash`, `engine_version` and `horizon_ms` that differ |
| `metric_differences` | Each metric that differs |
| `alarm_differences` | The alarms that only one run raised, by time, code and component |
| `transition_differences` | The events that only one run had, by time, kind and target. A transfer has no target, so it has its `event_id` there |
| `timeline_segments` | The number of segments of each timeline |
| `first_timeline_difference` | The first time span in which the two runs are not in the same state, and what differs then. It is `null` when they are in the same state for as long as both last |

A value of `null` says that this side does not have the entry. A connection
that is open, or that leads to a component out of service, has no flow.

A further key, `stored_split_not_unique`, is there when a result has the entry of
that name in its `explanations`. It lists the sides: `["left"]`, `["right"]` or
both. The IDs of the UPS units decided then which battery supplied what, so a
difference between the two runs can come from names alone. Chapter 6 explains it.

### Two runs that agree on every metric

The resolution change of chapter 15 moves the computation hash and no metric:

```powershell
dc-twin compare results/2n-res1000.json results/2n-res2000.json
```

```json
{"alarm_differences": {"left": [], "right": []}, "differences": {"scenario_hash": {"left": "4a76fd6e5a248e862e6c0127642a4b35f8e0d465f45301db5c6665b86cb8b7ad", "right": "c7093b0d6c5f4cc3f5a3da9d32d35cf34d84aed7f89ef44aa5e0bf7493a16751"}}, "differs_in": ["scenario_hash", "telemetry", "timeline"], "first_timeline_difference": null, "left_run_id": "run-eec3f5e4a5345b79", "metric_differences": {}, "right_run_id": "run-eb4c94f86e29f820", "same_computation": false, "timeline_segments": {"left": 600, "right": 300}, "transition_differences": {"left": [], "right": []}}
```

No alarm, no event and no state differs. The timeline tells the same story in
300 segments and not in 600.

When `differs_in` names a part and its details are empty, as here, that part
differs in something else: an ID, a text, a hash, or where the segments are cut.

### What it does not tell you

- **What comes after the first difference.** It gives the first time span only.
- **What differs in the telemetry and in the explanations.** It says whether
  they do.
- **Whether the comparison makes sense.** It operates on result files. It
  compares a run on `guide-n` with a run on `reference-2n` when you ask for it.
  `differences` names what the two runs do not share, and the
  [rules below](#discipline-for-comparisons) say what to make of it.

## The web explorer: *Compare runs*

Select two of the five fixtures and press *Compare runs*. Both run sequentially
and the results appear side by side. Comparing `REF-DC-N-001` with
`REF-DC-NP1-001`:

```text
Metric                     | A · Utility N loss…      | B · UPS R2 failure…
Demanded energy            | 166.67 kWh               | 266.67 kWh
Served energy              | 133.33 kWh               | 266.67 kWh
Unserved energy            | 33.33 kWh                | 0 kWh
Scenario service ratio     | 80%                      | 100%
Modeled redundancy state   | No path                  | Battery backed
Interruption duration      | 02:00                    | 00:00
Alarms                     | 4                        | 1
```

Plus a merged milestone table showing where the two runs diverge:

```text
Milestone                       | A       | B           | Alignment
UPS low-energy threshold · ups-n | T+04:24 | Not reached | Diverges
UPS depletion · ups-n            | T+05:00 | Not reached | Diverges
Restoration · utility-n          | T+07:00 | Not reached | Diverges
```

The milestone table is the better half. It aligns derived UPS transitions and
restorations across two runs, which is real analysis and is not available
anywhere else in the tool.

### Two cautions about that output

**The comparison above is not a meaningful one, and nothing said so.** Run A is
a 1 MW single-path topology; run B is a 1.6 MW N+1 topology. Their demanded
energies differ by 100 kWh — visible in the first row — and their service
ratios of 80% and 100% are therefore not comparable quantities. The explorer
presents them adjacent, in the same units, with no warning. It is very easy to
read "80% versus 100%" as a design comparison. It is not one.

**"Not reached" conflates two things.** `ups-n` does not exist in the N+1
topology at all, and the milestone table reports its transitions as "Not
reached" rather than "not present". A milestone that could never occur reads
the same as one that could have and did not.

## What you have to do by hand

### Which load lost service?

No metric carries this. Reconstruct it from `timeline[].load_service_w` and
`demand_w`, per load, per segment.

## Discipline for comparisons

Whatever route you use, the same rules apply and none of them is enforced.

**Hold the horizon constant.** Every energy metric is an integral over the
horizon. Two runs with different horizons are not comparable on any energy
figure. `dc-twin compare` names the two horizons in `differences`, and compares
the metrics all the same.

**Hold the demand profile constant.** The service ratio has demand in its
denominator. A design that serves less because it was asked for less scores
better.

**Hold the scenario constant when comparing designs**, and the design constant
when comparing scenarios. Change one thing. The chapter 5 comparison changes
only the topology; the chapter 6 battery comparison changes only
`usable_energy_mj`; the chapter 15 resolution experiment changes only
`resolution_ms`. Each is interpretable precisely because everything else is
pinned.

**Read `differences` before you believe a comparison.** It has the
`snapshot_hash` when the two results come from different designs, the
`scenario_hash` when they come from different scenarios, and the
`engine_version` when another engine wrote one of them. A scenario names its
design, so two designs with different `snapshot_id`s always bring two scenario
hashes as well.

**Record what you changed.** Because the computation hash moves for cosmetic
edits as readily as for physical ones, the hash alone cannot tell you or anyone
else what the difference was. That has to come from you.

---

Previous: [15. Result hashes, determinism and replay](15-determinism-and-replay.md) ·
Next: [17. The reference scenarios](17-reference-scenarios.md)
