"""What a replay says about a stored result, and the exit code that goes with it."""

from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from typing import Any

from dc_twin.canonical import sha256_json
from dc_twin.cli import main
from dc_twin.engine import simulate
from dc_twin.validation import parse_scenario, parse_snapshot
from tests.helpers import EXAMPLES, reference_scenario_data, reference_snapshot_data

INPUTS = (
    str(EXAMPLES / "reference-2n.snapshot.json"),
    str(EXAMPLES / "scenarios" / "healthy.scenario.json"),
)
EXIT_CODES = {
    "reproduced": 0,
    "integrity_failure": 5,
    "determinism_defect": 5,
    "inputs_changed": 6,
    "engine_version_differs": 6,
}


def _run(design: dict[str, Any], scenario: dict[str, Any]) -> dict[str, Any]:
    snapshot = parse_snapshot(design)
    return simulate(snapshot, parse_scenario(scenario, snapshot))


def written_with(result: dict[str, Any], **changes: Any) -> dict[str, Any]:
    """Change a result, and give it the hash and the ID of an engine that wrote it so."""
    content = {
        key: value
        for key, value in (result | changes).items()
        if key not in {"run_id", "computation_hash"}
    }
    computation_hash = sha256_json(content)
    return content | {
        "run_id": f"run-{computation_hash[:16]}",
        "computation_hash": computation_hash,
    }


def _replay(stored: dict[str, Any]) -> tuple[int, str, str]:
    """Replay a stored result with the bundled inputs: exit code, output and errors."""
    with (
        tempfile.TemporaryDirectory() as directory,
        contextlib.redirect_stdout(io.StringIO()) as output,
        contextlib.redirect_stderr(io.StringIO()) as errors,
    ):
        path = Path(directory) / "result.json"
        path.write_text(json.dumps(stored), encoding="utf-8")
        code = main(["replay", *INPUTS, str(path)])
    return code, output.getvalue(), errors.getvalue()


class ReplayTests(unittest.TestCase):
    def test_replay_names_why_a_stored_result_is_not_reproduced(self) -> None:
        design = reference_snapshot_data()
        scenario = reference_scenario_data("healthy.scenario.json")
        result = _run(design, scenario)
        relabelled = _run(design, scenario | {"label": "Another label"})
        revised = _run(design | {"design_revision": "another"}, scenario)
        earlier = {"engine_version": "1.0.0"}
        moved = {"metrics": result["metrics"] | {"alarm_count": 99}}
        cases = {
            "the same": (result, "reproduced", [], True),
            "earlier engine": (
                written_with(result, **earlier),
                "engine_version_differs",
                ["engine_version"],
                True,
            ),
            "earlier engine with another content": (
                written_with(result, **earlier, **moved),
                "engine_version_differs",
                ["engine_version"],
                False,
            ),
            "another scenario": (relabelled, "inputs_changed", ["scenario_hash"], False),
            "another design": (revised, "inputs_changed", ["snapshot_hash"], False),
            "another scenario and an earlier engine": (
                written_with(relabelled, **earlier),
                "inputs_changed",
                ["scenario_hash", "engine_version"],
                False,
            ),
            "same inputs and engine": (
                written_with(result, **moved),
                "determinism_defect",
                [],
                False,
            ),
            "edited content": (result | moved, "integrity_failure", [], False),
            "edited ID": (
                result | {"run_id": "run-0000000000000000"},
                "integrity_failure",
                [],
                True,
            ),
        }
        for name, (stored, verdict, differ, content_identical) in cases.items():
            with self.subTest(name):
                code, output, _ = _replay(stored)

                self.assertEqual(
                    json.loads(output),
                    {
                        "verdict": verdict,
                        "matches": verdict == "reproduced",
                        "content_identical": content_identical,
                        "differences": {
                            field: {"expected": stored[field], "actual": result[field]}
                            for field in differ
                        },
                        "expected_computation_hash": stored["computation_hash"],
                        "actual_computation_hash": result["computation_hash"],
                        "replay_run_id": result["run_id"],
                    },
                )
                self.assertEqual(code, EXIT_CODES[verdict])

    def test_result_without_a_computation_hash_is_refused(self) -> None:
        code, _, errors = _replay({"engine_version": "1.0.0"})

        self.assertEqual(code, 2)
        self.assertIn("result.missing_computation_hash", errors)


if __name__ == "__main__":
    unittest.main()
