"""Deterministic event engine with exact integer energy accounting."""

from __future__ import annotations

from collections import deque
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from dc_twin.canonical import sha256_json
from dc_twin.capacity import CapacityFlowSummary, initial_state, solve_capacity, stored_split_ranges
from dc_twin.errors import ContractError, InvariantError, TopologyError
from dc_twin.models import (
    Availability,
    ComponentKind,
    Event,
    EventKind,
    RuntimeState,
    Scenario,
    Snapshot,
)
from dc_twin.telemetry import build_telemetry
from dc_twin.validation import MAX_TRANSITIONS
from dc_twin.version import ENGINE_VERSION

# A run enters its first solved state from a nominal fully served baseline, so a scenario
# that is already short at time zero raises the same alarm as one that becomes short later.
_NOMINAL_UNSERVED_W = 0
# The most event references that result schema v1 allows in one explanation.
_MAX_EVENT_REFS = 1_000
# The summary of the end of a study names this many UPS units, so that it stays below the 2,000
# characters that the schema allows. input_refs has the figures of every unit.
_NAMED_UNITS = 8


@dataclass(slots=True)
class _Accumulator:
    demanded_energy_mj: int = 0
    served_energy_mj: int = 0
    unserved_energy_mj: int = 0
    interruption_duration_ms: int = 0
    interruption_count: int = 0
    peak_demand_w: int = 0
    peak_served_w: int = 0
    minimum_served_w: int | None = None
    peak_stranded_capacity_w: int = 0
    previous_unserved: bool = False
    redundancy_states: list[str] = field(default_factory=list)

    def add_segment(self, summary: CapacityFlowSummary, duration_ms: int) -> None:
        self.demanded_energy_mj += summary.demand_w * duration_ms
        self.served_energy_mj += summary.served_w * duration_ms
        self.unserved_energy_mj += summary.unserved_w * duration_ms
        is_unserved = summary.unserved_w > 0
        if is_unserved:
            self.interruption_duration_ms += duration_ms
            if not self.previous_unserved:
                self.interruption_count += 1
        self.previous_unserved = is_unserved
        self.peak_demand_w = max(self.peak_demand_w, summary.demand_w)
        self.peak_served_w = max(self.peak_served_w, summary.served_w)
        if summary.demand_w > 0:
            self.minimum_served_w = (
                summary.served_w
                if self.minimum_served_w is None
                else min(self.minimum_served_w, summary.served_w)
            )
        self.peak_stranded_capacity_w = max(
            self.peak_stranded_capacity_w, summary.stranded_capacity_w
        )
        self.redundancy_states.append(summary.redundancy_state)


class _AlarmLedger:
    def __init__(self) -> None:
        self.alarms: list[dict[str, Any]] = []
        self.active: dict[str, str] = {}

    def raise_alarm(
        self,
        *,
        time_ms: int,
        severity: str,
        code: str,
        message: str,
        component_id: str | None,
        causal_event_id: str,
        active_key: str | None = None,
    ) -> str:
        key = active_key or f"{code}:{component_id or 'system'}"
        existing = self.active.get(key)
        if existing is not None:
            return existing
        alarm_id = f"alarm-{len(self.alarms) + 1:04d}-{code.lower().replace('_', '-')}"
        self.alarms.append(
            {
                "id": alarm_id,
                "time_ms": time_ms,
                "severity": severity,
                "code": code,
                "message": message,
                "component_id": component_id,
                "causal_event_id": causal_event_id,
            }
        )
        self.active[key] = alarm_id
        return alarm_id

    def clear(self, key: str) -> list[str]:
        alarm_id = self.active.pop(key, None)
        return [alarm_id] if alarm_id is not None else []


@dataclass(frozen=True, slots=True)
class _StoredEnergy:
    """What a UPS holds at the end of a study, and the power that its battery supplies there."""

    ups_id: str
    energy_mj: int
    in_service: bool
    battery_w: int

    @property
    def needs_attention(self) -> bool:
        return self.energy_mj == 0 or not self.in_service or self.battery_w > 0

    def figures(self) -> str:
        """Write the unit in the fixed form that docs/MODEL_SPECIFICATION.md gives."""

        remaining = f" remaining_ms={self.energy_mj // self.battery_w}" if self.battery_w else ""
        return (
            f"component:{self.ups_id} energy_mj={self.energy_mj} "
            f"in_service={'true' if self.in_service else 'false'} "
            f"battery_w={self.battery_w}{remaining}"
        )

    def sentence(self) -> str:
        if not self.in_service:
            stored = (
                f"cannot use the {self.energy_mj} mJ that it holds"
                if self.energy_mj
                else "has no stored energy left"
            )
            return f"{self.ups_id} is out of service and {stored}."
        if not self.energy_mj:
            return f"{self.ups_id} has no stored energy left."
        if self.battery_w:
            return (
                f"{self.ups_id} holds {self.energy_mj} mJ and supplies {self.battery_w} W from its "
                f"battery, which lasts {self.energy_mj // self.battery_w} ms at that power."
            )
        return f"{self.ups_id} holds {self.energy_mj} mJ."


def _end_summary(time_ms: int, left: CapacityFlowSummary, units: Sequence[_StoredEnergy]) -> str:
    """Say the figures of the end of a study in sentences for a person."""

    if left.unserved_w:
        service = (
            f"would not serve {left.unserved_w} W of {left.demand_w} W. "
            "The metrics stop at this time and do not count it."
        )
    elif left.demand_w:
        service = f"serves the whole demand of {left.demand_w} W."
    else:
        service = "has no demand."
    sentences = [f"At {time_ms} ms, the end of the study, the state that it leaves {service}"]
    # The units that need attention come first, each group in the order of the IDs.
    ordered = sorted(units, key=lambda unit: not unit.needs_attention)
    sentences += [unit.sentence() for unit in ordered[:_NAMED_UNITS]]
    others = len(units) - _NAMED_UNITS
    if others > 0:
        noun = "UPS unit is" if others == 1 else "UPS units are"
        sentences.append(f"{others} more {noun} in input_refs.")
    if not units:
        sentences.append("The design has no UPS.")
    return " ".join(sentences)


class _Run:
    """The state of a run at one instant, and the transitions that led to it.

    The transitions of an instant have an order, which decides the state that they leave, but no
    time passes between them. So service is judged once, on the state after the last of them, and
    for the step that starts there. At the end of the study no step starts.
    """

    def __init__(self, snapshot: Snapshot, first_events: Sequence[Event]) -> None:
        self.snapshot = snapshot
        self.alarms = _AlarmLedger()
        self.state = initial_state(snapshot)
        self.transitions: list[dict[str, Any]] = []
        self.sequence = 0
        self.current_time = 0
        self.causes: list[str] = []
        self.split_explanation: dict[str, Any] | None = None
        self._record(
            event_id="system.initialized",
            event_kind="system_initialization",
            target_id=None,
            before_state_hash=_state_hash(self.state),
            raised=[],
            cleared=[],
        )
        for event in first_events:
            self._apply_external(event)
        _validate_runtime_switching(snapshot, self.state)
        self.summary = self._judge_service(before_unserved_w=_NOMINAL_UNSERVED_W)

    def _record(
        self,
        *,
        event_id: str,
        event_kind: str,
        target_id: str | None,
        before_state_hash: str,
        raised: list[str],
        cleared: list[str],
    ) -> None:
        self.transitions.append(
            {
                "sequence": self.sequence,
                "time_ms": self.current_time,
                "event_id": event_id,
                "event_kind": event_kind,
                "target_id": target_id,
                "before_state_hash": before_state_hash,
                "after_state_hash": _state_hash(self.state),
                "alarms_raised": raised,
                "alarms_cleared": cleared,
            }
        )
        self.causes.append(event_id)
        self.sequence += 1
        _check_transition_limit(self.sequence)

    def settle(self, events: Sequence[Event], *, step_follows: bool) -> None:
        """Apply the battery milestones and then the events of this instant.

        Service is judged when a step follows. Without one the service alarm stays as it is.
        """

        milestones = _battery_milestones(self.snapshot, self.state, self.summary)
        if not milestones and not events:
            return
        self.causes = []
        for kind, component_id in milestones:
            self._apply_internal(kind, component_id)
        for event in events:
            self._apply_external(event)
        _validate_runtime_switching(self.snapshot, self.state)
        if step_follows:
            self.summary = self._judge_service(before_unserved_w=self.summary.unserved_w)

    def _apply_external(self, event: Event) -> None:
        before_hash = _state_hash(self.state)
        raised, cleared = _apply_event(self.state, event, self.alarms)
        self._record(
            event_id=event.id,
            event_kind=event.kind.value,
            target_id=event.component_id,
            before_state_hash=before_hash,
            raised=raised,
            cleared=cleared,
        )

    def _apply_internal(self, kind: str, component_id: str) -> None:
        before_hash = _state_hash(self.state)
        event_id = f"system.{kind}.{component_id}.{self.current_time}"
        raised = [self._raise_internal_alarm(kind, component_id, event_id)]
        self._record(
            event_id=event_id,
            event_kind=kind,
            target_id=component_id,
            before_state_hash=before_hash,
            raised=raised,
            cleared=[],
        )

    def _judge_service(self, *, before_unserved_w: int) -> CapacityFlowSummary:
        """Solve the state that an instant leaves. Its last transition gets the service alarm."""

        summary = solve_capacity(self.snapshot, self.state)
        last = self.transitions[-1]
        raised, cleared = _service_alarms(
            self.alarms,
            time_ms=self.current_time,
            event_id=last["event_id"],
            before_unserved_w=before_unserved_w,
            after_unserved_w=summary.unserved_w,
        )
        last["alarms_raised"] += raised
        last["alarms_cleared"] += cleared
        return summary

    def note_stored_split(self) -> None:
        """Keep the ranges of the first interval in which UPS units can share their supply."""

        if self.split_explanation is not None or self.summary.stored_split_unique:
            return
        ranges = stored_split_ranges(self.snapshot, self.state)
        self.split_explanation = {
            "formula": (
                "min_w = stored supply - what the other UPS units can supply together; "
                "max_w = what this UPS can supply alone"
            ),
            "input_refs": [
                f"component:{ups_id} min_w={least} max_w={most}"
                for ups_id, (least, most) in ranges.items()
            ],
            "event_refs": list(self.causes),
            "summary": (
                f"From {self.current_time} ms on, the power of {len(ranges)} UPS units can be "
                "split in more than one way, and their IDs decide the split. With other IDs a "
                "battery can last for another time, and a load can receive other energy after that."
            ),
        }

    def explain_end(self) -> dict[str, Any]:
        """Say what the state after the last transition of the study serves, and what is stored.

        The state is solved for these figures alone: nothing else in the result has them.
        """

        left = solve_capacity(self.snapshot, self.state)
        battery_w = {ups_id: power_w for ups_id, power_w, _ in _discharging(self.snapshot, left)}
        units = [
            _StoredEnergy(
                ups_id, energy_mj, self.state.in_service(ups_id), battery_w.get(ups_id, 0)
            )
            for ups_id, energy_mj in sorted(self.state.battery_energy_mj.items())
        ]
        transitions = [
            item["event_id"] for item in self.transitions if item["time_ms"] == self.current_time
        ]
        return {
            "formula": (
                "state after the last transition at horizon_ms, where no step starts and no "
                "metric counts; remaining_ms = floor(energy_mj / battery_w)"
            ),
            "input_refs": [
                f"end_of_study time_ms={self.current_time} demand_w={left.demand_w} "
                f"served_w={left.served_w} unserved_w={left.unserved_w} "
                f"transitions={len(transitions)} ups_units={len(units)}",
                *(unit.figures() for unit in units),
            ],
            # An event can have the ID that the engine gives to a milestone.
            "event_refs": list(dict.fromkeys(transitions))[:_MAX_EVENT_REFS],
            "summary": _end_summary(self.current_time, left, units),
        }

    def _raise_internal_alarm(self, kind: str, component_id: str, event_id: str) -> str:
        if kind == "ups_low_energy":
            self.state.low_energy_alarm_raised.add(component_id)
            return self.alarms.raise_alarm(
                time_ms=self.current_time,
                severity="warning",
                code="ups_low_energy",
                message=f"{component_id} reached its modeled low-energy threshold.",
                component_id=component_id,
                causal_event_id=event_id,
            )
        if kind == "ups_depleted":
            if self.state.battery_energy_mj[component_id] != 0:
                raise InvariantError(
                    "engine.depletion_timing",
                    f"{component_id} depletion did not occur at zero energy.",
                )
            self.state.depletion_alarm_raised.add(component_id)
            return self.alarms.raise_alarm(
                time_ms=self.current_time,
                severity="critical",
                code="ups_energy_depleted",
                message=f"{component_id} exhausted its modeled usable battery energy.",
                component_id=component_id,
                causal_event_id=event_id,
            )
        raise InvariantError("engine.internal_event", f"Unknown internal transition {kind}.")


def simulate(snapshot: Snapshot, scenario: Scenario) -> dict[str, Any]:
    """Run one bounded deterministic scenario and return an immutable result envelope."""

    if scenario.snapshot_id != snapshot.snapshot_id:
        raise ContractError(
            "scenario.snapshot_mismatch", "Scenario and snapshot identifiers differ."
        )
    pending = deque(scenario.events)
    run = _Run(snapshot, _take_events(pending, 0))
    timeline: list[dict[str, Any]] = []
    accumulator = _Accumulator()

    while run.current_time < scenario.horizon_ms:
        boundary = min(
            pending[0].time_ms if pending else scenario.horizon_ms,
            _next_battery_milestone(snapshot, run.state, run.summary, run.current_time)
            or scenario.horizon_ms,
            ((run.current_time // scenario.resolution_ms) + 1) * scenario.resolution_ms,
            scenario.horizon_ms,
        )
        if boundary <= run.current_time:
            raise InvariantError("engine.time_regression", "Simulation time did not advance.")
        duration_ms = boundary - run.current_time
        run.note_stored_split()
        _integrate_batteries(run.state, run.summary, duration_ms)
        accumulator.add_segment(run.summary, duration_ms)
        timeline.append(
            _segment(
                start_ms=run.current_time,
                end_ms=boundary,
                summary=run.summary,
                state=run.state,
                causal_event_ids=run.causes,
            )
        )
        run.current_time = boundary
        run.settle(_take_events(pending, boundary), step_follows=boundary < scenario.horizon_ms)

    if pending:
        raise InvariantError("engine.unconsumed_events", "Not every validated event was consumed.")
    _assert_energy_balance(accumulator)
    metrics = _build_metrics(accumulator)
    explanations = _build_explanations(snapshot, scenario, metrics)
    if run.split_explanation is not None:
        run.split_explanation["input_refs"][:0] = explanations["unserved_energy_mj"]["input_refs"]
        explanations["stored_split_not_unique"] = run.split_explanation
    end_of_study = run.explain_end()
    end_of_study["input_refs"][:0] = explanations["unserved_energy_mj"]["input_refs"]
    explanations["end_of_study"] = end_of_study
    semantic_result: dict[str, Any] = {
        "schema_id": "dc-twin.simulation-result",
        "schema_version": "1.0.0",
        "engine_version": ENGINE_VERSION,
        "snapshot_hash": snapshot.source_hash,
        "scenario_hash": scenario.source_hash,
        "scenario": {
            "scenario_id": scenario.scenario_id,
            "label": scenario.label,
            "horizon_ms": scenario.horizon_ms,
        },
        "metrics": metrics,
        "timeline": timeline,
        "transitions": run.transitions,
        "alarms": run.alarms.alarms,
        "explanations": explanations,
    }
    telemetry = build_telemetry(snapshot, timeline)
    semantic_result["telemetry"] = telemetry
    return _identified(semantic_result)


def _identified(semantic_result: Mapping[str, Any]) -> dict[str, Any]:
    """Put the computation hash, and the run ID that it gives, before the rest of a result."""

    computation_hash = sha256_json(semantic_result)
    return {
        "run_id": f"run-{computation_hash[:16]}",
        "computation_hash": computation_hash,
        **semantic_result,
    }


def _without(result: Mapping[str, Any], *names: str) -> dict[str, Any]:
    return {name: value for name, value in result.items() if name not in names}


def verify_replay(
    snapshot: Snapshot, scenario: Scenario, stored: Mapping[str, Any]
) -> dict[str, Any]:
    """Run a stored result again, and say whether it is reproduced or why it is not.

    The first of these verdicts that applies is given:

    - integrity_failure: the stored result is not the one that its hash and run ID were made from;
    - inputs_changed: the design or the scenario is not the one of the stored result;
    - engine_version_differs: another version of the engine wrote it;
    - determinism_defect: the same engine gave another result for the same inputs;
    - reproduced.
    """

    replay = simulate(snapshot, scenario)
    differences = {
        name: {"expected": stored.get(name), "actual": replay[name]}
        for name in ("snapshot_hash", "scenario_hash", "engine_version")
        if stored.get(name) != replay[name]
    }
    if stored != _identified(_without(stored, "run_id", "computation_hash")):
        verdict = "integrity_failure"
    elif "snapshot_hash" in differences or "scenario_hash" in differences:
        verdict = "inputs_changed"
    elif differences:
        verdict = "engine_version_differs"
    elif stored["computation_hash"] != replay["computation_hash"]:
        verdict = "determinism_defect"
    else:
        verdict = "reproduced"
    content, replayed_content = (
        sha256_json(_without(result, "run_id", "computation_hash", "engine_version"))
        for result in (stored, replay)
    )
    return {
        "verdict": verdict,
        "matches": verdict == "reproduced",
        "content_identical": content == replayed_content,
        "differences": differences,
        "expected_computation_hash": stored["computation_hash"],
        "actual_computation_hash": replay["computation_hash"],
        "replay_run_id": replay["run_id"],
    }


_STATUS_EVENT_KINDS = frozenset(
    {
        EventKind.COMPONENT_FAILURE,
        EventKind.COMPONENT_RESTORE,
        EventKind.MAINTENANCE_START,
        EventKind.MAINTENANCE_END,
    }
)


def _apply_event(
    state: RuntimeState,
    event: Event,
    alarms: _AlarmLedger,
) -> tuple[list[str], list[str]]:
    raised: list[str] = []
    cleared: list[str] = []
    component_id = event.component_id
    if event.kind is EventKind.ATOMIC_TRANSFER:
        for connection_id in event.open_connection_ids:
            state.connection_closed[connection_id] = False
        for connection_id in event.close_connection_ids:
            state.connection_closed[connection_id] = True
        return raised, cleared
    if component_id is None:
        raise InvariantError("engine.event_target", f"{event.id} has no target.")
    if event.kind in _STATUS_EVENT_KINDS:
        return _apply_status_event(state, event, alarms, component_id)
    if event.kind is EventKind.GENERATOR_RUNNING:
        # Validation lets a generator start after a failed start, not in another failure.
        state.out_of_service[component_id].discard(Availability.FAILED)
        state.generator_running.add(component_id)
        cleared.extend(alarms.clear(f"generator_start_failed:{component_id}"))
    elif event.kind is EventKind.GENERATOR_START_FAILURE:
        state.out_of_service[component_id].add(Availability.FAILED)
        state.generator_running.discard(component_id)
        raised.append(
            alarms.raise_alarm(
                time_ms=event.time_ms,
                severity="critical",
                code="generator_start_failed",
                message=f"{component_id} failed its modeled start sequence.",
                component_id=component_id,
                causal_event_id=event.id,
            )
        )
    elif event.kind is EventKind.LOAD_STEP:
        if event.demand_w is None:
            raise InvariantError("engine.load_step", f"{event.id} has no demand value.")
        state.demand_w[component_id] = event.demand_w
    else:
        raise InvariantError("engine.event_kind", f"Unsupported event kind {event.kind}.")
    return raised, cleared


def _apply_status_event(
    state: RuntimeState,
    event: Event,
    alarms: _AlarmLedger,
    component_id: str,
) -> tuple[list[str], list[str]]:
    """Begin or end the failure or the maintenance of a component, and leave the other as it is."""

    raised: list[str] = []
    cleared: list[str] = []
    reasons = state.out_of_service[component_id]
    if event.kind is EventKind.COMPONENT_FAILURE:
        reasons.add(Availability.FAILED)
        raised.append(
            alarms.raise_alarm(
                time_ms=event.time_ms,
                severity="critical",
                code="component_failed",
                message=f"{component_id} entered the modeled failed state.",
                component_id=component_id,
                causal_event_id=event.id,
            )
        )
    elif event.kind is EventKind.COMPONENT_RESTORE:
        reasons.discard(Availability.FAILED)
        cleared.extend(alarms.clear(f"component_failed:{component_id}"))
        cleared.extend(alarms.clear(f"generator_start_failed:{component_id}"))
    elif event.kind is EventKind.MAINTENANCE_START:
        reasons.add(Availability.MAINTENANCE)
        raised.append(
            alarms.raise_alarm(
                time_ms=event.time_ms,
                severity="info",
                code="maintenance_active",
                message=f"{component_id} entered planned maintenance.",
                component_id=component_id,
                causal_event_id=event.id,
            )
        )
    elif event.kind is EventKind.MAINTENANCE_END:
        reasons.discard(Availability.MAINTENANCE)
        cleared.extend(alarms.clear(f"maintenance_active:{component_id}"))
    if reasons:
        state.generator_running.discard(component_id)
    return raised, cleared


def _take_events(pending: deque[Event], time_ms: int) -> list[Event]:
    """Take the events of one time from the front of those that are still to come."""

    events = []
    while pending and pending[0].time_ms == time_ms:
        events.append(pending.popleft())
    return events


def _validate_runtime_switching(snapshot: Snapshot, state: RuntimeState) -> None:
    incoming: dict[str, list[str]] = {}
    for connection in snapshot.connections:
        incoming.setdefault(connection.to_component, []).append(connection.id)
    for component in snapshot.components:
        if component.kind not in {ComponentKind.ATS, ComponentKind.STS}:
            continue
        closed_inputs = [
            connection_id
            for connection_id in incoming.get(component.id, [])
            if state.connection_closed[connection_id]
        ]
        if len(closed_inputs) > 1:
            raise TopologyError(
                "topology.parallel_sources",
                f"Runtime transfer would parallel inputs at {component.id}: "
                f"{', '.join(closed_inputs)}.",
            )


def _service_alarms(
    alarms: _AlarmLedger,
    *,
    time_ms: int,
    event_id: str,
    before_unserved_w: int,
    after_unserved_w: int,
) -> tuple[list[str], list[str]]:
    raised: list[str] = []
    cleared: list[str] = []
    if before_unserved_w == 0 and after_unserved_w > 0:
        raised.append(
            alarms.raise_alarm(
                time_ms=time_ms,
                severity="critical",
                code="load_unserved",
                message=f"Modeled unserved load increased to {after_unserved_w} W.",
                component_id=None,
                causal_event_id=event_id,
                active_key="load_unserved:system",
            )
        )
    elif before_unserved_w > 0 and after_unserved_w == 0:
        cleared.extend(alarms.clear("load_unserved:system"))
    return raised, cleared


def _battery_milestones(
    snapshot: Snapshot, state: RuntimeState, summary: CapacityFlowSummary
) -> list[tuple[str, str]]:
    """Name what the batteries that have supplied until now reach at this instant."""

    low = []
    depleted = []
    for ups_id, _power_w, threshold_mj in _discharging(snapshot, summary):
        energy_mj = state.battery_energy_mj[ups_id]
        if energy_mj <= threshold_mj and ups_id not in state.low_energy_alarm_raised:
            low.append(("ups_low_energy", ups_id))
        if energy_mj == 0:
            depleted.append(("ups_depleted", ups_id))
    return [*low, *depleted]


def _next_battery_milestone(
    snapshot: Snapshot, state: RuntimeState, summary: CapacityFlowSummary, current_time: int
) -> int | None:
    """Give the next time at which a battery reaches its threshold or is empty."""

    times = []
    for ups_id, power_w, threshold_mj in _discharging(snapshot, summary):
        energy_mj = state.battery_energy_mj[ups_id]
        if energy_mj > threshold_mj:
            duration_ms = _exact_duration(
                energy_mj - threshold_mj, power_w, ups_id, "low-energy threshold"
            )
        else:
            duration_ms = _exact_duration(energy_mj, power_w, ups_id, "depletion")
        times.append(current_time + duration_ms)
    return min(times, default=None)


def _discharging(
    snapshot: Snapshot, summary: CapacityFlowSummary
) -> Iterator[tuple[str, int, int]]:
    """Give the ID, the power and the low-energy threshold of each battery that supplies."""

    for ups_id in summary.battery_source_ids:
        power_w = summary.source_power_w.get(ups_id, 0)
        if power_w > 0:
            component = snapshot.component_by_id[ups_id]
            usable_mj = component.usable_energy_mj or 0
            yield ups_id, power_w, usable_mj * (component.low_energy_threshold_pct or 0) // 100


def _exact_duration(energy_mj: int, power_w: int, component_id: str, label: str) -> int:
    if energy_mj < 0 or power_w <= 0:
        raise InvariantError("engine.energy_state", f"Invalid energy state for {component_id}.")
    duration_ms, remainder = divmod(energy_mj, power_w)
    if remainder:
        raise ContractError(
            "scenario.temporal_precision",
            f"{component_id} reaches {label} between millisecond boundaries; "
            "v1 requires exact ms-grid milestones.",
        )
    return duration_ms


def _integrate_batteries(
    state: RuntimeState, summary: CapacityFlowSummary, duration_ms: int
) -> None:
    for ups_id in summary.battery_source_ids:
        discharge_mj = summary.source_power_w.get(ups_id, 0) * duration_ms
        if discharge_mj > state.battery_energy_mj[ups_id]:
            raise InvariantError("engine.energy_overdraw", f"Battery overdraw for {ups_id}.")
        state.battery_energy_mj[ups_id] -= discharge_mj


def _segment(
    *,
    start_ms: int,
    end_ms: int,
    summary: CapacityFlowSummary,
    state: RuntimeState,
    causal_event_ids: list[str],
) -> dict[str, Any]:
    return {
        "start_ms": start_ms,
        "end_ms": end_ms,
        "demand_w": summary.demand_w,
        "served_w": summary.served_w,
        "unserved_w": summary.unserved_w,
        "stranded_capacity_w": summary.stranded_capacity_w,
        "redundancy_state": summary.redundancy_state,
        "battery_energy_mj": dict(sorted(state.battery_energy_mj.items())),
        "source_power_w": summary.source_power_w,
        "load_service_w": summary.load_service_w,
        "connection_flow_w": summary.connection_flow_w,
        "state_hash": _state_hash(state),
        "causal_event_ids": list(causal_event_ids),
    }


def _state_hash(state: RuntimeState) -> str:
    return sha256_json(state.canonical())


def _build_metrics(accumulator: _Accumulator) -> dict[str, Any]:
    demanded = accumulator.demanded_energy_mj
    served = accumulator.served_energy_mj
    service_ratio_ppm = (
        1_000_000 if demanded == 0 else (served * 1_000_000 + demanded // 2) // demanded
    )
    severity = {
        "no_path": 0,
        "partial_service": 1,
        "battery_backed": 2,
        "single_path": 3,
        "supported": 4,
        "two_n": 5,
        "no_demand": 6,
    }
    observed = accumulator.redundancy_states or ["no_demand"]
    modeled_state = min(observed, key=lambda item: severity[item])
    return {
        "demanded_energy_mj": demanded,
        "served_energy_mj": served,
        "unserved_energy_mj": accumulator.unserved_energy_mj,
        "service_ratio_ppm": service_ratio_ppm,
        "interruption_duration_ms": accumulator.interruption_duration_ms,
        "interruption_count": accumulator.interruption_count,
        "peak_demand_w": accumulator.peak_demand_w,
        "peak_served_w": accumulator.peak_served_w,
        "minimum_served_w": accumulator.minimum_served_w or 0,
        "peak_stranded_capacity_w": accumulator.peak_stranded_capacity_w,
        "modeled_redundancy_state": modeled_state,
    }


def _build_explanations(
    snapshot: Snapshot, scenario: Scenario, metrics: dict[str, Any]
) -> dict[str, dict[str, Any]]:
    event_refs = [event.id for event in scenario.events]
    common_inputs = [
        f"snapshot:{snapshot.snapshot_id}",
        f"scenario:{scenario.scenario_id}",
    ]
    return {
        "unserved_energy_mj": {
            "formula": "sum(unserved_w * segment_duration_ms)",
            "input_refs": common_inputs,
            "event_refs": event_refs,
            "summary": f"Integrated {metrics['unserved_energy_mj']} mJ of unmet modeled demand.",
        },
        "service_ratio_ppm": {
            "formula": "round_half_up(served_energy_mj * 1_000_000 / demanded_energy_mj)",
            "input_refs": common_inputs,
            "event_refs": event_refs,
            "summary": "Scenario service ratio only; this is not annual availability.",
        },
        "interruption_duration_ms": {
            "formula": "sum(segment_duration_ms where unserved_w > 0)",
            "input_refs": common_inputs,
            "event_refs": event_refs,
            "summary": "Duration of intervals with any modeled unserved load.",
        },
        "peak_stranded_capacity_w": {
            "formula": "max(min(unserved_w, available_source_capacity_w - used_source_capacity_w))",
            "input_refs": common_inputs,
            "event_refs": event_refs,
            "summary": "Capacity isolated from unmet load; this is not ordinary spare margin.",
        },
        "modeled_redundancy_state": {
            "formula": "worst observed deterministic segment state",
            "input_refs": common_inputs,
            "event_refs": event_refs,
            "summary": (
                "Scenario evidence only; it is not a Tier or code-compliance classification."
            ),
        },
    }


def _assert_energy_balance(accumulator: _Accumulator) -> None:
    if accumulator.demanded_energy_mj != (
        accumulator.served_energy_mj + accumulator.unserved_energy_mj
    ):
        raise InvariantError(
            "engine.energy_balance", "Demanded energy does not equal served plus unserved energy."
        )


def _check_transition_limit(count: int) -> None:
    if count > MAX_TRANSITIONS:
        raise ContractError(
            "scenario.transition_limit", f"Simulation exceeded {MAX_TRANSITIONS} transitions."
        )
