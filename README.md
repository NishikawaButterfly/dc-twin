# dc-twin

[![CI](https://github.com/NishikawaButterfly/dc-twin/actions/workflows/ci.yml/badge.svg)](https://github.com/NishikawaButterfly/dc-twin/actions/workflows/ci.yml)

dc-twin is a deterministic, capacity-constrained simulator for synthetic data-center electrical architectures. The name is a repo slug, not a claim: nothing here connects to a live facility. You give it a versioned design snapshot and a scenario of failures, maintenance windows, and transfers. It returns a timeline of which loads stayed served, which paths carried the power, when each UPS ran down, and what caused every alarm.

I work around data-center electrical systems, and I wanted a way to reason about redundancy and failure timelines without bringing any real site information into public code. Everything in this repository is synthetic and hand-authored. The goal is to make event ordering and capacity consequences reviewable, not to model any real facility.

To be clear about scope: this is not AC power flow, a short-circuit or protection-coordination study, a safety analysis, a Tier assessment, or a live operational twin. It simulates lossless active power against capacity constraints, and nothing else.

[**Open the live explorer**](https://dc-twin.fly.dev/) - a small public
instance with the five synthetic reference scenarios. Runs live in memory
and disappear when the machine stops itself.

![Web explorer after running the composite reference scenario](assets/screenshots/web-explorer.png)

## What it does

- Models utilities, generators, ATS/STS, transformers, switchgear, UPS units, PDUs, and loads as a directed acyclic topology, and reports a modeled redundancy state (2N, single path, battery backed, and so on) for each timeline segment.
- Applies failure, restoration, maintenance, load-step, generator-outcome, and atomic-transfer events in a deterministic order, with explicit tie-breaks for equal-time events.
- Allocates power with an integer max-flow pass over component and connection ratings, in `(priority, service_order, component_id)` order. A later load can move an earlier one to another route and cannot take power from it, and batteries supply only what live sources cannot.
- Records SHA-256 replay and state hashes plus a formula-level explanation for each metric, so the same inputs and model version reproduce the same result hash.
- Says what the study leaves at its end: what that state would serve, and what each UPS still holds. No metric shows it, because the metrics stop there.
- Serves stored runs through a read-only FastAPI application, a dependency-free web page, and immutable PostgreSQL records with Alembic migrations. The API exposes only the bundled reference scenarios and accepts no arbitrary topology.
- Shows the page in English, Spanish, simplified Chinese, Arabic, German, Hindi, Thai, Polish, French, Russian or Japanese, as the reader chooses in its header. See [the language of the page](docs/user-guide/10-running-a-scenario.md#the-language-of-the-page) and the limits below.

The simulation kernel imports no web or database framework. Contracts, the full model rules, and the [architecture decision records](adr/) are documented under [docs/](docs/).

## Example scenario

The bundled `REF-DC-2N-001` fixture is a fictional ten-minute run on a 2N topology: two 2 MW paths, two 800 kW dual-cord loads, and two UPS systems with 120 kWh of usable energy each. Path B goes into planned maintenance, then path A loses its utility and its generator fails to start, so UPS A carries the full 1.6 MW until it is empty. Service returns when the loads transfer back to the restored path B.

| Result | Value |
| --- | ---: |
| Demanded energy | 266.7 kWh |
| Served energy | 252.4 kWh |
| Unserved energy | 14.2 kWh |
| Scenario service ratio | 94.7% |
| UPS A discharge | 120.0 kWh |
| Low-energy alarm | 336 s |
| Battery depleted | 390 s |
| Service restored | 422 s |
| Interruption | 32 s |
| Stranded capacity during the outage | 1.6 MW |

The engine computes energy internally as exact integer millijoules (watts times milliseconds), so the table shows rounded views of exact integers. The service ratio describes this artificial ten-minute run only. It is not annual availability, an SLA, MTBF, or an uptime claim. The hand calculation behind each number lives in [docs/REFERENCE_SCENARIO.md](docs/REFERENCE_SCENARIO.md), and the expected values are committed independently of the engine in [`examples/synthetic/expected/reference-metrics.json`](examples/synthetic/expected/reference-metrics.json).

## Quick start

With Docker (Engine plus Compose v2):

```powershell
Copy-Item .env.example .env
# Replace both placeholder passwords in .env first.
docker compose --env-file .env up --build --wait
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000). PostgreSQL stays inside the Compose network and is not published to the host. The API container runs as a non-root user on a read-only filesystem. `docker compose down` stops the stack and keeps the database volume.

Or run the CLI directly (Python 3.12 or newer):

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -e ".[test]"
dc-twin validate-design examples/synthetic/reference-2n.snapshot.json
dc-twin validate-scenario examples/synthetic/reference-2n.snapshot.json examples/synthetic/scenarios/composite-failure.scenario.json
dc-twin run examples/synthetic/reference-2n.snapshot.json examples/synthetic/scenarios/composite-failure.scenario.json --output results/composite.json
dc-twin replay examples/synthetic/reference-2n.snapshot.json examples/synthetic/scenarios/composite-failure.scenario.json results/composite.json
```

To install a release with the tested version of each package that it needs, see [docs/RELEASES.md](docs/RELEASES.md).

`replay` runs the simulation again and says whether it gives the stored result, or why not: changed inputs, another engine version, an edited result or a determinism defect. The CLI refuses to overwrite an existing result unless you pass `--force`. API routes, error format (RFC 9457 Problem Details), and health endpoints are described in [docs/API.md](docs/API.md).

## Tests

```powershell
python scripts/check_contracts.py
python scripts/check_reference_results.py
python -m unittest discover -s tests -v
node --check web/app.js
node --check web/i18n.js
node --check web/study-end.js
node --check web/topology.js
node --test "tests/web/*.test.js"
```

The last command needs Node 22 or newer. It runs the language logic of the page, compares each language file with the English one, compares the state that `web/topology.js` gives each component with the one that the engine had, checks the layout that it gives a design, and checks how `web/study-end.js` reads the end of a study.

CI additionally opens the page in Chromium in each of its languages, and runs Ruff, strict mypy, branch-coverage gates on the calculation kernel, Linux and Windows test jobs, PostgreSQL migration and persistence tests, a build of the package that is installed in an empty environment and used there, dependency audit, CodeQL, dependency review, and a Compose smoke test against the hardened stack.

## Limitations

The synchronous v1 envelope is bounded before simulation starts: at most 250 components, 500 connections, 1,000 external events, 10,000 timeline segments, 250,000 telemetry points, a 1 MiB input document, and a seven-day horizon. A result file has at most 128 MiB.

The model is lossless active power only. There is no voltage, frequency, reactive power, power factor, or efficiency. No short-circuit currents, protection settings, arc flash, harmonics, or transients. No thermal or mechanical behavior, no probabilistic reliability, and no economics. Nothing connects to real equipment (no Modbus or SCADA), and no result implies code compliance, construction suitability, or an Uptime Institute Tier rating. Read [docs/MODEL_SPECIFICATION.md](docs/MODEL_SPECIFICATION.md) and [docs/THREAT_MODEL.md](docs/THREAT_MODEL.md) before interpreting a result.

The redundancy state of a run (`two_n`, `single_path`, `supported`, `battery_backed`) is evidence about source capacity. It says nothing about independence. Three limits are known:

- Two paths that meet in one element, such as a final bus between both feeds and the load, report `two_n` until that element fails ([#41](https://github.com/NishikawaButterfly/dc-twin/issues/41)). The guide runs that case in [chapter 5](docs/user-guide/05-redundancy.md#what-n-n1-and-2n-mean-here).
- A path counts only if one of its sources carries the whole demand. Two 500 kW sources on one path and a 1 MW source on the other report `single_path` for a 1 MW load ([#115](https://github.com/NishikawaButterfly/dc-twin/issues/115)).
- `battery_backed` is also reported when an eligible battery delivers nothing. Two 600 kW sources serve a 1 MW load as `supported`, and as `battery_backed` once an idle UPS is added ([#115](https://github.com/NishikawaButterfly/dc-twin/issues/115)).

[#115](https://github.com/NishikawaButterfly/dc-twin/issues/115) is to replace the state with the supply that a run observed, and to judge redundancy by simulating the failures that test it.

Only the page has languages. The documents, the reports, the command line, and text from the server and from data stay in English: the sentence of each row in the table of events and alarms is one such text. In Arabic the page is laid out from right to left, and its drawing, timeline, bars, values, identifiers and hashes keep left to right; a state word in the drawing reads in its own direction. The translations were written without a review by native speakers of each language. If a sentence is wrong or awkward, open an issue with the language, the English text and a better wording.

All public data is synthetic. The repository contains no customer topology, site identifiers, operational telemetry, or client-derived ratings, and every sample declares `data_classification: "synthetic"`. See [docs/DATA_PROVENANCE.md](docs/DATA_PROVENANCE.md).

## Documentation

If none of this vocabulary is familiar, start with the [plain-language explainer](docs/EXPLAINER.md).

- [Architecture](docs/ARCHITECTURE.md) and the [architecture decision records](adr/)
- [Model specification](docs/MODEL_SPECIFICATION.md)
- [Reference scenario](docs/REFERENCE_SCENARIO.md) and [Reference topologies](docs/REFERENCE_TOPOLOGIES.md)
- [API](docs/API.md), [Operations](docs/OPERATIONS.md), [Test matrix](docs/TEST_MATRIX.md)
- [Threat model](docs/THREAT_MODEL.md) and [Data provenance](docs/DATA_PROVENANCE.md)
- [Roadmap](ROADMAP.md) and [Changelog](CHANGELOG.md)

If you intend to model your own topology and quote the result, read the
[Simulation and Analysis Guide](docs/user-guide/). It is written for an
electrical engineer and works through building a topology, running a scenario
across all three interfaces, and reading the timeline, alarms, unserved energy
and stranded capacity correctly. Its closing chapter sets out, with worked
examples from the same run, which conclusions a result supports and which it
does not.

## Contributing and license

See [CONTRIBUTING.md](CONTRIBUTING.md) and the [Code of Conduct](CODE_OF_CONDUCT.md) before opening a change. Report vulnerabilities privately as described in [SECURITY.md](SECURITY.md).

Licensed under the [MIT License](LICENSE).
