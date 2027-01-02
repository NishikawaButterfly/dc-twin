# 10. Running a scenario

There are three ways to run a scenario, and they are not equivalent. The CLI
runs anything you author. The API and the web explorer run only the five
bundled fixtures. Choose accordingly.

| | CLI | API | Web explorer |
|---|---|---|---|
| Your own topology | yes | no | no |
| Your own scenario | yes | no | no |
| Bundled fixtures | yes | yes | yes |
| Full result JSON | yes | yes | download |
| Telemetry CSV | no | yes | download |
| Replay verification | yes | yes | yes |
| Compare two runs | metrics only | no | side by side |
| Retains runs | files you write | in memory or PostgreSQL | no |

## Installing

Python 3.12 or newer. Install into a virtual environment:

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -e ".[test]"
```

Confirm the engine version before comparing anything to this guide:

```powershell
dc-twin --version
```

```text
dc-twin 0.3.0.dev0 (engine 2.0.0-dev.5)
```

Then validate a bundled design:

```powershell
dc-twin validate-design examples/synthetic/reference-2n.snapshot.json
```

```json
{"hash": "56b8365e147fafdc4834152664f19af00bbc381a593ebbde06ed533d6283e27f", "snapshot_id": "reference-2n", "valid": true}
```

## The CLI

Six subcommands: `validate-design`, `validate-scenario`, `run`, `replay`,
`compare`, `serve`. Every one writes a single line of JSON to stdout on
success, a single line of JSON to stderr on failure, and communicates outcome
through the exit code. `dc-twin --version`, which takes no subcommand, prints
the package and engine versions as a line of text.

### Exit codes

| Code | Meaning |
|---:|---|
| 0 | Success |
| 1 | An error that the tool did not foresee, with a Python traceback. Report it |
| 2 | Contract, topology or resource-limit rejection, and a command line that cannot be read |
| 3 | Internal invariant failure |
| 4 | Filesystem operation failed |
| 5 | Replay: the stored result was edited, or the same engine gives another result for the same inputs |
| 6 | Replay: the inputs or the engine version are not the ones of the stored result |

To tell one rejection from another in a script, branch on `error_code` from the
JSON body. It is the stable contract.

### The four analysis commands

```powershell
dc-twin validate-design guide-2n.snapshot.json
dc-twin validate-scenario guide-2n.snapshot.json maint-overlap.scenario.json
dc-twin run guide-2n.snapshot.json maint-overlap.scenario.json --output results/maint.json
dc-twin replay guide-2n.snapshot.json maint-overlap.scenario.json results/maint.json
```

`run` requires `--output` and refuses to overwrite:

```json
{"detail": "Refusing to overwrite ...\\results\\maint.json; pass --force explicitly.", "error_code": "output.exists"}
```

Pass `--force` when you mean it. The write is atomic — the engine writes to a
temporary file in the destination directory, fsyncs it, and renames it into
place — so an interrupted run never leaves a half-written result.

The success line carries the three things you will want:

```json
{"computation_hash": "91ae233cb677abfef347688c66fd0f5838548c94278847c33c5ea8464bfe1792", "output": "...\\results\\maint.json", "run_id": "run-91ae233cb677abfe"}
```

The `run_id` is content-addressed: `run-` plus the first 16 hex characters of
the computation hash. Two runs with the same ID are the same computation.

### Reading the result file

The result is a single JSON document with 14 top-level fields:

```text
schema_id, schema_version, engine_version,
run_id, snapshot_hash, scenario_hash, computation_hash,
scenario, metrics, timeline, transitions, alarms, telemetry, explanations
```

It is written sorted and indented, so it diffs cleanly in version control. It
is also large: the ten-minute composite reference run at 1,000 ms resolution
produces 600 timeline segments and 5,790 telemetry points.

Each entry of `explanations` carries the name of a metric, but for two.
`end_of_study` is in every completed result and says what the study leaves at its
end, as [chapter 9](09-creating-a-scenario.md#choosing-the-horizon) describes.
`stored_split_not_unique` is there when it applies, as chapter 6 describes.

For reading it interactively, extract what you need:

```powershell
python -c "import json; d=json.load(open('results/maint.json')); print(json.dumps(d['metrics'], indent=1, sort_keys=True))"
```

```json
{
 "demanded_energy_mj": 600000000000,
 "interruption_count": 1,
 "interruption_duration_ms": 72000,
 "minimum_served_w": 0,
 "modeled_redundancy_state": "no_path",
 "peak_demand_w": 1000000,
 "peak_served_w": 1000000,
 "peak_stranded_capacity_w": 1000000,
 "served_energy_mj": 528000000000,
 "service_ratio_ppm": 880000,
 "unserved_energy_mj": 72000000000
}
```

## The API

Start it on loopback:

```powershell
dc-twin serve --host 127.0.0.1 --port 8099
```

The CLI refuses any non-loopback host:

```json
{"detail": "The CLI binds to loopback only; use a hardened reverse proxy for deployment.", "error_code": "server.non_loopback_host"}
```

For anything beyond a local session, use the container workflow in
[OPERATIONS.md](../OPERATIONS.md). The reference API has no authentication and
must not be exposed to an untrusted network.

### The routes you will use

Full documentation is in [API.md](../API.md). In analysis terms there are five.

**Catalog.** `GET /api/v1/reference-scenarios` lists the five allowlisted
fixtures with their labels, horizons and event counts. Its `designs`
has the whole document of each topology that they run on, under its snapshot
hash. The response also carries the standing disclaimer:

```text
Deterministic active-power capacity simulation; not AC power flow, protection,
safety, control, or certification.
```

**Run.** `POST /api/v1/reference-scenarios/{scenario_id}/runs` with no body.
Running `REF-DC-2N-001` returns the complete result envelope:

```text
  run_id            run-d4566d6664b4ecfd
  computation_hash  d4566d6664b4ecfda981065f00b90c81f48f93238aee20d254b4d2fca02e3912
```

That is character for character the hash the CLI produces for the same fixture.
The two interfaces run the same kernel and agree exactly, which is the point.

**Retrieve.** `GET /api/v1/runs/{run_id}` returns the retained payload. It is
byte-identical to the payload the `POST` returned. Run IDs are locators, not
credentials.

**Replay.** `POST /api/v1/runs/{run_id}/replay` runs it again and compares:

```json
{"run_id": "run-d4566d6664b4ecfd", "verdict": "reproduced", "matches": true, "content_identical": true, "differences": {}, "expected_computation_hash": "d4566d6664b4ecfda981065f00b90c81f48f93238aee20d254b4d2fca02e3912", "actual_computation_hash": "d4566d6664b4ecfda981065f00b90c81f48f93238aee20d254b4d2fca02e3912", "replay_run_id": "run-d4566d6664b4ecfd"}
```

**Telemetry.** `GET /api/v1/runs/{run_id}/telemetry.csv` is the only export
format the tool offers, and it exists only on the API:

```text
sequence,time_ms,component_id,metric,value,unit,quality,state_hash
0,1000,system,demand_w,1600000,W,synthetic,362778558f48e21606829577e060f126e1568b80eb4c0b718db4d2f9502f2f40
1,1000,system,served_w,1600000,W,synthetic,362778558f48e21606829577e060f126e1568b80eb4c0b718db4d2f9502f2f40
```

Every row carries `quality=synthetic`. The composite reference run yields 5,790
rows. If you want the timeline in a spreadsheet, this is the route — but note
what it is: a point stream of per-component values at segment end times, not
the timeline table. There is no CSV export of segments, metrics or alarms.

### Errors

Failures return RFC 9457 Problem Details with `application/problem+json`:

```json
{"detail": "No allowlisted synthetic scenario is named 'NOT-A-SCENARIO'.", "error_code": "reference.scenario_not_found", "instance": "/api/v1/reference-scenarios/NOT-A-SCENARIO/runs", "request_id": "40d01a4f-fd01-4fb1-a90d-bf7a0a6b6f4b", "status": 404, "title": "Reference scenario not found", "type": "https://github.com/NishikawaButterfly/dc-twin/blob/main/docs/API.md#problem-details"}
```

Branch on `status` and `error_code`. Log `request_id` — every response carries
it in an `X-Request-ID` header too, and a client-supplied one is echoed back.

### Health

```powershell
curl http://127.0.0.1:8099/health/live
curl http://127.0.0.1:8099/health/ready
```

```json
{"status": "live", "engine_version": "2.0.0-dev.5"}
{"status": "ready", "engine_version": "2.0.0-dev.5"}
```

`/health/live` is process-level and does not test the database. `/health/ready`
does. Use `/health/live` to confirm which engine version produced a result you
are holding.

## The web explorer

The API serves a dependency-free page at its root. Open
`http://127.0.0.1:8099/` after `dc-twin serve`, or use the public instance at
`https://dc-twin.fly.dev/`.

The layout, top to bottom:

**Select and run.** A dropdown of the five fixtures, each annotated with its
catalogue redundancy note, plus the scenario description, duration and event
count. Three buttons: *Run scenario*, *Replay and verify*, and — in a separate
panel — *Compare runs* against two scenario selectors.

**Five KPI tiles.** Demanded energy, served energy, unserved energy, scenario
service ratio, and modeled redundancy state, each with a permanent caveat line
and a "Why this value?" expander carrying the engine's own explanation text.
Running `REF-DC-2N-001` gives:

```text
Demanded energy           266.67 kWh   Across this modeled scenario only
Served energy             252.44 kWh   Delivered by modeled available paths
Unserved energy            14.22 kWh   Demand not served in this scenario
Scenario service ratio       94.67%    Not a site-availability or SLA claim
Modeled redundancy state    No path    Scenario state, not certification
```

Those caveat lines are not decoration. They are the shortest correct reading of
each number, and chapter 19 expands every one of them.

**At the close of the study.** A block under the tiles says what the run leaves
at its end, which no tile counts: whether that state would serve the whole load,
and what each UPS holds. It does not follow the slider. For `REF-DC-2N-001` it
reads:

```text
At the close of the study
The state that the study leaves serves the whole load.
ups-a: no stored energy left.
ups-b: 120 kWh stored.
```

When the state would leave load without supply, the first sentence says how much,
of how much, and that the metrics do not count it.

A UPS that is failed or in maintenance is named as out of service, with the
energy that it cannot use. One that is on its battery has the power that it
supplies and the time that its energy lasts at that power, rounded down. The
block has a symbol as well as a colour:

| Mark | Colour | At the end |
|:---:|---|---|
| × | red | load would not be served |
| ! | brown | all load is served, and a UPS is empty, out of service or on its battery |
| ✓ | green | all load is served, and no UPS is in one of those states |

A result of an older engine has no such block. If the page cannot read the
figures of a result, the block shows the sentences of the server, in English,
with the symbol — in grey.

**Timeline position.** A slider across the segments, with the drawing of the
design, the served-versus-unserved chart and the aggregate UPS energy gauge all
following it. Dragging through the composite run:

```text
Step   1/600 at T+00:00. Reported modeled state: 2N.
Step 101/600 at T+01:40. Reported modeled state: Single path.
Step 201/600 at T+03:20. Reported modeled state: Battery backed.
Step 392/600 at T+06:31. Reported modeled state: No path.
Step 426/600 at T+07:05. Reported modeled state: Single path.
```

This is the explorer's real strength: it is the fastest way to find *where* in
a run the state changed, before going to the JSON for the exact figures.

**The design at the selected time.** The drawing has every component of the
design of the result, from the sources at the top to the loads at the bottom,
and a line for each connection. Two lines that cross are not joined: lines meet
only at a box. Each line is one of three kinds:

| Line | The connection |
|---|---|
| thick | carries power |
| thin | could carry power and carries none |
| dashed | cannot carry power: it is open, or a component at one of its ends is out of service |

A box has a symbol and the ID of its component. Under them it says when the
component is failed or in maintenance, when a generator runs, and when a UPS is
on its battery or has an empty one. Then comes the power, as in the table below.
A component out of service shows no power.

| Symbol | The component |
|:---:|---|
| ✓ | carries power, is a generator that runs, or is a load that receives its whole demand |
| ○ | is in service, carries no power and has none of the other marks, or is a load without demand |
| ! | is a UPS on its battery or with an empty one, or a load that receives a part of its demand |
| × | is failed or in maintenance, or is a load that receives nothing |
| — | is a load whose demand the result does not say |

An ID of more than 22 characters is shortened in its box. Point at the box for
the whole ID, the label, the state and the power, and at a line for the ID of
the connection. The drawing keeps its size, so a wide design scrolls sideways
in its frame, also with the arrow keys once the frame has the focus. A result
whose design is not in the catalogue is not drawn, and a note says so.

**State of each component.** Under the drawing, *State of each component* opens
a table that says the same in words and follows the slider. It has a row for
each component, from the sources down to the loads. *State* says
whether the component is failed, in maintenance or in service, and in service
does not mean that it carries power. A generator that runs, a UPS on its battery
or with an empty one, and a load have words of their own. *Power* is what enters
the component and what it supplies itself. For a load it is what the load
receives and its demand, as in `0 / 800 kW`, or only what it receives when the
result does not say the demand. *Fed by* has a line for each connection that
enters the component: the component at its other end, and the power that it
carries. It says "cannot carry power" when the connection is open or a component
at one of its ends is out of service. `0 kW` is a connection that could carry
power and carries none. A result whose design is not in the catalogue has no
table.

**Events and alarms.** A merged, time-ordered table of transitions and alarms:

```text
T+01:02 | Transition | Maintenance start        | pdu-b       | Modeled state transition.
T+01:02 | Alarm      | Info                     | pdu-b       | pdu-b entered planned maintenance.
T+02:00 | Alarm      | Critical                 | utility-a   | utility-a entered the modeled failed state.
T+06:30 | Alarm      | Critical                 | ups-a       | ups-a exhausted its modeled usable battery energy.
T+06:30 | Alarm      | Critical                 | System      | Modeled unserved load increased to 1600000 W.
```

The status of each row has a mark before it. The mark is a symbol as well as a
colour, so it can be read without the colour:

| Mark | Colour | The row is |
|:---:|---|---|
| × | red | an alarm of severity `critical` |
| ! | brown | an alarm of severity `warning` |
| ✓ | green | the event `component_restore` or `maintenance_end`, which ends a failure or a maintenance |
| ◆ | blue-green | any other event, or an alarm of severity `info` |

A severity comes from the engine, which gives one to each alarm and none to an
event. So the event of a failure has the neutral mark ◆, and the alarm that the
failure raises has a row of its own, with the red ×. The mark of an event goes
by its kind alone: `generator_running` has the neutral mark also when the
generator runs after a failed start.

At the last step no row is shown as still to come: what falls on the end of the
run has no step of its own. The drawing and the table of the components show that
last step, and not the state that the run leaves. So a UPS that empties at the
end is still on its battery there, and the block *At the close of the study* says
that it is empty.

One caution: **this table shows alarms raised and never shows alarms cleared.**
The composite run clears `maintenance_active` at 420,000 ms and `load_unserved`
at 422,000 ms, and neither clearance appears. From the table alone you cannot
tell which alarms were still active at the end of the run. The clearances are
in the result JSON, under `transitions[].alarms_cleared`.

**Run provenance.** Run ID, engine version, and all three hashes, with the
correct framing beside them: a matching hash supports reproducibility; it does
not validate real-world equipment or operation.

**Downloads.** *Result JSON* and *Telemetry CSV*.

### The language of the page

The header has a selector, marked with a globe and the word for "Language". It
offers English, Spanish (Español), simplified Chinese (简体中文), Arabic
(العربية), German (Deutsch), Hindi (हिन्दी), Thai (ไทย), Polish (Polski), French
(Français), Russian (Русский) and Japanese (日本語). A change redraws every text
at once, without loading the page again, and keeps the selected scenarios, the
result, the position in its timeline and the comparison.

The page decides its language in this order:

1. `?lang=` in the address, with one of the codes `en`, `es`, `zh-Hans`, `ar`,
   `de`, `hi`, `th`, `pl`, `fr`, `ru` and `ja`, as in
   `http://127.0.0.1:8099/?lang=de`.
2. The last choice in the selector, which the browser keeps under the key
   `dc-twin.lang`.
3. The first language of the browser that the page has. Any Chinese gives
   simplified Chinese.
4. English.

Nothing about the language is sent to the API. The server sees the request for
the language file, and `?lang=` when the address has it. Each language is one file
that the page fetches, and a language whose file cannot be read leaves the page
as it is, with a note under the selector; choosing it again asks for the file
again. When the English file itself cannot be read, the page shows one English
sentence that asks for a reload, and its controls are off.

The page translates its own text, the names and descriptions of the five
reference scenarios, and the codes of a result, such as `single_path` or
`maintenance_start`. A code without a translation reads as its English words.

What stays in English:

- the documents, this guide among them;
- the reports: the result JSON and the telemetry CSV, with their file names;
- the command line;
- text from the server and from data: the explanation of a metric, the message
  of an alarm, the sentence of an error answer, the label of a component, and
  the name of a scenario that is not one of the five. Identifiers and hashes are
  shown as they are. In the
  table of events and alarms, the sentence of each row reads in English in
  every language, as "pdu-b entered planned maintenance."

Numbers have Latin digits in every language, so that a value is not misread,
and the separators of the language: `1,600 kW` in English is `1.600 kW` in
German and `1600 kW` in Polish, which groups a number from five digits on.
French and Russian put a space that does not break between the groups, a
narrow one in French, and before the sign of a percentage. Japanese writes a
number as English does. Units are SI symbols and are not translated.

Limits:

- In Arabic the page is laid out from right to left. The drawing of the design,
  the timeline with its slider, the bars, the values, the identifiers and the
  hashes keep left to right. A state word in the drawing reads in its own
  direction.
- An error answer has a translated heading, and under it the sentence of the
  server, in English.

The translations were written without a review by native speakers of each language. If a sentence is wrong or awkward, open an issue with the language, the English text and a better wording.

### What the explorer cannot do

It cannot load your topology. It cannot load your scenario. It cannot edit an
event, change a rating, or re-run anything with a modified input. It is a
viewer for five fixed fixtures.

That is a deliberate security boundary, documented in
[THREAT_MODEL.md](../THREAT_MODEL.md): the API accepts no arbitrary topology,
so a public instance cannot be used to run someone's real site data through a
tool that would then publish it. It also means that all of the analysis in this
guide — every custom topology, every deliberate case — is CLI work.

---

Previous: [9. Creating a scenario](09-creating-a-scenario.md) ·
Next: [11. Reading the timeline](11-reading-the-timeline.md)
