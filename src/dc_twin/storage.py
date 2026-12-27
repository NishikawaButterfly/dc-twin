"""Immutable run storage ports and adapters."""

from __future__ import annotations

import threading
from collections.abc import Mapping
from copy import deepcopy
from typing import Any, Protocol

from sqlalchemy import create_engine, select, text
from sqlalchemy.dialects.postgresql import insert

from dc_twin.errors import InvariantError
from dc_twin.results import input_hashes
from dc_twin.tables import design_snapshots, scenarios, simulation_runs


class RunStore(Protocol):
    def save_run(
        self,
        result: Mapping[str, Any],
        *,
        snapshot: Mapping[str, Any],
        scenario: Mapping[str, Any],
    ) -> dict[str, Any]:
        """Keep a result under its run ID, and return the document that is stored there.

        A run ID has 64 bits of the computation hash, so another computation can hold it. Then
        nothing is saved, and storage.run_id_collision is raised.
        """
        ...

    def get_run(self, run_id: str) -> dict[str, Any] | None: ...

    def ready(self) -> bool: ...


def _check_same_computation(run_id: str, stored: object, computation_hash: object) -> None:
    if stored != computation_hash:
        raise InvariantError(
            "storage.run_id_collision",
            f"{run_id} is the ID of another stored computation, {stored}. "
            f"The computation {computation_hash} was not saved.",
            status_code=500,
        )


class MemoryRunStore:
    """Thread-safe bounded adapter for local demo and tests."""

    def __init__(self, *, max_runs: int = 100) -> None:
        self._max_runs = max_runs
        self._runs: dict[str, dict[str, Any]] = {}
        self._lock = threading.Lock()

    def save_run(
        self,
        result: Mapping[str, Any],
        *,
        snapshot: Mapping[str, Any],
        scenario: Mapping[str, Any],
    ) -> dict[str, Any]:
        del snapshot, scenario
        run_id = str(result["run_id"])
        with self._lock:
            stored = self._runs.get(run_id)
            if stored is None:
                if len(self._runs) >= self._max_runs:
                    self._runs.pop(next(iter(self._runs)))
                stored = self._runs[run_id] = deepcopy(dict(result))
            _check_same_computation(run_id, stored["computation_hash"], result["computation_hash"])
            return deepcopy(stored)

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        with self._lock:
            result = self._runs.get(run_id)
            return deepcopy(result) if result is not None else None

    def ready(self) -> bool:
        return True


class PostgresRunStore:
    """SQLAlchemy adapter; migrations must be applied before application startup."""

    def __init__(self, database_url: str) -> None:
        self._engine = create_engine(database_url, pool_pre_ping=True)

    def save_run(
        self,
        result: Mapping[str, Any],
        *,
        snapshot: Mapping[str, Any],
        scenario: Mapping[str, Any],
    ) -> dict[str, Any]:
        snapshot_hash, scenario_hash = input_hashes(result)
        run_id = str(result["run_id"])
        # Each insert waits for a session that is adding the same row, and then leaves that row.
        with self._engine.begin() as connection:
            connection.execute(
                insert(design_snapshots)
                .values(
                    content_hash=snapshot_hash,
                    snapshot_id=str(snapshot["snapshot_id"]),
                    schema_version=str(snapshot["schema_version"]),
                    content=dict(snapshot),
                )
                .on_conflict_do_nothing()
            )
            connection.execute(
                insert(scenarios)
                .values(
                    content_hash=scenario_hash,
                    scenario_id=str(scenario["scenario_id"]),
                    snapshot_hash=snapshot_hash,
                    schema_version=str(scenario["schema_version"]),
                    content=dict(scenario),
                )
                .on_conflict_do_nothing()
            )
            connection.execute(
                insert(simulation_runs)
                .values(
                    run_id=run_id,
                    computation_hash=str(result["computation_hash"]),
                    snapshot_hash=snapshot_hash,
                    scenario_hash=scenario_hash,
                    engine_version=str(result["engine_version"]),
                    result_schema_version=str(result["schema_version"]),
                    result=dict(result),
                )
                .on_conflict_do_nothing()
            )
            stored = connection.execute(
                select(simulation_runs.c.computation_hash, simulation_runs.c.result).where(
                    simulation_runs.c.run_id == run_id
                )
            ).one()
            _check_same_computation(run_id, stored.computation_hash, result["computation_hash"])
        return dict(stored.result)

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as connection:
            result = connection.scalar(
                select(simulation_runs.c.result).where(simulation_runs.c.run_id == run_id)
            )
        return dict(result) if result is not None else None

    def ready(self) -> bool:
        try:
            with self._engine.connect() as connection:
                connection.execute(text("SELECT 1"))
            return True
        except Exception:
            return False
