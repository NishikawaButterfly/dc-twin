"""The states of the engine that the tests of the page compare with."""

from __future__ import annotations

import contextlib
import io
import json
import runpy
import shutil
import sys
import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest import mock

from dc_twin import engine
from dc_twin.models import Availability, Event, EventKind, RuntimeState
from tests.helpers import ROOT

UPDATE = "scripts/update_topology_cases.py"
CASES = "tests/web/topology-cases.json"
MADE_UP = "MADE-UP-GENERATOR-AND-DEMANDS"
FAILED = "The cases of the page do not match the engine:\n- "
ADVICE = f"Write them with: uv run python {UPDATE}\n"


def committed() -> dict[str, Any]:
    value = json.loads((ROOT / CASES).read_text(encoding="utf-8"))
    assert isinstance(value, dict)
    return value


class TopologyCasesTests(unittest.TestCase):
    maxDiff = None

    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def test_cases_are_what_the_engine_gives(self) -> None:
        cases = committed()["cases"]
        steps = sum(len(case["steps"]) for case in cases)
        self.assertEqual(
            self.run_script("--check"),
            (0, f"{CASES} matches {steps} steps of {len(cases)} runs.\n", ""),
        )

    def test_cases_have_each_kind_of_event_and_each_reference_scenario(self) -> None:
        # A kind that no case has could change in the engine, and no test of the page would fail.
        cases = committed()["cases"]
        kinds = {item["event_kind"] for case in cases for item in case["transitions"]}
        self.assertEqual({kind.value for kind in EventKind} - kinds, set())
        scenarios = {
            path.relative_to(ROOT).as_posix()
            for path in (ROOT / "examples/synthetic/scenarios").glob("*.scenario.json")
        }
        self.assertEqual(len(scenarios), 5)
        self.assertEqual(scenarios - {case["scenario"] for case in cases}, set())

    def test_check_names_a_run_in_which_the_engine_has_another_state(self) -> None:
        # An engine in which a generator that starts stays failed.
        apply_event: Callable[..., Any] = engine._apply_event

        def changed(state: RuntimeState, event: Event, alarms: Any) -> Any:
            found = apply_event(state, event, alarms)
            if event.kind is EventKind.GENERATOR_RUNNING and event.component_id:
                state.out_of_service[event.component_id].add(Availability.FAILED)
            return found

        before = (ROOT / CASES).read_bytes()
        with mock.patch.object(engine, "_apply_event", changed):
            status, printed, errors = self.run_script("--check")
        scenario = "examples/synthetic/scenarios/generator-success.scenario.json"
        self.assertEqual((status, printed), (1, ""))
        self.assertEqual(
            errors,
            f"{FAILED}{scenario} gives other steps or states.\n"
            f"- {MADE_UP} gives other steps or states.\n{ADVICE}",
        )
        self.assertEqual((ROOT / CASES).read_bytes(), before)

    def test_state_without_the_hash_of_its_step_is_refused(self) -> None:
        with mock.patch.object(engine, "_state_hash", lambda _state: "0" * 64):
            status, printed, errors = self.run_script("--check")
        self.assertEqual((status, printed), (1, ""))
        self.assertRegex(
            errors,
            r"\ANo case was written:\n- examples/synthetic/scenarios/\S+: the state at 0 ms does "
            r"not have the hash of its step\.\n\Z",
        )

    def test_script_writes_the_committed_file_again(self) -> None:
        cases = committed()
        for name in {
            UPDATE,
            *(case["snapshot"] for case in cases["cases"]),
            *(case["scenario"] for case in cases["cases"] if case["scenario"] != MADE_UP),
        }:
            (self.root / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / name, self.root / name)
        path = self.root / CASES
        path.parent.mkdir(parents=True)
        self.assertEqual(
            self.run_script("--check", root=self.root),
            (1, "", f"{FAILED}There is no {CASES}.\n{ADVICE}"),
        )
        self.assertEqual(self.run_script(root=self.root)[::2], (0, ""))
        text = (ROOT / CASES).read_text(encoding="utf-8")
        self.assertEqual(path.read_bytes(), text.encode())

        # What a hand changes in the file is named too.
        gone = cases["cases"].pop()["scenario"]
        cases["cases"][0]["steps"][0]["state"]["demand_w"] = {}
        path.write_text(json.dumps(cases), encoding="utf-8")
        self.assertEqual(
            self.run_script("--check", root=self.root),
            (
                1,
                "",
                f"{FAILED}{CASES} does not have {gone}.\n"
                f"- {cases['cases'][0]['scenario']} gives other steps or states.\n{ADVICE}",
            ),
        )

    def run_script(self, *arguments: str, root: Path = ROOT) -> tuple[Any, str, str]:
        """Run the script, and return its exit status, stdout and stderr."""
        path = root / UPDATE
        printed, errors = io.StringIO(), io.StringIO()
        with (
            mock.patch.object(sys, "argv", [str(path), *arguments]),
            contextlib.redirect_stdout(printed),
            contextlib.redirect_stderr(errors),
            self.assertRaises(SystemExit) as raised,
        ):
            runpy.run_path(str(path), run_name="__main__")
        return raised.exception.code, printed.getvalue(), errors.getvalue()


if __name__ == "__main__":
    unittest.main()
