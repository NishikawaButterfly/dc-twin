from __future__ import annotations

import unittest
from typing import Any

from dc_twin.errors import DCTwinError
from dc_twin.storage import MemoryRunStore

RUN_ID = "run-0000000000000000"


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


if __name__ == "__main__":
    unittest.main()
