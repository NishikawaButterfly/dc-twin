# ADR 0003: Let the engine version say what can differ between results

- Status: Accepted
- Date: 2026-12-26
- Decision owners: Project maintainers

## Context

Each result records `engine_version`, and its computation hash covers it. No rule said when that version moves, and it stayed at 1.0.0 while #49 changed the engine in two ways after the 0.2.0 release:

- The allocation changed which source serves a load, so a battery no longer discharges while a live utility or a running generator can reach the load.
- A scenario that begins under-served now raises `load_unserved` at `0 ms`.

A result from before those changes has the same version as one from after them. The hashes tell that they differ, and nothing tells that the engine is the reason. The five reference scenarios did not show it either, because neither change moves their results.

## Decision

The *content* of a result is the result without `run_id`, `computation_hash` and `engine_version`. The engine version follows [Semantic Versioning 2.0.0](https://semver.org/spec/v2.0.0.html), with these meanings for the same inputs:

| Step | What can differ |
|---|---|
| MAJOR | The content. A run that gave a result can also stop with an error |
| MINOR | Which inputs run: one that was rejected or that stopped can give a result, or another error. The content of every other result stays |
| PATCH | Nothing but the version and the hashes that cover it |
| `-dev.N` | What the release that it leads to can change. So `2.0.0-dev.2` can have other content than `2.0.0-dev.1`, and `2.1.0-dev.2` cannot have other content than `2.1.0-dev.1` |

A release removes `-dev.N` and changes no content. A released version stands for one behavior: the same inputs give the same content.

`examples/synthetic/expected/golden-computations.json` pins the hashes of the inputs, the content and the computation of each scenario in the repository, for one engine version. `scripts/update_golden.py` writes it, and refuses when the content of a run with the same inputs moved and the version does not allow that. A test computes the hashes again and compares, on each Python version and operating system that CI runs the tests on.

Since #49 changes content, the engine has a development version of 2.0.0 until the next release, `2.0.0-dev.1` at first.

## Consequences

### Positive

- With the same released version and the same inputs, another computation hash is a defect.
- The content hash separates a new version from a new behavior: when the engine went from 1.0.0 to `2.0.0-dev.1`, each computation hash moved and no content hash did.

### Negative

- A new engine version changes every computation hash and run ID, even when no content moves. The hashes in the documents move with them.
- A replay of a result from another engine version reports `matches: false`, whether or not its content moved.
- The pins cover the scenarios in the repository, not every input. A change that moves none of them needs its author to see it and to add a scenario that shows it.
- Deleting the file of pins and writing it anew skips the rules. The diff of the file still shows which content moved.

## Alternatives considered

### Leave the engine version out of the computation hash

Rejected for version 1 results. It would change what `computation_hash` means in a released contract.

### Pin the five reference scenarios only

Rejected. #49 moved none of them. The pins include the feed losses that it did move.

### Use the package version

Rejected. It moves with the API, the CLI and the web explorer, which do not change results.

## Compatibility

The contracts, the API and the database do not change. Results of 1.0.0 stay valid against the version 1 schema and can still be read. 1.0.0 stands for more than one behavior, so its version alone does not tell which one wrote a result. `tests/fixtures/legacy/` keeps one result from before #49 and one from after it.

## Verification

`tests/test_golden.py` computes the pinned hashes independently of the script, and runs the script on made-up engines that change content under allowed and refused versions. `scripts/check_reference_results.py` compares the reference metrics with the values calculated by hand. `scripts/check_versions.py` compares the versions that the documents state with the one in `src/dc_twin/version.py`.
