# Test Matrix

## Quality objective

Tests must demonstrate more than happy-path execution. The release gate covers strict input handling, topology rejection, deterministic state transitions, exact energy accounting, replay, persistence, API behavior, deployment health, and public-data boundaries.

Normative values are integer watts, millijoules, milliseconds, and parts per million. Decimal kWh and percentage displays are not acceptance oracles.

## Automated matrix

| Area | Evidence | Required cases |
|---|---|---|
| Strict JSON | Unit tests | Duplicate keys, invalid UTF-8, malformed JSON, `NaN`/infinity, oversized payload, canonical Unicode |
| Snapshot contract | Unit and schema tests | Every component subtype; required fields; unknown fields; invalid IDs; wrong units/version/classification; bounds and uniqueness |
| Scenario contract | Unit and schema tests | Every event kind; status-kind agreement; atomic open/close; load step; horizon and resolution bounds; unknown fields |
| Topology | Unit tests | Broken references; self-edge; directed cycle; nonterminal load; initially paralleled ATS/STS; invalid redundancy member |
| Event semantics | Unit tests | Stable priority; ID tie-break; contradictory same-target event; unknown target; wrong target kind; transfer overlap, within one event and between two at one time; load above rating; start of a generator that is failed or in maintenance |
| Capacity allocator | Unit tests | Node and edge limits; multiple sources; bottleneck; unreachable load; stable adjacency/source order; priority and service-order allocation; live sources before stored energy, including a feed loss with a battery closer to the load |
| Allocation order | Unit tests against searches that share no code with the engine | Each of the 265 networks of three feeds and three loads under the 6 orders of the feed names, against each assignment of feeds to loads; 300 made-up networks under 3 sets of names each, against prefix maximum flows, for the power of each load; the live and stored supply, the power of each UPS and the ranges of their split, on such networks; flows that balance at each component; loads of one priority |
| Names | Unit tests | Whole runs under other names of the components, connections and events, with the same power for each load at each time unless the result has `stored_split_not_unique`; a split that is reported with its ranges under both names, from the first time that it holds; a battery that stays full under both names of the utilities |
| UPS model | Unit tests | Pass-through; battery source eligibility; exact debit; low threshold; exact depletion split; no negative energy; no modeled recharge |
| Timeline | Unit tests | Half-open contiguous segments; event and resolution boundaries; causal IDs; state hashes; conservation invariants |
| Instants | Unit tests | `load_unserved` active exactly while load is unserved, and changed at most once at each time, in 200 made-up runs whose events and battery milestones coincide; a design completed at 0 ms; a supply that returns as the battery empties; all that falls on the horizon; a transfer written as two events of one time |
| Component state | Unit tests | Failure and maintenance of one component in both orders, with repeated events, from each initial status and from 0 ms; return when both have ended; a generator, a UPS and a transfer switch among them |
| Alarms | Unit tests | Raise and clear per code; no active alarm for a state that a component has left; deduplicated re-raise; service alarm at time zero for a run that begins under-served, and its later clear |
| Metrics | Unit tests | Exact demanded/served/unserved energy; round-half-up ratio; zero-demand ratio; interruption duration/count; extrema; worst redundancy state; stranded capacity |
| Determinism | Unit tests | Input key reordering; repeated run; replay, with each of its verdicts; stable hash; run ID excluded; meaningful input or engine-version change detected |
| Reference fixtures | Acceptance tests | Healthy, generator success, and every composite value in `REFERENCE_SCENARIO.md` |
| API | HTTP tests | Route success; RFC-style problem response; unknown scenario/run; invalid body; result contract; telemetry CSV content type and headers |
| Comparison | Unit tests | Same result; another resolution; an event, an ID, a battery or a horizon that differs; first difference between the boundaries of two timelines; documents that are not results |
| OpenAPI contract | Unit tests and CI check | Committed `contracts/openapi/v1/openapi.json` identical, byte for byte, to the document the API generates, and identical, both written out with sorted keys, to the document the running API serves at `/api/v1/openapi.json`, with a served title edit reported as a unified diff; a stale contract rewritten by the generator, byte for byte, as the document the API generates; a one-character difference, a missing final newline included, reported as a unified diff with the command that regenerates the file; CRLF or CR line endings and a UTF-8 byte order mark named, alone and together; bytes that are not UTF-8 named and shown as `\xNN`; a space at the end of a line, U+00A0, U+200B, U+FEFF inside a line or after a first byte order mark, NUL, and other characters that are not printable, among them a tab, a form feed, U+0085, U+2029, U+202E and U+FFFF, shown as escapes, a backslash escaped with them so that a JSON escape reads apart from its character, and unchanged lines escaped with the others; printable characters outside ASCII and JSON escapes shown as they are when nothing needs an escape; the changed lines shown again in ASCII when one of them holds a printable character outside ASCII, so that a look-alike (U+0430), a character that draws nothing (U+FE0F) and one that stderr cannot encode (U+03A3 in code page 1252) read apart, with an emoji there as `\U0001f600` and bytes that are not UTF-8 as `\xNN`; an em dash, a no-break space, two spaces at the end of a line and a missing final newline reported in one escaped diff; a line holding U+2028 kept whole and escaped; a missing file reported |
| Stated versions | Unit tests and CI check | The package version written once, in `src/dc_twin/version.py`, and either the latest release in `CHANGELOG.md` or a `.dev` version of one that can follow it; `dc-twin --version` on one line in a narrow terminal; the engine's version in every `engine_version` of `docs/API.md`; another version named where it is stated: in Python, the installed package, a wheel, the CLI, the API's document, health and catalog answers, the result of a run, the committed contract, `README.md` and `docs/`, there after `engine_version`, "engine", "dc-twin" or "version", on the same line or the next, and compared whole, so that `1.0.0+x` does not pass for `1.0.0`; an `engine_version` that holds no version number; an installed package older than `src/dc_twin/version.py`; the wheels of a pattern that the shell does not expand, and a pattern that finds none; contract versions, other numbers, and an earlier engine in a document that does not describe the current one left alone; a place that must state a version and does not; a package version that does not fit the changelog, a `.dev` version with nothing unreleased or with a heading alone, and a release with something unreleased or with a development engine |
| Engine version | Unit tests | The major version later than the one of a result from before #49, on the same inputs; the input, content and computation hashes of each scenario in the repository equal to `golden-computations.json`, on each Python version and system of the matrix; a move of content refused when the version stays, and in a MINOR, a PATCH or a release that ends its development versions, and accepted in a MAJOR or a new development number of one; a run that no longer stops accepted from a MINOR on; an earlier or an unreadable version refused; changed inputs, a run that is not pinned and a pin without a scenario named; a row for each step in chapter 15 of the user guide |
| Quoted hashes, links and paths | Unit tests and CI check | Every hash and run ID that a Markdown document quotes, whole or cut short, given by a committed topology, scenario or run, or listed with a reason in `docs/hash-allowlist.json`; the topologies that chapter 3 of the user guide builds, and the scenario that chapters 7 and 9 give together, having the hashes that the guide prints; the components, connections, redundancy groups and events that the guide prints equal to those of the files, except for an event that the reader adds; relative links that lead to a file, a directory or a heading; no path from a drive or a home directory; the check's report of a fixture with one character changed, of each form of a quote that no run gives, a mistyped one with a letter after f among them, of the hash of a state that the manifest does not name, of an entry of the allowlist without a reason or a quote, of a run that does not end as the manifest says, and of a fixture in no run; numbers, UUIDs and seven-digit commits left alone; the tests of the documents passing on what the check accepts; new hashes written into the manifest and the documents, whose line endings stay, and nothing written when a run does not end as the manifest says or a quote could become two different ones |
| Contract documents | Unit tests and CI check | Each snapshot, scenario and result file in `docs/`, `examples/` and `tests/`, and the result of each reference scenario, valid against the JSON Schema that its `schema_id` and `schema_version` name; documents with one fault each rejected by the schema and, for a snapshot or a scenario, by the parser; each difference between them that `contracts/ERRATA.md` lists; each of these files read by the CI check, whatever its size; the check's report of a document that its schema rejects, with the place and the rule, also when a reference run fails, of one that names no contract or cannot be read, and of a schema that it cannot use, such as one that does not require `schema_id` or `schema_version`; a failure instead of a skip when CI lacks `jsonschema` |
| Released contracts | Unit tests | Each file that `contracts/FROZEN.json` pins, the version 1 schemas and OpenAPI document among them, has its pinned SHA-256 when CRLF line endings are read as LF; a copy with CRLF line endings accepted, and one with an edit or a stray CR reported; each JSON file under `contracts/`, other than `FROZEN.json`, either pinned or titled as a draft |
| Result version 2 draft | Unit tests | The hand-written example valid against the draft schema; a field the draft does not name, and a missing required one, rejected; the list of required fields; no object of the draft, at any depth, taking a field that it does not name; the content hash the same for another engine version and another producer; the computation hash different for another engine version and the same for another producer; an edited metric, engine version, content hash, computation hash or run ID detected, also a metric edited together with the content hash, or with the computation hash and the run ID, that fit it; the version 1 rule giving the recorded hash of each legacy result and of a result the engine writes; no rule for an unknown result version; a value that is not a JSON object not verified |
| Legacy results | Unit tests | Each engine 1.0.0 result in `tests/fixtures/legacy/` has the SHA-256 of what its recorded command wrote, reproduces its computation hash and run ID, and states the hashes of the inputs that its recorded command names; both proof designs read `two_n`; the feed loss drains UPS A before #49 and not after it, with the same inputs and engine version |
| Persistence | PostgreSQL integration tests | Migration up; append and retrieve; rollback on failure; replay lineage; canonical payload round trip; readiness failure; a result of version 1 and one of the draft version 2 saved and read back verbatim; the result version that each row records; a row from before revision `20261227_0002` read back after the upgrade; the downgrade refused for a version 2 result and for an engine version of more than 16 characters. CI also runs [`alembic check`](https://alembic.sqlalchemy.org/en/latest/autogenerate.html#running-alembic-check-to-test-for-new-upgrade-operations) after the upgrade, which fails when Alembic finds a difference between the tables of `src/dc_twin/tables.py` and the ones that the migrations make |
| Browser | Smoke and accessibility checks | Scenario listing; run state; timeline/alarms; empty/error state; JSON and CSV export; keyboard use; reduced motion; narrow viewport |
| Page languages | Node unit tests, unit tests, and Chromium in CI | The language logic without a document: the language of the page for a language of the browser, the order of address, kept choice, browser and English, a storage that fails, placeholders, a value isolated in a sentence that reads from right to left, the plural forms of each language, a count grouped as the language does, Latin digits and the separators of each language, the plural form of Polish, French, Russian and Japanese for a count, and a number and a percentage as each of the four writes them; each language file against `web/locales/en.json`: the same entries and placeholders, exactly the plural forms that `Intl.PluralRules` names, no empty sentence, no markup, and no sentence left in English outside the list in `tests/web/same-as-english.js`, and a whole number of millions written as any other number in Spanish and French; no sentence in `web/index.html` or in the scripts, each entry that the page asks for present and each entry used; the scripts write text and never markup; the styles load no font, name fonts of the system for each script, keep the fonts of Japanese and of Chinese apart, with the Japanese ones before the font of the system, name each script without italics in the rule that takes them away, and give no button or label a fixed width; the reference scenarios named as the catalog names them; an English text for each code of the result contract; the language files served as the checkout has them, and each language of the page named in the check of the built package; the content security policy unchanged. In Chromium, for each language: `lang` and `dir`, the selector, a known sentence, no English sentence left on the first view, a result or a comparison, the choice kept after a reload, `?lang=` first, the language of the browser, no console error and no violation of the content security policy; the sentence of the server in the table of events and alarms marked as English, and two full-page pictures at 1280 pixels, with a result and with a comparison, that CI uploads for a person to look at; in each box of the drawing at four positions of the timeline, the state symbol and the name apart and inside the box; the share of the scenario as English, German, Polish, Spanish, French, Russian and Japanese write a percentage; a Japanese and a Chinese page that each ask for fonts of their own letter shapes; labels in capitals with letter spacing in French and Russian, as in English; for Arabic, a name of the drawing in its reading order, nothing past an edge of the window at 1280 and at 375 pixels, and a count drawn after the name that it follows. With a pseudo language in place of the files: every text of each view from a language file or data, Latin digits in a language with digits of its own, a refusal with a translated heading over the sentence of the server, the selector used with the keyboard alone, a change of language that keeps the result and the position in its timeline, nothing about the language sent to the API, the layout mirrored without overflow, and no capitals or letter spacing in a script without them. A language file that cannot be read (an answer 404, a body that is not JSON, a request that fails): the page stays in the language in use with the note in that language, the choice is not stored, and the same choice asks for the file again; the English file unreadable gives one plain sentence and no control that can be used, and a reload recovers. No string of the scripts reads as a sentence, but the one listed |
| Packaging | Build and unit tests | Source and wheel build; metadata, including `License-Expression: MIT` with no `License` field or license classifier, and `LICENSE` as the only `License-File`, shipped byte-identical to the repository copy; `twine check`; the build backend of `[build-system]` named by the `build` dependency group, which `uv.lock` records with hashes; in CI, the wheel built against those hashes and installed with the listed packages and their hashes in an environment with nothing else, where `dc-twin --version` states the version, the five example scenarios give the computation hashes of `golden-computations.json` and pass a replay, and the server answers its readiness check, states the version in its OpenAPI document, serves the page, serves each language file of the page as the checkout has it, and lists the example scenarios |
| Containers | Compose smoke | Build; migration; liveness; readiness; API-to-database path; non-root/runtime configuration where declared |
| Supply chain | CI checks | Dependency audit; pinned action revisions; secret scan; no unexpected tracked binaries or generated results |

## Independent reference assertions

The composite fixture must produce exactly:

| Assertion | Expected value |
|---|---:|
| Demanded energy | 960,000,000,000 mJ |
| Served energy | 908,800,000,000 mJ |
| Unserved energy | 51,200,000,000 mJ |
| Service ratio | 946,667 ppm |
| Interruption duration | 32,000 ms |
| Interruption count | 1 |
| Peak demand / served power | 1,600,000 W / 1,600,000 W |
| Minimum served power | 0 W |
| Peak stranded capacity | 1,600,000 W |
| UPS A low-energy boundary | 336,000 ms |
| UPS A depletion boundary | 390,000 ms |
| Service restoration boundary | 422,000 ms |

Tests must also assert, for every segment:

```text
demand_w = served_w + unserved_w
demanded_energy_mj = served_energy_mj + unserved_energy_mj
battery_energy_mj >= 0
connection_flow_w <= connection_capacity_w
```

## Compatibility matrix

| Environment | Gate |
|---|---|
| Linux, Python 3.12 | Full format, lint, strict typing, unit/API tests, branch coverage, build, audit |
| Linux, Python 3.13 | Full format, lint, strict typing, unit/API tests, branch coverage |
| Windows, Python 3.13 | Focused import, contract, reference, CLI, and path-handling smoke |
| PostgreSQL service | Migration and repository integration suite |
| Container runtime | Image build and health/API smoke |

## Release gates

A release candidate is acceptable only when:

- formatting and lint checks have no differences or warnings;
- strict type checking passes;
- all unit, API, reference, and required integration tests pass without unexpected skips;
- branch coverage is at least 90%;
- package and container smoke tests pass;
- dependency audit reports no known unaccepted vulnerability;
- schema examples validate and independently calculated metrics match exactly;
- replay hashes are stable across supported Python versions and operating systems; and
- documentation, changelog, threat model, provenance, and limitations match the shipped behavior.

Coverage is a diagnostic, not a substitute for the failure-path and invariant evidence above.

## Manual release review

Before publication, review the complete tracked-file list and diff for secrets, personal data, customer data, proprietary materials, generated results, and misleading claims. Exercise the UI at desktop and narrow widths, inspect browser console and network failures, verify every documented command, and confirm that the API cannot be mistaken for an equipment-control surface.
