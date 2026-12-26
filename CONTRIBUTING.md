# Contributing

Thank you for improving the Data Center Electrical Digital Twin. Contributions should preserve the project's central properties: deterministic execution, explicit units, strict contracts, traceable results, and synthetic-only public data.

## Before you start

- Open an issue before a large behavioral or contract change.
- Keep one concern per pull request.
- Never contribute data from a real facility, customer, tender, monitoring system, or incident.
- Do not present modeled capacity results as AC power-flow, protection, certification, or control-system outputs.

## Local workflow

This project requires Python 3.12 or 3.13. Create an isolated environment, then install the project using the dependency groups declared in `pyproject.toml`.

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
pytest --cov=dc_twin --cov-branch --cov-report=term-missing
python -m build
twine check dist\*
python scripts/check_versions.py dist\*.whl
pip-audit
```

When the first check fails, it prints the command that regenerates the contract, `uv run python scripts/generate_openapi.py`. That is the command for uv, the tool CI uses; in the environment above, the same command is `python scripts/generate_openapi.py`.

Do not commit virtual environments, generated results, database volumes, credentials, or local environment files.

## Contracts and compatibility

Input and output files must validate against the JSON Schemas in `contracts/`. Contract changes require:

1. an architecture decision record;
2. new or updated positive and negative contract tests;
3. regenerated synthetic examples;
4. API and model-documentation updates; and
5. an explicit compatibility and migration statement.

Breaking changes use a new contract directory and schema version. Existing versioned contracts are not silently reinterpreted.

## Versions

`src/dc_twin/version.py` sets the version of the package and the version of the engine. The build, the API, the CLI and the results take them from there. `python scripts/check_versions.py` compares that file with what states either version elsewhere, and with `CHANGELOG.md`:

- With an entry under `[Unreleased]`, the package has a `.dev` version of a release that can follow the latest one.
- With none, it has the version of the latest release, and a released engine.

So the first entry after a release needs a new `.dev` version. Until then, a change without an entry, such as a dependency update, leaves the version as it is, and a build with that change has the version of the release. To avoid that, give the first change after a release an entry and a `.dev` version.

After changing the package version, regenerate the OpenAPI contract, which states it, and install the package again, which `uv run` and `uv sync` do by themselves. The check says when either is missing, and names each line of a document where it finds the former version.

A new engine version also changes every computation hash and every run ID. The check does not read those, or images. So besides changing the lines that it names, repeat the runs that the documents quote, and renew the screenshot in `README.md`, `assets/screenshots/web-explorer.png`, which shows the engine version.

In `README.md` and `docs/`, the check goes by the words right before a version number of three parts or more, such as 0.2.0:

- After "dc-twin", or after "version" when it is a dc-twin release or a `.dev` version, the number has to be the current version of the package.
- After "engine", "engine version" or `engine_version`, the number has to be the version of the current engine, and so does the whole string of an `"engine_version"` field. This applies to `README.md`, `docs/API.md` and `docs/user-guide/`, because the other documents can speak of an earlier engine.

The check does not see a version that is stated in another way. For an earlier version, write "the 0.2.0 release", "since 0.2.0" or "the 1.0.0 engine". For the engine of another product, leave "engine" out, as in "Docker 23.0.0".

## Determinism and test evidence

Every behavioral change should include a test that proves the intended result and a failure-path test where applicable. Reference-scenario metrics must also be checked against the hand calculations in [Reference Scenario](docs/REFERENCE_SCENARIO.md). Replaying identical canonical inputs with the same engine version must produce the same computation hash.

## Pull requests

Use an imperative commit subject and explain:

- the problem and scope;
- contract or persistence impact;
- security and data-provenance impact;
- validation performed; and
- known limitations or follow-up work.

By contributing, you agree that your contribution is licensed under the MIT License and that you will follow the [Code of Conduct](CODE_OF_CONDUCT.md).
