from __future__ import annotations

import os
import threading
import time
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from sqlalchemy import create_engine, insert, text

from dc_twin.engine import simulate, verify_replay
from dc_twin.errors import DCTwinError
from dc_twin.reference import ReferenceCatalog
from dc_twin.storage import PostgresRunStore
from dc_twin.tables import design_snapshots
from dc_twin.validation import parse_scenario, parse_snapshot

DATABASE_URL = os.getenv("DC_TWIN_TEST_DATABASE_URL", "")


@unittest.skipUnless(DATABASE_URL, "PostgreSQL integration URL is not configured")
class PostgresStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.store = PostgresRunStore(DATABASE_URL)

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
