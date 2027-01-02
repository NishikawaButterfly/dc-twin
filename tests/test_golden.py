from __future__ import annotations

import contextlib
import io
import json
import re
import runpy
import shutil
import sys
import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest import mock

from dc_twin import ENGINE_VERSION, simulate
from dc_twin.canonical import load_path_strict, sha256_json
from dc_twin.errors import DCTwinError, InvariantError
from dc_twin.reference import ReferenceCatalog
from dc_twin.validation import parse_scenario, parse_snapshot
from tests.helpers import ROOT, minimal_scenario_data, minimal_snapshot_data

UPDATE = "scripts/update_golden.py"
CORPUS = "examples/synthetic/expected/golden-computations.json"
GUIDE = "docs/user-guide/15-determinism-and-replay.md"
LEGACY = "tests/fixtures/legacy"
ENDS_EMPTY = "tests/fixtures/end-of-study/battery-empties-at-the-end.scenario.json"
# Two runs whose battery would reach its threshold between two milliseconds, and does not.
NEVER_LOW = (
    "tests/fixtures/battery-threshold/study-ends-before-the-threshold.scenario.json",
    "tests/fixtures/battery-threshold/supply-returns-before-the-threshold.scenario.json",
)
# The files of the made-up repository that the tests of the script run it on.
SNAPSHOT = "examples/small.snapshot.json"
SCENARIO = "tests/fixtures/small.scenario.json"
FAILED = "The golden computations do not match:\n- "
REFUSED = "No computation was written:\n- "

type Engine = Callable[..., dict[str, Any]]


def other_content(*inputs: Any) -> dict[str, Any]:
    """The engine after a change to what it computes."""
    return simulate(*inputs) | {"alarms": [{"alarm_id": "made-up"}]}


def stops_with(code: str) -> Engine:
    def engine(*_inputs: Any) -> dict[str, Any]:
        raise InvariantError(code, "Made up.")

    return engine


def files(kind: str) -> dict[str, Any]:
    return {
        path.relative_to(ROOT).as_posix(): load_path_strict(path)
        for folder in ("docs", "examples", "tests")
        for path in sorted((ROOT / folder).rglob(f"*.{kind}.json"))
    }


class GoldenTests(unittest.TestCase):
    maxDiff = None

    def test_every_bundled_computation_reproduces_its_pinned_hashes(self) -> None:
        # Computed here and not by the script, so that a fault in it cannot hide a move.
        corpus = json.loads((ROOT / CORPUS).read_text(encoding="utf-8"))
        self.assertEqual(corpus["engine_version"], ENGINE_VERSION)
        designs = {value["snapshot_id"]: (name, value) for name, value in files("snapshot").items()}
        computed = {}
        for name, raw in files("scenario").items():
            design, raw_snapshot = designs[raw["snapshot_id"]]
            computed[name] = {
                "snapshot": design,
                "snapshot_hash": sha256_json(raw_snapshot),
                "scenario_hash": sha256_json(raw),
            }
            try:
                snapshot = parse_snapshot(raw_snapshot)
                result = simulate(snapshot, parse_scenario(raw, snapshot))
            except DCTwinError as error:
                computed[name]["error_code"] = error.code
                continue
            computation_hash = result.pop("computation_hash")
            del result["run_id"], result["engine_version"]
            computed[name]["content_hash"] = sha256_json(result)
            computed[name]["computation_hash"] = computation_hash
        self.assertEqual(corpus["computations"], computed)

    def test_corpus_has_the_reference_scenarios_and_a_run_that_49_changed(self) -> None:
        # The reference scenarios give the same content before and after #49.
        corpus = json.loads((ROOT / CORPUS).read_text(encoding="utf-8"))["computations"]
        pinned = {load_path_strict(ROOT / name)["scenario_id"] for name in corpus}
        self.assertLessEqual(set(ReferenceCatalog.load().scenarios), pinned)
        before, after = (
            load_path_strict(ROOT / LEGACY / f"feed-loss.{when}-49.result.json")
            for when in ("before", "after")
        )
        for key in ("run_id", "computation_hash", "engine_version"):
            del before[key], after[key]
        content_hash = corpus[f"{LEGACY}/feed-loss.scenario.json"]["content_hash"]
        self.assertNotEqual(sha256_json(before), sha256_json(after))
        self.assertNotEqual(sha256_json(before), content_hash)

    def test_corpus_has_a_run_that_ends_as_a_battery_empties(self) -> None:
        # Service is not judged at the end of a study, and no other run has anything there.
        corpus = json.loads((ROOT / CORPUS).read_text(encoding="utf-8"))["computations"]
        self.assertIn(ENDS_EMPTY, corpus)
        snapshot = parse_snapshot(load_path_strict(ROOT / corpus[ENDS_EMPTY]["snapshot"]))
        result = simulate(snapshot, parse_scenario(load_path_strict(ROOT / ENDS_EMPTY), snapshot))
        last = result["transitions"][-1]
        self.assertEqual(
            (last["time_ms"], last["event_kind"]),
            (result["scenario"]["horizon_ms"], "ups_depleted"),
        )

    def test_corpus_has_the_runs_that_never_reach_a_threshold(self) -> None:
        # The engine stopped both before #179, and no other pinned run shows that.
        corpus = json.loads((ROOT / CORPUS).read_text(encoding="utf-8"))["computations"]
        for name in NEVER_LOW:
            with self.subTest(name):
                self.assertIn(name, corpus)
                self.assertIn("content_hash", corpus[name])

    def test_guide_says_what_another_engine_version_means(self) -> None:
        text = (ROOT / GUIDE).read_text(encoding="utf-8")
        section = text.partition("\n## What another engine version means\n")[2].partition("\n## ")[
            0
        ]
        steps = re.findall(r"^\| (MAJOR|MINOR|PATCH|`-dev\.N`)[ ,]", section, re.MULTILINE)
        self.assertEqual(steps, ["MAJOR", "MINOR", "PATCH", "`-dev.N`"])
        self.assertIn("(../../adr/0003-engine-version.md)", section)


class UpdateGoldenTests(unittest.TestCase):
    """scripts/update_golden.py, on a made-up repository with one run."""

    maxDiff = None

    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.write(SNAPSHOT, minimal_snapshot_data())
        self.write(SCENARIO, minimal_scenario_data())
        for name in (UPDATE, CORPUS):
            (self.root / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / UPDATE, self.root / UPDATE)

    def test_check_passes_on_this_repository(self) -> None:
        status, printed, errors = self.run_script("--check", root=ROOT)
        self.assertEqual((status, errors), (0, ""))
        self.assertIn(f"engine {ENGINE_VERSION}", printed)

    def test_content_change_without_version_change_is_rejected(self) -> None:
        old = self.pin("7.0.0")
        self.assertEqual(self.run_script("--check", version="7.0.0")[::2], (0, ""))
        status, printed, errors = self.run_script("--check", version="7.0.0", engine=other_content)
        self.assertEqual((status, printed), (1, ""))
        self.assertTrue(
            errors.startswith(f"{FAILED}{SCENARIO} gives other content: content_hash "), errors
        )
        self.assertIn(f", not content_hash {old['content_hash']}.\n", errors)
        # A run that now stops has no content.
        errors = self.run_script("--check", version="7.0.0", engine=stops_with("made.up"))[2]
        self.assertIn(
            f"{SCENARIO} gives other content: error_code made.up, "
            f"not content_hash {old['content_hash']}.\n",
            errors,
        )

    def test_check_names_a_version_that_the_corpus_does_not_have(self) -> None:
        self.pin("7.0.0")
        self.assertEqual(
            self.run_script("--check", version="7.0.1")[2].splitlines()[1],
            f"- {CORPUS} has engine 7.0.0, not 7.0.1.",
        )

    def test_check_names_inputs_that_changed(self) -> None:
        self.pin("7.0.0")
        self.write(SCENARIO, minimal_scenario_data() | {"label": "Another label"})
        line = f"- The inputs of {SCENARIO} changed."
        self.assertEqual(self.run_script("--check", version="7.0.0")[2].splitlines()[1:-1], [line])
        # Other inputs give another result, which says nothing of the engine.
        self.assertEqual(self.run_script(version="7.0.0")[0], 0)
        self.assertEqual(self.run_script("--check", version="7.0.0")[0], 0)

    def test_check_names_a_computation_that_is_not_pinned_or_has_no_scenario(self) -> None:
        self.pin("7.0.0")
        (self.root / SCENARIO).rename(self.root / "tests/fixtures/other.scenario.json")
        self.assertEqual(
            self.run_script("--check", version="7.0.0")[2].splitlines()[1:-1],
            [
                f"- {CORPUS} does not have tests/fixtures/other.scenario.json.",
                f"- {CORPUS} has {SCENARIO}, which is not in the repository.",
            ],
        )
        (self.root / CORPUS).unlink()
        self.assertEqual(
            self.run_script("--check", version="7.0.0")[::2],
            (1, f"{FAILED}There is no {CORPUS}.\nWrite it with: uv run python {UPDATE}\n"),
        )

    def test_check_names_a_computation_hash_that_moved_alone(self) -> None:
        self.pin("7.0.0")
        corpus = json.loads((self.root / CORPUS).read_text(encoding="utf-8"))
        corpus["computations"][SCENARIO]["computation_hash"] = "0" * 64
        self.write(CORPUS, corpus)
        self.assertIn(
            f"{SCENARIO} gives another computation hash for the same content.\n",
            self.run_script("--check", version="7.0.0")[2],
        )

    def test_update_refuses_content_change_within_a_released_line(self) -> None:
        for old, new in (
            ("7.1.0", "7.1.0"),
            ("7.1.0", "7.1.1"),
            ("7.1.0", "7.2.0"),
            ("7.1.0", "7.2.0-dev.1"),
            # Every version of 7.2.0 follows 7.1.0, so none of them can change content.
            ("7.2.0-dev.1", "7.2.0-dev.2"),
            ("7.0.1-dev.1", "7.0.1-dev.2"),
            ("7.0.0-dev.2", "7.0.0-dev.2"),
            ("7.0.0-dev.2", "7.0.0"),
        ):
            for engine in (other_content, stops_with("made.up")):
                with self.subTest(old=old, new=new):
                    self.pin(old)
                    self.assert_refuses(
                        f"{SCENARIO} gives other content. From {old} to {new} it cannot.",
                        new,
                        engine,
                    )

    def test_update_accepts_content_change_with_a_major_version_or_a_dev_number(self) -> None:
        for old, new in (
            ("1.0.0", "2.0.0-dev.1"),
            ("2.0.0-dev.9", "2.0.0-dev.10"),
            ("2.1.0-dev.1", "3.0.0-dev.1"),
            ("2.3.1", "3.0.0"),
        ):
            with self.subTest(old=old, new=new):
                before = self.pin(old)
                self.assertEqual(self.run_script(version=new, engine=other_content)[::2], (0, ""))
                self.assertNotEqual(self.pinned()["content_hash"], before["content_hash"])
                self.assertEqual(
                    self.run_script("--check", version=new, engine=other_content)[0], 0
                )

    def test_update_accepts_a_later_version_without_content_change(self) -> None:
        for old, new in (("2.0.0-dev.3", "2.0.0"), ("2.0.0", "2.0.1"), ("2.0.1", "2.1.0-dev.1")):
            with self.subTest(old=old, new=new):
                before = self.pin(old)
                self.assertEqual(self.run_script(version=new)[::2], (0, ""))
                after = self.pinned()
                self.assertEqual(after["content_hash"], before["content_hash"])
                self.assertNotEqual(after["computation_hash"], before["computation_hash"])

    def test_update_refuses_an_earlier_or_an_unreadable_version(self) -> None:
        for old, new in (("2.0.0", "2.0.0-dev.9"), ("2.0.0-dev.10", "2.0.0-dev.9")):
            with self.subTest(old=old, new=new):
                self.pin(old)
                self.assert_refuses(f"Engine {new} does not follow {old}.", new)
        self.pin("2.0.0")
        for new in ("2.1", "2.0.0-rc.1", "02.0.0", "2.0.0-dev.0"):
            with self.subTest(new=new):
                self.assert_refuses(f"{new} is not MAJOR.MINOR.PATCH, with or without -dev.N.", new)

    def test_update_accepts_a_run_that_no_longer_stops_with_a_minor_version(self) -> None:
        stopped = stops_with("made.up")
        for engine in (simulate, stops_with("other.reason")):
            for old, new in (
                ("2.0.0", "2.0.0"),
                ("2.0.0", "2.0.1"),
                ("2.0.1-dev.1", "2.0.1-dev.2"),
                ("2.1.0-dev.2", "2.1.0"),
            ):
                with self.subTest(old=old, new=new):
                    self.assertEqual(self.pin(old, stopped)["error_code"], "made.up")
                    self.assert_refuses(
                        f"{SCENARIO} no longer stops with made.up. From {old} to {new} it cannot.",
                        new,
                        engine,
                    )
            for old, new in (("2.0.0", "2.1.0"), ("2.1.0-dev.1", "2.1.0-dev.2")):
                with self.subTest(old=old, new=new):
                    self.pin(old, stopped)
                    self.assertEqual(self.run_script(version=new, engine=engine)[0], 0)

    def test_update_refuses_two_designs_with_one_id(self) -> None:
        self.write("docs/copy.snapshot.json", minimal_snapshot_data())
        status, _printed, errors = self.run_script(version="7.0.0")
        self.assertEqual(status, 1)
        self.assertIn(f"docs/copy.snapshot.json and {SNAPSHOT} have the same snapshot_id", errors)

    def write(self, name: str, value: Any) -> None:
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value), encoding="utf-8")

    def pinned(self) -> dict[str, str]:
        corpus = json.loads((self.root / CORPUS).read_text(encoding="utf-8"))
        computation: dict[str, str] = corpus["computations"][SCENARIO]
        return computation

    def pin(self, version: str, engine: Engine = simulate) -> dict[str, str]:
        """Write the corpus of a version anew."""
        (self.root / CORPUS).unlink(missing_ok=True)
        self.assertEqual(self.run_script(version=version, engine=engine)[::2], (0, ""))
        return self.pinned()

    def assert_refuses(self, line: str, version: str, engine: Engine = simulate) -> None:
        before = (self.root / CORPUS).read_bytes()
        self.assertEqual(
            self.run_script(version=version, engine=engine), (1, "", f"{REFUSED}{line}\n")
        )
        self.assertEqual((self.root / CORPUS).read_bytes(), before)

    def run_script(
        self,
        *arguments: str,
        version: str = ENGINE_VERSION,
        engine: Engine = simulate,
        root: Path | None = None,
    ) -> tuple[Any, str, str]:
        """Run the script with a made-up engine; return its exit status, stdout and stderr."""
        path = (root or self.root) / UPDATE
        printed, errors = io.StringIO(), io.StringIO()
        with (
            mock.patch.object(sys, "argv", [str(path), *arguments]),
            mock.patch("dc_twin.ENGINE_VERSION", version),
            mock.patch("dc_twin.engine.ENGINE_VERSION", version),
            mock.patch("dc_twin.simulate", engine),
            contextlib.redirect_stdout(printed),
            contextlib.redirect_stderr(errors),
            self.assertRaises(SystemExit) as raised,
        ):
            runpy.run_path(str(path), run_name="__main__")
        return raised.exception.code, printed.getvalue(), errors.getvalue()


if __name__ == "__main__":
    unittest.main()
