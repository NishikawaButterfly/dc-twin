from __future__ import annotations

import contextlib
import copy
import io
import json
import re
import runpy
import sys
import tempfile
import unittest
from collections.abc import Mapping
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest import mock

from dc_twin.canonical import load_path_strict
from dc_twin.engine import simulate
from dc_twin.errors import TopologyError
from dc_twin.validation import parse_scenario, parse_snapshot
from tests.helpers import (
    ROOT,
    active_alarms,
    minimal_scenario_data,
    minimal_snapshot_data,
    reference_scenario_data,
    reference_snapshot_data,
    served_at,
    status_event,
)

CHECK = "scripts/check_docs.py"
REBASE = "scripts/rebase_doc_hashes.py"
ALLOWLIST = "docs/hash-allowlist.json"
GUIDE = "docs/user-guide"
FIXTURES = f"{GUIDE}/fixtures"
MANIFEST = f"{FIXTURES}/manifest.json"
REFERENCE = "examples/synthetic/scenarios"
JSON_BLOCK = re.compile(r"^```json\n(.*?)^```$", re.MULTILINE | re.DOTALL)
# The files that hold the components, connections, groups and events that each chapter prints.
PRINTED = {
    "03-building-a-topology.md": (
        f"{FIXTURES}/guide-n.snapshot.json",
        f"{FIXTURES}/guide-2n.snapshot.json",
    ),
    "05-redundancy.md": (
        f"{FIXTURES}/feed-loss-n.scenario.json",
        f"{FIXTURES}/feed-loss-2n.scenario.json",
    ),
    "07-events.md": (f"{FIXTURES}/maint-overlap.scenario.json",),
    "08-transfers.md": (
        f"{FIXTURES}/parallel.scenario.json",
        f"{REFERENCE}/composite-failure.scenario.json",
        f"{REFERENCE}/generator-success.scenario.json",
    ),
    "14-stranded-capacity.md": (f"{FIXTURES}/guide-strand.snapshot.json",),
}
# Chapter 12 prints an alarm of a result, and chapter 14 an event for the reader to add.
IN_NO_FILE = frozenset({"alarm-0005-ups-energy-depleted", "event-001-close-reserve-cord"})
# The files of the made-up repository that the tests of the scripts run them on, and a hash that
# its run does not give.
SNAPSHOT = f"{FIXTURES}/small.snapshot.json"
SCENARIO = f"{FIXTURES}/small.scenario.json"
DOCUMENT = "docs/made-up.md"
OTHER = "0123456789abcdef" * 4
WRITE_THEM = f"If the runs changed on purpose, write their hashes with: uv run python {REBASE}\n"
# What builds, tests and tools leave in a checkout, and the check does not read.
LEFTOVERS = (
    ".venv",
    "build",
    "dist",
    "htmlcov",
    "node_modules",
    "results",
    "web/playwright-report",
    "web/test-results",
)


class DocumentsTests(unittest.TestCase):
    """What the documents quote, read by the rules of scripts/check_docs.py."""

    maxDiff = None

    def setUp(self) -> None:
        self.check = SimpleNamespace(**runpy.run_path(str(ROOT / CHECK)))
        self.paths = self.check.committed_paths()
        self.texts = {
            name: (ROOT / name).read_text(encoding="utf-8")
            for name in self.check.documents(self.paths)
        }

    def test_every_quoted_hash_comes_from_a_committed_fixture(self) -> None:
        runs, _failures = self.check.repeat(load_path_strict(ROOT / MANIFEST)["runs"])
        hashes = {value for given in runs.values() for value in given.values()}
        allowed = load_path_strict(ROOT / ALLOWLIST)
        unknown = [
            f"{name}:{self.check.line_of(word)}: {word[0]}"
            for name, text in self.texts.items()
            for word in self.check.quotes(text)
            if word[0] not in allowed.get(name, {})
            and not any(self.check.stands_for(word, value) for value in hashes)
        ]
        self.assertEqual(unknown, [])

    def test_allowlisted_tokens_state_a_reason(self) -> None:
        for name, reasons in load_path_strict(ROOT / ALLOWLIST).items():
            quoted = {word[0] for word in self.check.quotes(self.texts.get(name, ""))}
            for token, reason in reasons.items():
                with self.subTest(document=name, token=token):
                    self.assertIn(token, quoted)
                    self.assertTrue(reason.strip())

    def test_relative_links_resolve(self) -> None:
        broken = [
            f"{name}:{line}: {target}"
            for name, text in self.texts.items()
            for line, target in self.check.relative_links(text)
            if self.check.leads_nowhere(name, target, self.paths)
        ]
        self.assertEqual(broken, [])

    def test_docs_quote_no_absolute_paths(self) -> None:
        quoted = [
            f"{name}:{self.check.line_of(path)}: {path[0]}"
            for name, text in self.texts.items()
            for path in self.check.ABSOLUTE_PATH.finditer(text)
        ]
        self.assertEqual(quoted, [])


class GuideTests(unittest.TestCase):
    """The inputs that the user guide prints, next to the files that hold them."""

    maxDiff = None

    def chapter(self, name: str) -> str:
        return (ROOT / GUIDE / name).read_text(encoding="utf-8")

    def test_chapter_3_prints_the_hashes_of_the_topologies_that_it_builds(self) -> None:
        chapter = self.chapter("03-building-a-topology.md")
        envelope, stages = chapter.split("\n## Stage one")
        first, second = stages.split("\n## Stage two")
        guide_n, output_n = map(json.loads, JSON_BLOCK.findall(first))
        # The second stage gives what to add to the first one, and what to change in it.
        second = second.partition("\n### ")[0]
        *changes, output_2n = JSON_BLOCK.findall(second)
        guide_2n = copy.deepcopy(guide_n)
        for change in changes:
            if change.lstrip().startswith("{"):
                items = json.loads(f"[{change}]")
                guide_2n["connections" if "to_component" in items[0] else "components"] += items
            else:
                guide_2n |= json.loads(f"{{{change}}}")
        in_words = re.search(
            r"`snapshot_id` to `([^`]+)`,\s+set\s+the\s+redundancy\s+group\s+to\s+`([^`]+)`", second
        )
        guide_2n["snapshot_id"] = in_words[1]
        guide_2n["redundancy_groups"] = [json.loads(in_words[2])]
        printed = {
            output["snapshot_id"]: output["hash"] for output in (output_n, json.loads(output_2n))
        }
        built = {
            topology["snapshot_id"]: parse_snapshot(topology).source_hash
            for topology in (guide_n, guide_2n)
        }
        self.assertEqual(built, printed)
        # The envelope is that of guide-n, without its free text and what its arrays hold.
        fields = json.loads(JSON_BLOCK.search(envelope)[1].replace("[ ... ]", "[]"))
        self.assertEqual(fields.keys(), guide_n.keys())
        for name in ("provenance", "assumptions", "components", "connections", "redundancy_groups"):
            fields[name] = guide_n[name]
        self.assertEqual(fields, guide_n)

    def test_chapters_7_and_9_print_the_scenario_whose_hash_they_quote(self) -> None:
        block = re.compile(r'^```json\n"events": (.*?)^```$', re.MULTILINE | re.DOTALL)
        [events] = block.findall(self.chapter("07-events.md"))
        blocks = JSON_BLOCK.findall(self.chapter("09-creating-a-scenario.md"))
        scenario = json.loads(blocks[0].replace("[ ... ]", events))
        printed = {
            output["scenario_id"]: output["hash"]
            for output in map(json.loads, blocks[1:])
            if "hash" in output
        }
        snapshot = parse_snapshot(load_path_strict(ROOT / FIXTURES / "guide-2n.snapshot.json"))
        built = {scenario["scenario_id"]: parse_scenario(scenario, snapshot).source_hash}
        self.assertEqual(built, printed)

    def test_chapter_7_states_when_a_component_returns_to_service(self) -> None:
        chapter = self.chapter("07-events.md")
        self.assertIn(
            "A component is in service while it is neither failed nor in maintenance.",
            " ".join(chapter.split()),
        )
        steps = {
            100: "maintenance_start",
            200: "component_failure",
            300: "maintenance_end",
            600: "component_restore",
        }
        snapshot = parse_snapshot(minimal_snapshot_data())
        events = [status_event(time_ms, kind, "bus") for time_ms, kind in steps.items()]
        result = simulate(snapshot, parse_scenario(minimal_scenario_data(events=events), snapshot))
        served, alarms = served_at(result), active_alarms(result)
        for time_ms, kind in steps.items():
            codes = [f"`{code}`" for code, component_id in alarms[time_ms] if component_id]
            row = (
                f"| {time_ms} ms | `{kind}` | {', '.join(codes) or 'none'} | {served[time_ms]} W |"
            )
            with self.subTest(kind=kind):
                self.assertIn(row, chapter)

    def test_chapters_7_and_20_print_why_a_generator_is_not_started(self) -> None:
        scenario = reference_scenario_data("healthy.scenario.json")
        scenario["events"] = [
            status_event(30_000, "maintenance_start", "generator-a")
            | {"id": "event-001-generator-a-maintenance-start"},
            status_event(60_000, "component_failure", "utility-a")
            | {"id": "event-002-utility-a-failure"},
            status_event(75_000, "generator_running", "generator-a")
            | {"id": "event-003-generator-a-running"},
        ]
        with self.assertRaises(TopologyError) as context:
            parse_scenario(scenario, parse_snapshot(reference_snapshot_data()))
        error = context.exception
        printed = json.dumps({"detail": str(error), "error_code": error.code})
        for name in ("07-events.md", "20-troubleshooting.md"):
            with self.subTest(chapter=name):
                self.assertIn(f"```json\n{printed}\n```", self.chapter(name))

    def test_the_guide_prints_its_inputs_as_the_files_hold_them(self) -> None:
        for path in sorted((ROOT / GUIDE).glob("*.md")):
            files = [load_path_strict(ROOT / name) for name in PRINTED.get(path.name, ())]
            held = [
                item
                for file in files
                for part in ("components", "connections", "redundancy_groups", "events")
                for item in file.get(part, ())
            ]
            # Where a chapter leaves fields out, it prints three dots after the others.
            text = path.read_text(encoding="utf-8").replace(", ...", ', "...": ""')
            for start in re.finditer(r'\{\s*"id"', text):
                line = text.count("\n", 0, start.start()) + 1
                with self.subTest(chapter=path.name, line=line):
                    printed, _end = json.JSONDecoder().raw_decode(text, start.start())
                    same = [item for item in held if item["id"] == printed["id"]]
                    if printed["id"] not in IN_NO_FILE:
                        self.assertTrue(same, "Its file goes in PRINTED, or its ID in IN_NO_FILE.")
                    in_part = printed.pop("...", None) is not None
                    for item in same:
                        left_out = item.keys() - printed.keys() if in_part else ()
                        self.assertEqual(printed | {name: item[name] for name in left_out}, item)


class MadeUpRepository(unittest.TestCase):
    """Both scripts, in a repository that has one run and no documents."""

    maxDiff = None

    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        for script in (CHECK, REBASE):
            self.write(script, (ROOT / script).read_text(encoding="utf-8"))
        self.write(SNAPSHOT, json.dumps(minimal_snapshot_data()))
        self.write(SCENARIO, json.dumps(minimal_scenario_data()))
        self.hashes = self.given()
        self.write_runs(small={"hashes": self.hashes})
        self.write_json(ALLOWLIST, {})

    def write(self, name: str, text: str) -> None:
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="")

    def write_json(self, name: str, value: Any) -> None:
        self.write(name, json.dumps(value, ensure_ascii=False, indent=2) + "\n")

    def write_runs(self, **runs: Mapping[str, Any]) -> None:
        inputs = {"snapshot": SNAPSHOT, "scenario": SCENARIO}
        listed = {name: inputs | run for name, run in runs.items()}
        self.write_json(MANIFEST, {"description": "Made up…", "runs": listed})

    def edit(self, name: str, old: str, new: str) -> None:
        text = (self.root / name).read_text(encoding="utf-8")
        self.assertEqual(text.count(old), 1)
        self.write(name, text.replace(old, new))

    def files(self) -> dict[str, str]:
        """What the documents and the other files in docs/ hold, with their line endings."""
        return {
            path.relative_to(self.root).as_posix(): path.read_bytes().decode()
            for path in (*self.root.glob("*.md"), *(self.root / "docs").rglob("*.*"))
        }

    def result(self) -> dict[str, Any]:
        """What the engine gives for the run, with its files as they are now."""
        snapshot = parse_snapshot(load_path_strict(self.root / SNAPSHOT))
        return simulate(snapshot, parse_scenario(load_path_strict(self.root / SCENARIO), snapshot))

    def given(self) -> dict[str, str]:
        """The hashes that the manifest has of the run, when it names no other."""
        result = self.result()
        names = ("run_id", "snapshot_hash", "scenario_hash", "computation_hash")
        return {name: result[name] for name in names}

    def run_script(self, script: str, root: Path | None = None) -> tuple[Any, str, str]:
        path = (root or self.root) / script
        printed, errors = io.StringIO(), io.StringIO()
        # rebase_doc_hashes.py imports the check_docs.py next to it.
        sys.modules.pop("check_docs", None)
        self.addCleanup(sys.modules.pop, "check_docs", None)
        with (
            mock.patch.object(sys, "argv", [str(path)]),
            mock.patch.object(sys, "path", [str(path.parent), *sys.path]),
            contextlib.redirect_stdout(printed),
            contextlib.redirect_stderr(errors),
            self.assertRaises(SystemExit) as raised,
        ):
            runpy.run_path(str(path), run_name="__main__")
        return raised.exception.code, printed.getvalue(), errors.getvalue()

    def assert_check_fails(self, *lines: str, after: str = "") -> None:
        errors = "Documentation checks failed:\n- " + "\n- ".join(lines) + "\n" + after
        self.assertEqual(self.run_script(CHECK), (1, "", errors))


class CheckDocsTests(MadeUpRepository):
    def test_check_passes_on_this_repository(self) -> None:
        status, _printed, errors = self.run_script(CHECK, ROOT)
        self.assertEqual((status, errors), (0, ""))

    def test_check_counts_what_it_reads(self) -> None:
        self.write("README.md", f"{self.hashes['run_id']} and {OTHER}: [more]({DOCUMENT})\n")
        self.write(DOCUMENT, f"`{self.hashes['snapshot_hash'][:8]}…` [start](../README.md)\n")
        self.write(".github/a.md", "Nothing to check.\n")
        self.write_json(ALLOWLIST, {"README.md": {OTHER: "Made up."}})
        for directory in LEFTOVERS:
            self.write(f"{directory}/a.md", f"{OTHER} C:\\a [a](none.md)\n")
        self.assertEqual(
            self.run_script(CHECK),
            (
                0,
                "Repeated 1 runs and checked 3 documents: 2 hashes of those runs, 1 with a reason "
                f"in {ALLOWLIST}, and 2 relative links.\n",
                "",
            ),
        )

    def test_check_fails_when_one_character_of_a_fixture_changes(self) -> None:
        self.write(DOCUMENT, f"Run `{self.hashes['run_id']}`.\n")
        self.edit(SNAPSHOT, "Synthetic load", "Synthetic lead")
        now = self.given()
        moved = ("run_id", "snapshot_hash", "computation_hash")
        self.assert_check_fails(
            *(
                f"{MANIFEST}: run small gives {name} {now[name]}, not {self.hashes[name]}."
                for name in moved
            ),
            f"{DOCUMENT}:1: no run of {MANIFEST} gives {self.hashes['run_id']}.",
            after=WRITE_THEM,
        )

    def test_check_names_the_hashes_that_no_run_gives(self) -> None:
        run_id, given = self.hashes["run_id"], self.hashes["computation_hash"]
        unknown = (
            OTHER,
            "0" * 64,
            "run-0123456789abcdef",
            "run-000000",
            "012345…",
            "run-012345...",
            f"{given[:8]}…{OTHER[-4:]}",
            "run-abcdef…",
            "0123abcd",
            "0123ABCD",
            given.upper(),
            given[:-1],
            f"{given}0",
            run_id[:-1],
            f"{given[:-1]}o",
            f"{given}o",
            f"{run_id[:-1]}o",
            "run-a1b2c3d4e5f6g7h8",
            "run-2n7k1p…",
        )
        text = "".join(f"In `{quote}`, results/{quote}_1.json\n" for quote in unknown)
        self.write(DOCUMENT, f"{given} {given[:8]}…{given[-4:]} {given[:6]}... {run_id}\n{text}")
        self.assert_check_fails(
            *(
                f"{DOCUMENT}:{line}: no run of {MANIFEST} gives {quote}."
                for line, quote in enumerate(unknown, 2)
            )
        )

    def test_check_leaves_other_words_alone(self) -> None:
        identifier = "0f8fad5b-d9cb-469f-a165-70867728950e"
        self.write(
            DOCUMENT,
            "600000000000 mJ at 12345678.9 W is 432e9, 0.333333… or 1.666666..., at 60001ms\n"
            f"395dacd, defaced, fabaceae, run-time, {identifier}, {identifier.upper()},\n"
            "0123abcdxyz, xyz0123abcd, 12345…, run-2n4kw, run-through-600000, run-unfinished…,\n"
            f"run-{'x' * 16}, {'x' * 64}, y{'x1' * 31}\n",
        )
        status, printed, errors = self.run_script(CHECK)
        self.assertEqual((status, errors), (0, ""))
        self.assertIn(" 0 hashes of those runs, 0 with a reason ", printed)

    def test_allowlist_covers_a_hash_only_in_the_document_that_it_names(self) -> None:
        for name in ("README.md", DOCUMENT):
            self.write(name, f"{OTHER}\n")
        self.write_json(ALLOWLIST, {DOCUMENT: {OTHER: "Made up."}})
        self.assert_check_fails(f"README.md:1: no run of {MANIFEST} gives {OTHER}.")

    def test_check_names_the_entries_of_the_allowlist_without_reason_or_quote(self) -> None:
        self.write(DOCUMENT, f"{OTHER} run-0123456789abcdef\n")
        reasons = {OTHER: " ", "run-0123456789abcdef": "Made up.", "0123abcd": "Made up."}
        # The check reads no .txt file.
        self.write("docs/a.txt", f"{OTHER}\n")
        others = {name: {OTHER: "Made up."} for name in ("docs/a.txt", "none.md")}
        self.write_json(ALLOWLIST, {DOCUMENT: reasons} | others)
        self.assert_check_fails(
            f"{ALLOWLIST}: {OTHER} has no reason in {DOCUMENT}.",
            f"{ALLOWLIST}: {DOCUMENT} does not quote 0123abcd.",
            f"{ALLOWLIST}: docs/a.txt does not quote {OTHER}.",
            f"{ALLOWLIST}: none.md does not quote {OTHER}.",
        )

    def test_check_names_the_links_that_lead_nowhere(self) -> None:
        self.write("web/picture.svg", "<svg/>")
        self.write("docs/a page.md", "")
        self.write("docs/a_(b).md", "")
        self.write(
            "docs/other.md",
            "# Two: `three_four`, [five](a%20page.md)\n\n## Same\n\n   ## Same ##\n\n"
            "```\n# Code\n```\n",
        )
        resolve = (
            "# Here",
            "[a](other.md), [a](./other.md 'Other'), [a](other.md#two-three_four-five)",
            "[a](a%20page.md), [a](<a page.md>), [a](a_(b).md), [a](../docs/), [a](..), [a](#here)",
            "[a](other.md#same), [a](other.md#same-1), ![a](../web/picture.svg#top)",
            '[a](https://example.org/none.md), <img src="../web/picture.svg">',
            "[a]: other.md",
            "[^1]: none.md",
            "`[a](none.md)`",
            "~~~",
            "[a](none.md)",
            "~~~",
        )
        broken = {
            "[a](none.md)": "none.md",
            "[a](Other.md)": "Other.md",
            "[a](other.md#none)": "other.md#none",
            "[a](other.md#code)": "other.md#code",
            "[a](other.md#same-2)": "other.md#same-2",
            "[a](#none)": "#none",
            "[a](<no page.md>)": "no page.md",
            "[a](../../outside.md)": "../../outside.md",
            "![a](none.svg)": "none.svg",
            "<a href='none.html'>a</a>": "none.html",
            '<img src="none.png">': "none.png",
            "[b]: none.md": "none.md",
        }
        # The last block has no end.
        self.write(DOCUMENT, "\n".join((*resolve, *broken, OTHER, "```", "[a](none.md)")) + "\n")
        self.assert_check_fails(
            *(
                f"{DOCUMENT}:{line}: the link {target} leads nowhere."
                for line, target in enumerate(broken.values(), len(resolve) + 1)
            ),
            f"{DOCUMENT}:{len(resolve) + len(broken) + 1}: no run of {MANIFEST} gives {OTHER}.",
        )

    def test_check_names_the_absolute_paths(self) -> None:
        paths = (
            r"C:\Users\somebody\a.json",
            r"C:\\...\\results\\a.json",
            "d:/data/a.json",
            "/home/somebody/a.json",
            "/Users/somebody/a.json",
            "/c/Users/somebody/a.json",
            "/mnt/c/Users/somebody/a.json",
        )
        lines = (
            r"https://example.org/home/a, ../home/a, ~/home/a, docs/home/a, 1:/2, ...\\a.json",
            *(f'{{"output": "{path}"}}' for path in paths),
            "<file:///home/somebody/a.html>",
        )
        self.write(DOCUMENT, "\n".join(lines) + "\n")
        self.assert_check_fails(
            *(
                f"{DOCUMENT}:{line}: {path} is an absolute path."
                for line, path in enumerate((*paths, "/home/somebody/a.html"), 2)
            )
        )

    def test_check_names_the_runs_that_are_not_as_the_manifest_says(self) -> None:
        self.write(f"{FIXTURES}/a.snapshot.json", '{"schema_version": "9"}')
        invalid = {"snapshot": f"{FIXTURES}/a.snapshot.json"}
        self.write_runs(
            small={"hashes": self.hashes},
            completes={"error_code": "topology.parallel_sources"},
            invalid=invalid,
            other=invalid | {"error_code": "topology.parallel_sources"},
            misnamed={"hashes": {**self.hashes, "timeline.99.state_hash": OTHER}},
            recent={"hashes": {name: self.hashes[name] for name in ("run_id", "snapshot_hash")}},
        )
        status, _printed, errors = self.run_script(CHECK)
        self.assertEqual(status, 1)
        for expected in (
            "run completes does not stop with topology.parallel_sources.",
            "run invalid stops with contract.",
            "run other stops with contract.",
            "run misnamed has no timeline.99.state_hash.",
            f"run recent gives scenario_hash {self.hashes['scenario_hash']}, and the manifest "
            "has none.",
        ):
            self.assertIn(f"\n- {MANIFEST}: {expected}", errors)
        self.assertNotIn("run small", errors)

    def test_check_accepts_a_run_that_stops_as_the_manifest_says(self) -> None:
        # A second source, that a transfer connects without disconnecting the first one.
        snapshot = minimal_snapshot_data()
        source, bus = snapshot["components"][:2]
        bus["kind"] = "ats"
        snapshot["components"].append({**source, "id": "second"})
        closed = snapshot["connections"][0]
        other = {"id": "second-bus", "from_component": "second", "initial_closed": False}
        snapshot["connections"].append(closed | other)
        event = {
            "id": "connect",
            "time_ms": 500,
            "kind": "atomic_transfer",
            "open_connection_ids": [],
            "close_connection_ids": ["second-bus"],
        }
        scenario = minimal_scenario_data(events=[event])
        self.write_json(SNAPSHOT, snapshot)
        self.write_json(SCENARIO, scenario)
        parsed = parse_snapshot(snapshot)
        hashes = {
            "snapshot_hash": parsed.source_hash,
            "scenario_hash": parse_scenario(scenario, parsed).source_hash,
        }
        self.write_runs(small={"error_code": "topology.parallel_sources", "hashes": hashes})
        self.write(DOCUMENT, "{snapshot_hash} {scenario_hash}\n".format(**hashes))
        self.assertEqual(self.run_script(CHECK)[::2], (0, ""))
        self.write_runs(small={"hashes": hashes})
        self.assertIn("run small stops with topology.parallel_sources: ", self.run_script(CHECK)[2])
        self.write_runs(small={"error_code": "topology.parallel_sources"})
        self.assert_check_fails(
            *(
                f"{MANIFEST}: run small gives {name} {value}, and the manifest has none."
                for name, value in hashes.items()
            ),
            after=WRITE_THEM,
        )

    def test_check_says_where_a_state_hash_is_until_the_manifest_names_it(self) -> None:
        # Two events at one time, and between them a state that is in no segment of the timeline.
        failure = {"id": "a", "kind": "component_failure", "component_id": "source"}
        maintenance = {"id": "b", "kind": "maintenance_start", "component_id": "bus"}
        events = [
            failure | {"time_ms": 500, "status": "failed"},
            maintenance | {"time_ms": 500, "status": "maintenance"},
        ]
        self.write_json(SCENARIO, minimal_scenario_data(events=events))
        result = self.result()
        states = {
            "timeline.0.state_hash": result["timeline"][0]["state_hash"],
            "transitions.1.after_state_hash": result["transitions"][1]["after_state_hash"],
        }
        first, between = states.values()
        self.write(DOCUMENT, f"{first}\n{between[:8]}…\n")
        self.write_runs(small={"hashes": self.given()})
        self.assert_check_fails(
            f"{DOCUMENT}:1: run small gives {first} as timeline.0.state_hash, which {MANIFEST} "
            "does not name.",
            f"{DOCUMENT}:2: run small gives {between[:8]}… as transitions.1.after_state_hash, "
            f"which {MANIFEST} does not name.",
        )
        # With the names there, the other script writes the hashes.
        self.write_runs(small={"hashes": self.given() | dict.fromkeys(states, "")})
        self.assert_check_fails(
            *(
                f"{MANIFEST}: run small gives {name} {value}, and the manifest has none."
                for name, value in states.items()
            ),
            after=WRITE_THEM,
        )
        self.assertEqual(self.run_script(REBASE)[::2], (0, ""))
        run = load_path_strict(self.root / MANIFEST)["runs"]["small"]
        self.assertEqual(run["hashes"], self.given() | states)
        self.assertEqual(self.run_script(CHECK)[::2], (0, ""))

    def test_the_tests_of_the_documents_accept_what_the_check_accepts(self) -> None:
        # The topology of the second run has the snapshot_id of the first one, as the scenario asks.
        variant = f"{FIXTURES}/variant.snapshot.json"
        self.write_json(variant, minimal_snapshot_data() | {"design_revision": "2"})
        self.write_runs(small={}, variant={"snapshot": variant})
        self.assertEqual(self.run_script(REBASE)[::2], (0, ""))
        runs = load_path_strict(self.root / MANIFEST)["runs"].values()
        self.write("README.md", "".join(f"{run['hashes']['run_id']}\n" for run in runs))
        self.write("docs/a page.md", "")
        links = "`[a](none.md)` [a](<a page.md>) [a](none/../made-up.md)"
        self.write(DOCUMENT, f"{OTHER} 0.333333… {links} ~/home/a\n")
        self.write_json(ALLOWLIST, {DOCUMENT: {OTHER: "Made up."}, "none.md": {}})
        self.write("web/test-results/a.md", f"{OTHER} C:\\a [a](none.md)\n")
        self.assertEqual(self.run_script(CHECK)[::2], (0, ""))
        outcome = unittest.TestResult()
        with mock.patch.dict(globals(), ROOT=self.root):
            unittest.TestLoader().loadTestsFromTestCase(DocumentsTests).run(outcome)
        self.assertEqual(outcome.testsRun, 4)
        self.assertEqual([report for _test, report in outcome.failures + outcome.errors], [])

    def test_check_names_the_fixtures_that_no_run_uses(self) -> None:
        self.write(f"{FIXTURES}/a.scenario.json", "{}")
        self.assert_check_fails(f"{FIXTURES}/a.scenario.json is in no run of {MANIFEST}.")


class RebaseDocHashesTests(MadeUpRepository):
    def test_rebase_writes_the_hashes_that_moved(self) -> None:
        def document(hashes: Mapping[str, str]) -> str:
            run_id, given = hashes["run_id"], hashes["computation_hash"]
            return (
                f"Run `{run_id}`, in results/{run_id}.json, has the hash\r\n"
                f"`{given}`, in short `{given[:8]}…`, `{given[:6]}...` or\n"
                f"`{given[:9]}…{given[-4:]}`. Its scenario is {hashes['scenario_hash']}.\n"
            )

        old = self.hashes
        self.write(DOCUMENT, document(old))
        self.write("CHANGELOG.md", f"{old['run_id']} was {old['snapshot_hash']}\n")
        reasons = {"CHANGELOG.md": {old["run_id"]: "The run ID before the change."}}
        self.write_json(ALLOWLIST, reasons)
        self.edit(SNAPSHOT, "Synthetic load", "Synthetic lead")
        new = self.given()
        self.assertEqual(
            self.run_script(REBASE),
            (
                0,
                f"CHANGELOG.md: 1\n{DOCUMENT}: 6\n"
                "Replaced in the documents: 7. Runs in the manifest: 1.\n",
                "",
            ),
        )
        files = self.files()
        self.assertEqual(files[DOCUMENT], document(new))
        self.assertEqual(files["CHANGELOG.md"], f"{old['run_id']} was {new['snapshot_hash']}\n")
        self.assertEqual(json.loads(files[MANIFEST])["runs"]["small"]["hashes"], new)
        self.assertEqual(self.run_script(CHECK)[::2], (0, ""))

    def test_rebase_changes_nothing_when_no_hash_moved(self) -> None:
        self.write(DOCUMENT, f"{self.hashes['run_id']}, {OTHER}\r\n")
        before = self.files()
        printed = "Replaced in the documents: 0. Runs in the manifest: 1.\n"
        self.assertEqual(self.run_script(REBASE), (0, printed, ""))
        self.assertEqual(self.files(), before)

    def test_rebase_writes_the_hashes_of_a_new_run(self) -> None:
        self.write_runs(small={})
        self.assertEqual(self.run_script(REBASE)[::2], (0, ""))
        run = load_path_strict(self.root / MANIFEST)["runs"]["small"]
        self.assertEqual(run, {"snapshot": SNAPSHOT, "scenario": SCENARIO, "hashes": self.hashes})

    def test_rebase_writes_nothing_when_a_quote_can_become_two(self) -> None:
        self.write(DOCUMENT, f"\n{self.hashes['run_id']}\n")
        other = f"{FIXTURES}/other.snapshot.json"
        self.write(other, (self.root / SNAPSHOT).read_text(encoding="utf-8"))
        self.edit(SNAPSHOT, "Synthetic load", "Synthetic lead")
        run = {"hashes": self.hashes}
        self.write_runs(small=run, other=run | {"snapshot": other})
        before = self.files()
        old = self.hashes["run_id"]
        either = " or ".join(sorted((old, self.given()["run_id"])))
        errors = f"No hash was written:\n- {DOCUMENT}:2: {old} can become {either}.\n"
        self.assertEqual(self.run_script(REBASE), (1, "", errors))
        self.assertEqual(self.files(), before)

    def test_rebase_writes_nothing_when_a_run_is_not_as_the_manifest_says(self) -> None:
        self.write(DOCUMENT, f"{self.hashes['snapshot_hash']}\n")
        self.edit(SNAPSHOT, "Synthetic load", "Synthetic lead")
        self.write_runs(
            small={"hashes": self.hashes},
            completes={"error_code": "topology.parallel_sources"},
            misnamed={"hashes": {"timeline.99.state_hash": OTHER}},
        )
        before = self.files()
        errors = (
            "No hash was written:\n"
            f"- {MANIFEST}: run completes does not stop with topology.parallel_sources.\n"
            f"- {MANIFEST}: run misnamed has no timeline.99.state_hash.\n"
        )
        self.assertEqual(self.run_script(REBASE), (1, "", errors))
        self.assertEqual(self.files(), before)


if __name__ == "__main__":
    unittest.main()
