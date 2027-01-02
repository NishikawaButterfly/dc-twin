from __future__ import annotations

import codecs
import contextlib
import copy
import difflib
import hashlib
import importlib.util
import io
import json
import os
import runpy
import shlex
import shutil
import sys
import tempfile
import unittest
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any
from unittest import mock

from dc_twin.engine import simulate
from dc_twin.errors import ContractError, DCTwinError
from dc_twin.models import Scenario, Snapshot
from dc_twin.reference import ReferenceCatalog, ReferenceScenario, ReferenceSnapshot
from dc_twin.validation import parse_scenario, parse_snapshot
from tests.helpers import (
    ROOT,
    loss_of_utility_a,
    minimal_scenario_data,
    minimal_snapshot_data,
    network_data,
    reference_snapshot_data,
    status_event,
)

HAS_API = importlib.util.find_spec("fastapi") is not None
HAS_JSONSCHEMA = importlib.util.find_spec("jsonschema") is not None
# CI sets this. The tests that need jsonschema then fail without it, where they are otherwise
# skipped, so a run that validates nothing cannot pass there.
REQUIRE_SCHEMA_TESTS = bool(os.getenv("DC_TWIN_REQUIRE_SCHEMA_TESTS"))

needs_jsonschema = unittest.skipUnless(
    HAS_JSONSCHEMA or REQUIRE_SCHEMA_TESTS, "jsonschema is not installed"
)

if HAS_API:
    from fastapi.testclient import TestClient

    from dc_twin.api import app

CONTRACT = Path("contracts", "openapi", "v1", "openapi.json")
SERVED = "/api/v1/openapi.json"
GENERATOR = Path("scripts", "generate_openapi.py")
MISMATCH = f"{CONTRACT.as_posix()} does not match the OpenAPI document the API generates:\n"
NOT_SERVED = f"{CONTRACT.as_posix()} does not match the document the API serves at {SERVED}:\n"
NOT_UTF8 = "It is not valid UTF-8; bytes that do not decode are shown as \\xNN.\n"
BYTE_ORDER_MARK = "It starts with a UTF-8 byte order mark; the generator writes none.\n"
CR_LINE_ENDINGS = "It has CRLF or CR line endings; the generator writes LF.\n"
ESCAPES = (
    "The diff shows a backslash as \\\\, a space at the end of a line as \\u0020, and a"
    " character that is not printable as \\uNNNN, or \\UNNNNNNNN above U+FFFF.\n"
)
IN_ASCII = (
    "The changed lines again in ASCII, with a backslash as \\\\, a space at the end of a line"
    " as \\u0020, and a character outside printable ASCII as \\uNNNN, or \\UNNNNNNNN above"
    " U+FFFF:\n"
)
REGENERATE = "Regenerate it with: uv run python scripts/generate_openapi.py\n"
# The title of the made-up document: ASCII, with nothing in it that JSON escapes.
TITLE = "a made-up title"

CHECKER = Path("scripts", "check_contracts.py")
# The directory in contracts/ of the schemas for each kind of document. A file names its kind
# before .json, as in healthy.scenario.json.
CONTRACT_OF = {
    "snapshot": "electrical-design-snapshot",
    "scenario": "scenario",
    "result": "result",
}
RELEASED_CONTRACTS = {
    "contracts/electrical-design-snapshot/v1/schema.json",
    "contracts/openapi/v1/openapi.json",
    "contracts/result/v1/schema.json",
    "contracts/scenario/v1/schema.json",
}
LEGACY = "tests/fixtures/legacy"
# The commit that wrote each legacy result: the last one before #49 was merged, or one after it.
BEFORE_49 = "19b444dcc2c8109ec14296447a0be3ccf4723b16"
AFTER_49 = "395dacd4793d8cc3950af5b0825e04394dd10695"
LEGACY_RESULTS = {
    "feed-loss.after-49.result.json": AFTER_49,
    "feed-loss.before-49.result.json": BEFORE_49,
    "healthy-coarse.result.json": AFTER_49,
    "minimal.result.json": AFTER_49,
    "proof-independent.result.json": AFTER_49,
    "proof-shared-bus.result.json": AFTER_49,
}
REMOVED = object()
# Edits after which a document breaks its contract: where, and the value put there.
type Edit = tuple[tuple[str | int, ...], object]
SNAPSHOT_FAULTS: list[Edit] = [
    (("schema_version",), "2.0.0"),
    (("snapshot_id",), "bad id!"),
    (("design_revision",), "rev:1"),
    (("data_classification",), "internal"),
    (("added",), True),
    (("units",), REMOVED),
    (("units", "power"), "kW"),
    (("assumptions",), ["Same.", "Same."]),
    (("components",), []),
    (("components", 0, "kind"), "flux-capacitor"),
    (("components", 0, "path"), "C"),
    (("components", 0, "capacity_w"), 0),
    (("components", 0, "capacity_w"), True),
    (("components", 0, "voltage_v"), 400),
    (("components", 2, "demand_w"), REMOVED),
    (("connections", 0, "initial_closed"), 1),
    (("redundancy_groups", 0, "mode"), "THREE_N"),
    (("redundancy_groups", 0, "members"), []),
    (("redundancy_groups", 0, "members"), ["source", "source"]),
]
SCENARIO_FAULTS: list[Edit] = [
    (("schema_id",), "dc-twin.scenarios"),
    (("data_classification",), "internal"),
    (("label",), ""),
    (("horizon_ms",), 604_800_001),
    (("resolution_ms",), 0),
    (("events",), {}),
    (("events", 0, "kind"), "component_teardown"),
    (("events", 0, "time_ms"), -1),
    (("events", 0, "status"), "available"),
    (("events", 1, "close_connection_ids"), []),
    (("events", 2, "demand_w"), REMOVED),
    (("events", 2, "status"), "available"),
]
RESULT_FAULTS: list[Edit] = [
    (("run_id",), "run id"),
    (("computation_hash",), "0" * 63),
    (("explanations",), REMOVED),
    (("metrics", "served_energy_mj"), -1),
    (("timeline",), []),
    (("timeline", 0, "redundancy_state"), "n_plus_1"),
    (("telemetry", 0, "unit"), "kW"),
    (("transitions", 0, "added"), 1),
]
# Edits that a schema accepts and the parser does not, as contracts/ERRATA.md lists them.
SNAPSHOT_ERRATA: list[Edit] = [
    (("components", 0, "label"), "a\x00b"),
    (("provenance", "title"), "a\tb"),
    (("assumptions", 0), "a\x1fb"),
    (("components", 0, "capacity_w"), 100.0),
    (("components", 1, "id"), "source"),
    (("connections", 1, "id"), "source-bus"),
    (("redundancy_groups",), [{"id": "n", "mode": "N", "members": ["source"]}] * 2),
    # The pattern rejects this one. Python's jsonschema accepts it, as the note on patterns says.
    (("snapshot_id",), "minimal\n"),
]
SCENARIO_ERRATA: list[Edit] = [
    (("label",), "a\nb"),
    (("horizon_ms",), 1e3),
    (("resolution_ms",), 1_001),
    (("events", 0, "time_ms"), 1_001),
    (("events", 1, "open_connection_ids"), ["bus-load"]),
    (("events", 1, "id"), "fail"),
]


def made_up_document(title: str) -> dict[str, object]:
    """The document of the tests that edit a contract, so that they do not depend on the API's.

    Its paths keep the title line and the last line apart: a diff that changes both has two
    hunks.
    """
    return {
        "info": {"description": "Made up.", "title": title, "version": "0.1.0"},
        "openapi": "3.1.0",
        "paths": {f"/made-up/{number}": {} for number in range(1, 10)},
    }


def copy_generator(root: Path) -> Path:
    script = root / GENERATOR
    script.parent.mkdir(parents=True)
    shutil.copyfile(ROOT / GENERATOR, script)
    return script


def title_line(title: str, *, ensure_ascii: bool = False) -> str:
    """The line of the title as the generator writes it, or in ASCII as canonical() does."""
    return f'    "title": {json.dumps(title, ensure_ascii=ensure_ascii)},\n'


def lines_of(text: str) -> list[str]:
    """Split at LF only, keeping it: str.splitlines() also splits at U+2028 and others."""
    return io.StringIO(text, newline="\n").readlines()


def rendered(document: object) -> str:
    """A document as the generator writes it: JSON with sorted keys, indented, not only ASCII."""
    return json.dumps(document, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def canonical(document: object) -> str:
    """A parsed JSON document written out with sorted keys, indented, in ASCII."""
    return json.dumps(document, ensure_ascii=True, indent=2, sort_keys=True) + "\n"


def read_json(name: str) -> Any:
    """Parse a file of the repository."""
    return json.loads((ROOT / name).read_bytes())


def named_documents() -> dict[str, Any]:
    """The committed files whose name gives the kind of a document, by path."""
    return {
        path.relative_to(ROOT).as_posix(): json.loads(path.read_bytes())
        for directory in ("docs", "examples", "tests")
        for kind in CONTRACT_OF
        for path in (ROOT / directory).rglob(f"*.{kind}.json")
    }


def version_1_hash(document: object) -> str:
    """The SHA-256 of a document's canonical JSON, as section 6 of the model specification says.

    The rule is written out here, and not taken from the package, so that a change of the
    package's rule cannot move the hashes that these tests expect.
    """
    text = json.dumps(document, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return hashlib.sha256(text.encode()).hexdigest()


def changed_files(directory: Path, pins: Mapping[str, str]) -> list[str]:
    """The files of a directory that do not have the SHA-256 they are pinned to.

    A pin is the hash of a file with LF line endings, and CRLF ones are read as LF. A clone can
    have those: Git does not write an unchanged file again when .gitattributes comes to ask for
    LF.
    """
    changed = []
    for name, pin in pins.items():
        content = (directory / name).read_bytes().replace(b"\r\n", b"\n")
        if hashlib.sha256(content).hexdigest() != pin:
            changed.append(name)
    return changed


def edited(document: dict[str, Any], edit: Edit) -> dict[str, Any]:
    """A copy of a document with the value at one place replaced, added or removed."""
    (*parents, last), value = edit
    copied = copy.deepcopy(document)
    target: Any = copied
    for key in parents:
        target = target[key]
    if value is REMOVED:
        del target[last]
    else:
        target[last] = value
    return copied


def snapshot_with_group_of(count: int) -> dict[str, Any]:
    """The minimal snapshot, with buses added until its group has this many members."""
    snapshot = minimal_snapshot_data()
    bus = snapshot["components"][1]
    added = [f"bus-{number}" for number in range(3, count + 1)]
    snapshot["components"].extend({**bus, "id": name} for name in added)
    snapshot["redundancy_groups"][0]["members"] = ["source", "bus", *added]
    return snapshot


def scenario_with_events() -> dict[str, Any]:
    """The minimal scenario with an event of each shape: a status, a transfer and a load step."""
    return minimal_scenario_data(
        events=[
            {
                "id": "fail",
                "time_ms": 100,
                "kind": "component_failure",
                "component_id": "source",
                "status": "failed",
            },
            {
                "id": "transfer",
                "time_ms": 200,
                "kind": "atomic_transfer",
                "open_connection_ids": [],
                "close_connection_ids": ["bus-load"],
            },
            {
                "id": "step",
                "time_ms": 300,
                "kind": "load_step",
                "component_id": "load",
                "demand_w": 40,
            },
        ]
    )


def parse(kind: str, document: object) -> Snapshot | Scenario:
    """Parse a snapshot, or a scenario of the minimal snapshot."""
    if kind == "snapshot":
        return parse_snapshot(document)
    return parse_scenario(document, parse_snapshot(minimal_snapshot_data()))


def minimal_catalog() -> ReferenceCatalog:
    """A catalog of one scenario, with events, on the minimal snapshot."""
    snapshot = parse_snapshot(minimal_snapshot_data())
    scenario = parse_scenario(scenario_with_events(), snapshot)
    return ReferenceCatalog(
        snapshots={snapshot.snapshot_id: ReferenceSnapshot(snapshot, minimal_snapshot_data())},
        scenarios={scenario.scenario_id: ReferenceScenario(scenario, scenario_with_events())},
    )


def minimal_result() -> dict[str, Any]:
    """The result of that catalog's scenario."""
    [reference] = minimal_catalog().scenarios.values()
    return simulate(parse_snapshot(minimal_snapshot_data()), reference.scenario)


@unittest.skipUnless(HAS_API, "FastAPI test dependencies are not installed")
class OpenApiContractTests(unittest.TestCase):
    def test_committed_openapi_matches_its_generator(self) -> None:
        generated = rendered(app.openapi())
        committed = (ROOT / CONTRACT).read_bytes()
        if committed != generated.encode():
            # The verdict is this test's own; the script only words the difference.
            describe = runpy.run_path(str(ROOT / GENERATOR))["describe_difference"]
            self.fail(MISMATCH + describe(committed, generated, CONTRACT.as_posix()) + REGENERATE)

    def test_api_serves_the_committed_contract(self) -> None:
        with TestClient(app) as client:
            response = client.get(SERVED)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["content-type"], "application/json")
        # The API serves the document compact, so both are compared written out alike.
        committed = canonical(json.loads((ROOT / CONTRACT).read_bytes()))
        served = canonical(response.json())
        if served != committed:
            diff = difflib.unified_diff(
                lines_of(committed),
                lines_of(served),
                f"{CONTRACT.as_posix()} (committed)",
                f"{SERVED} (served)",
            )
            self.fail(NOT_SERVED + "".join(diff))

    def test_a_served_title_edit_is_reported_as_a_unified_diff(self) -> None:
        served = copy.deepcopy(app.openapi())
        served["info"]["title"] = app.title[:-1]
        with (
            mock.patch.object(app, "openapi", return_value=served),
            self.assertRaises(AssertionError) as raised,
        ):
            self.test_api_serves_the_committed_contract()
        lines = lines_of(str(raised.exception))
        header = [
            NOT_SERVED,
            f"--- {CONTRACT.as_posix()} (committed)\n",
            f"+++ {SERVED} (served)\n",
        ]
        self.assertEqual(lines[: len(header)], header)
        self.assertTrue(lines[len(header)].startswith("@@ "))
        self.assertEqual(
            [line for line in lines[len(header) + 1 :] if not line.startswith(" ")],
            [
                "-" + title_line(app.title, ensure_ascii=True),
                "+" + title_line(app.title[:-1], ensure_ascii=True),
            ],
        )

    def test_generator_rewrites_a_stale_contract(self) -> None:
        # The tests that edit a contract use a made-up document; this one, the API's own.
        with tempfile.TemporaryDirectory() as directory:
            script = copy_generator(Path(directory))
            target = Path(directory) / CONTRACT
            target.parent.mkdir(parents=True)
            target.write_bytes(b"{}\n")
            self.assertEqual(self.run_generator(script), (0, ""))
            self.assertEqual(target.read_bytes(), rendered(app.openapi()).encode())
            self.assertEqual(self.run_generator(script, "--check"), (0, ""))

    def test_check_reports_a_one_character_title_edit_as_a_unified_diff(self) -> None:
        shortened = title_line(TITLE[:-1])
        status, lines = self.check_edited_contract(self.with_title_line(shortened.encode()))
        self.assert_reported_as_diff(status, lines, ["-" + shortened, "+" + title_line(TITLE)])

    def test_check_marks_a_missing_final_newline_in_its_diff(self) -> None:
        status, lines = self.check_edited_contract(lambda generated: generated[:-1])
        self.assert_reported_as_diff(
            status, lines, ["-}\n", "\\ No newline at end of file\n", "+}\n"]
        )

    def test_check_names_cr_and_crlf_line_endings(self) -> None:
        endings: dict[str, Callable[[bytes], bytes]] = {
            "CRLF": lambda generated: generated.replace(b"\n", b"\r\n"),
            "CR": lambda generated: generated.replace(b"\n", b"\r"),
            "one CRLF": lambda generated: generated.replace(b"\n", b"\r\n", 1),
        }
        for name, edit in endings.items():
            self.assertEqual(
                self.check_edited_contract(edit),
                (1, [MISMATCH, CR_LINE_ENDINGS, REGENERATE]),
                name,
            )

    def test_check_names_a_byte_order_mark(self) -> None:
        self.assertEqual(
            self.check_edited_contract(lambda generated: codecs.BOM_UTF8 + generated),
            (1, [MISMATCH, BYTE_ORDER_MARK, REGENERATE]),
        )

    def test_check_names_a_byte_order_mark_and_crlf_line_endings_together(self) -> None:
        # Windows PowerShell 5.1 writes both: Get-Content | Set-Content -Encoding UTF8.
        self.assertEqual(
            self.check_edited_contract(
                lambda generated: codecs.BOM_UTF8 + generated.replace(b"\n", b"\r\n")
            ),
            (1, [MISMATCH, BYTE_ORDER_MARK, CR_LINE_ENDINGS, REGENERATE]),
        )

    def test_check_shows_bytes_that_are_not_utf8_as_escapes(self) -> None:
        title = title_line(TITLE)
        latin1 = title.encode().replace(b'",\n', b'\xe9",\n')
        status, lines = self.check_edited_contract(self.with_title_line(latin1))
        self.assert_reported_as_diff(
            status,
            lines,
            ["-" + title.replace('",\n', '\\xe9",\n'), "+" + title],
            [NOT_UTF8, ESCAPES],
        )
        # The lowest and the highest such byte, after an em dash, which calls for the lines in
        # ASCII. The bytes read there as they do in the diff.
        edges = title.encode().replace(b'",\n', "\u2014".encode() + b'\x80\xff",\n')
        status, lines = self.check_edited_contract(self.with_title_line(edges))
        self.assert_reported_as_diff(
            status,
            lines,
            ["-" + title.replace('",\n', '\u2014\\x80\\xff",\n'), "+" + title],
            [NOT_UTF8, ESCAPES],
            ["-" + title.replace('",\n', '\\u2014\\x80\\xff",\n'), "+" + title],
        )

    def test_check_splits_its_diff_at_line_feeds_only(self) -> None:
        title = title_line(TITLE)
        self.assert_shown_escaped(
            title.replace('",\n', '\u2028",\n'), title.replace('",\n', '\\u2028",\n')
        )

    def test_check_escapes_a_space_at_the_end_of_a_line(self) -> None:
        title = title_line(TITLE)
        self.assert_shown_escaped(title.replace(",\n", ", \n"), title.replace(",\n", ",\\u0020\n"))

    def test_check_escapes_a_no_break_space(self) -> None:
        title = title_line(TITLE)
        self.assert_shown_escaped(title.replace(": ", ":\u00a0"), title.replace(": ", ":\\u00a0"))
        # At the end of a line, where a space reads \u0020, it keeps its own escape.
        self.assert_shown_escaped(
            title.replace(",\n", ",\u00a0\n"), title.replace(",\n", ",\\u00a0\n")
        )

    def test_check_escapes_a_zero_width_space(self) -> None:
        title = title_line(TITLE)
        self.assert_shown_escaped(
            title.replace('",\n', '\u200b",\n'), title.replace('",\n', '\\u200b",\n')
        )

    def test_check_escapes_a_byte_order_mark_inside_a_line(self) -> None:
        title = title_line(TITLE)
        self.assert_shown_escaped(
            title.replace('",\n', '\ufeff",\n'), title.replace('",\n', '\\ufeff",\n')
        )

    def test_check_escapes_a_nul_byte(self) -> None:
        title = title_line(TITLE)
        self.assert_shown_escaped(
            title.replace('",\n', '\x00",\n'), title.replace('",\n', '\\u0000",\n')
        )

    def test_check_escapes_a_second_byte_order_mark(self) -> None:
        # The check names the first mark and sets it aside, so the second starts the text.
        status, lines = self.check_edited_contract(
            lambda generated: codecs.BOM_UTF8 * 2 + generated
        )
        self.assert_reported_as_diff(
            status, lines, ["-\\ufeff{\n", "+{\n"], [BYTE_ORDER_MARK, ESCAPES]
        )

    def test_check_escapes_other_characters_that_are_not_printable(self) -> None:
        title = title_line(TITLE)
        shown = {
            "\t": "\\u0009",
            "\x0c": "\\u000c",
            "\x85": "\\u0085",
            "\u00ad": "\\u00ad",
            "\u2029": "\\u2029",
            "\u202e": "\\u202e",
            "\u3000": "\\u3000",
            "\uffff": "\\uffff",
            "\U000e0001": "\\U000e0001",
        }
        for character, escape in shown.items():
            self.assert_shown_escaped(
                title.replace('",\n', f'{character}",\n'), title.replace('",\n', f'{escape}",\n')
            )

    def test_check_shows_printable_characters_outside_ascii_as_they_are(self) -> None:
        # An em dash, a multiplication sign and a capital sigma, as docs/user-guide/ uses them,
        # and an emoji, whose code point is above U+FFFF.
        title = title_line(TITLE)
        self.assert_shown_again_in_ascii(
            title.replace('",\n', ' \u2014 2 \u00d7 \u03a3 \U0001f600",\n'),
            title.replace('",\n', ' \\u2014 2 \\u00d7 \\u03a3 \\U0001f600",\n'),
        )

    def test_check_tells_apart_changed_lines_that_look_alike(self) -> None:
        title = title_line(TITLE)
        # A Cyrillic a in place of each Latin one.
        self.assert_shown_again_in_ascii(
            title.replace("a", "\u0430"), title.replace("a", "\\u0430")
        )
        # A variation selector after the title, which draws nothing.
        self.assert_shown_again_in_ascii(
            title.replace('",\n', '\ufe0f",\n'), title.replace('",\n', '\\ufe0f",\n')
        )

    def test_check_tells_a_json_escape_from_a_character_stderr_cannot_encode(self) -> None:
        # Redirected on Windows, stderr can have a code page without a capital sigma, such as
        # 1252. Python then writes the character as \u03a3, which is also how JSON escapes it.
        status, lines = self.check_edited_contract(
            lambda generated: generated.replace("\u03a3".encode(), b"\\u03a3"),
            title="\u03a3",
            encoding="cp1252",
        )
        shown = '    "title": "\\u03a3",\n'
        self.assert_reported_as_diff(
            status,
            lines,
            ["-" + shown, "+" + shown],
            in_ascii=["-" + shown.replace("\\", "\\\\"), "+" + shown],
        )

    def test_check_shows_json_escapes_as_they_are(self) -> None:
        # Quotes and a line feed in a string, as a description may hold them.
        edited = title_line(f'{TITLE} "2N"\n')
        self.assertTrue(edited.endswith(' \\"2N\\"\\n",\n'))
        status, lines = self.check_edited_contract(self.with_title_line(edited.encode()))
        self.assert_reported_as_diff(status, lines, ["-" + edited, "+" + title_line(TITLE)])

    def test_check_shows_a_json_escape_apart_from_the_character_it_encodes(self) -> None:
        # In JSON, the six characters \u00a0 stand for a no-break space: once the diff is
        # escaped, it must not show them as it shows the no-break space itself.
        title = title_line(TITLE)
        self.assert_shown_escaped(
            title.replace('",\n', '\\u00a0\u00a0",\n'),
            title.replace('",\n', '\\\\u00a0\\u00a0",\n'),
        )

    def test_check_reports_several_edits_in_one_escaped_diff(self) -> None:
        # After the title, an em dash and a no-break space; after the comma, two spaces; and no
        # final newline. The em dash is printable, so only the lines in ASCII escape it.
        title = title_line(TITLE)
        edit_title = self.with_title_line(title.replace('",\n', '\u2014\u00a0",  \n').encode())
        status, lines = self.check_edited_contract(lambda generated: edit_title(generated)[:-1])
        shown = title.replace('",\n', '\u2014\\u00a0",\\u0020\\u0020\n')
        last = ["-}\n", "\\ No newline at end of file\n", "+}\n"]
        self.assert_reported_as_diff(
            status,
            lines,
            ["-" + shown, "+" + title, *last],
            [ESCAPES],
            ["-" + shown.replace("\u2014", "\\u2014"), "+" + title, *last],
        )
        # One hunk for the title line and one for the last line.
        self.assertEqual(sum(line.startswith("@@ ") for line in lines), 2)

    def test_check_escapes_every_line_its_diff_shows(self) -> None:
        # The tests above compare only the changed lines of a diff. This one compares all of it,
        # for two made-up texts in which an unchanged line holds a no-break space. The em dash
        # next to it stays as it is, and no changed line calls for lines in ASCII.
        describe = runpy.run_path(str(ROOT / GENERATOR))["describe_difference"]
        generated = '{\n  "a": "x\u2014\u00a0y",\n  "b": 2\n}\n'
        committed = generated.replace('"b": 2', '"b": 1').encode()
        self.assertEqual(
            describe(committed, generated, "made-up.json"),
            ESCAPES
            + "--- made-up.json (committed)\n+++ made-up.json (generated)\n@@ -1,4 +1,4 @@\n"
            + ' {\n   "a": "x\u2014\\u00a0y",\n-  "b": 1\n+  "b": 2\n }\n',
        )

    def test_check_reports_a_missing_contract(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            script = copy_generator(Path(directory))
            status, output = self.run_generator(script, "--check")
        self.assertEqual(status, 1)
        self.assertEqual(output, f"{CONTRACT.as_posix()} is missing.\n{REGENERATE}")

    def with_title_line(self, line: bytes) -> Callable[[bytes], bytes]:
        """An edit that puts `line` in place of the title line the generator wrote."""
        title = title_line(TITLE).encode()

        def edit(generated: bytes) -> bytes:
            self.assertEqual(generated.count(title), 1)
            return generated.replace(title, line)

        return edit

    def assert_shown_escaped(self, edited: str, shown: str) -> None:
        """Check a contract whose title line reads `edited`: its diff must show it as `shown`."""
        status, lines = self.check_edited_contract(self.with_title_line(edited.encode()))
        self.assert_reported_as_diff(
            status, lines, ["-" + shown, "+" + title_line(TITLE)], [ESCAPES]
        )

    def assert_shown_again_in_ascii(self, edited: str, again: str) -> None:
        """Check a contract whose title line reads `edited`: a plain diff, then `again` in ASCII."""
        title = title_line(TITLE)
        status, lines = self.check_edited_contract(self.with_title_line(edited.encode()))
        self.assert_reported_as_diff(
            status, lines, ["-" + edited, "+" + title], in_ascii=["-" + again, "+" + title]
        )

    def check_edited_contract(
        self, edit: Callable[[bytes], bytes], *, title: str = TITLE, encoding: str = "utf-8"
    ) -> tuple[object, list[str]]:
        """Generate a contract in a scratch tree, edit its bytes, and check it as CI does.

        While the script runs, the made-up document stands in for the API's own.
        """
        with (
            mock.patch.object(app, "openapi", return_value=made_up_document(title)),
            tempfile.TemporaryDirectory() as directory,
        ):
            root = Path(directory)
            script = copy_generator(root)
            self.assertEqual(self.run_generator(script), (0, ""))
            target = root / CONTRACT
            generated = target.read_bytes()
            self.assertNotIn(b"\r", generated)
            self.assertEqual(self.run_generator(script, "--check"), (0, ""))
            edited = edit(generated)
            self.assertNotEqual(edited, generated)
            target.write_bytes(edited)
            status, output = self.run_generator(script, "--check", encoding=encoding)
        return status, lines_of(output)

    def assert_reported_as_diff(
        self,
        status: object,
        lines: list[str],
        changes: list[str],
        notes: Sequence[str] = (),
        in_ascii: Sequence[str] = (),
    ) -> None:
        self.assertEqual(status, 1)
        header = [
            MISMATCH,
            *notes,
            f"--- {CONTRACT.as_posix()} (committed)\n",
            f"+++ {CONTRACT.as_posix()} (generated)\n",
        ]
        self.assertEqual(lines[: len(header)], header)
        closing = [IN_ASCII, *in_ascii, REGENERATE] if in_ascii else [REGENERATE]
        self.assertEqual(lines[-len(closing) :], closing)
        hunks = lines[len(header) : -len(closing)]
        self.assertTrue(hunks[0].startswith("@@ "))
        self.assertEqual([line for line in hunks if not line.startswith(("@@ ", " "))], changes)

    def run_generator(
        self, script: Path, *arguments: str, encoding: str = "utf-8"
    ) -> tuple[object, str]:
        """Run a copy of the generator as a script; return its exit status and stderr.

        The stream that stands in for stderr writes a character that its encoding lacks as
        an escape, as sys.stderr does.
        """
        errors = io.TextIOWrapper(
            io.BytesIO(), encoding=encoding, errors="backslashreplace", newline="\n"
        )
        with (
            mock.patch.object(sys, "argv", [str(script), *arguments]),
            contextlib.redirect_stderr(errors),
            self.assertRaises(SystemExit) as raised,
        ):
            runpy.run_path(str(script), run_name="__main__")
        errors.seek(0)
        return raised.exception.code, errors.read()


class SchemaTests(unittest.TestCase):
    @needs_jsonschema
    def test_check_contracts_rejects_a_document_its_schema_rejects(self) -> None:
        # The parser accepts a group of up to 250 members, and the schema one of up to 64.
        wide = snapshot_with_group_of(65)
        self.assertEqual(parse_snapshot(wide).snapshot_id, "minimal")
        validate = runpy.run_path(str(ROOT / CHECKER))["validate_documents"]
        self.assertEqual(validate({"made-up.snapshot.json": snapshot_with_group_of(64)}), [])
        [failure] = validate({"made-up.snapshot.json": wide})
        self.assert_names_the_wide_group(failure, "made-up.snapshot.json")

    @needs_jsonschema
    def test_every_committed_document_validates(self) -> None:
        documents = named_documents()
        # The reference and the legacy ones are among them, so that none drops out unnoticed.
        found = Counter(name.rpartition("/")[0] for name in documents)
        self.assertGreaterEqual(found["examples/synthetic"], 3)
        self.assertGreaterEqual(found["examples/synthetic/scenarios"], 5)
        self.assertGreaterEqual(found["tests/fixtures/legacy"], 14)
        catalog = ReferenceCatalog.load()
        self.assertEqual(len(catalog.scenarios), 5)
        for scenario_id, reference in catalog.scenarios.items():
            snapshot = catalog.snapshot_for(reference.scenario).snapshot
            documents[f"{scenario_id}.result.json"] = simulate(snapshot, reference.scenario)
        errors = {
            name: [error.json_path for error in self.validator_for(name, document)(document)]
            for name, document in documents.items()
        }
        self.assertEqual({name: places for name, places in errors.items() if places}, {})

    def test_a_missing_jsonschema_fails_only_where_it_is_required(self) -> None:
        missing = "ModuleNotFoundError: import of jsonschema halted; None in sys.modules"
        for required, outcome, reason in (
            ("", "skipped", "jsonschema is not installed"),
            ("1", "errors", missing),
        ):
            with (
                mock.patch.dict(sys.modules, jsonschema=None),
                mock.patch.dict(os.environ, DC_TWIN_REQUIRE_SCHEMA_TESTS=required),
            ):
                tests = runpy.run_path(__file__)["SchemaTests"]
                result = unittest.TestResult()
                tests("test_check_contracts_rejects_a_document_its_schema_rejects").run(result)
            [(_, text)] = getattr(result, outcome)
            self.assertEqual(text.splitlines()[-1], reason)

    @needs_jsonschema
    def test_schemas_reject_documents_that_break_their_contract(self) -> None:
        corpus = [
            ("snapshot", minimal_snapshot_data(), SNAPSHOT_FAULTS),
            ("scenario", scenario_with_events(), SCENARIO_FAULTS),
            ("result", minimal_result(), RESULT_FAULTS),
        ]
        for kind, document, faults in corpus:
            errors_in = self.validator_for(f"made-up.{kind}.json", document)
            self.assertEqual(list(errors_in(document)), [], kind)
            for fault in faults:
                broken = edited(document, fault)
                self.assertNotEqual(list(errors_in(broken)), [], (kind, fault))
                if kind != "result":
                    with self.assertRaises(DCTwinError, msg=(kind, fault)):
                        parse(kind, broken)

    @needs_jsonschema
    def test_a_result_that_reports_its_stored_split_validates(self) -> None:
        # The entry is in the open map of explanations, so version 1 of the schema admits it.
        fixture = "tests/fixtures/allocation/stored-split.{}.json"
        snapshot = parse_snapshot(read_json(fixture.format("snapshot")))
        result = simulate(snapshot, parse_scenario(read_json(fixture.format("scenario")), snapshot))
        self.assertIn("stored_split_not_unique", result["explanations"])
        errors_in = self.validator_for("made-up.result.json", result)
        self.assertEqual(list(errors_in(result)), [])

    def end_of(self, design: dict[str, Any], scenario: dict[str, Any]) -> dict[str, Any]:
        """Run a scenario, validate its result, and give the entry on the end of the study."""
        snapshot = parse_snapshot(design)
        result = simulate(snapshot, parse_scenario(scenario, snapshot))
        errors_in = self.validator_for("made-up.result.json", result)
        self.assertEqual([error.json_path for error in errors_in(result)], [])
        self.assertIn("end_of_study", result["explanations"])
        entry: dict[str, Any] = result["explanations"]["end_of_study"]
        return entry

    @needs_jsonschema
    def test_every_completed_result_says_what_the_study_leaves_and_validates(self) -> None:
        documents = named_documents()
        designs = {
            document["snapshot_id"]: document
            for name, document in documents.items()
            if name.endswith(".snapshot.json")
        }
        stopped = []
        for name, scenario in documents.items():
            if not name.endswith(".scenario.json"):
                continue
            with self.subTest(name):
                try:
                    entry = self.end_of(designs[scenario["snapshot_id"]], scenario)
                except DCTwinError:
                    stopped.append(name.rpartition("/")[2])
                    continue
                head = f"end_of_study time_ms={scenario['horizon_ms']} "
                self.assertTrue(entry["input_refs"][2].startswith(head), entry["input_refs"])
        self.assertEqual(stopped, ["parallel.scenario.json"])
        for failed_ms in (59_000, 60_000, 61_000):
            with self.subTest(failed_ms=failed_ms):
                self.end_of(reference_snapshot_data(), loss_of_utility_a(failed_ms))

    @needs_jsonschema
    def test_entry_on_the_end_lists_no_more_events_than_the_schema_allows(self) -> None:
        # The battery empties at the instant of the most events that a scenario can have.
        data = network_data(
            [
                ("source", "utility", 100, {"initial_status": "failed"}),
                ("ups", "ups", 100, {"usable_energy_mj": 80_000}),
                ("load", "load", 80),
            ],
            [("source", "ups", 100), ("ups", "load", 100)],
        )
        transfers = [
            {
                "id": f"transfer-{number:04}",
                "time_ms": 1_000,
                "kind": "atomic_transfer",
                "open_connection_ids": [],
                "close_connection_ids": ["source-to-ups"],
            }
            for number in range(1_000)
        ]
        milestone = "system.ups_depleted.ups.1000"
        for count in (999, 1_000):
            with self.subTest(count):
                events = transfers[:count]
                entry = self.end_of(data, minimal_scenario_data(events=events))
                self.assertIn(f" transitions={count + 1} ", entry["input_refs"][2])
                expected = [milestone, *(event["id"] for event in events)]
                self.assertEqual(entry["event_refs"], expected[:1_000])

    @needs_jsonschema
    def test_entry_on_the_end_names_an_event_with_the_id_of_a_milestone_once(self) -> None:
        data = minimal_snapshot_data()
        data["components"][1] |= {
            "kind": "ups",
            "usable_energy_mj": 80_000,
            "low_energy_threshold_pct": 50,
        }
        milestone = "system.ups_depleted.bus.1000"
        events = [
            status_event(0, "component_failure", "source"),
            status_event(1_000, "component_restore", "source") | {"id": milestone},
        ]
        entry = self.end_of(data, minimal_scenario_data(events=events))
        self.assertIn(" transitions=2 ", entry["input_refs"][2])
        self.assertEqual(entry["event_refs"], [milestone])

    @needs_jsonschema
    def test_entry_on_the_end_has_room_for_every_ups_that_a_design_can_have(self) -> None:
        # A design has at most 250 components, and an entry has room for 1,000 inputs. So each UPS
        # has its figures there, with the longest IDs and the largest numbers too.
        most = read_json("contracts/electrical-design-snapshot/v1/schema.json")["properties"][
            "components"
        ]["maxItems"]
        room = read_json("contracts/result/v1/schema.json")["$defs"]["explanation"]["properties"][
            "input_refs"
        ]["maxItems"]
        self.assertLessEqual(most + 3, room)
        names = [f"ups-{number:03}-".ljust(64, "x") for number in range(most - 1)]
        fields = {"usable_energy_mj": 10**18}
        data = network_data(
            [*((name, "ups", 10**10, fields) for name in names), ("load", "load", 10**10)],
            [(name, "load", 10**10) for name in names],
        )
        # A connection has an ID of at most 64 characters.
        for number, connection in enumerate(data["connections"]):
            connection["id"] = f"line-{number}"
        scenario = minimal_scenario_data() | {"resolution_ms": 1_000}
        entry = self.end_of(data, scenario)
        self.assertEqual(len(entry["input_refs"]), most + 2)
        self.assertTrue(entry["input_refs"][2].endswith(f" ups_units={most - 1}"))
        self.assertEqual(
            [reference.split()[0] for reference in entry["input_refs"][3:]],
            [f"component:{name}" for name in names],
        )
        self.assertTrue(entry["summary"].endswith(" 241 more UPS units are in input_refs."))

    @needs_jsonschema
    def test_parser_and_schemas_differ_as_the_errata_say(self) -> None:
        snapshot, scenario = minimal_snapshot_data(), scenario_with_events()
        # The largest group has every component as a member, the load included.
        largest = snapshot_with_group_of(249)
        largest["redundancy_groups"][0]["members"].append("load")
        for wide in (snapshot_with_group_of(65), largest):
            parse("snapshot", wide)
            errors = self.validator_for("made-up.snapshot.json", wide)(wide)
            self.assertEqual(
                [error.json_path for error in errors], ["$.redundancy_groups[0].members"]
            )
        accepted = [
            *(("snapshot", edited(snapshot, edit), ContractError) for edit in SNAPSHOT_ERRATA),
            *(("scenario", edited(scenario, edit), ContractError) for edit in SCENARIO_ERRATA),
            # An unpaired surrogate stops the parser without an error code.
            ("snapshot", edited(snapshot, (("assumptions", 0), "\ud800")), UnicodeEncodeError),
            ("scenario", edited(scenario, (("label",), "\ud800")), UnicodeEncodeError),
        ]
        for kind, document, expected in accepted:
            errors = self.validator_for(f"made-up.{kind}.json", document)(document)
            self.assertEqual(list(errors), [], document)
            with self.assertRaises(expected, msg=document) as raised:
                parse(kind, document)
            if isinstance(raised.exception, ContractError):
                self.assertEqual(raised.exception.code, "contract.invalid_field", document)
        # The schema rejects these too, but they also stop the parser without an error code.
        for place in (("components", 0, "path"), ("redundancy_groups", 0, "mode")):
            for value in ([], {}):
                document = edited(snapshot, (place, value))
                errors = self.validator_for("made-up.snapshot.json", document)(document)
                self.assertNotEqual(list(errors), [], (place, value))
                with self.assertRaises(TypeError, msg=(place, value)):
                    parse("snapshot", document)

    @needs_jsonschema
    def test_check_contracts_reads_every_named_document(self) -> None:
        documents, unreadable = runpy.run_path(str(ROOT / CHECKER))["committed_documents"]()
        self.assertEqual(unreadable, [])
        self.assertEqual(set(named_documents()) - set(documents), set())

    @needs_jsonschema
    def test_check_contracts_counts_what_it_validates(self) -> None:
        self.assertEqual(
            self.run_checker(
                {
                    "docs/guide.snapshot.json": minimal_snapshot_data(),
                    "examples/synthetic/scenarios/events.scenario.json": scenario_with_events(),
                    "tests/fixtures/legacy/events.result.json": minimal_result(),
                    # The two files that no contract governs are not counted.
                    "examples/synthetic/expected/reference-metrics.json": {"scenarios": {}},
                    "tests/fixtures/legacy/manifest.json": {"commands": {}},
                }
            ),
            (
                0,
                "Validated 4 contracts, 3 committed documents, and the results of 1 reference"
                " scenarios.\n",
                "",
            ),
        )

    @needs_jsonschema
    def test_check_contracts_validates_a_document_by_the_version_it_names(self) -> None:
        # A made-up version 2 of the scenario contract allows a longer label than version 1.
        later = read_json("contracts/scenario/v1/schema.json")
        later["properties"]["schema_version"]["const"] = "2.0.0"
        later["properties"]["label"]["maxLength"] = 200
        scenario = edited(scenario_with_events(), (("label",), "x" * 200))
        status, output, errors = self.run_checker(
            {
                "contracts/scenario/v2/schema.json": later,
                "examples/first.scenario.json": scenario,
                "examples/second.scenario.json": edited(scenario, (("schema_version",), "2.0.0")),
            }
        )
        self.assertEqual((status, output), (1, ""))
        heading, failure = errors.splitlines()
        self.assertEqual(heading, "Contract checks failed:")
        self.assertTrue(failure.startswith("- examples/first.scenario.json: $.label: 'x"), failure)
        self.assertTrue(failure.endswith("x' is too long (maxLength 160)"), failure)

    @needs_jsonschema
    def test_check_contracts_names_each_committed_document_it_rejects(self) -> None:
        snapshot, scenario = minimal_snapshot_data(), scenario_with_events()
        status, output, errors = self.run_checker(
            {
                "docs/duplicate.scenario.json": b'{"schema_id": "a", "schema_id": "b"}',
                "docs/guide.snapshot.json": snapshot_with_group_of(65),
                # It has the name of a file that no contract governs, in another directory.
                "docs/manifest.json": {"text": "Not a document."},
                "examples/synthetic/kind.snapshot.json": edited(
                    snapshot, (("components", 0, "kind"), "flux-capacitor")
                ),
                "examples/synthetic/later.snapshot.json": edited(
                    snapshot, (("schema_version",), "2.0.0")
                ),
                # Its status is still that of the failure it was.
                "examples/synthetic/scenarios/status.scenario.json": edited(
                    scenario, (("events", 0, "kind"), "maintenance_start")
                ),
                "examples/synthetic/scenarios/valid.scenario.json": scenario,
                "tests/fixtures/unit.result.json": edited(
                    minimal_result(), (("telemetry", 0, "unit"), "kW")
                ),
            }
        )
        self.assertEqual((status, output), (1, ""))
        heading, unreadable, wide_group, *others = errors.splitlines()
        self.assertEqual(heading, "Contract checks failed:")
        self.assertEqual(
            unreadable, "- docs/duplicate.scenario.json: Duplicate JSON key: schema_id"
        )
        self.assert_names_the_wide_group(wide_group, "- docs/guide.snapshot.json")
        self.assertEqual(
            others,
            [
                "- docs/manifest.json: it has no schema_id and schema_version to name its"
                " contract. If none governs it, add it to NOT_DOCUMENTS in"
                " scripts/check_contracts.py.",
                "- examples/synthetic/kind.snapshot.json: $.components[0]: {'id': 'source',"
                " 'label': 'Synthetic source', 'kind': 'flux-capacitor', 'path': 'A',"
                " 'capacity_w': 100, 'initial_status': 'available'} is not valid under any of"
                " the given schemas (oneOf)",
                "- examples/synthetic/later.snapshot.json: no contract has schema_id"
                " 'dc-twin.electrical-design-snapshot' and schema_version '2.0.0'.",
                "- examples/synthetic/scenarios/status.scenario.json: $.events[0].status:"
                " 'maintenance' was expected (const)",
                "- tests/fixtures/unit.result.json: $.telemetry[0].unit: 'W' was expected (const)",
            ],
        )

    @needs_jsonschema
    def test_check_contracts_shows_the_first_errors_of_a_document(self) -> None:
        result = minimal_result()
        for segment in result["timeline"][:7]:
            segment["served_w"] = -1
        status, output, errors = self.run_checker({"tests/fixtures/negative.result.json": result})
        self.assertEqual((status, output), (1, ""))
        self.assertEqual(
            errors.splitlines(),
            [
                "Contract checks failed:",
                *(
                    f"- tests/fixtures/negative.result.json: $.timeline[{index}].served_w:"
                    " -1 is less than the minimum of 0 (minimum 0)"
                    for index in range(5)
                ),
                "- tests/fixtures/negative.result.json: 2 more errors.",
            ],
        )

    @needs_jsonschema
    def test_check_contracts_validates_a_document_of_any_size(self) -> None:
        # A result is often over the 1 MiB that dc-twin reads of a snapshot or a scenario. This
        # one is over the 20,000,000 bytes that dc-twin replay reads of a result, too.
        result = edited(minimal_result(), (("telemetry", 0, "unit"), "kW"))
        content = json.dumps(result).encode() + b" " * 20_000_000
        self.assertEqual(
            self.run_checker({"tests/fixtures/large.result.json": content}),
            (
                1,
                "",
                "Contract checks failed:\n- tests/fixtures/large.result.json:"
                " $.telemetry[0].unit: 'W' was expected (const)\n",
            ),
        )

    @needs_jsonschema
    def test_check_contracts_rejects_a_computed_result_its_schema_rejects(self) -> None:
        def simulate_and_add(snapshot: Snapshot, scenario: Scenario) -> dict[str, Any]:
            return {**simulate(snapshot, scenario), "added": 1}

        with mock.patch("dc_twin.engine.simulate", simulate_and_add):
            status, output, errors = self.run_checker({})
        self.assertEqual((status, output), (1, ""))
        self.assertEqual(
            errors,
            "Contract checks failed:\n- the result of minimal-scenario: $: Additional properties"
            " are not allowed ('added' was unexpected) (additionalProperties)\n",
        )

    @needs_jsonschema
    def test_check_contracts_finds_an_unsafe_sink_in_any_script_of_the_page(self) -> None:
        status, output, errors = self.run_checker(
            {"web/topology.js": b"box.innerHTML = label;\n", "web/app.js": b"eval(text);\n"}
        )
        self.assertEqual((status, output), (1, ""))
        self.assertEqual(
            errors.splitlines(),
            [
                "Contract checks failed:",
                r"- Unsafe web sink matched in web/app.js: \beval\s*\(",
                r"- Unsafe web sink matched in web/topology.js: \.innerHTML\b",
            ],
        )

    @needs_jsonschema
    def test_check_contracts_validates_documents_when_a_reference_run_fails(self) -> None:
        result = edited(minimal_result(), (("telemetry", 0, "unit"), "kW"))
        with mock.patch("dc_twin.engine.simulate", side_effect=RuntimeError("made up")):
            status, output, errors = self.run_checker({"docs/unit.result.json": result})
        self.assertEqual((status, output), (1, ""))
        self.assertEqual(
            errors.splitlines(),
            [
                "Contract checks failed:",
                "- Reference contract validation failed: made up",
                "- docs/unit.result.json: $.telemetry[0].unit: 'W' was expected (const)",
            ],
        )

    @needs_jsonschema
    def test_check_contracts_rejects_a_schema_it_cannot_use(self) -> None:
        scenario = read_json("contracts/scenario/v1/schema.json")
        status, output, errors = self.run_checker(
            {
                "contracts/a-cut/v1/schema.json": b"{",
                "contracts/a-draft-7/v1/schema.json": edited(
                    scenario, (("$schema",), "http://json-schema.org/draft-07/schema#")
                ),
                "contracts/any-id/v1/schema.json": edited(
                    scenario, (("properties", "schema_id"), {"type": "string"})
                ),
                **{
                    f"contracts/optional-{field}/v1/schema.json": edited(
                        scenario,
                        (("required",), [name for name in scenario["required"] if name != field]),
                    )
                    for field in ("schema_id", "schema_version")
                },
                "contracts/result/v1/schema.json": edited(
                    read_json("contracts/result/v1/schema.json"),
                    (("properties", "metrics", "type"), "objects"),
                ),
                "contracts/scenario/v2/schema.json": scenario,
            }
        )
        self.assertEqual((status, output), (1, ""))
        self.assertEqual(
            errors.splitlines(),
            [
                "Contract checks failed:",
                "- contracts/a-cut/v1/schema.json is invalid JSON: Expecting property name"
                " enclosed in double quotes: line 1 column 2 (char 1)",
                "- contracts/a-draft-7/v1/schema.json is not declared as JSON Schema 2020-12.",
                *(
                    f"- contracts/{name}/v1/schema.json does not require a schema_id and a"
                    " schema_version with a const string each. A document names its contract by"
                    " these two."
                    for name in ("any-id", "optional-schema_id", "optional-schema_version")
                ),
                "- contracts/result/v1/schema.json is not a valid JSON Schema:"
                " $.properties.metrics.type: 'objects' is not one of ['array', 'boolean',"
                " 'integer', 'null', 'number', 'object', 'string'] (enum)",
                "- contracts/scenario/v2/schema.json governs the same documents as"
                " contracts/scenario/v1/schema.json.",
                "- the result of minimal-scenario: no contract has schema_id"
                " 'dc-twin.simulation-result' and schema_version '1.0.0'.",
            ],
        )

    def test_released_contracts_are_frozen(self) -> None:
        pinned = read_json("contracts/FROZEN.json")["sha256"]
        self.assertLessEqual(RELEASED_CONTRACTS, set(pinned))
        self.assertEqual(changed_files(ROOT, pinned), [])

    def test_a_contract_is_pinned_or_says_that_it_is_a_draft(self) -> None:
        # A contract that a release forgot to pin shows here once its title drops the word.
        pinned = read_json("contracts/FROZEN.json")["sha256"]
        neither = []
        for path in sorted((ROOT / "contracts").rglob("*.json")):
            name = path.relative_to(ROOT).as_posix()
            if name == "contracts/FROZEN.json" or name in pinned:
                continue
            title = read_json(name).get("title")
            if not (isinstance(title, str) and "draft" in title.lower()):
                neither.append(name)
        self.assertEqual(neither, [])

    def test_pinned_hashes_hold_for_crlf_line_endings(self) -> None:
        # In a clone with core.autocrlf=true, Git once wrote the schemas with CRLF. It does not
        # write an unchanged file again when .gitattributes comes to ask for LF.
        pinned = read_json("contracts/FROZEN.json")["sha256"]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in pinned:
                text = (ROOT / name).read_text(encoding="utf-8")
                (root / name).parent.mkdir(parents=True, exist_ok=True)
                (root / name).write_text(text, encoding="utf-8", newline="\r\n")
            self.assertEqual(changed_files(root, pinned), [])
            # An edit still shows, and so does a CR that is not half of a CRLF.
            schema = root / "contracts/scenario/v1/schema.json"
            content = schema.read_bytes()
            for old, new in ((b"604800000", b"604800001"), (b"\r\n", b"\r\r\n")):
                schema.write_bytes(content.replace(old, new, 1))
                self.assertEqual(
                    changed_files(root, pinned), ["contracts/scenario/v1/schema.json"], new
                )

    def test_legacy_results_have_their_pinned_hashes(self) -> None:
        # An edited result still reproduces its own hashes when they are computed again.
        pinned = read_json(f"{LEGACY}/manifest.json")["sha256"]
        self.assertEqual(sorted(pinned), sorted(LEGACY_RESULTS))
        self.assertEqual(changed_files(ROOT / LEGACY, pinned), [])

    def test_legacy_results_reproduce_their_v1_hashes(self) -> None:
        results = self.legacy_results()
        for name, result in results.items():
            covered = {
                key: value
                for key, value in result.items()
                if key not in {"run_id", "computation_hash"}
            }
            computation_hash = version_1_hash(covered)
            self.assertEqual(result["schema_version"], "1.0.0", name)
            self.assertEqual(result["engine_version"], "1.0.0", name)
            self.assertEqual(result["computation_hash"], computation_hash, name)
            self.assertEqual(result["run_id"], f"run-{computation_hash[:16]}", name)

    def test_legacy_results_record_the_command_that_wrote_them(self) -> None:
        commands = read_json(f"{LEGACY}/manifest.json")["commands"]
        self.assertEqual(sorted(commands), sorted(LEGACY_RESULTS))
        for name, result in self.legacy_results().items():
            *run, design, scenario, output, target = shlex.split(commands[name])
            source = f"git+https://github.com/NishikawaButterfly/dc-twin@{LEGACY_RESULTS[name]}"
            self.assertEqual(run, ["uvx", "--from", source, "dc-twin", "run", "--force"], name)
            self.assertEqual([output, target], ["--output", f"{LEGACY}/{name}"], name)
            # The inputs that the command names are still the ones that the result states.
            self.assertEqual(result["snapshot_hash"], version_1_hash(read_json(design)), name)
            self.assertEqual(result["scenario_hash"], version_1_hash(read_json(scenario)), name)

    def test_legacy_results_show_what_they_are_kept_for(self) -> None:
        results = self.legacy_results()
        # 0.2.0 calls both designs two_n, although the paths of one of them meet at a single bus.
        for name in ("proof-independent.result.json", "proof-shared-bus.result.json"):
            self.assertEqual(results[name]["metrics"]["modeled_redundancy_state"], "two_n", name)
        # #49 changed which source serves the loads once feed A is lost, and no version says so.
        before = results["feed-loss.before-49.result.json"]
        after = results["feed-loss.after-49.result.json"]
        for key in ("snapshot_hash", "scenario_hash", "engine_version"):
            self.assertEqual(before[key], after[key], key)
        stored = [
            result["timeline"][-1]["battery_energy_mj"]["ups-a"] for result in (before, after)
        ]
        self.assertEqual(stored, [0, 432_000_000_000])

    def legacy_results(self) -> dict[str, dict[str, Any]]:
        """The committed legacy results, by file name: exactly the ones LEGACY_RESULTS names."""
        paths = sorted((ROOT / LEGACY).glob("*.result.json"))
        self.assertEqual([path.name for path in paths], sorted(LEGACY_RESULTS))
        return {path.name: json.loads(path.read_bytes()) for path in paths}

    def validator_for(
        self, name: str, document: Mapping[str, Any]
    ) -> Callable[[object], Iterable[Any]]:
        """What lists the errors in a document by the schema for its kind and major version.

        It reads the schema itself, so a fault in scripts/check_contracts.py cannot hide one.
        """
        jsonschema = importlib.import_module("jsonschema")
        contract = CONTRACT_OF[name.split(".")[-2]]
        major = document["schema_version"].split(".")[0]
        schema = read_json(f"contracts/{contract}/v{major}/schema.json")
        jsonschema.Draft202012Validator.check_schema(schema)
        errors_in: Callable[[object], Iterable[Any]]
        errors_in = jsonschema.Draft202012Validator(schema).iter_errors
        return errors_in

    def assert_names_the_wide_group(self, failure: str, name: str) -> None:
        """Check the line about a group of 65 members, which quotes the group only in part."""
        self.assertTrue(failure.startswith(f"{name}: $.redundancy_groups[0].members: ["), failure)
        self.assertTrue(failure.endswith(", 'bus-65'] is too long (maxItems 64)"), failure)
        self.assertLess(len(failure), 300)

    def run_checker(self, files: Mapping[str, object]) -> tuple[object, str, str]:
        """Run a copy of the script, as CI does, in a scratch tree that holds these JSON files.

        A file is given as its value or as its bytes. The tree also has the committed contracts,
        unless a file replaces one. A catalog of one minimal scenario stands in for the reference
        catalog, whose results take longer to validate. Return the exit status, stdout and stderr.
        """
        output, errors = io.StringIO(), io.StringIO()
        with (
            mock.patch.object(ReferenceCatalog, "load", return_value=minimal_catalog()),
            tempfile.TemporaryDirectory() as directory,
        ):
            root = Path(directory)
            shutil.copytree(ROOT / "contracts", root / "contracts")
            for name, value in {"web/app.js": b"", **files}.items():
                (root / name).parent.mkdir(parents=True, exist_ok=True)
                content = value if isinstance(value, bytes) else json.dumps(value).encode()
                (root / name).write_bytes(content)
            (root / CHECKER).parent.mkdir()
            shutil.copyfile(ROOT / CHECKER, root / CHECKER)
            with (
                contextlib.redirect_stdout(output),
                contextlib.redirect_stderr(errors),
                self.assertRaises(SystemExit) as raised,
            ):
                runpy.run_path(str(root / CHECKER), run_name="__main__")
        return raised.exception.code, output.getvalue(), errors.getvalue()


RESULT_V2_SCHEMA = "contracts/result/v2/schema.json"
RESULT_V2_EXAMPLE = "tests/fixtures/result-v2/minimal.result.json"
# What each version 2 hash leaves out of the result, written out here as version_1_hash is.
NOT_IN_V2_CONTENT = {"run_id", "computation_hash", "content_hash", "engine_version", "producer"}
NOT_IN_V2_COMPUTATION = {"run_id", "computation_hash", "producer"}
# The fields that a version 2 result must have.
V2_REQUIRED = {
    "schema_id",
    "schema_version",
    "run_id",
    "computation_hash",
    "content_hash",
    "engine_version",
    "producer",
    "inputs",
    "design",
    "metrics",
    "timeline",
    "transitions",
    "alarms",
    "explanations",
}


class ResultV2Tests(unittest.TestCase):
    def example(self) -> dict[str, Any]:
        example: dict[str, Any] = read_json(RESULT_V2_EXAMPLE)
        return example

    @needs_jsonschema
    def test_example_validates_against_the_draft(self) -> None:
        jsonschema = importlib.import_module("jsonschema")
        schema = read_json(RESULT_V2_SCHEMA)
        jsonschema.Draft202012Validator.check_schema(schema)
        validator = jsonschema.Draft202012Validator(schema)
        example = self.example()
        self.assertEqual(example["schema_version"], "2.0.0")
        self.assertEqual([error.message for error in validator.iter_errors(example)], [])
        # The example has each block that the draft names, except the topology states.
        self.assertEqual(set(schema["properties"]) - set(example), {"topology_states"})
        # The draft is strict: it has no telemetry, and it takes no field that it does not name.
        for extra in ("telemetry", "snapshot_hash", "note"):
            errors = [error.message for error in validator.iter_errors({**example, extra: []})]
            self.assertEqual(len(errors), 1, extra)
            self.assertIn("Additional properties are not allowed", errors[0])
        for name in sorted(schema["required"]):
            missing = {key: value for key, value in example.items() if key != name}
            self.assertTrue(list(validator.iter_errors(missing)), name)

    def test_draft_requires_its_fields_and_is_strict_at_each_depth(self) -> None:
        schema = read_json(RESULT_V2_SCHEMA)
        self.assertEqual(set(schema["required"]), V2_REQUIRED)
        self.assertEqual(
            set(schema["$defs"]["producer"]["required"]),
            {"package", "package_version", "python_version"},
        )
        # An object at any depth takes the fields that the draft names for it, and no other.
        open_objects = []
        pending: list[tuple[str, Any]] = [("#", schema)]
        while pending:
            place, node = pending.pop()
            if isinstance(node, dict):
                kind = node.get("type")
                is_object = kind == "object" or (isinstance(kind, list) and "object" in kind)
                if is_object and node.get("additionalProperties") is not False:
                    open_objects.append(place)
                pending.extend((f"{place}/{key}", value) for key, value in node.items())
            elif isinstance(node, list):
                pending.extend((f"{place}/{index}", value) for index, value in enumerate(node))
        self.assertEqual(open_objects, [])

    def test_v2_hash_rules(self) -> None:
        results = importlib.import_module("dc_twin.results")

        example = self.example()
        content = {key: value for key, value in example.items() if key not in NOT_IN_V2_CONTENT}
        covered = {key: value for key, value in example.items() if key not in NOT_IN_V2_COMPUTATION}
        content_hash, computation_hash = version_1_hash(content), version_1_hash(covered)
        self.assertEqual(results.content_hash(example), content_hash)
        self.assertEqual(results.computation_hash(example), computation_hash)
        self.assertEqual(example["content_hash"], content_hash)
        self.assertEqual(example["computation_hash"], computation_hash)
        self.assertEqual(example["run_id"], f"run-{computation_hash[:16]}")
        self.assertTrue(results.verify_integrity(example))

        # The content hash covers neither the engine version nor the producer.
        other_engine = {**example, "engine_version": "9.9.9"}
        other_producer = {**example, "producer": {**example["producer"], "python_version": "0"}}
        self.assertEqual(results.content_hash(other_engine), content_hash)
        self.assertEqual(results.content_hash(other_producer), content_hash)
        # The computation hash binds the engine version, and it does not cover the producer.
        self.assertNotEqual(results.computation_hash(other_engine), computation_hash)
        self.assertEqual(results.computation_hash(other_producer), computation_hash)
        self.assertTrue(results.verify_integrity(other_producer))

        # An edit of a metric, of the engine version or of a hash or the run ID is detected.
        metrics = {**example["metrics"], "served_energy_mj": 1}
        edits: dict[str, dict[str, Any]] = {
            "metric": {"metrics": metrics},
            "engine_version": {"engine_version": "9.9.9"},
            "content_hash": {"content_hash": "0" * 64},
            "computation_hash": {"computation_hash": "0" * 64},
            "run_id": {"run_id": "run-0000000000000000"},
        }
        for name, edit in edits.items():
            self.assertFalse(results.verify_integrity({**example, **edit}), name)
        # So is a metric edited together with the content hash that then fits it.
        refit = {**example, "metrics": metrics}
        refit["content_hash"] = results.content_hash(refit)
        self.assertFalse(results.verify_integrity(refit))
        # And so is one edited together with the computation hash and the run ID that fit it.
        refit = {**example, "metrics": metrics}
        refit["computation_hash"] = results.computation_hash(refit)
        refit["run_id"] = results.run_id(refit["computation_hash"])
        self.assertFalse(results.verify_integrity(refit))
        # A result without its content hash is not verified, also when the other two fit it.
        without_hash = {key: value for key, value in example.items() if key != "content_hash"}
        self.assertFalse(results.verify_integrity(without_hash))
        without_hash["computation_hash"] = results.computation_hash(without_hash)
        without_hash["run_id"] = results.run_id(without_hash["computation_hash"])
        self.assertFalse(results.verify_integrity(without_hash))

    def test_v1_rule_recomputes_the_legacy_hashes(self) -> None:
        results = importlib.import_module("dc_twin.results")

        names = sorted(path.name for path in (ROOT / LEGACY).glob("*.result.json"))
        self.assertEqual(names, sorted(LEGACY_RESULTS))
        for name in names:
            result = read_json(f"{LEGACY}/{name}")
            covered = {
                key: value
                for key, value in result.items()
                if key not in {"run_id", "computation_hash"}
            }
            content = {key: value for key, value in covered.items() if key != "engine_version"}
            self.assertEqual(result["schema_version"], "1.0.0", name)
            self.assertNotIn("content_hash", result, name)
            self.assertEqual(results.computation_hash(result), result["computation_hash"], name)
            self.assertEqual(results.computation_hash(result), version_1_hash(covered), name)
            self.assertEqual(results.content_hash(result), version_1_hash(content), name)
            self.assertTrue(results.verify_integrity(result), name)
            edited_metric = {**result, "metrics": {**result["metrics"], "served_energy_mj": 1}}
            self.assertFalse(results.verify_integrity(edited_metric), name)
            self.assertFalse(results.verify_integrity({**result, "engine_version": "9.9.9"}), name)
        # A result that the engine writes now has the hashes of the version 1 rule too.
        written = minimal_result()
        self.assertEqual(written["schema_version"], "1.0.0")
        self.assertEqual(results.computation_hash(written), written["computation_hash"])
        self.assertTrue(results.verify_integrity(written))

    def test_input_hashes_are_read_where_each_version_keeps_them(self) -> None:
        results = importlib.import_module("dc_twin.results")

        example = self.example()
        inputs = example["inputs"]
        in_version_2 = (inputs["snapshot"]["hash"], inputs["scenario"]["hash"])
        self.assertNotIn("snapshot_hash", example)
        self.assertEqual(results.input_hashes(example), in_version_2)
        # Fields with the version 1 names do not stand in for the ones under inputs.
        misplaced = {**example, "snapshot_hash": "0" * 64, "scenario_hash": "1" * 64}
        self.assertEqual(results.input_hashes(misplaced), in_version_2)

        written = minimal_result()
        in_version_1 = (written["snapshot_hash"], written["scenario_hash"])
        self.assertEqual(written["schema_version"], "1.0.0")
        self.assertNotEqual(written["snapshot_hash"], written["scenario_hash"])
        self.assertEqual(results.input_hashes(written), in_version_1)
        self.assertEqual(results.input_hashes({**written, "inputs": inputs}), in_version_1)

        for version in ("3.0.0", "2.0", None, 2):
            with self.assertRaises(ContractError, msg=version) as raised:
                results.input_hashes({**example, "schema_version": version})
            self.assertEqual(raised.exception.code, "result.unknown_version")

    def test_a_value_that_is_not_a_json_object_is_not_verified(self) -> None:
        results = importlib.import_module("dc_twin.results")
        example = read_json(RESULT_V2_EXAMPLE)
        self.assertTrue(results.verify_integrity(example))
        for value in ([], [example], None, "run-0000000000000000", 5, True):
            with self.subTest(value=type(value).__name__):
                self.assertFalse(results.verify_integrity(value))

    def test_a_result_of_an_unknown_version_has_no_hash_rule(self) -> None:
        results = importlib.import_module("dc_twin.results")

        for version in ("3.0.0", "2.0", None, 2):
            unknown = {**self.example(), "schema_version": version}
            self.assertFalse(results.verify_integrity(unknown), version)
            for rule in (results.content_hash, results.computation_hash):
                with self.assertRaises(ContractError, msg=version) as raised:
                    rule(unknown)
                self.assertEqual(raised.exception.code, "result.unknown_version")


if __name__ == "__main__":
    unittest.main()
