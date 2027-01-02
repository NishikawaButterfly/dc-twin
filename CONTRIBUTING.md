# Contributing

Thank you for improving the Data Center Electrical Digital Twin. Contributions should preserve the project's central properties: deterministic execution, explicit units, strict contracts, traceable results, and synthetic-only public data.

## Before you start

- Open an issue before a large behavioral or contract change.
- Keep one concern per pull request.
- Never contribute data from a real facility, customer, tender, monitoring system, or incident.
- Do not present modeled capacity results as AC power-flow, protection, certification, or control-system outputs.

## Local workflow

This project requires Python 3.12 or newer. CI runs the tests on 3.12, 3.13 and 3.14. Create an isolated environment, then install the project using the dependency groups declared in `pyproject.toml`.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e ".[test,release]"
```

Run the same focused checks used by CI:

```powershell
python scripts/generate_openapi.py --check
python scripts/check_versions.py
ruff format --check --diff .
ruff check .
mypy src
python scripts/check_contracts.py
python scripts/check_docs.py
python scripts/update_golden.py --check
python scripts/update_topology_cases.py --check
pytest --cov=dc_twin --cov-branch --cov-report=term-missing
python -m build
twine check dist\*
python scripts/check_versions.py dist\*.whl
pip-audit
node --check web/app.js
node --check web/i18n.js
node --check web/study-end.js
node --check web/topology.js
node --test "tests/web/*.test.js"
```

When the first check fails, it prints the command that regenerates the contract, `uv run python scripts/generate_openapi.py`. That is the command for uv, the tool CI uses; in the environment above, the same command is `python scripts/generate_openapi.py`. A regenerated contract also needs its new SHA-256 in `contracts/FROZEN.json`.

The tests that validate documents against the JSON Schemas are skipped when `jsonschema`, which the `test` extra installs, is missing. CI sets `DC_TWIN_REQUIRE_SCHEMA_TESTS=1`, and they then fail instead.

Do not commit virtual environments, generated results, database volumes, credentials, or local environment files. The exception is `tests/fixtures/legacy/`, which keeps results of engine 1.0.0 to compare later ones with.

## The page and its languages

Every sentence of the page is in `web/locales/en.json`, under a name that says where it is used, and each other language has a file with the same entries. `web/index.html` and the scripts hold no sentence: an element names its entry in `data-i18n`, and `web/app.js` asks for the others by name. A translation is text, without markup. A value that changes is a placeholder such as `{count}`, the same in every language.

A sentence with a count has one entry for each plural form of the language, as `evidence.count#one` and `evidence.count#other`. A language file has exactly the forms that `Intl.PluralRules` names for it: one for Chinese, Thai and Japanese, three for Spanish and French, four for Polish and Russian, six for Arabic. An entry may read as the English one only when `tests/web/same-as-english.js` lists it, as an acronym, a unit or a name.

The `node` commands above need Node 22 or newer. The last one runs the language logic of `web/i18n.js` without a document, compares each language file with the English one, compares the state that `web/topology.js` gives each component with the one that the engine had, checks the layout that it gives a design, and checks how `web/study-end.js` reads the end of a study. The tests that open the page in Chromium are left out of `pytest`. To run them:

```powershell
uv sync --all-extras --group browser
uv run playwright install chromium
uv run pytest -m browser
```

## The state of a component in the page

`web/topology.js` gives the state of each component at a step, from a design and a result. It repeats a small part of the rules of the engine: what a failure, a maintenance and the start of a generator do. `tests/web/topology-cases.json` has what the engine gives at the steps of some runs and the state that it had there, and the Node tests compare the module with it. `python scripts/update_topology_cases.py` writes that file from the engine, and a test fails when it is not what the engine gives.

When the engine or one of those runs changes on purpose, write the file again and run the Node tests. When they fail, correct the module, and not the file. The cases have to hold each kind of event: add a run to the script for a new one.

### The layout of a design

The same module gives the layout of a design: where the box of each component stands, and the path of the line of each connection. It measures nothing in the page, so a design has one layout in every browser. `tests/web/topology-layouts.json` has the layouts of the three reference designs and of one fixture, and `tests/web/topology-layout.test.js` has the SHA-256 of each of them. It also has a fifth value, the SHA-256 of the layouts of the 60 designs that it generates, because some rules of the layout move nothing in the four. A test fails when one of the five values changes.

When the drawing changes on purpose:

1. Run `node tests/web/update-topology-layouts.js`. It writes the four layouts again. No test and no CI job runs it.
2. Look at the new drawing of each design, or have another person look at it. The browser job of CI uploads pictures of the page: one for each reference scenario, one of a design whose two paths share a bus, and one in each language. The tests check that no box is over a box and that no line goes through one. They cannot tell whether a drawing reads well.
3. Write the new SHA-256 values into the test by hand: the four, and the fifth. The command does not write them. The failed tests show the new value of one of the four designs at a time, and the fifth. The fifth can change alone, when the change moves nothing in the four designs, or when the test generates other designs.

## Contracts and compatibility

Input and output files must validate against the JSON Schemas in `contracts/`. `scripts/check_contracts.py` validates every JSON file in `docs/`, `examples/` and `tests/`, except the ones it lists because no contract governs them, and the result of each reference scenario. [`contracts/ERRATA.md`](contracts/ERRATA.md) lists where the version 1 parser and schemas differ.

A released contract does not change: `contracts/FROZEN.json` pins each one by the SHA-256 that it has with LF line endings, and a test fails when a file no longer matches. The exception is the OpenAPI document, which follows the API it is generated from. Contract changes require:

1. an architecture decision record;
2. new or updated positive and negative contract tests;
3. regenerated synthetic examples;
4. API and model-documentation updates; and
5. an explicit compatibility and migration statement.

Breaking changes use a new contract directory and schema version. Existing versioned contracts are not silently reinterpreted.

A contract that no release contains yet is a draft, as `contracts/result/v2/schema.json` is. Its title says so, `contracts/FROZEN.json` does not pin it, and it can change until a release freezes it.

## Versions

`src/dc_twin/version.py` sets the version of the package and the version of the engine. The build, the API, the CLI and the results take them from there. `python scripts/check_versions.py` compares that file with what states either version elsewhere, and with `CHANGELOG.md`:

- With an entry under `[Unreleased]`, the package has a `.dev` version of a release that can follow the latest one.
- With none, it has the version of the latest release, and a released engine.

So the first entry after a release needs a new `.dev` version. Until then, a change without an entry, such as a dependency update, leaves the version as it is, and a build with that change has the version of the release. To avoid that, give the first change after a release an entry and a `.dev` version.

After changing the package version, regenerate the OpenAPI contract, which states it, and install the package again, which `uv run` and `uv sync` do by themselves. The check says when either is missing, and names each line of a document where it finds the former version. The new contract also needs its SHA-256 in `contracts/FROZEN.json`, and a test fails until it is there.

A new engine version also changes every computation hash and every run ID. The check does not read those, or images. So besides changing the lines that it names:

1. Run `python scripts/update_golden.py`, as [described below](#engine-version).
2. Run `python scripts/rebase_doc_hashes.py`, as [described below](#hashes-links-and-paths-in-the-documents).

[docs/RELEASES.md](docs/RELEASES.md) has the steps of a release and the files that it publishes.

The screenshot in `README.md`, `assets/screenshots/web-explorer.png`, shows the engine version too. Renew it for each release. Between releases it can show an earlier version.

For each release, after those two steps, also name the engine version in the heading "This engine" of the "Changed results" table in `CHANGELOG.md`, and list the hashes of that column in `docs/hash-allowlist.json`. Otherwise `rebase_doc_hashes.py` replaces them when the engine version changes again.

In `README.md` and `docs/`, the check goes by the words right before a version number of three parts or more, such as 0.2.0:

- After "dc-twin", or after "version" when it is a dc-twin release or a `.dev` version, the number has to be the current version of the package.
- After "engine", "engine version" or `engine_version`, the number has to be the version of the current engine, and so does the whole string of an `"engine_version"` field. This applies to `README.md`, `docs/API.md` and `docs/user-guide/`, because the other documents can speak of an earlier engine.

The check does not see a version that is stated in another way. For an earlier version, write "the 0.2.0 release", "since 0.2.0" or "the 1.0.0 engine". For the engine of another product, leave "engine" out, as in "Docker 23.0.0".

## Engine version

The engine version says what can differ between results for the same inputs. [ADR 0003](adr/0003-engine-version.md) has the rules. The content of a result is the result without `run_id`, `computation_hash` and `engine_version`.

`examples/synthetic/expected/golden-computations.json` has the hashes of the content and of the inputs of each scenario in the repository. A test fails when one of them moves. After a change on purpose:

1. When the content of a run moved, set the next `-dev.N` of a MAJOR version in `src/dc_twin/version.py`, such as `2.0.0-dev.2` after `2.0.0-dev.1`, or `3.0.0-dev.1` after `2.4.0`. When a run that stopped now gives a result and no content moved, a MINOR version is enough. When only inputs moved, leave the version.
2. Run `python scripts/update_golden.py`. It writes nothing when the version does not allow what moved.
3. Name the runs whose content moved, and the reason, under "Changed results" in `CHANGELOG.md`.
4. Run `python scripts/update_topology_cases.py` and the Node tests, as [described above](#the-state-of-a-component-in-the-page): the page repeats a small part of the rules of the engine.

Change inputs and the engine in separate commits: when the inputs of a run move, the script cannot tell what the engine changed. When a change of the engine moves no pinned run, add a scenario that it moves.

## Determinism and test evidence

Every behavioral change should include a test that proves the intended result and a failure-path test where applicable. Reference-scenario metrics must also be checked against the hand calculations in [Reference Scenario](docs/REFERENCE_SCENARIO.md). Replaying identical canonical inputs with the same released engine version must produce the same computation hash.

## Hashes, links and paths in the documents

`python scripts/check_docs.py` repeats the runs listed in `docs/user-guide/fixtures/manifest.json`. It fails when a Markdown document quotes a hash or a run ID, whole or cut short with an ellipsis, that none of them gives. To quote another run, add its snapshot and its scenario to the manifest, without hashes, and run `python scripts/rebase_doc_hashes.py`, which writes them there.

Each state of a run has a hash too, and the manifest has those that the documents quote. To quote another one, add its name to the `hashes` of its run with an empty value, such as `"timeline.0.state_hash": ""`, and run the same command. The report of the check has the name.

When a fixture or the engine changes on purpose, the same command writes the new hashes into the manifest, and into the documents in place of the old ones. It does not change the figures that a document quotes with a hash, so read those again.

The tests compare the topologies, scenarios, components, connections, redundancy groups and events that the user guide prints as JSON with the files that hold them, so change both. `tests/test_docs.py` lists the files of each chapter, and the objects that are in no file. What a chapter says of an input in words or in a table is not compared.

A hash that no run gives, such as a made-up one in an example or one of an earlier engine in `CHANGELOG.md`, needs a reason in `docs/hash-allowlist.json`, under the document that quotes it. A hash with a reason stays as it is when the runs change.

The check also fails when a relative link leads to no file, directory or heading, and when a path starts at a drive or at a home directory. In a quoted output, write an ellipsis for the first directories, as in `...\results\n.json`.

## Pull requests

Use an imperative commit subject and explain:

- the problem and scope;
- contract or persistence impact;
- security and data-provenance impact;
- validation performed; and
- known limitations or follow-up work.

By contributing, you agree that your contribution is licensed under the MIT License and that you will follow the [Code of Conduct](CODE_OF_CONDUCT.md).
