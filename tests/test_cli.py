from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from typing import Any

from dc_twin.cli import main
from dc_twin.engine import simulate
from dc_twin.validation import parse_scenario, parse_snapshot
from tests.helpers import (
    EXAMPLES,
    ROOT,
    minimal_scenario_data,
    minimal_snapshot_data,
    reference_scenario_data,
    reference_snapshot_data,
    status_event,
)


class CliTests(unittest.TestCase):
    def test_compare_says_which_result_has_a_split_that_names_decided(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            paths = {}
            for name in ("stored-split", "two-feeds"):
                paths[name] = str(Path(directory) / f"{name}.json")
                inputs = [
                    str(ROOT / f"tests/fixtures/allocation/{name}.{kind}.json")
                    for kind in ("snapshot", "scenario")
                ]
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(main(["run", *inputs, "--output", paths[name]]), 0)
            for left, right, sides in (
                ("stored-split", "two-feeds", ["left"]),
                ("two-feeds", "stored-split", ["right"]),
                ("stored-split", "stored-split", ["left", "right"]),
                ("two-feeds", "two-feeds", None),
            ):
                with contextlib.redirect_stdout(io.StringIO()) as output:
                    self.assertEqual(main(["compare", paths[left], paths[right]]), 0)
                comparison = json.loads(output.getvalue())
                self.assertEqual(comparison.get("stored_split_not_unique"), sides)

    def test_validate_run_replay_compare_and_overwrite_guard(self) -> None:
        design = EXAMPLES / "reference-2n.snapshot.json"
        scenario = EXAMPLES / "scenarios" / "healthy.scenario.json"
        with tempfile.TemporaryDirectory() as directory:
            result_path = Path(directory) / "result.json"
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(main(["validate-design", str(design)]), 0)
                self.assertEqual(main(["validate-scenario", str(design), str(scenario)]), 0)
                self.assertEqual(
                    main(
                        [
                            "run",
                            str(design),
                            str(scenario),
                            "--output",
                            str(result_path),
                        ]
                    ),
                    0,
                )
                self.assertEqual(main(["replay", str(design), str(scenario), str(result_path)]), 0)
                self.assertEqual(main(["compare", str(result_path), str(result_path)]), 0)
            value = json.loads(result_path.read_text(encoding="utf-8"))
            self.assertEqual(value["metrics"]["unserved_energy_mj"], 0)
            with (
                contextlib.redirect_stdout(io.StringIO()),
                contextlib.redirect_stderr(io.StringIO()),
            ):
                self.assertEqual(
                    main(
                        [
                            "run",
                            str(design),
                            str(scenario),
                            "--output",
                            str(result_path),
                        ]
                    ),
                    2,
                )
                self.assertEqual(
                    main(
                        [
                            "run",
                            str(design),
                            str(scenario),
                            "--output",
                            str(result_path),
                            "--force",
                        ]
                    ),
                    0,
                )

    def test_non_loopback_server_binding_is_rejected(self) -> None:
        with contextlib.redirect_stderr(io.StringIO()):
            # The wildcard address is the input under test; the CLI must refuse to bind it.
            self.assertEqual(main(["serve", "--host", "0.0.0.0"]), 2)  # noqa: S104


class ValidateScenarioTests(unittest.TestCase):
    def validate(
        self, design: dict[str, Any], scenario: dict[str, Any], *options: str
    ) -> tuple[int, dict[str, Any]]:
        """Validate a scenario with the command line: exit code, and the answer or the error."""
        with (
            tempfile.TemporaryDirectory() as directory,
            contextlib.redirect_stdout(io.StringIO()) as output,
            contextlib.redirect_stderr(io.StringIO()) as errors,
        ):
            paths = [Path(directory) / name for name in ("design.json", "scenario.json")]
            for path, document in zip(paths, (design, scenario), strict=True):
                path.write_text(json.dumps(document), encoding="utf-8")
            code = main(["validate-scenario", *map(str, paths), *options])
        return code, json.loads(output.getvalue() or errors.getvalue())

    def test_answer_says_what_the_run_gives(self) -> None:
        design = reference_snapshot_data()
        scenario = reference_scenario_data("composite-failure.scenario.json")
        snapshot = parse_snapshot(design)
        result = simulate(snapshot, parse_scenario(scenario, snapshot))

        code, answer = self.validate(design, scenario)

        self.assertEqual(code, 0)
        self.assertEqual(
            answer,
            {
                "valid": True,
                "scenario_id": "REF-DC-2N-001",
                "hash": result["scenario_hash"],
                "dry_run": {
                    "run_id": result["run_id"],
                    "computation_hash": result["computation_hash"],
                    "timeline_segments": len(result["timeline"]),
                    "transitions": len(result["transitions"]),
                },
            },
        )

    def test_scenario_that_cannot_run_is_refused(self) -> None:
        design = reference_snapshot_data()
        uneven = reference_snapshot_data()
        for component in uneven["components"]:
            if component["id"] == "ups-a":
                # The battery is empty between two milliseconds.
                component["usable_energy_mj"] += 1
        healthy = reference_scenario_data("healthy.scenario.json")
        failure = status_event(0, "component_failure", "utility-a")
        second_input = {
            "id": "close-the-second-input",
            "time_ms": 90_000,
            "kind": "atomic_transfer",
            "open_connection_ids": [],
            "close_connection_ids": ["generator-a-to-ats-a"],
        }
        for reason, inputs in {
            "topology.parallel_sources": (design, healthy | {"events": [second_input]}),
            "scenario.temporal_precision": (uneven, healthy | {"events": [failure]}),
        }.items():
            with self.subTest(reason):
                code, error = self.validate(*inputs)

                self.assertEqual((code, error.get("error_code")), (2, reason))

                code, answer = self.validate(*inputs, "--static-only")

                self.assertEqual((code, answer["valid"], answer["dry_run"]), (0, True, None))

    def test_scenario_above_a_limit_is_a_rejection_like_the_others(self) -> None:
        code, error = self.validate(
            minimal_snapshot_data(),
            minimal_scenario_data() | {"horizon_ms": 10_001, "resolution_ms": 1},
        )

        self.assertEqual((code, error["error_code"]), (2, "contract.timeline_limit"))


if __name__ == "__main__":
    unittest.main()
