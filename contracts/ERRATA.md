# Contract errata

The version 1 JSON Schemas in this directory and the parser (`src/dc_twin/validation.py`) do not give the same answer on every document. This page lists where they differ. The schemas are as 0.1.0 released them. A released schema is not edited, so a difference is settled in a new version.

A document that keeps to the stricter side of every line below gets the same answer from both, apart from the rules that only the parser has.

## Accepted by the parser, rejected by the schema

| Document | Schema | Parser |
|---|---|---|
| A redundancy group of 65 to 250 members | At most 64 members | At most 250, the limit on components |

## Accepted by the schema, rejected by the parser

| Document | Schema | Parser |
|---|---|---|
| A control character, U+0000 to U+001F, in a label, an assumption or a text of `provenance` | Any character | `contract.invalid_field` |
| An integer written with a fraction or an exponent, such as `1.0` or `1e3` | An integer, as JSON Schema defines it | `contract.invalid_field` |
| A `resolution_ms` above the scenario's `horizon_ms` | At most 604,800,000, whatever the horizon | `contract.invalid_field` |
| An event whose `time_ms` is above the scenario's `horizon_ms` | At most 604,800,000, whatever the horizon | `contract.invalid_field` |
| An atomic transfer that opens and closes the same connection | Allowed | `contract.invalid_field` |
| Two components, connections, redundancy groups or events with the same `id` | Allowed | `contract.invalid_field` |
| An unpaired surrogate, such as `"\ud800"`, in a label, an assumption or a text of `provenance` | Any character | Stops with a Python `UnicodeEncodeError`, without an error code |

The parser also stops without an error code, with a Python `TypeError`, on a component's `path` or a redundancy group's `mode` that is an array or an object. The schema rejects those too.

`tests/test_contracts.py` checks at least one document for each of these differences.

## Rules that only the parser has

`dc-twin` refuses a snapshot or a scenario file over 1 MiB, text that is not UTF-8, a key given twice in one object, `NaN` and the infinities while it reads a file, before the parser sees a document. `scripts/check_contracts.py` refuses the same, except that it reads a file of any size.

The parser also checks what the schemas do not express: that each identifier names something, that a scenario belongs to its design, the shape of the network, the targets, timing and demand of events, and the size of the run that a scenario asks for. Sections 3 and 7 of the [model specification](../docs/MODEL_SPECIFICATION.md) and [chapter 20](../docs/user-guide/20-troubleshooting.md) of the user guide give these rules.

## A note on patterns

JSON Schema patterns follow ECMA-262, where `$` matches at the end of the text only. Python's `$` also matches before a line feed at the end, so a validator that uses Python's regular expressions, such as the `jsonschema` package that `scripts/check_contracts.py` runs, accepts the identifier `"bus\n"`. The pattern rejects it, and so does the parser.
