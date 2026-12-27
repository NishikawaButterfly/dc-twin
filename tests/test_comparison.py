"""What dc-twin compare says about two results."""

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
    minimal_scenario_data,
    minimal_snapshot_data,
    reference_scenario_data,
    reference_snapshot_data,
    status_event,
)


def _run(
    *events: dict[str, Any], design: dict[str, Any] | None = None, **scenario: Any
) -> dict[str, Any]:
    snapshot = parse_snapshot(design or minimal_snapshot_data())
    data = minimal_scenario_data(events=list(events)) | scenario
    return simulate(snapshot, parse_scenario(data, snapshot))


def _compare(left: Any, right: Any) -> tuple[int, dict[str, Any], str]:
    """Compare two results with the command line: exit code, answer and errors."""
    with (
        tempfile.TemporaryDirectory() as directory,
        contextlib.redirect_stdout(io.StringIO()) as output,
        contextlib.redirect_stderr(io.StringIO()) as errors,
    ):
        paths = [Path(directory) / name for name in ("left.json", "right.json")]
        for path, result in zip(paths, (left, right), strict=True):
            path.write_text(json.dumps(result), encoding="utf-8")
        code = main(["compare", *map(str, paths)])
    return code, json.loads(output.getvalue() or "{}"), errors.getvalue()


class ComparisonTests(unittest.TestCase):
    def difference(self, left: dict[str, Any], right: dict[str, Any]) -> dict[str, Any]:
        """Compare two results, and give what the answer has beside its fixed parts."""
        code, answer, _ = _compare(left, right)
        self.assertEqual(code, 0)
        self.assertEqual(answer.pop("left_run_id"), left["run_id"])
        self.assertEqual(answer.pop("right_run_id"), right["run_id"])
        nothing = {
            "same_computation": left["computation_hash"] == right["computation_hash"],
            "differs_in": [],
            "differences": {},
            "metric_differences": {},
            "alarm_differences": {"left": [], "right": []},
            "transition_differences": {"left": [], "right": []},
            "timeline_segments": {
                "left": len(left["timeline"]),
                "right": len(right["timeline"]),
            },
            "first_timeline_difference": None,
        }
        self.assertLessEqual(nothing.keys(), answer.keys())
        return {name: value for name, value in answer.items() if value != nothing.get(name)}

    def test_result_does_not_differ_from_itself(self) -> None:
        result = _run(status_event(350, "component_failure", "bus"))

        self.assertEqual(self.difference(result, result), {})

    def test_another_resolution_cuts_the_same_story_into_other_segments(self) -> None:
        fine, coarse = _run(), _run(resolution_ms=200)

        difference = self.difference(fine, coarse)

        self.assertEqual(difference.pop("differences").keys(), {"scenario_hash"})
        self.assertEqual(difference, {"differs_in": ["scenario_hash", "telemetry", "timeline"]})
        self.assertEqual((len(fine["timeline"]), len(coarse["timeline"])), (10, 5))

    def test_event_of_one_run_is_named_with_what_it_does(self) -> None:
        failed = _run(status_event(350, "component_failure", "bus"))
        # The 200 ms segments of this run do not end where the failure comes.
        healthy = _run(resolution_ms=200)

        difference = self.difference(failed, healthy)

        self.assertEqual(
            difference["first_timeline_difference"],
            {
                "start_ms": 350,
                "end_ms": 400,
                "differences": {
                    "served_w": {"left": 0, "right": 80},
                    "unserved_w": {"left": 80, "right": 0},
                    "stranded_capacity_w": {"left": 80, "right": 0},
                    "redundancy_state": {"left": "no_path", "right": "single_path"},
                    "load_service_w": {"load": {"left": 0, "right": 80}},
                    "source_power_w": {"source": {"left": 0, "right": 80}},
                    "connection_flow_w": {
                        "bus-load": {"left": None, "right": 80},
                        "source-bus": {"left": None, "right": 80},
                    },
                },
            },
        )
        self.assertEqual(
            difference["transition_differences"],
            {
                "left": [{"time_ms": 350, "event_kind": "component_failure", "target_id": "bus"}],
                "right": [],
            },
        )
        self.assertEqual(
            difference["alarm_differences"],
            {
                "left": [
                    {"time_ms": 350, "code": "component_failed", "component_id": "bus"},
                    {"time_ms": 350, "code": "load_unserved", "component_id": None},
                ],
                "right": [],
            },
        )
        self.assertEqual(
            difference["metric_differences"]["interruption_duration_ms"], {"left": 650, "right": 0}
        )

    def test_event_with_another_id_is_the_same_event(self) -> None:
        failure = status_event(350, "component_failure", "bus")

        difference = self.difference(_run(failure), _run(failure | {"id": "another-name"}))

        self.assertEqual(difference.pop("differences").keys(), {"scenario_hash"})
        parts = ["alarms", "explanations", "scenario_hash", "timeline", "transitions"]
        self.assertEqual(difference, {"differs_in": parts})

    def test_transfer_is_known_by_its_id(self) -> None:
        transfer = {
            "id": "one",
            "time_ms": 350,
            "kind": "atomic_transfer",
            "open_connection_ids": ["bus-load"],
            "close_connection_ids": [],
        }

        difference = self.difference(_run(transfer), _run(transfer | {"id": "two"}))

        self.assertEqual(
            difference["transition_differences"],
            {
                side: [{"time_ms": 350, "event_kind": "atomic_transfer", "event_id": name}]
                for side, name in (("left", "one"), ("right", "two"))
            },
        )

    def test_battery_that_starts_with_more_energy_is_named_before_it_is_used(self) -> None:
        small, large = reference_snapshot_data(), reference_snapshot_data()
        for component in large["components"]:
            if component["id"] == "ups-a":
                component["usable_energy_mj"] += 1_000_000
        scenario = reference_scenario_data("healthy.scenario.json")

        difference = self.difference(_run(design=small, **scenario), _run(design=large, **scenario))

        self.assertEqual(difference["differences"].keys(), {"snapshot_hash"})
        self.assertNotIn("metric_differences", difference)
        first = difference["first_timeline_difference"]
        self.assertEqual((first["start_ms"], first["end_ms"]), (0, 1_000))
        energy = first["differences"].pop("battery_energy_mj")
        self.assertEqual(first["differences"], {})
        self.assertEqual(energy.keys(), {"ups-a"})
        self.assertEqual(energy["ups-a"]["right"] - energy["ups-a"]["left"], 1_000_000)

    def test_longer_run_is_told_by_its_horizon(self) -> None:
        difference = self.difference(_run(), _run(horizon_ms=2_000))

        self.assertEqual(difference["differences"]["horizon_ms"], {"left": 1_000, "right": 2_000})
        self.assertNotIn("first_timeline_difference", difference)

    def test_entry_that_one_side_has_twice_is_named_once(self) -> None:
        result = _run(status_event(350, "component_failure", "bus"))
        twice = result | {"alarms": [result["alarms"][0], *result["alarms"]]}

        self.assertEqual(
            self.difference(twice, result),
            {
                "differs_in": ["alarms"],
                "alarm_differences": {
                    "left": [{"time_ms": 350, "code": "component_failed", "component_id": "bus"}],
                    "right": [],
                },
            },
        )

    def test_result_whose_explanations_are_not_an_object_is_read(self) -> None:
        result = _run()
        for explanations in (5, "text", ["stored_split_not_unique"], None):
            with self.subTest(explanations=explanations):
                other = result | {"explanations": explanations}
                self.assertEqual(self.difference(result, other), {"differs_in": ["explanations"]})

    def test_document_without_the_parts_of_a_result_is_refused(self) -> None:
        result = _run()
        faults = {
            "an array": ([result], "is not an object"),
            "a segment without an end": (
                result | {"timeline": [{"start_ms": 0}]},
                "has a timeline segment without its times",
            ),
        }
        for part in ("metrics", "scenario", "timeline", "transitions", "alarms"):
            without = {name: value for name, value in result.items() if name != part}
            faults[f"no {part}"] = (without, f"has no {part}")
            faults[f"text in {part}"] = (result | {part: ["text"]}, f"has no {part}")
        for fault, (document, reason) in faults.items():
            for side, pair in (("left", (document, result)), ("right", (result, document))):
                with self.subTest(fault, side=side):
                    code, _, errors = _compare(*pair)

                    self.assertEqual(code, 2)
                    self.assertEqual(json.loads(errors)["error_code"], "result.invalid")
                    self.assertIn(f"The {side} result {reason}", json.loads(errors)["detail"])


if __name__ == "__main__":
    unittest.main()
