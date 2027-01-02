# Model Specification

## 1. Scope and normative language

This document specifies version 1 of the deterministic active-power capacity model. The terms **must**, **must not**, **should**, and **may** describe requirements on the implementation.

The model answers one bounded question: given a directed synthetic topology, component and connection capacities, load demand, finite UPS energy, and timestamped state changes, how much demand can be served during each modeled interval?

It does not solve electrical circuit equations and must not be used for design approval, switching instructions, protection settings, safety studies, certification, or regulatory compliance.

## 2. Units and arithmetic

Inputs and normative results use integers:

| Quantity | Unit | Symbol |
|---|---:|---:|
| Active power | watt | `W` |
| Energy | millijoule | `mJ` |
| Time | millisecond | `ms` |
| Ratio | parts per million | `ppm` |

For constant active power over an interval, the numeric identity is exact:

```text
energy_mj = power_w * duration_ms
```

This follows because one watt-millisecond equals one millijoule. Binary floating-point is not used for normative energy accounting. Human-readable kWh values in documentation and the UI are presentation conversions only, using `1 kWh = 3,600,000,000 mJ`.

## 3. Input model

### 3.1 Topology

The snapshot defines a directed graph `G = (V, E)`:

- `V` contains utilities, generators, switchgear, transformers, UPS units, ATS units, STS units, PDUs, and terminal loads.
- Every component has a positive active-power capacity and an initial availability state.
- Every connection has a positive capacity and an initial open or closed state.
- Loads additionally define demand, priority, and deterministic service order.
- UPS units additionally define initially usable energy and a low-energy threshold.
- Generators additionally define a minimum modeled start delay.

Version 1 supports directed acyclic graphs only. Component IDs, connection IDs, event IDs, and scenario IDs must be unique in their respective scopes. Every reference must resolve. A load must be terminal. An ATS or STS must not have more than one initially closed input because source paralleling is not modeled.

Redundancy groups are descriptive design intent. They do not increase capacity and cannot override graph reachability or state.

### 3.2 Source eligibility

A utility is an eligible non-battery source while its component state is `available`.

A generator is an eligible non-battery source only when its component state is `available` and a `generator_running` event has established its running state. An available standby generator is not implicitly energized.

Version 1 models reactive starts only. Every `generator_running` or `generator_start_failure` outcome must have a preceding `component_failure` for a utility on the same A or B path. The outcome must occur no earlier than the generator's `start_delay_ms` after the latest such preceding loss. Proactive starts without source loss and early outcomes are rejected as `scenario.generator_without_source_loss` and `scenario.generator_start_too_early`, respectively.

A `generator_running` event for a generator that is failed by a `component_failure` or in maintenance is rejected as `scenario.invalid_status_transition`, and so is one for a generator whose `initial_status` is `failed` or `maintenance` and has not ended. After a `generator_start_failure`, a later `generator_running` is a new attempt.

A UPS passes upstream power while an available utility or running generator can energize it through the current closed, available graph. A UPS becomes a finite battery source only when no such non-battery source can energize it upstream, its own state is `available`, and its stored energy is positive. Version 1 does not model charging, conversion losses, bypass ratings distinct from component capacity, or battery degradation.

### 3.3 Scenarios

A scenario has a positive horizon, a positive output resolution no greater than the horizon, and zero or more events. Events at the same time are ordered by semantic priority and then by event ID:

| Priority | Event kinds |
|---:|---|
| 10 | `component_failure`, `generator_start_failure` |
| 20 | `maintenance_start` |
| 30 | `component_restore`, `maintenance_end` |
| 35 | `generator_running` |
| 40 | `atomic_transfer` |
| 50 | `load_step` |

This ordering applies independently of JSON array order. Multiple component events targeting the same component at the same timestamp are rejected as contradictory. So are transfers at the same timestamp of which one opens and another closes the same connection, with `scenario.contradictory_transfers`: the order of the event IDs would decide the outcome.

At each time, the engine applies the battery milestones that fall on it and then the events in the order above. The milestones come in the order low energy, depletion, and then by UPS ID. After all of them, and once, it checks that no transfer switch has two closed inputs, solves the capacity flow and judges service (section 5.5). No time passes between the transitions of one time, so a state between two of them is not solved. This also holds at `0 ms`, where `system.initialized` comes first. At the horizon the transitions are applied and the inputs of the transfer switches are checked in the same way, but service is not judged, because no interval starts there (section 5.7).

An atomic transfer applies all listed opens and closes as one state transition. The same connection cannot appear in both lists. The event describes a scenario state change; it is not a command to physical equipment.

### 3.4 Component state

A component is `available` while it is neither failed nor in maintenance. While either holds, it is out of service. This corresponds to the down state of [IEC 60050-192:2015, term 192-02-20](https://www.electropedia.org/iev/iev.nsf/display?openform&ievref=192-02-20), which an internal fault or preventive maintenance causes.

The failure and the maintenance are separate, and both can hold at once:

| State | Begins with | Ends with |
|---|---|---|
| Failed | `component_failure`, `generator_start_failure`, or `initial_status` | `component_restore`, or `generator_running` after a failed start |
| In maintenance | `maintenance_start`, or `initial_status` | `maintenance_end` |

An event that begins a state that holds, or ends one that does not, leaves the state as it is. A generator that fails or enters maintenance stops, and needs another `generator_running` after its return. `component_restore` clears `component_failed` and `generator_start_failed`, `generator_running` clears `generator_start_failed`, and `maintenance_end` clears `maintenance_active`.

## 4. Capacity allocation

### 4.1 Available network

For each interval, unavailable components and open connections are excluded. Component capacities are enforced by deterministic node splitting; connection capacities are enforced on directed edges. Eligible sources connect to a conceptual super-source.

Sources belong to two classes. **Live** sources are the eligible non-battery sources of section 3.2: available utilities and running generators. **Stored** sources are the eligible battery sources of section 3.2: available UPS units with positive stored energy that no live source can energize upstream.

### 4.2 Objective and algorithm

In each interval, among the flows that respect ratings, positions, availability and eligibility, the allocation applies these rules in turn:

1. **Service.** Loads are considered in ascending `(priority, service_order, component_id)` order. Each load receives as much of its demand as the network can give it while every earlier load keeps the power it received. Live and stored sources count alike. The rule fixes the power of the earlier loads and not their route, so a later load can move them to another one.
2. **Live supply.** With the power of each load fixed, the live sources supply as much as they can. The UPS units supply the rest, which no routing of the live sources can cover.
3. **Stored supply.** With that fixed too, the UPS units are taken in ascending ID, and each supplies as much as it can.

The first rule is the lexicographic maximum of the served power in allocation order. An integral maximum-flow calculation on one residual network finds it: the loads are connected to the sink one after the other, and the flow is raised along shortest augmenting paths after each. A second calculation, with the served powers as demands, finds the routing of rules 2 and 3. [ADR 0004](../adr/0004-lexicographic-allocation.md) says why this reaches the objective, and names the methods.

Source IDs and adjacency lists are sorted, so the routing does not depend on dictionary, file-system, or database order. The results of the rules depend on names as follows:

| Quantity in an interval | Can it change when components, connections or events get other names? |
|---|---|
| Power of each load | No, unless two loads have the same `priority` and `service_order`. The `component_id` then decides which goes first. Distinct `service_order` values avoid it |
| Total live supply, total stored supply, stranded capacity, redundancy evidence | No, with the same exception for such loads |
| `source_power_w` of each source, `connection_flow_w` | Yes. They are one possible routing |

A battery remembers what it supplied. So when two or more UPS units can share the stored supply in more than one way, their IDs can change which one empties first, and with it what a load receives later in the run. The result then has the entry `stored_split_not_unique` in `explanations`:

- `summary` gives the time from which the split is first not unique.
- `input_refs` has, after the snapshot and the scenario, a line such as `component:ups-1 min_w=0 max_w=100` for each UPS whose share can vary at that time. `min_w` is the stored supply less what the other units can supply together, and `max_w` is what the unit can supply alone. The power of each load and the live supply are the same at both ends.
- `event_refs` names the event or transition that began the interval.

A result without the entry gives each load the same power at each time under other names, with the exception for loads of the same order.

Every eligible source appears in `source_power_w`, with a value of `0 W` when it delivers nothing, including in intervals where total demand is zero. Presence in that map means eligible, not supplying. Every closed connection between available components appears in `connection_flow_w`, at `0 W` too.

This policy is deliberate and auditable. It is not an economic dispatch, optimal power flow, proportional fairness algorithm, or prediction of protective-device behavior. In particular, the model does not represent a real UPS's electrical behavior on loss of its own input: it decides which modeled source class serves a load, not how a static-switch or double-conversion topology would transfer. It looks at one interval at a time and does not save stored energy for later.

### 4.3 Interval boundaries

The simulation evaluates scheduled event times, requested resolution boundaries, the scenario horizon, and internally derived UPS low-energy and depletion times. A derived battery transition splits an interval at the exact integer millisecond boundary so that energy debit, alarms, and service changes remain traceable.

Within an interval, component state, connection state, load demand, and allocated power are constant. The model debits each discharging UPS by:

```text
battery_debit_mj = battery_output_w * interval_duration_ms
```

Stored energy must never become negative. When energy reaches zero, the kernel recomputes service for the remainder of the scenario.

## 5. State and outputs

### 5.1 Timeline

Each half-open segment `[start_ms, end_ms)` records demand, served and unserved power, stranded capacity, redundancy evidence, per-UPS energy, per-source power, per-load service, per-connection flow, causal event IDs, and a state hash. Power and flow values apply throughout the interval. `battery_energy_mj` and `state_hash` represent the state at `end_ms`, after the interval's exact energy debit and before any transition at that same boundary.

The following invariants must hold for every segment:

```text
0 <= served_w <= demand_w
unserved_w = demand_w - served_w
0 <= connection_flow_w[id] <= connection.capacity_w
0 <= component_throughput_w[id] <= component.capacity_w
battery_energy_mj[id] >= 0
```

### 5.2 Redundancy evidence

Redundancy evidence evaluates each distinct eligible non-battery source path with a separate deterministic full-demand allocation. The check preserves current upstream component state, connection state, component ratings, and connection ratings. Only eligible load-input transfer connections belonging to the same available A or B path are hypothetically closed for this evidence calculation. That hypothetical closure is not applied to the scenario state and is not a claim that an actual transfer is safe or automatic.

The timeline then reports modeled evidence, not an engineering certification:

- `two_n`: at least two distinct non-battery source paths can each serve total demand alone in the evaluated graph;
- `supported`: non-battery capacity fully serves demand, but the graph does not prove either `two_n` or `single_path` evidence;
- `single_path`: exactly one non-battery source path can serve total demand alone;
- `battery_backed`: battery supply is required to serve total demand and no non-battery path can do so alone;
- `partial_service`: served power is greater than zero but less than demand; and
- `no_path`: served power is zero; and
- `no_demand`: current demand is zero, so service-path evidence is not applicable.

The run-level `modeled_redundancy_state` is the worst non-zero-duration state observed under this order, from worst to strongest: `no_path`, `partial_service`, `battery_backed`, `single_path`, `supported`, `two_n`. `no_demand` is ignored unless every segment has zero demand. This is scenario evidence only; it does not establish N, N+1, or 2N compliance.

Three limits of this evidence are known:

- An element that both paths share does not lower the state. Two paths through one bus report `two_n` until the bus fails ([#41](https://github.com/NishikawaButterfly/dc-twin/issues/41)).
- A path is judged by one source alone. Two sources on one path whose ratings add up to the demand do not make that path count ([#115](https://github.com/NishikawaButterfly/dc-twin/issues/115)).
- `battery_backed` is also reported when the demand is met, no path qualifies and an eligible battery delivers nothing, which the definition above does not allow ([#115](https://github.com/NishikawaButterfly/dc-twin/issues/115)).

### 5.3 Stranded capacity

Stranded capacity is an isolation indicator and is nonzero only while demand is unserved:

```text
stranded_capacity_w = min(unserved_w, unused_available_source_capacity_w)
```

It highlights modeled source capacity that cannot reach unserved load because of topology, component state, connection state, or a downstream capacity constraint. It is not reserve margin, firm capacity, or a claim that a switch can safely be closed.

### 5.4 Aggregate metrics

Demanded, served, and unserved energy are exact sums over timeline segments. Interruption duration is the total duration of segments with unserved demand. Interruption count increments on each transition from full service to any under-service. Peak and minimum power metrics are extrema across nonempty segments.

`service_ratio_ppm` uses deterministic integer round-half-up arithmetic:

```text
service_ratio_ppm
  = (served_energy_mj * 1,000,000 + demanded_energy_mj // 2)
    // demanded_energy_mj
```

When demanded energy is zero, the ratio is defined as `1,000,000 ppm`.

### 5.5 Service alarms

The `load_unserved` alarm reports the modeled service condition rather than any single event. It is evaluated once at each time at which something happens and an interval starts, by comparing total unserved power before the first transition of that time and after the last. It is raised when unserved power moves from zero to positive and cleared when it returns to zero, and the last transition records the change. So the alarm is active exactly while load is unserved, and is never raised and cleared at one time. No interval starts at the horizon, so the alarm is neither raised nor cleared there. At `0 ms` the state before is a nominal fully served baseline, so a scenario that is short after its events at `0 ms` must raise the alarm at `0 ms`, with the same code and severity as any later raise. Without events at `0 ms`, its cause is the `system.initialized` transition. One raise covers a condition until it clears; the alarm carries no magnitude and no duration.

### 5.6 Traceability and telemetry

Every transition records before and after state hashes and alarm changes. Every timeline segment records a state hash, and in `causal_event_ids` every transition of the time that opened it. A segment that only the output resolution opened has the ones of the last time at which something happened. Metric explanations identify formulas, input references, causal event references, and a concise interpretation. The entry `stored_split_not_unique`, described in section 4.2, is present when it applies. The entry `end_of_study`, described in section 5.7, is in every completed result.

Telemetry is a protocol-neutral, SCADA-style point stream deterministically derived from each segment's end state at `time_ms=end_ms`. It is synthetic, carries `quality=synthetic`, and is never evidence that a physical measurement occurred. Version 1 does not implement Modbus registers, packets, polling, device addressing, timestamp uncertainty, or a live SCADA connector.

### 5.7 The end of the study

Timeline segments are half-open, so none starts at the horizon. What falls on that instant is state and not service:

- Battery milestones and events at the horizon are applied and recorded as transitions, with the alarms of components and of batteries: `component_failed`, `maintenance_active`, `generator_start_failed`, `ups_low_energy` and `ups_energy_depleted`. The alarms of components also clear there.
- `load_unserved` is neither raised nor cleared at the horizon, and no metric counts what happens there. When the last segment is unserved, the alarm stays active, also when the supply returns at the horizon.

Every completed result has the entry `end_of_study` in `explanations`. It describes the state after the last transition at the horizon, which no segment shows. The engine solves that state once for this entry, and nothing else in the result uses the solution.

After the snapshot and the scenario, `input_refs` has one string on the service, and then one string for each UPS of the design, in the order of the IDs:

```text
end_of_study time_ms=600000 demand_w=1600000 served_w=800000 unserved_w=800000 transitions=1 ups_units=2
component:ups-a energy_mj=0 in_service=true battery_w=0
component:ups-b energy_mj=432000000000 in_service=true battery_w=0
```

This form is fixed: the keys in this order, one space between them, and whole numbers without separators.

| Key | Meaning |
|---|---|
| `time_ms` | The horizon |
| `demand_w`, `served_w`, `unserved_w` | The demand, and the power that the state would serve and would not serve. `served_w + unserved_w = demand_w` |
| `transitions` | How many transitions the horizon has |
| `ups_units` | How many UPS units the design has |
| `energy_mj` | The stored energy of the UPS |
| `in_service` | `false` when the UPS is failed or in maintenance. It cannot use its energy then |
| `battery_w` | The power that the state draws from the battery of the UPS |
| `remaining_ms` | `energy_mj // battery_w`, how long the stored energy lasts at that power. It is there only when `battery_w` is above zero |

The energy of a UPS says nothing of whether it can reach a load: a full UPS behind an open connection has `in_service=true` and `battery_w=0`, and `unserved_w` tells what the loads lack.

When UPS units can share the stored supply in more than one way, `battery_w` and `remaining_ms` are those of one possible split, which the IDs of the units decide (section 4.2). The entry `stored_split_not_unique` speaks of intervals only, so it is absent when the units begin to share their supply at the horizon.

`event_refs` has the transitions at the horizon, in the order in which they were applied. It has at most 1,000, the limit of the result schema, and each ID once; `transitions` has their true number. `summary` says the figures in sentences. It names up to eight UPS units, first those that are empty, out of service or on their battery, and says how many more there are.

## 6. Canonicalization and replay

Canonical JSON uses UTF-8, recursively sorted object keys, `,` and `:` separators without optional whitespace, preserved Unicode, and no non-finite values. Snapshot and scenario hashes are SHA-256 digests of their canonical JSON representations.

The computation hash covers the deterministic semantic result, excluding `run_id` and the computation-hash field. It covers `engine_version`, so another engine version gives another hash; [ADR 0003](../adr/0003-engine-version.md) says what else can differ then. Given the same canonical inputs and released engine version, replay must produce the same computation hash. A replay gives a verdict: the result is reproduced, or it is not because the inputs changed, because another engine version wrote it, or because it was edited after its run. When none of these holds, it is a determinism defect.

The paragraph above gives the rule of a version 1 result, which is what the engine writes. The draft of version 2 records two hashes. `content_hash` covers the result without `run_id`, `computation_hash`, `content_hash`, `engine_version` and `producer`. `computation_hash` covers the result without `run_id`, `computation_hash` and `producer`, so it covers `engine_version` and `content_hash`. In both versions `run_id` is `run-` followed by the first 16 hexadecimal digits of `computation_hash`. [ADR 0005](../adr/0005-result-version-2-hashes.md) gives the reasons.

## 7. Rejection conditions

Version 1 applies these synchronous execution limits:

| Resource | Limit |
|---|---:|
| Snapshot or scenario document | 1 MiB |
| Result file | 128 MiB |
| Components | 250 |
| Connections | 500 |
| Redundancy groups | 100 |
| External events | 1,000 |
| Scenario horizon | 604,800,000 ms / 7 days |
| Timeline segments | 10,000 |
| State transitions | 10,000 |
| Synthetic telemetry points | 250,000 |

Before execution, the parser estimates the resolution, external-event, UPS-milestone, and telemetry envelope and rejects a scenario that cannot remain within these limits.

Some refusals depend on the state of the run: transfers that leave a transfer switch with two closed inputs, and a battery milestone between two milliseconds. `dc-twin validate-scenario` runs the scenario and writes no result, so it finds these too. With `--static-only` it checks the documents alone.

The size of a result is known after its run. `dc-twin run` and `dc-twin validate-scenario` refuse a result file above the limit with `result.size_limit`, and `dc-twin compare` and `dc-twin replay` read up to the same limit.

The simulator fails closed for, among other cases:

- unknown or additional contract fields;
- duplicate JSON keys or identifiers;
- unsupported schema versions or non-synthetic classification;
- non-integer, negative, out-of-range, or non-finite values;
- references to missing components or connections;
- directed cycles, self-connections, nonterminal loads, or initially paralleled ATS/STS inputs;
- load steps above the load rating;
- transfers at one time that both open and close a connection;
- generator events aimed at non-generators;
- generator outcomes without a preceding same-path utility failure or before the declared start delay;
- events outside the scenario horizon; and
- payload, component, connection, event, horizon, or output sizes above documented limits.

An invalid model must never be coerced into a plausible-looking simulation.

## 8. Explicit limitations

Version 1 does **not** model voltage, current, phase, reactive power, power factor, frequency, harmonics, losses, inrush, transformer impedance, voltage drop, fault current, short-circuit duty, selectivity, relay coordination, breaker curves, arc flash, grounding, thermal behavior, fuel, generator dynamics, battery chemistry, battery aging, UPS efficiency, recharge, communications latency, mechanical systems, probabilistic reliability, common-cause failure, human procedure, or regulatory rules.

The outputs are not AC power-flow results, protection studies, equipment ratings, availability guarantees, certifications, operating instructions, or control signals. A qualified engineer must use appropriate validated tools and governed site data for real decisions.
