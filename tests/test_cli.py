from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from dc_twin.cli import main
from tests.helpers import EXAMPLES, ROOT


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

    def test_compare_reads_a_result_whose_explanations_are_not_an_object(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "result.json"
            for explanations in (5, "text", ["stored_split_not_unique"], None):
                path.write_text(json.dumps({"metrics": {}, "explanations": explanations}))
                with (
                    self.subTest(explanations=explanations),
                    contextlib.redirect_stdout(io.StringIO()) as output,
                ):
                    self.assertEqual(main(["compare", str(path), str(path)]), 0)
                self.assertNotIn("stored_split_not_unique", json.loads(output.getvalue()))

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


if __name__ == "__main__":
    unittest.main()
