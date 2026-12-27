from __future__ import annotations

import json
import os
import threading
import time
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from unittest import mock

from alembic import command
from alembic.config import Config
from sqlalchemy import NullPool, column, create_engine, insert, select, table, text
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import DBAPIError

from dc_twin.engine import simulate, verify_replay
from dc_twin.errors import DCTwinError
from dc_twin.reference import ReferenceCatalog
from dc_twin.storage import PostgresRunStore
from dc_twin.tables import design_snapshots, scenarios
from dc_twin.validation import parse_scenario, parse_snapshot
from tests.helpers import ROOT, minimal_scenario_data, minimal_snapshot_data

DATABASE_URL = os.getenv("DC_TWIN_TEST_DATABASE_URL", "")
V2_EXAMPLE = ROOT / "tests/fixtures/result-v2/minimal.result.json"
# The revision before the one that records the version of a result.
BEFORE_RESULT_VERSIONS = "20260801_0001"


def migrate(direction: str, revision: str) -> None:
    """Run alembic upgrade or alembic downgrade on the test database."""
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "migrations"))
    with mock.patch.dict(os.environ, {"DC_TWIN_DATABASE_URL": DATABASE_URL}):
        getattr(command, direction)(config, revision)


@unittest.skipUnless(DATABASE_URL, "PostgreSQL integration URL is not configured")
class PostgresStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.store = PostgresRunStore(DATABASE_URL)
        self.engine = create_engine(DATABASE_URL, poolclass=NullPool)

    def new_run(self) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
        """Run a reference scenario on a design that the database has not seen."""
        catalog = ReferenceCatalog.load()
        reference = catalog.scenarios["REF-DC-2N-001"]
        design = catalog.snapshot_for(reference.scenario).raw | {
            "design_revision": uuid.uuid4().hex
        }
        snapshot = parse_snapshot(design)
        result = simulate(snapshot, parse_scenario(reference.raw, snapshot))
        return result, {"snapshot": design, "scenario": reference.raw}

    def test_immutable_idempotent_run_round_trip(self) -> None:
        result, inputs = self.new_run()
        for _ in range(2):
            self.assertEqual(self.store.save_run(result, **inputs), result)
        self.assertEqual(self.store.get_run(result["run_id"]), result)
        self.assertTrue(self.store.ready())

    def test_stored_run_is_reproduced(self) -> None:
        result, inputs = self.new_run()
        stored = self.store.save_run(result, **inputs)

        snapshot = parse_snapshot(inputs["snapshot"])
        scenario = parse_scenario(inputs["scenario"], snapshot)
        self.assertEqual(verify_replay(snapshot, scenario, stored)["verdict"], "reproduced")

    def test_another_computation_under_a_stored_id_is_refused(self) -> None:
        result, inputs = self.new_run()
        self.store.save_run(result, **inputs)

        with self.assertRaises(DCTwinError) as refused:
            self.store.save_run(result | {"computation_hash": uuid.uuid4().hex * 2}, **inputs)

        self.assertEqual(refused.exception.code, "storage.run_id_collision")
        self.assertEqual(self.store.get_run(result["run_id"]), result)

    def test_run_is_saved_while_another_one_saves_the_same_design(self) -> None:
        result, inputs = self.new_run()
        design = inputs["snapshot"]
        engine = create_engine(DATABASE_URL)
        with ThreadPoolExecutor(1) as pool, engine.connect() as other:
            with other.begin():
                other.execute(
                    insert(design_snapshots).values(
                        content_hash=result["snapshot_hash"],
                        snapshot_id=design["snapshot_id"],
                        schema_version=design["schema_version"],
                        content=design,
                    )
                )
                saved = pool.submit(self.store.save_run, result, **inputs)
                self.wait_for_a_lock(engine)
            self.assertEqual(saved.result(timeout=30), result)
        engine.dispose()

    def test_new_run_is_saved_by_eight_sessions_at_once(self) -> None:
        result, inputs = self.new_run()
        together = threading.Barrier(8, timeout=30)

        def save(_: int) -> bool:
            together.wait()
            return self.store.save_run(result, **inputs) == result

        with ThreadPoolExecutor(8) as pool:
            self.assertEqual(list(pool.map(save, range(8))), [True] * 8)
        self.assertEqual(self.store.get_run(result["run_id"]), result)

    def test_row_records_the_version_of_its_result(self) -> None:
        result, inputs = self.new_run()
        self.store.save_run(result, **inputs)
        example = self.save_v2_example()

        self.assertEqual(self.column("result_schema_version", result["run_id"]), "1.0.0")
        self.assertEqual(self.column("result_schema_version", example["run_id"]), "2.0.0")

    def test_version_2_example_goes_in_and_comes_back_verbatim(self) -> None:
        example = self.save_v2_example()
        run_id, inputs = example["run_id"], example["inputs"]

        self.assertEqual(self.store.get_run(run_id), example)
        self.assertEqual(self.column("snapshot_hash", run_id), inputs["snapshot"]["hash"])
        self.assertEqual(self.column("scenario_hash", run_id), inputs["scenario"]["hash"])
        self.assertEqual(self.column("engine_version", run_id), example["engine_version"])
        self.assertEqual(self.save_v2_example(), example)

    def test_row_written_before_the_result_versions_reads_back_after_the_upgrade(self) -> None:
        result, inputs = self.new_run()
        design, scenario = inputs["snapshot"], inputs["scenario"]
        names = ("run_id", "computation_hash", "snapshot_hash", "scenario_hash", "engine_version")
        self.addCleanup(migrate, "upgrade", "head")

        migrate("downgrade", BEFORE_RESULT_VERSIONS)
        self.assertEqual(self.run_columns(), {"engine_version": (16, "NO", None)})
        with self.engine.begin() as connection:
            connection.execute(
                insert(design_snapshots).values(
                    content_hash=result["snapshot_hash"],
                    snapshot_id=design["snapshot_id"],
                    schema_version=design["schema_version"],
                    content=design,
                )
            )
            # Each run of this class has the same scenario, so the row can be there already.
            connection.execute(
                postgresql.insert(scenarios)
                .values(
                    content_hash=result["scenario_hash"],
                    scenario_id=scenario["scenario_id"],
                    snapshot_hash=result["snapshot_hash"],
                    schema_version=scenario["schema_version"],
                    content=scenario,
                )
                .on_conflict_do_nothing()
            )
            connection.execute(
                text(
                    "INSERT INTO simulation_runs (run_id, computation_hash, snapshot_hash, "
                    "scenario_hash, engine_version, result) VALUES (:run_id, :computation_hash, "
                    ":snapshot_hash, :scenario_hash, :engine_version, CAST(:result AS jsonb))"
                ),
                {name: result[name] for name in names} | {"result": json.dumps(result)},
            )
        migrate("upgrade", "head")

        self.assertEqual(
            self.run_columns(),
            {"engine_version": (64, "NO", None), "result_schema_version": (16, "NO", None)},
        )
        self.assertEqual(self.column("result_schema_version", result["run_id"]), "1.0.0")
        self.assertEqual(self.store.get_run(result["run_id"]), result)
        self.assertEqual(self.store.save_run(result, **inputs), result)

    def test_downgrade_refuses_while_a_row_holds_a_version_2_result(self) -> None:
        self.save_v2_example()

        self.assert_downgrade_refused("a result that is not version 1.0.0")

    def test_downgrade_refuses_while_a_row_holds_a_long_engine_version(self) -> None:
        result, inputs = self.new_run()
        result["engine_version"] += ".build.20270101"
        self.assertGreater(len(result["engine_version"]), 16)
        self.addCleanup(self.forget, result["run_id"])
        self.assertEqual(self.store.save_run(result, **inputs), result)

        self.assert_downgrade_refused("an engine version of more than 16 characters")

    def assert_downgrade_refused(self, reason: str) -> None:
        """Try the downgrade, and check that it says why it stops and changes nothing."""
        before = (self.revision(), self.run_columns())
        self.addCleanup(migrate, "upgrade", "head")

        with self.assertRaises(DBAPIError) as refused:
            migrate("downgrade", BEFORE_RESULT_VERSIONS)

        self.assertIn(reason, refused.exception.orig.diag.message_primary)
        self.assertEqual((self.revision(), self.run_columns()), before)

    def save_v2_example(self) -> dict[str, Any]:
        """Save the version 2 example, and delete it after the test.

        The downgrade refuses while the row is there, and CI downgrades after these tests.
        """
        example: dict[str, Any] = json.loads(V2_EXAMPLE.read_text(encoding="utf-8"))
        self.addCleanup(self.forget, example["run_id"])
        stored = self.store.save_run(
            example, snapshot=minimal_snapshot_data(), scenario=minimal_scenario_data()
        )
        self.assertEqual(stored, example)
        return example

    def forget(self, run_id: str) -> None:
        with self.engine.begin() as connection:
            connection.execute(
                text("DELETE FROM simulation_runs WHERE run_id = :run_id"), {"run_id": run_id}
            )

    def column(self, name: str, run_id: str) -> Any:
        """What the row of a run has in a column."""
        with self.engine.connect() as connection:
            return connection.scalar(
                select(column(name))
                .select_from(table("simulation_runs"))
                .where(column("run_id") == run_id)
            )

    def revision(self) -> Any:
        with self.engine.connect() as connection:
            return connection.scalar(text("SELECT version_num FROM alembic_version"))

    def run_columns(self) -> dict[str, tuple[Any, ...]]:
        """The width, the nullability and the default of the columns that the migration changes."""
        columns = text(
            "SELECT column_name, character_maximum_length, is_nullable, column_default "
            "FROM information_schema.columns WHERE table_schema = current_schema() "
            "AND table_name = 'simulation_runs' "
            "AND column_name IN ('engine_version', 'result_schema_version')"
        )
        with self.engine.connect() as connection:
            return {row[0]: tuple(row[1:]) for row in connection.execute(columns)}

    def wait_for_a_lock(self, engine: Any) -> None:
        """Wait until a session of the database waits for another one."""
        waiting = text("SELECT count(*) FROM pg_stat_activity WHERE wait_event_type = 'Lock'")
        for _ in range(100):
            with engine.connect() as connection:
                if connection.scalar(waiting):
                    return
            time.sleep(0.1)


if __name__ == "__main__":
    unittest.main()
