# Changelog

All notable changes are documented here. This project follows [Semantic Versioning](https://semver.org/) and the structure of [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

### Added

- `dc-twin --version` prints the version of the package and the version of the engine.
- `docs/user-guide/fixtures/` holds the topologies and scenarios that the commands of the user guide name without a directory, except the ones that validation rejects. Before, the guide gave the whole text of only one topology and one scenario, so a reader could not repeat its runs exactly.
- CI repeats the runs whose hashes the documents quote. `scripts/check_docs.py` fails when a Markdown document quotes a hash or a run ID that none of them gives, unless `docs/hash-allowlist.json` gives a reason for it. It also fails when a relative link leads nowhere, and when a path starts at a drive or at a home directory. `scripts/rebase_doc_hashes.py` writes the new hashes into the documents when a fixture or the engine changes on purpose.
- `contracts/ERRATA.md` lists the documents that the version 1 parser and JSON Schemas do not agree on. For example, the parser accepts a redundancy group of 65 to 250 members, and the snapshot schema rejects it. Neither the parser nor the schemas change.
- `contracts/FROZEN.json` pins the version 1 JSON Schemas and the version 1 OpenAPI document by the SHA-256 that each has with LF line endings, and a test fails when one of them changes. The test reads CRLF line endings as LF. `.gitattributes` keeps the LF line endings of the JSON Schemas when Git writes them, whatever `core.autocrlf` is set to.

### Changed

- `scripts/check_contracts.py` validates each snapshot, scenario and result file in `docs/`, `examples/` and `tests/`, and the result it computes for each reference scenario, against the JSON Schemas in `contracts/`. Before, it read the schemas only to check that each one was JSON and declared draft 2020-12. It needs `jsonschema`, which the `test` extra now installs.
- The capacity allocation now treats sources as two classes and solves each interval in two stages: every load from the live sources (available utilities and running generators) first, then, only for demand still short, the same loads with the battery edges added. A UPS therefore never discharges while a live source can reach the load, and supplies exactly the demand no live source can reach. Both stages remain deterministic, so results stay reproducible. Every eligible source is now reported in `source_power_w`, including at `0 W` and including in intervals with zero demand.
- The wheel and sdist metadata declare the license as the SPDX expression `MIT` (`License-Expression`, PEP 639) instead of the full text of `LICENSE` in the deprecated `License` field, and drop the deprecated `License :: OSI Approved :: MIT License` classifier. `LICENSE` is still listed as `License-File` and ships in both archives.

### Fixed

- Most of the hashes that the user guide quoted for its own topologies, scenarios and runs did not come from what its text says, among them the one that chapter 3 printed for `guide-2n`. Those inputs are written again from the text, and the guide quotes their hashes. The results that it prints are the same.
- A scenario whose first solved state is already under-served now raises `load_unserved` at `0 ms` against the `system.initialized` transition, with the same code and severity as a later raise, and clears normally when service returns. Such runs previously reported an empty alarm list for the whole horizon. No bundled reference scenario begins under-served, so every published reference hash is unchanged.
- A battery is no longer drained in preference to a live utility feed that could reach the load. The previous single-pass allocation pooled both source classes and took the shortest augmenting path, so on a healthy 2N topology the loss of feed A discharged UPS A to empty while utility B delivered 0 W. All five bundled reference results, including their computation hashes, are byte-identical; the worked examples in `docs/user-guide/` that demonstrated the defect were re-baselined.
- The committed OpenAPI contract, `contracts/openapi/v1/openapi.json`, now matches the document the API serves. It had kept the title "Data Center Electrical Digital Twin" after the API was renamed "dc-twin electrical simulator" for 0.2.0, because CI regenerated the file without comparing it with the committed copy. CI now runs `scripts/generate_openapi.py --check`, which compares the file byte for byte with the document the API generates, fails whenever they differ, and ends its report with the command that regenerates the file. It reports a missing file, and names three differences on lines of their own: bytes that are not UTF-8, a UTF-8 byte order mark at the start, and CRLF or CR line endings. Any other difference appears in a unified diff from the committed file to the generated document. A character is printable, as Python's `str.isprintable()` says, when it is a letter, mark, number, punctuation or symbol, or the space U+0020; control and format characters, and every other space, are among those that are not. The diff shows its lines as they are unless one of them holds a character that is not printable or ends in a space. It then shows every line escaped, and a line before it says how: a backslash as `\\`, a space at the end of a line as `\u0020`, and a character that is not printable as `\uNNNN` (`\UNNNNNNNN` above U+FFFF). Bytes that are not UTF-8 appear in it as `\xNN`. A printable character outside ASCII can still look like another, draw nothing, or be one that stderr cannot encode, for which Python writes an escape; so when a line that the diff removes or adds holds one, the removed and added lines follow again in ASCII, with such characters as escapes too. The test suite makes the same byte comparison, and checks that the running API serves the committed document at `/api/v1/openapi.json`, showing a difference between the two documents as a unified diff. `.gitattributes` keeps the file's LF line endings when Git writes it, whatever `core.autocrlf` is set to.
- 0.2.0 was released with 0.1.0 as its package version: a wheel built from the `v0.2.0` tag is `dc_twin-0.1.0-py3-none-any.whl`, and `dc_twin.__version__` and the OpenAPI document say 0.1.0 as well. `src/dc_twin/version.py` now sets the version of the package and the version of the engine, and the build, the API, the CLI and the results take them from there. CI runs `scripts/check_versions.py`, which fails when it finds another version elsewhere. It reads the version of the package in `dc_twin.__version__`, the installed package, the built wheel, `dc-twin --version`, the OpenAPI document that the API serves and the committed one, `README.md` and `docs/`. It reads the version of the engine in `dc_twin.ENGINE_VERSION`, `dc-twin --version`, the health and catalog answers of the API, the result of a run, `README.md`, `docs/API.md` and the user guide. In the documents it goes by the words before a number, as `CONTRIBUTING.md` says. It also fails when the package version does not fit this file. With an entry under `[Unreleased]`, the package has a `.dev` version of a release that can follow the latest one; with none, it has the version of that release, and a released engine. So the version moves with the first entry after a release, and not with a change that has no entry, such as a dependency update.
- `docs/API.md` gave `0.1.0` as the `engine_version` that the API returns, where the API returned `1.0.0`. It now gives the version of the engine, and the same check holds it to that.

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
