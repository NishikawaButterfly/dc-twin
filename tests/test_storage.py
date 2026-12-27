from __future__ import annotations

import json
import unittest
from typing import Any
from unittest import mock

from sqlalchemy.dialects import postgresql

from dc_twin.errors import DCTwinError
from dc_twin.storage import MemoryRunStore, PostgresRunStore
from dc_twin.tables import simulation_runs
from tests.helpers import ROOT, minimal_scenario_data, minimal_snapshot_data
from tests.test_contracts import minimal_result

RUN_ID = "run-0000000000000000"
RESULT_SCHEMAS = ("contracts/result/v1/schema.json", "contracts/result/v2/schema.json")


def _v2_example() -> dict[str, Any]:
    path = ROOT / "tests/fixtures/result-v2/minimal.result.json"
    example: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return example


def _result(computation: str, run_id: str = RUN_ID, answer: int = 1) -> dict[str, Any]:
    return {"run_id": run_id, "computation_hash": computation * 64, "value": {"answer": answer}}


class MemoryStoreTests(unittest.TestCase):
    def test_results_are_copied_and_retention_is_bounded(self) -> None:
        store = MemoryRunStore(max_runs=1)
        first = _result("0")
        store.save_run(first, snapshot={}, scenario={})
        first["value"]["answer"] = 2
        stored = store.get_run(RUN_ID)
        assert stored is not None
        self.assertEqual(stored["value"]["answer"], 1)
        stored["value"]["answer"] = 3
        self.assertEqual(store.get_run(RUN_ID), _result("0"))
        store.save_run(_result("1", "run-1111111111111111"), snapshot={}, scenario={})
        self.assertIsNone(store.get_run(RUN_ID))
        self.assertTrue(store.ready())

    def test_saving_a_computation_again_returns_the_document_that_is_stored(self) -> None:
        store = MemoryRunStore()

        for _ in range(2):
            saved = store.save_run(_result("0"), snapshot={}, scenario={})
            self.assertEqual(saved, _result("0"))
            saved["value"]["answer"] = 2

        self.assertEqual(store.get_run(RUN_ID), _result("0"))

    def test_another_computation_under_a_stored_id_is_refused(self) -> None:
        store = MemoryRunStore()
        store.save_run(_result("0"), snapshot={}, scenario={})

        with self.assertRaises(DCTwinError) as refused:
            store.save_run(_result("1", answer=2), snapshot={}, scenario={})

        self.assertEqual(refused.exception.code, "storage.run_id_collision")
        self.assertEqual(refused.exception.status_code, 500)
        self.assertEqual(store.get_run(RUN_ID), _result("0"))

    def test_version_2_result_is_kept_as_it_is(self) -> None:
        store = MemoryRunStore()
        example = _v2_example()

        self.assertEqual(example["schema_version"], "2.0.0")
        self.assertEqual(store.save_run(example, snapshot={}, scenario={}), example)
        self.assertEqual(store.get_run(example["run_id"]), _v2_example())


class PostgresStatementTests(unittest.TestCase):
    """The rows that the PostgreSQL store sends, read from its statements without a database.

    tests/test_postgres_integration.py saves the same results in a database.
    """

    def rows(self, result: dict[str, Any]) -> dict[str, dict[str, Any]]:
        with mock.patch("dc_twin.storage.create_engine") as create_engine:
            connection = create_engine.return_value.begin.return_value.__enter__.return_value
            connection.execute.return_value.one.return_value = mock.Mock(
                computation_hash=result["computation_hash"], result=dict(result)
            )
            saved = PostgresRunStore("postgresql+psycopg://").save_run(
                result, snapshot=minimal_snapshot_data(), scenario=minimal_scenario_data()
            )
        self.assertEqual(saved, result)
        inserts = [call.args[0] for call in connection.execute.call_args_list[:3]]
        return {
            insert.table.name: insert.compile(dialect=postgresql.dialect()).params
            for insert in inserts
        }

    def assert_rows(self, result: dict[str, Any], snapshot_hash: str, scenario_hash: str) -> None:
        rows = self.rows(result)
        self.assertEqual(list(rows), ["design_snapshots", "scenarios", "simulation_runs"])
        self.assertNotEqual(snapshot_hash, scenario_hash)
        self.assertEqual(rows["design_snapshots"]["content_hash"], snapshot_hash)
        self.assertEqual(rows["scenarios"]["content_hash"], scenario_hash)
        self.assertEqual(rows["scenarios"]["snapshot_hash"], snapshot_hash)
        run = rows["simulation_runs"]
        self.assertEqual(run["snapshot_hash"], snapshot_hash)
        self.assertEqual(run["scenario_hash"], scenario_hash)
        self.assertEqual(run["result_schema_version"], result["schema_version"])
        self.assertEqual(run["engine_version"], result["engine_version"])
        self.assertEqual(run["result"], result)

    def test_version_1_row_has_the_hashes_and_the_version_of_its_result(self) -> None:
        result = minimal_result()

        self.assertEqual(result["schema_version"], "1.0.0")
        self.assert_rows(result, result["snapshot_hash"], result["scenario_hash"])

    def test_version_2_row_has_the_hashes_and_the_version_of_its_result(self) -> None:
        example = _v2_example()
        inputs = example["inputs"]

        self.assertEqual(example["schema_version"], "2.0.0")
        self.assert_rows(example, inputs["snapshot"]["hash"], inputs["scenario"]["hash"])


class TableTests(unittest.TestCase):
    def test_run_row_has_a_result_version_and_the_engine_version_width_of_the_schemas(self) -> None:
        self.assertIn("result_schema_version", simulation_runs.c)
        version = simulation_runs.c["result_schema_version"]
        self.assertEqual(
            (version.type.length, version.nullable, version.server_default), (16, False, None)
        )
        for name in RESULT_SCHEMAS:
            schema = json.loads((ROOT / name).read_text(encoding="utf-8"))
            widest = schema["properties"]["engine_version"]["maxLength"]
            self.assertEqual(simulation_runs.c.engine_version.type.length, widest, name)
            self.assertLessEqual(len(schema["properties"]["schema_version"]["const"]), 16, name)


if __name__ == "__main__":
    unittest.main()
