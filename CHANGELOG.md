# Changelog

All notable changes are documented here. This project follows [Semantic Versioning](https://semver.org/) and the structure of [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

### Added

- A release has files to install and to check: the source archive, the wheel, the list of the packages that it needs with their hashes, a software bill of materials and `SHA256SUMS`, each with a signed provenance. A workflow builds them from the tag with the build backend that `uv.lock` records, installs them in an empty environment, runs the example scenarios there and leaves the files in a draft. [docs/RELEASES.md](docs/RELEASES.md) says how to install and check them. CI builds and tries the package the same way on each change. The 0.2.0 release and the 0.1.0 release have no such files.
- `dc-twin --version` prints the version of the package and the version of the engine.
- `dc-twin compare` says what differs, and not only that something does (#44): each part of the result that is not equal, the input hashes, the engine version and the horizon, the alarms and events of one run only, and the first time span in which the two runs are not in the same state. Before, two runs with the same metrics gave `same_computation: false` and nothing else. A result file without its timeline, transitions, alarms or scenario is refused with `result.invalid`; before, only the metrics were required.
- `docs/user-guide/fixtures/` holds the topologies and scenarios that the commands of the user guide name without a directory, except the ones that validation rejects. Before, the guide gave the whole text of only one topology and one scenario, so a reader could not repeat its runs exactly.
- CI repeats the runs whose hashes the documents quote. `scripts/check_docs.py` fails when a Markdown document quotes a hash or a run ID that none of them gives, unless `docs/hash-allowlist.json` gives a reason for it. It also fails when a relative link leads nowhere, and when a path starts at a drive or at a home directory. `scripts/rebase_doc_hashes.py` writes the new hashes into the documents when a fixture or the engine changes on purpose.
- `contracts/ERRATA.md` lists the documents that the version 1 parser and JSON Schemas do not agree on. For example, the parser accepts a redundancy group of 65 to 250 members, and the snapshot schema rejects it. Neither the parser nor the schemas change.
- `contracts/FROZEN.json` pins the version 1 JSON Schemas and the version 1 OpenAPI document by the SHA-256 that each has with LF line endings, and a test fails when one of them changes. The test reads CRLF line endings as LF. `.gitattributes` keeps the LF line endings of the JSON Schemas when Git writes them, whatever `core.autocrlf` is set to.

- `examples/synthetic/expected/golden-computations.json` pins the input, content and computation hashes of each scenario in the repository, for one engine version. The content is the result without its run ID, its computation hash and its engine version. `scripts/update_golden.py` writes the file, and refuses when the content of a run moved and the engine version does not allow that. A test computes the hashes again in each CI job that runs the test suite.
- `adr/0003-engine-version.md` says what each step of the engine version means, and chapter 15 of the user guide says what a reader can infer from a different one.
- `adr/0004-lexicographic-allocation.md` says what the allocation maximizes, why its algorithm reaches that, and what component IDs can still change.
- `contracts/result/v2/schema.json` is a draft of version 2.0.0 of the result contract, and `tests/fixtures/result-v2/minimal.result.json` is an example of it, written by hand from the version 1 result of the same run. A version 2 result records a content hash, names the package and the Python version that wrote it, repeats the design, and has no telemetry. The draft is not released and can change. The engine still writes version 1 results.
- `dc_twin.results` computes the content hash and the computation hash of a result by the rule of the version it names, and `verify_integrity` says whether a result records the hashes and the run ID that its fields give. The version 1 rule is the one the engine uses. `adr/0005-result-version-2-hashes.md` gives both rules.
- A result has the entry `stored_split_not_unique` in `explanations` when two or more UPS units could have shared the stored supply in another way (#108). Their IDs decide the split, and with it which battery empties first. The entry gives the time from which this holds, and the least and the most power of each unit. The version 1 result schema admits it. `dc-twin compare` lists the sides that have it.
- The run stores keep a result of version 1 or of the draft version 2, and return it as it was saved. `dc_twin.results.input_hashes` gives the hashes of the snapshot and of the scenario that a result records, from where its version keeps them. Before, the PostgreSQL store read them where version 1 keeps them, and failed on a version 2 result. The engine still writes version 1 results.
- Each row of `simulation_runs` records the `schema_version` of its result in the new column `result_schema_version`. Migration `20261227_0002` adds it, with `1.0.0` for the rows that exist, and widens `engine_version` from 16 to 64 characters, the width that the result schemas allow. Back up the database, and then run `alembic upgrade head`: an application version from before the migration cannot save a run after it. The downgrade refuses while a row holds an engine version of more than 16 characters or a result that is not version `1.0.0`. `docs/OPERATIONS.md` has the steps.
- The PostgreSQL job of CI runs `alembic check` after the upgrade, which fails when Alembic finds a difference between the tables of `src/dc_twin/tables.py` and the ones that the migrations make.
- The page can be read in eleven languages: English, Spanish, simplified Chinese, Arabic, German, Hindi, Thai, Polish, French, Russian and Japanese. A selector in the header changes the language without loading the page again, and keeps the result on it. The page takes `?lang=` from the address first, then the choice that the browser keeps under `dc-twin.lang`, then the languages of the browser, then English. Nothing about the language is sent to the API. The server sees the request for the language file, and `?lang=` when the address has it. A language whose file cannot be read leaves the page as it is, with a note; without the English file the page shows one English sentence that asks for a reload. Arabic is laid out from right to left; the drawing, the timeline, the bars, the values, the identifiers and the hashes keep left to right, and a name in the drawing reads in its own direction. Numbers have Latin digits in every language, and the separators of the language. The names of the five reference scenarios and the codes of a result are translated. The documents, the reports, the command line, and text from the server and from data stay in English. The translations were written without a review by native speakers of each language. If a sentence is wrong or awkward, open an issue with the language, the English text and a better wording. [Chapter 10 of the user guide](docs/user-guide/10-running-a-scenario.md#the-language-of-the-page) has the details.

### Changed

- The engine version is `2.0.0-dev.4`. The allocation change below, and the alarm at `0 ms` under Fixed, changed results for the same inputs and left it at 1.0.0. `2.0.0-dev.1` stands for both, `2.0.0-dev.2` adds the correction of overlapping states (#135) under Fixed, `2.0.0-dev.3` the correction of the allocation (#108), and `2.0.0-dev.4` the one judgement of service at each time (#109). Since the computation hash covers the engine version, every computation hash and run ID is new. A replay of a stored result of the 1.0.0 engine reports `matches: false`, whether or not anything else in it differs.
- `scripts/check_contracts.py` validates each snapshot, scenario and result file in `docs/`, `examples/` and `tests/`, and the result it computes for each reference scenario, against the JSON Schemas in `contracts/`. Before, it read the schemas only to check that each one was JSON and declared draft 2020-12. It needs `jsonschema`, which the `test` extra now installs.
- The capacity allocation now treats sources as two classes. Once the power of each load is settled, the live sources (available utilities and running generators) supply as much of it as they can, and the UPS units supply the rest. Every eligible source is now reported in `source_power_w`, including at `0 W` and including in intervals with zero demand. Every closed connection between available components is reported in `connection_flow_w` in the same way.
- Validation refuses two transfers at one time of which one opens and the other closes the same connection, with `scenario.contradictory_transfers` (#108). Before, the order of the event IDs decided which of the two held.
- The wheel and sdist metadata declare the license as the SPDX expression `MIT` (`License-Expression`, PEP 639) instead of the full text of `LICENSE` in the deprecated `License` field, and drop the deprecated `License :: OSI Approved :: MIT License` classifier. `LICENSE` is still listed as `License-File` and ships in both archives.
- A result file has at most 128 MiB (#112). `dc-twin run` and `dc-twin validate-scenario` refuse a larger one with `result.size_limit`. Before, `run` wrote a file of any size.
- `dc-twin validate-scenario` runs the scenario and writes no result, so it refuses what `dc-twin run` would refuse (#43). Before, a scenario that leaves a transfer switch with two closed inputs passed, and only the run stopped. The answer has a new entry, `dry_run`, with the run ID, the computation hash, the numbers of segments and transitions and the size of the result file. `--static-only` checks the documents alone.
- A rejection for size exits 2, as the other rejections do. It exited 1 (#48).
- The README and the model specification state three known limits of the redundancy state: an element that both paths share, sources that count one at a time, and a battery that delivers nothing (#41, #115).
- The page says under its drawing that the layout is fixed and is not drawn from the design of the result, and the heading of the drawing no longer calls it the topology (#117).
- `dc-twin replay` and the replay of the API give a `verdict`, the first of these that applies: `integrity_failure`, `inputs_changed`, `engine_version_differs`, `determinism_defect` or `reproduced` (#116). `differences` has the input hashes and the engine version that differ, and `content_identical` says whether anything else does. `dc-twin replay` exits 6 when the inputs or the engine version differ. Before, any mismatch exited 5, so a changed input looked like a determinism defect. `matches` is false for a stored result that was edited and kept its hash, which was a match before.
- The `causal_event_ids` of a segment name every transition of the time that opened it, in the order in which they were applied (#109). Before, they named the last one alone.
- Every sentence of the page is in `web/locales/en.json`, and each other language has a file with the same entries. The page loads `web/app.js` as a module, which imports the language logic from `web/i18n.js`, and fetches the language files from its own origin. The content security policy is unchanged, and the page in English reads as before. CI runs the language logic and compares the language files under Node 22, opens the page in Chromium in each language, and keeps two full-page pictures of each language, with a result and with a comparison, as an artifact of the run, for a person to look at. Playwright, which drives Chromium, is in a dependency group of its own, `browser`.

### Changed results

These runs of the repository give other content than with the 0.2.0 release. Their metrics are the same, except where the table names them.

| Scenario | What moved | Why |
|---|---|---|
| `feed-loss-2n`, `feed-loss-2n-at-60001` and `feed-loss-2n-res2000` in `docs/user-guide/fixtures/`, `feed-loss` in `tests/fixtures/legacy/` | Timeline, transitions, alarms, telemetry | The allocation serves the loads from the live utility, and the UPS stays full |
| `priority` and `strand` in `docs/user-guide/fixtures/` | Transitions, alarms | The scenario begins under-served, and `load_unserved` is raised at `0 ms` |
| `failure-in-maintenance` and `maintenance-in-failure` in `tests/fixtures/overlap/`, new in this version | Metrics, timeline, transitions, telemetry, explanations | The bus returns at 600 ms, when both its failure and its maintenance have ended, and not at 300 ms. The interruption lasts 500 ms instead of 200 ms |
| `REF-DC-N-001`, and `feed-loss-n` in `docs/user-guide/fixtures/` | Timeline | The connections that can carry power after the UPS has emptied are in `connection_flow_w`, at `0 W`. Nothing else moved |
| `two-feeds` in `tests/fixtures/allocation/`, new in this version | Metrics, timeline, telemetry, explanations | The allocation serves both loads, and not the first alone |
| `stored-split` in `tests/fixtures/allocation/`, new in this version | Timeline, explanations | The idle connection is reported, and the result says that the split between the two UPS units is not unique |
| `REF-DC-2N-001`, `REF-DC-2N-GEN-SUCCESS` and `REF-DC-NP1-001` | Timeline | `causal_event_ids` name every transition of the time that opened a segment. Nothing else moved |

The other 6 runs give the same content as with the 0.2.0 release, and one stops with the same error. `REF-DC-2N-HEALTHY` is among the 6, and the metrics of all five reference scenarios are the same. The computation hash of each reference scenario moved:

| Scenario | 1.0.0 engine | This engine |
|---|---|---|
| `REF-DC-2N-001` | `71c0ef262cfc15d0fd449b53adcbad62c8c51418ab33d211f64031e01c77b5a0` | `08d7b363191f52c39cc81eec6a9ae3d4d8a767ed840f6e5f7995220d027aef62` |
| `REF-DC-2N-GEN-SUCCESS` | `7c384ec1d8819490194ed8f6a34911bf142f0c61fc6f98c23a06a724bca6c666` | `38b5d13c64417c2faf5a17a32e6c682f464c6450d7bda5f3e35e2061b61e359d` |
| `REF-DC-2N-HEALTHY` | `1f1e00ac43d257059830ab0ebb1e05c60941edb68ae1111f62cc23484775f7b8` | `fa6c55286c34f40fc3d556a7775f89e9c34561c5a89f3db2164810587d9d978f` |
| `REF-DC-NP1-001` | `c7be0bbf239dc8b1a99f8a911de55e1a127767233edaea2cb51fd9056858b78f` | `f1ce95330fb5c70a6d86832bf2b63cfc1d28ae5074bf8f405f0e652e2b442e37` |
| `REF-DC-N-001` | `ccc58e6ac828e6e06d961eaa7f30455ee2977442a52c0da57b7e6ccfbed7bffb` | `a967017705ab3ea12f9f71a0e60a855cffe600357c2012029120a6aac46c86c7` |

### Fixed

- In the drawing of the page, the state symbol of a box no longer meets its name. The symbol and the name are one centred line, and a line wider than its box takes smaller type. Before, the dash of an unknown state touched the names of source B and of path B, and the check mark stood against the name of path A.
- `dc-twin compare` and `dc-twin replay` read every result that `dc-twin run` writes (#112). They stopped at 20,000,000 bytes, and `run` did not. The error for a file that is too large gives its size and the limit; before, it said 1 MiB whatever the limit was.
- A run is refused with `storage.run_id_collision` when the store holds another computation under its ID (#114). A run ID has the first 16 of the 64 characters of the computation hash. Before, PostgreSQL kept the earlier document without a word while the API returned the new one, and the memory store replaced the earlier one.
- A request with the wrong method for its route is answered with `405 api.method_not_allowed` and an `Allow` header, and an unknown path with `404 api.route_not_found`, both as Problem Details (#48). Before, a `GET` on a route that takes only `POST` gave a 404 of the framework.
- The first runs of one design can be saved to PostgreSQL at the same time. Before, the one that came second could fail with an integrity error, because both added the design.
- Service is judged once at each time, after all the battery milestones and events of that time (#109). Before, the first state of a run was judged before its events at `0 ms`, and a battery that emptied was judged before an event of the same millisecond, so a critical `load_unserved` could be raised and cleared in one millisecond in which no load lost any energy.
- All that falls on the horizon is applied (#109). Before, a battery that emptied there hid the events of that time and the other batteries that emptied with it. A scenario with such an event passed validation and stopped with `engine.unconsumed_events`.
- A run stops with `topology.parallel_sources` when the transfers of one time leave a transfer switch with two closed inputs, and no longer when only a state between two of them has them (#109). So a transfer can be written as one event that closes an input and another of the same time that opens the other.
- A load is served whenever the network can serve it without taking power from a load before it in the allocation order, whatever the components are called (#108). Before, the allocation fixed the route of each load before it looked at the next one. A route chosen by the order of the IDs could leave a later load without power that another route had left free, and so could a live source that served a load which a UPS could serve. Two components with their names exchanged could give another result.
- A component that is failed and in maintenance returns to service when both have ended, in either order (#135). Before, each event replaced the one status of the component: a `maintenance_end` put a failed component back in service, a `component_restore` put one back during its maintenance, and the alarm of the other state stayed active. `component_restore` now also clears `generator_start_failed`.
- Validation refuses a `generator_running` for a generator that is failed by a `component_failure` or in maintenance, with `scenario.invalid_status_transition`, and names the events (#135). Before, the event put the generator in service. The same holds for a generator whose `initial_status` is `failed` or `maintenance`.
- Most of the hashes that the user guide quoted for its own topologies, scenarios and runs did not come from what its text says, among them the one that chapter 3 printed for `guide-2n`. Those inputs are written again from the text, and the guide quotes their hashes. The results that it prints are the same.
- A scenario whose first solved state is already under-served now raises `load_unserved` at `0 ms` against the `system.initialized` transition, with the same code and severity as a later raise, and clears normally when service returns. Such runs previously reported an empty alarm list for the whole horizon. No bundled reference scenario begins under-served, so the content of their results is unchanged.
- A battery is no longer drained in preference to a live utility feed that could reach the load. The previous single-pass allocation pooled both source classes and took the shortest augmenting path, so on a healthy 2N topology the loss of feed A discharged UPS A to empty while utility B delivered 0 W. The content of all five bundled reference results is the same; the worked examples in `docs/user-guide/` that demonstrated the defect were re-baselined.
- The committed OpenAPI contract, `contracts/openapi/v1/openapi.json`, now matches the document the API serves. It had kept the title "Data Center Electrical Digital Twin" after the API was renamed "dc-twin electrical simulator" for 0.2.0, because CI regenerated the file without comparing it with the committed copy. CI now runs `scripts/generate_openapi.py --check`, which compares the file byte for byte with the document the API generates, fails whenever they differ, and ends its report with the command that regenerates the file. It reports a missing file, and names three differences on lines of their own: bytes that are not UTF-8, a UTF-8 byte order mark at the start, and CRLF or CR line endings. Any other difference appears in a unified diff from the committed file to the generated document. A character is printable, as Python's `str.isprintable()` says, when it is a letter, mark, number, punctuation or symbol, or the space U+0020; control and format characters, and every other space, are among those that are not. The diff shows its lines as they are unless one of them holds a character that is not printable or ends in a space. It then shows every line escaped, and a line before it says how: a backslash as `\\`, a space at the end of a line as `\u0020`, and a character that is not printable as `\uNNNN` (`\UNNNNNNNN` above U+FFFF). Bytes that are not UTF-8 appear in it as `\xNN`. A printable character outside ASCII can still look like another, draw nothing, or be one that stderr cannot encode, for which Python writes an escape; so when a line that the diff removes or adds holds one, the removed and added lines follow again in ASCII, with such characters as escapes too. The test suite makes the same byte comparison, and checks that the running API serves the committed document at `/api/v1/openapi.json`, showing a difference between the two documents as a unified diff. `.gitattributes` keeps the file's LF line endings when Git writes it, whatever `core.autocrlf` is set to.
- 0.2.0 was released with 0.1.0 as its package version: a wheel built from the `v0.2.0` tag is `dc_twin-0.1.0-py3-none-any.whl`, and `dc_twin.__version__` and the OpenAPI document say 0.1.0 as well. `src/dc_twin/version.py` now sets the version of the package and the version of the engine, and the build, the API, the CLI and the results take them from there. CI runs `scripts/check_versions.py`, which fails when it finds another version elsewhere. It reads the version of the package in `dc_twin.__version__`, the installed package, the built wheel, `dc-twin --version`, the OpenAPI document that the API serves and the committed one, `README.md` and `docs/`. It reads the version of the engine in `dc_twin.ENGINE_VERSION`, `dc-twin --version`, the health and catalog answers of the API, the result of a run, `README.md`, `docs/API.md` and the user guide. In the documents it goes by the words before a number, as `CONTRIBUTING.md` says. It also fails when the package version does not fit this file. With an entry under `[Unreleased]`, the package has a `.dev` version of a release that can follow the latest one; with none, it has the version of that release, and a released engine. So the version moves with the first entry after a release, and not with a change that has no entry, such as a dependency update.
- `docs/API.md` gave `0.1.0` as the `engine_version` that the API returns, where the API returned `1.0.0`. It now gives the version of the engine, and the same check holds it to that.
- The page shows the sentence of an error answer of the API under its heading. Before, it showed the first 300 characters of the JSON document of the answer, because it read `application/problem+json` as text.

## [0.2.0] - 2026-08-02

### Added

- Synthetic N and N+1 reference topologies, each with one hand-calculated scenario: a single-path utility loss with UPS ride-through to depletion, and an absorbed single-UPS failure with a bounded reserve battery bridge.
- A side-by-side scenario comparison in the web explorer, with a merged milestone table showing where two runs diverge.
- A plain-language explainer for readers without an electrical background.
- A public demo of the reference explorer.

### Changed

- The project presents itself as a deterministic reference simulator; the explorer and API titles match.

### Fixed

- Web assets are served with explicit media types, so the explorer also works on hosts whose registry maps .js to text/plain.

## [0.1.0] - 2026-08-01

### Added

- Deterministic active-power capacity simulation core.
- Strict versioned snapshot, scenario, and result contracts.
- Synthetic 2N reference topology and three reproducible scenarios.
- Traceable timelines with alarms, synthetic telemetry, state hashes, and metric explanations.
- Versioned HTTP API and PostgreSQL persistence.
- Static interactive explorer, containers, and continuous integration.
- Architecture, model, security, provenance, operations, and test documentation.

### Security

- Synthetic-only public data policy.
- Explicit non-control deployment boundary.

[Unreleased]: https://github.com/NishikawaButterfly/dc-twin/commits/main
