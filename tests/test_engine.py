from __future__ import annotations

import copy
import itertools
import random
import unittest
from collections.abc import Sequence
from typing import Any

from dc_twin.canonical import load_path_strict, sha256_json
from dc_twin.engine import simulate, verify_replay
from dc_twin.errors import ContractError, TopologyError
from dc_twin.validation import parse_scenario, parse_snapshot
from tests.helpers import (
    ROOT,
    active_alarms,
    best_assignment,
    generator_snapshot_data,
    loss_of_utility_a,
    minimal_scenario_data,
    minimal_snapshot_data,
    network_data,
    random_network,
    reference_scenario_data,
    reference_snapshot_data,
    renamed,
    seeded,
    served_at,
    shuffled_names,
    status_event,
    three_by_three,
    three_feeds,
)


def _starved_snapshot_data() -> dict[str, object]:
    """Return a topology whose only source cannot cover the load from the first instant."""

    data = minimal_snapshot_data()
    for component in data["components"]:
        if component["id"] == "source":
            component["capacity_w"] = 50
    return data


class ReferenceEngineTests(unittest.TestCase):
    def setUp(self) -> None:
        self.snapshot = parse_snapshot(reference_snapshot_data())

    def _run(self, filename: str) -> dict[str, object]:
        scenario = parse_scenario(reference_scenario_data(filename), self.snapshot)
        return simulate(self.snapshot, scenario)

    def test_healthy_scenario_is_fully_served(self) -> None:
        result = self._run("healthy.scenario.json")
        metrics = result["metrics"]
        assert isinstance(metrics, dict)
        self.assertEqual(metrics["unserved_energy_mj"], 0)
        self.assertEqual(metrics["service_ratio_ppm"], 1_000_000)
        self.assertEqual(metrics["modeled_redundancy_state"], "two_n")

    def test_composite_reference_matches_independent_calculation(self) -> None:
        result = self._run("composite-failure.scenario.json")
        metrics = result["metrics"]
        assert isinstance(metrics, dict)
        self.assertEqual(metrics["demanded_energy_mj"], 960_000_000_000)
        self.assertEqual(metrics["served_energy_mj"], 908_800_000_000)
        self.assertEqual(metrics["unserved_energy_mj"], 51_200_000_000)
        self.assertEqual(metrics["service_ratio_ppm"], 946_667)
        self.assertEqual(metrics["interruption_duration_ms"], 32_000)
        self.assertEqual(metrics["interruption_count"], 1)
        timeline = result["timeline"]
        assert isinstance(timeline, list)
        outage = [segment for segment in timeline if segment["unserved_w"] > 0]
        self.assertEqual(outage[0]["start_ms"], 390_000)
        self.assertEqual(outage[-1]["end_ms"], 422_000)
        alarms = result["alarms"]
        assert isinstance(alarms, list)
        alarm_times = {(alarm["code"], alarm["time_ms"]) for alarm in alarms}
        self.assertIn(("ups_low_energy", 336_000), alarm_times)
        self.assertIn(("ups_energy_depleted", 390_000), alarm_times)
        self.assertIn(("load_unserved", 390_000), alarm_times)

    def test_generator_success_has_exact_ups_bridge_energy_and_no_outage(self) -> None:
        result = self._run("generator-success.scenario.json")
        metrics = result["metrics"]
        timeline = result["timeline"]
        assert isinstance(metrics, dict)
        assert isinstance(timeline, list)
        self.assertEqual(metrics["unserved_energy_mj"], 0)
        self.assertEqual(timeline[-1]["battery_energy_mj"]["ups-a"], 408_000_000_000)

    def test_feed_loss_never_discharges_a_battery_a_utility_can_reach(self) -> None:
        data = reference_scenario_data("healthy.scenario.json")
        data["scenario_id"] = "GUIDE-2N-FEED-LOSS-BOTH-CORDS"
        data["label"] = "Utility A loss while both cords of both PDUs are closed"
        data["events"] = [
            {
                "id": "event-001-close-transfer-cords",
                "time_ms": 0,
                "kind": "atomic_transfer",
                "open_connection_ids": [],
                "close_connection_ids": [
                    "pdu-a-to-load-1-transfer",
                    "pdu-a-to-load-2-transfer",
                    "pdu-b-to-load-1-transfer",
                    "pdu-b-to-load-2-transfer",
                ],
            },
            {
                "id": "event-002-utility-a-failure",
                "time_ms": 60_000,
                "kind": "component_failure",
                "component_id": "utility-a",
                "status": "failed",
            },
        ]
        scenario = parse_scenario(data, self.snapshot)
        result = simulate(self.snapshot, scenario)
        metrics = result["metrics"]
        timeline = result["timeline"]
        alarms = result["alarms"]
        assert isinstance(metrics, dict)
        assert isinstance(timeline, list)
        assert isinstance(alarms, list)
        self.assertEqual(metrics["unserved_energy_mj"], 0)
        self.assertEqual(metrics["service_ratio_ppm"], 1_000_000)
        self.assertEqual(
            timeline[-1]["battery_energy_mj"], {"ups-a": 432_000_000_000, "ups-b": 432_000_000_000}
        )
        after_loss = [segment for segment in timeline if segment["start_ms"] >= 60_000]
        for segment in after_loss:
            self.assertEqual(segment["source_power_w"].get("ups-a", 0), 0)
            self.assertEqual(segment["source_power_w"]["utility-b"], 1_600_000)
        self.assertEqual([alarm["code"] for alarm in alarms], ["component_failed"])

    def test_replay_and_semantic_hash_are_stable(self) -> None:
        scenario = parse_scenario(reference_scenario_data("healthy.scenario.json"), self.snapshot)
        first = simulate(self.snapshot, scenario)
        second = simulate(self.snapshot, scenario)
        self.assertEqual(first, second)
        semantic = {
            key: value for key, value in first.items() if key not in {"run_id", "computation_hash"}
        }
        self.assertEqual(first["computation_hash"], sha256_json(semantic))
        self.assertEqual(verify_replay(self.snapshot, scenario, first)["verdict"], "reproduced")

    def test_runtime_source_paralleling_is_rejected(self) -> None:
        data = reference_scenario_data("healthy.scenario.json")
        data["events"] = [
            {
                "id": "unsafe-transfer",
                "time_ms": 1,
                "kind": "atomic_transfer",
                "open_connection_ids": [],
                "close_connection_ids": ["generator-a-to-ats-a"],
            }
        ]
        scenario = parse_scenario(data, self.snapshot)
        with self.assertRaises(TopologyError):
            simulate(self.snapshot, scenario)

    def test_sub_millisecond_battery_milestone_fails_explicitly(self) -> None:
        snapshot_data = reference_snapshot_data()
        for component in snapshot_data["components"]:
            if component["id"] == "ups-a":
                component["usable_energy_mj"] += 1
        snapshot = parse_snapshot(snapshot_data)
        scenario_data = reference_scenario_data("healthy.scenario.json")
        scenario_data["snapshot_id"] = snapshot.snapshot_id
        scenario_data["events"] = [
            {
                "id": "fail-a",
                "time_ms": 0,
                "kind": "component_failure",
                "component_id": "utility-a",
                "status": "failed",
            }
        ]
        scenario = parse_scenario(scenario_data, snapshot)
        with self.assertRaisesRegex(ContractError, "millisecond"):
            simulate(snapshot, scenario)


class SinglePathReferenceEngineTests(unittest.TestCase):
    def setUp(self) -> None:
        self.snapshot = parse_snapshot(reference_snapshot_data("reference-n.snapshot.json"))

    def test_utility_loss_matches_independent_calculation(self) -> None:
        scenario = parse_scenario(
            reference_scenario_data("n-utility-loss.scenario.json"), self.snapshot
        )
        result = simulate(self.snapshot, scenario)
        metrics = result["metrics"]
        assert isinstance(metrics, dict)
        self.assertEqual(metrics["demanded_energy_mj"], 600_000_000_000)
        self.assertEqual(metrics["served_energy_mj"], 480_000_000_000)
        self.assertEqual(metrics["unserved_energy_mj"], 120_000_000_000)
        self.assertEqual(metrics["service_ratio_ppm"], 800_000)
        self.assertEqual(metrics["interruption_duration_ms"], 120_000)
        self.assertEqual(metrics["interruption_count"], 1)
        self.assertEqual(metrics["modeled_redundancy_state"], "no_path")
        timeline = result["timeline"]
        assert isinstance(timeline, list)
        outage = [segment for segment in timeline if segment["unserved_w"] > 0]
        self.assertEqual(outage[0]["start_ms"], 300_000)
        self.assertEqual(outage[-1]["end_ms"], 420_000)
        self.assertEqual(timeline[-1]["battery_energy_mj"]["ups-n"], 0)
        alarms = result["alarms"]
        assert isinstance(alarms, list)
        alarm_times = {(alarm["code"], alarm["time_ms"]) for alarm in alarms}
        self.assertIn(("ups_low_energy", 264_000), alarm_times)
        self.assertIn(("ups_energy_depleted", 300_000), alarm_times)
        self.assertIn(("load_unserved", 300_000), alarm_times)


class ReserveUpsReferenceEngineTests(unittest.TestCase):
    def setUp(self) -> None:
        self.snapshot = parse_snapshot(reference_snapshot_data("reference-n-plus-1.snapshot.json"))

    def test_absorbed_ups_failure_matches_independent_calculation(self) -> None:
        scenario = parse_scenario(
            reference_scenario_data("n-plus-1-ups-failure.scenario.json"), self.snapshot
        )
        result = simulate(self.snapshot, scenario)
        metrics = result["metrics"]
        assert isinstance(metrics, dict)
        self.assertEqual(metrics["unserved_energy_mj"], 0)
        self.assertEqual(metrics["service_ratio_ppm"], 1_000_000)
        self.assertEqual(metrics["interruption_count"], 0)
        self.assertEqual(metrics["minimum_served_w"], 1_600_000)
        self.assertEqual(metrics["modeled_redundancy_state"], "battery_backed")
        timeline = result["timeline"]
        assert isinstance(timeline, list)
        bridge = [
            segment for segment in timeline if segment["redundancy_state"] == "battery_backed"
        ]
        self.assertEqual(bridge[0]["start_ms"], 120_000)
        self.assertEqual(bridge[-1]["end_ms"], 150_000)
        final_energy = timeline[-1]["battery_energy_mj"]
        self.assertEqual(final_energy["ups-r1"], 432_000_000_000)
        self.assertEqual(final_energy["ups-r2"], 432_000_000_000)
        self.assertEqual(final_energy["ups-r3"], 408_000_000_000)


class GenericEngineTests(unittest.TestCase):
    def test_failure_and_restore_create_one_exact_interruption(self) -> None:
        snapshot = parse_snapshot(minimal_snapshot_data())
        scenario = parse_scenario(
            minimal_scenario_data(
                events=[
                    {
                        "id": "fail",
                        "time_ms": 100,
                        "kind": "component_failure",
                        "component_id": "source",
                        "status": "failed",
                    },
                    {
                        "id": "restore",
                        "time_ms": 300,
                        "kind": "component_restore",
                        "component_id": "source",
                        "status": "available",
                    },
                    {
                        "id": "step",
                        "time_ms": 500,
                        "kind": "load_step",
                        "component_id": "load",
                        "demand_w": 40,
                    },
                ]
            ),
            snapshot,
        )
        result = simulate(snapshot, scenario)
        metrics = result["metrics"]
        assert isinstance(metrics, dict)
        self.assertEqual(metrics["interruption_duration_ms"], 200)
        self.assertEqual(metrics["interruption_count"], 1)
        self.assertEqual(metrics["unserved_energy_mj"], 16_000)
        transitions = result["transitions"]
        assert isinstance(transitions, list)
        self.assertEqual([item["time_ms"] for item in transitions], [0, 100, 300, 500])

    def test_run_that_begins_under_served_raises_the_alarm_at_time_zero(self) -> None:
        snapshot = parse_snapshot(_starved_snapshot_data())
        scenario = parse_scenario(minimal_scenario_data(), snapshot)
        result = simulate(snapshot, scenario)
        timeline = result["timeline"]
        assert isinstance(timeline, list)
        self.assertEqual(timeline[0]["served_w"], 50)
        self.assertEqual(timeline[0]["unserved_w"], 30)
        alarms = result["alarms"]
        assert isinstance(alarms, list)
        self.assertEqual(
            [(alarm["code"], alarm["severity"], alarm["time_ms"]) for alarm in alarms],
            [("load_unserved", "critical", 0)],
        )
        self.assertEqual(alarms[0]["causal_event_id"], "system.initialized")
        transitions = result["transitions"]
        assert isinstance(transitions, list)
        self.assertEqual(transitions[0]["alarms_raised"], [alarms[0]["id"]])

    def test_alarm_raised_at_time_zero_still_clears_when_service_returns(self) -> None:
        snapshot = parse_snapshot(_starved_snapshot_data())
        scenario = parse_scenario(
            minimal_scenario_data(
                events=[
                    {
                        "id": "shed",
                        "time_ms": 500,
                        "kind": "load_step",
                        "component_id": "load",
                        "demand_w": 50,
                    }
                ]
            ),
            snapshot,
        )
        result = simulate(snapshot, scenario)
        alarms = result["alarms"]
        transitions = result["transitions"]
        assert isinstance(alarms, list)
        assert isinstance(transitions, list)
        self.assertEqual([alarm["code"] for alarm in alarms], ["load_unserved"])
        self.assertEqual(transitions[0]["alarms_raised"], [alarms[0]["id"]])
        self.assertEqual(transitions[1]["alarms_cleared"], [alarms[0]["id"]])
        metrics = result["metrics"]
        assert isinstance(metrics, dict)
        self.assertEqual(metrics["interruption_duration_ms"], 500)

    def test_input_objects_are_not_mutated(self) -> None:
        snapshot_data = minimal_snapshot_data()
        scenario_data = minimal_scenario_data()
        original_snapshot = copy.deepcopy(snapshot_data)
        original_scenario = copy.deepcopy(scenario_data)
        snapshot = parse_snapshot(snapshot_data)
        scenario = parse_scenario(scenario_data, snapshot)
        simulate(snapshot, scenario)
        self.assertEqual(snapshot_data, original_snapshot)
        self.assertEqual(scenario_data, original_scenario)


def _last(kinds: Sequence[str], *of: str) -> str | None:
    """Return the last of some kinds of event in a sequence, if one is there."""
    return next((kind for kind in reversed(kinds) if kind in of), None)


class OverlappingStatesTests(unittest.TestCase):
    """A component is out of service while its failure, its maintenance or both hold."""

    STATUS_KINDS = (
        "component_failure",
        "component_restore",
        "maintenance_start",
        "maintenance_end",
    )

    def run_events(self, data: dict[str, Any], *events: dict[str, Any]) -> dict[str, Any]:
        snapshot = parse_snapshot(data)
        return simulate(snapshot, parse_scenario(minimal_scenario_data(events=[*events]), snapshot))

    def run_bus(self, *kinds: str) -> dict[str, Any]:
        """Run events on the bus, one each 100 ms."""
        events = [status_event(100 * step, kind, "bus") for step, kind in enumerate(kinds, 1)]
        return self.run_events(minimal_snapshot_data(), *events)

    def assert_bus(self, result: dict[str, Any], *steps: tuple[int, list[str]]) -> None:
        """Check the power served and the alarms of the bus after each event."""
        served, alarms = served_at(result), active_alarms(result)
        found = [
            (served[time_ms], [code for code, component_id in alarms[time_ms] if component_id])
            for time_ms in range(100, 100 * len(steps) + 1, 100)
        ]
        self.assertEqual(found, [*steps])

    def test_end_of_maintenance_leaves_a_component_that_failed_in_it_out_of_service(self) -> None:
        result = self.run_bus(
            "maintenance_start", "component_failure", "maintenance_end", "component_restore"
        )
        self.assert_bus(
            result,
            (0, ["maintenance_active"]),
            (0, ["component_failed", "maintenance_active"]),
            (0, ["component_failed"]),
            (80, []),
        )
        self.assertEqual(result["metrics"]["interruption_duration_ms"], 300)
        self.assertEqual(result["metrics"]["interruption_count"], 1)
        self.assertEqual(result["metrics"]["unserved_energy_mj"], 24_000)

    def test_end_of_maintenance_leaves_a_component_that_failed_before_it_out_of_service(
        self,
    ) -> None:
        self.assert_bus(
            self.run_bus(
                "component_failure", "maintenance_start", "maintenance_end", "component_restore"
            ),
            (0, ["component_failed"]),
            (0, ["component_failed", "maintenance_active"]),
            (0, ["component_failed"]),
            (80, []),
        )

    def test_restore_leaves_a_component_in_its_maintenance(self) -> None:
        for first, second in (
            ("maintenance_start", "component_failure"),
            ("component_failure", "maintenance_start"),
        ):
            with self.subTest(first=first):
                result = self.run_bus(first, second, "component_restore", "maintenance_end")
                served, alarms = served_at(result), active_alarms(result)
                self.assertEqual((served[300], served[400]), (0, 80))
                self.assertIn(("maintenance_active", "bus"), alarms[300])
                self.assertNotIn(("component_failed", "bus"), alarms[300])
                self.assertEqual(alarms[400], [])

    def test_each_sequence_of_events_on_a_component_follows_its_reasons(self) -> None:
        # From each initial status, four events from the start of the run on, repeats included.
        unexpected = []
        for initial in ("available", "failed", "maintenance"):
            data = minimal_snapshot_data()
            data["components"][1]["initial_status"] = initial
            for kinds in itertools.product(self.STATUS_KINDS, repeat=4):
                events = [status_event(100 * step, kind, "bus") for step, kind in enumerate(kinds)]
                result = self.run_events(data, *events)
                served, alarms = served_at(result), active_alarms(result)
                for step in range(4):
                    done = kinds[: step + 1]
                    failure = _last(done, "component_failure", "component_restore")
                    maintenance = _last(done, "maintenance_start", "maintenance_end")
                    failed = failure == "component_failure" or (
                        failure is None and initial == "failed"
                    )
                    maintained = maintenance == "maintenance_start" or (
                        maintenance is None and initial == "maintenance"
                    )
                    expected = [
                        alarm
                        for alarm, holds in (
                            (("component_failed", "bus"), failure == "component_failure"),
                            (("load_unserved", None), failed or maintained),
                            (("maintenance_active", "bus"), maintenance == "maintenance_start"),
                        )
                        if holds
                    ]
                    given = served[100 * step], alarms[100 * step]
                    if given != (0 if failed or maintained else 80, expected):
                        unexpected.append((initial, done, given))
        self.assertEqual(unexpected[:3], [])

    def test_pinned_overlaps_last_until_both_have_ended(self) -> None:
        # By hand: one of the two holds from 100 ms to 600 ms, and 80 W * 500 ms = 40,000 mJ.
        fixtures = ROOT / "tests/fixtures"
        snapshot = parse_snapshot(load_path_strict(fixtures / "legacy/minimal.snapshot.json"))
        for name in ("failure-in-maintenance", "maintenance-in-failure"):
            with self.subTest(scenario=name):
                scenario = load_path_strict(fixtures / f"overlap/{name}.scenario.json")
                metrics = simulate(snapshot, parse_scenario(scenario, snapshot))["metrics"]
                self.assertEqual(metrics["interruption_duration_ms"], 500)
                self.assertEqual(metrics["interruption_count"], 1)
                self.assertEqual(metrics["unserved_energy_mj"], 40_000)

    def test_state_hash_tells_a_failure_and_a_maintenance_from_either_alone(self) -> None:
        def state(*kinds: str) -> str:
            return str(self.run_bus(*kinds)["transitions"][-1]["after_state_hash"])

        both = state("maintenance_start", "component_failure")
        self.assertEqual(both, state("component_failure", "maintenance_start"))
        self.assertNotIn(both, {state("component_failure"), state("maintenance_start")})
        self.assertEqual(
            state("maintenance_start", "component_failure", "maintenance_end"),
            state("component_failure"),
        )

    def test_events_of_one_time_on_other_components_do_not_end_a_failure(self) -> None:
        result = self.run_events(
            minimal_snapshot_data(),
            status_event(0, "maintenance_start", "bus"),
            status_event(100, "component_failure", "bus"),
            status_event(200, "component_failure", "source"),
            status_event(300, "maintenance_end", "bus"),
            status_event(300, "component_restore", "source"),
        )
        self.assertEqual(set(served_at(result).values()), {0})
        self.assertEqual(
            active_alarms(result)[300], [("component_failed", "bus"), ("load_unserved", None)]
        )

    def test_generator_runs_after_an_outcome_that_follows_its_return(self) -> None:
        # Neither the end of its maintenance nor its restoration starts the generator again.
        result = self.run_events(
            generator_snapshot_data(),
            status_event(0, "component_failure", "source"),
            status_event(100, "generator_running", "generator"),
            status_event(200, "maintenance_start", "generator"),
            status_event(300, "component_failure", "generator"),
            status_event(400, "maintenance_end", "generator"),
            status_event(500, "component_restore", "generator"),
            status_event(600, "generator_running", "generator"),
        )
        served = served_at(result)
        self.assertEqual([served[time_ms] for time_ms in range(0, 700, 100)], [0, 80, *[0] * 4, 80])
        alarms = active_alarms(result)
        self.assertIn(("component_failed", "generator"), alarms[400])
        self.assertNotIn(("maintenance_active", "generator"), alarms[400])
        self.assertEqual(alarms[600], [("component_failed", "source")])

    def test_each_sequence_of_events_on_a_generator_is_refused_or_follows_its_reasons(self) -> None:
        kinds_of_event = (*self.STATUS_KINDS, "generator_running", "generator_start_failure")
        unexpected = []
        for initial in ("available", "failed", "maintenance"):
            snapshot = parse_snapshot(generator_snapshot_data(initial_status=initial))
            for kinds in itertools.product(kinds_of_event, repeat=3):
                failure = maintenance = False
                failed, maintained = initial == "failed", initial == "maintenance"
                failed_start = running = refused = False
                for kind in kinds:
                    if kind == "generator_running":
                        refused = refused or failed or maintained
                        running, failed_start = True, False
                    elif kind == "generator_start_failure":
                        running, failed_start = False, True
                    elif kind == "component_failure":
                        running, failed, failure = False, True, True
                    elif kind == "component_restore":
                        failed = failure = failed_start = False
                    elif kind == "maintenance_start":
                        running, maintained, maintenance = False, True, True
                    else:
                        maintained = maintenance = False
                events = [
                    status_event(100 * step, kind, "generator") for step, kind in enumerate(kinds)
                ]
                events.append(
                    status_event(0, "component_failure", "source") | {"id": "source-failure"}
                )
                try:
                    scenario = parse_scenario(minimal_scenario_data(events=events), snapshot)
                except TopologyError as error:
                    if not refused or error.code != "scenario.invalid_status_transition":
                        unexpected.append((initial, kinds, str(error)))
                    continue
                result = simulate(snapshot, scenario)
                given = served_at(result)[200], set(active_alarms(result)[200])
                expected = {
                    alarm
                    for alarm, holds in (
                        (("component_failed", "source"), True),
                        (("component_failed", "generator"), failure),
                        (("generator_start_failed", "generator"), failed_start),
                        (("load_unserved", None), not running),
                        (("maintenance_active", "generator"), maintenance),
                    )
                    if holds
                }
                if refused or given != (80 if running else 0, expected):
                    unexpected.append((initial, kinds, given))
        self.assertEqual(unexpected[:3], [])

    def test_failed_start_stays_through_a_maintenance_until_the_generator_runs(self) -> None:
        result = self.run_events(
            generator_snapshot_data(),
            status_event(0, "component_failure", "source"),
            status_event(100, "generator_start_failure", "generator"),
            status_event(200, "maintenance_start", "generator"),
            status_event(300, "maintenance_end", "generator"),
            status_event(400, "generator_running", "generator"),
        )
        states = [item["after_state_hash"] for item in result["transitions"]]
        self.assertEqual(states[4], states[2])
        alarms = active_alarms(result)
        self.assertIn(("generator_start_failed", "generator"), alarms[300])
        self.assertEqual(alarms[400], [("component_failed", "source")])
        self.assertEqual(served_at(result)[400], 80)

    def test_restore_ends_a_failed_start(self) -> None:
        for other in ((), ("component_failure",)):
            with self.subTest(other=other):
                kinds = ("generator_start_failure", *other, "component_restore")
                result = self.run_events(
                    generator_snapshot_data(),
                    status_event(0, "component_failure", "source"),
                    *(
                        status_event(100 * step, kind, "generator")
                        for step, kind in enumerate(kinds, 1)
                    ),
                )
                self.assertEqual(
                    active_alarms(result)[100 * len(kinds)],
                    [("component_failed", "source"), ("load_unserved", None)],
                )

    def test_ups_supplies_from_its_battery_again_after_both_have_ended(self) -> None:
        data = minimal_snapshot_data()
        data["components"][1] |= {
            "kind": "ups",
            "usable_energy_mj": 80_000,
            "low_energy_threshold_pct": 50,
        }
        result = self.run_events(
            data,
            status_event(0, "component_failure", "source"),
            status_event(100, "maintenance_start", "bus"),
            status_event(200, "component_failure", "bus"),
            status_event(300, "maintenance_end", "bus"),
            status_event(500, "component_restore", "bus"),
        )
        served = served_at(result)
        self.assertEqual([served[time_ms] for time_ms in range(0, 600, 100)], [80, *[0] * 4, 80])
        energy = {item["end_ms"]: item["battery_energy_mj"]["bus"] for item in result["timeline"]}
        self.assertEqual((energy[100], energy[500], energy[1_000]), (72_000, 72_000, 32_000))
        self.assertEqual(result["metrics"]["served_energy_mj"], 48_000)

    def test_transfer_switch_keeps_its_new_input_while_both_hold(self) -> None:
        data = minimal_snapshot_data()
        data["components"][1]["kind"] = "ats"
        data["components"].append(data["components"][0] | {"id": "reserve", "path": "B"})
        data["connections"].append(
            data["connections"][0]
            | {"id": "reserve-bus", "from_component": "reserve", "initial_closed": False}
        )
        result = self.run_events(
            data,
            status_event(100, "component_failure", "bus"),
            status_event(200, "maintenance_start", "bus"),
            {
                "id": "transfer",
                "time_ms": 300,
                "kind": "atomic_transfer",
                "open_connection_ids": ["source-bus"],
                "close_connection_ids": ["reserve-bus"],
            },
            status_event(400, "maintenance_end", "bus"),
            status_event(500, "component_restore", "bus"),
        )
        served = served_at(result)
        self.assertEqual([served[time_ms] for time_ms in range(0, 600, 100)], [80, *[0] * 4, 80])
        self.assertEqual(result["timeline"][-1]["source_power_w"], {"reserve": 80, "source": 0})


_BATTERY = {"kind": "ups", "usable_energy_mj": 8_000, "low_energy_threshold_pct": 50}


def _transfer(event_id: str, time_ms: int, opened: Sequence[str], closed: Sequence[str]) -> Any:
    return {
        "id": event_id,
        "time_ms": time_ms,
        "kind": "atomic_transfer",
        "open_connection_ids": [*opened],
        "close_connection_ids": [*closed],
    }


class InstantTests(unittest.TestCase):
    """Service is judged once at each time, after all that happens at that time."""

    def run_events(self, data: dict[str, Any], *events: dict[str, Any]) -> dict[str, Any]:
        snapshot = parse_snapshot(data)
        return simulate(snapshot, parse_scenario(minimal_scenario_data(events=[*events]), snapshot))

    def happened(self, result: dict[str, Any], time_ms: int) -> tuple[list[str], list[str]]:
        """Give the kinds of the transitions of one time, and the codes of the alarms raised."""
        return (
            [item["event_kind"] for item in result["transitions"] if item["time_ms"] == time_ms],
            [alarm["code"] for alarm in result["alarms"] if alarm["time_ms"] == time_ms],
        )

    def test_design_completed_at_time_zero_raises_no_service_alarm(self) -> None:
        data = minimal_snapshot_data()
        data["connections"][1]["initial_closed"] = False

        result = self.run_events(data, _transfer("connect", 0, [], ["bus-load"]))

        self.assertEqual(result["alarms"], [])
        self.assertEqual(result["metrics"]["unserved_energy_mj"], 0)

    def test_run_that_its_first_events_leave_short_raises_the_alarm_at_time_zero(self) -> None:
        shed = {"id": "shed", "time_ms": 0, "kind": "load_step", "component_id": "load"}

        result = self.run_events(_starved_snapshot_data(), shed | {"demand_w": 60})

        [alarm] = result["alarms"]
        self.assertEqual((alarm["code"], alarm["time_ms"]), ("load_unserved", 0))
        self.assertEqual(alarm["message"], "Modeled unserved load increased to 10 W.")
        self.assertEqual(alarm["causal_event_id"], "shed")

    def test_supply_that_returns_as_the_battery_empties_raises_no_service_alarm(self) -> None:
        data = minimal_snapshot_data()
        data["components"][1] |= _BATTERY

        result = self.run_events(
            data,
            status_event(100, "component_failure", "source"),
            status_event(200, "component_restore", "source"),
        )

        self.assertEqual(
            self.happened(result, 200),
            (["ups_depleted", "component_restore"], ["ups_energy_depleted"]),
        )
        self.assertNotIn("load_unserved", [alarm["code"] for alarm in result["alarms"]])
        self.assertEqual(result["metrics"]["unserved_energy_mj"], 0)

    def test_segment_names_every_transition_of_the_time_that_opened_it(self) -> None:
        data = minimal_snapshot_data()
        data["components"][1] |= _BATTERY

        result = self.run_events(
            data,
            {"id": "step", "time_ms": 0, "kind": "load_step", "component_id": "load"}
            | {"demand_w": 80},
            status_event(100, "component_failure", "source"),
            status_event(200, "component_restore", "source"),
        )

        causes = {item["start_ms"]: item["causal_event_ids"] for item in result["timeline"]}
        depleted = ["system.ups_depleted.bus.200", "component_restore-200"]
        self.assertEqual(causes[0], ["system.initialized", "step"])
        self.assertEqual(causes[100], ["component_failure-100"])
        self.assertEqual(causes[150], ["system.ups_low_energy.bus.150"])
        self.assertEqual(causes[200], depleted)
        # Only the output resolution opened this one, and nothing had happened since.
        self.assertEqual(causes[300], depleted)

    def test_all_that_happens_at_the_horizon_is_applied(self) -> None:
        data = minimal_snapshot_data()
        data["components"][1] |= _BATTERY | {"usable_energy_mj": 72_000}

        result = self.run_events(
            data,
            status_event(100, "component_failure", "source"),
            status_event(1_000, "component_restore", "source"),
        )

        self.assertEqual(
            self.happened(result, 1_000),
            (["ups_depleted", "component_restore"], ["ups_energy_depleted"]),
        )

    def test_batteries_that_empty_together_at_the_horizon_all_raise_their_alarms(self) -> None:
        battery = _BATTERY | {"usable_energy_mj": 80_000}
        data = network_data(
            [
                ("source", "utility", 200),
                ("ups-a", "ups", 100, battery),
                ("ups-b", "ups", 100, battery),
                ("load-a", "load", 80),
                ("load-b", "load", 80),
            ],
            [
                ("source", "ups-a", 100),
                ("source", "ups-b", 100),
                ("ups-a", "load-a", 100),
                ("ups-b", "load-b", 100),
            ],
        )

        result = self.run_events(data, status_event(0, "component_failure", "source"))

        self.assertEqual(
            self.happened(result, 1_000),
            (["ups_depleted"] * 2, ["ups_energy_depleted"] * 2),
        )

    def test_transfer_can_be_written_as_two_of_the_same_time(self) -> None:
        snapshot = parse_snapshot(reference_snapshot_data())
        whole = reference_scenario_data("generator-success.scenario.json")
        halves = copy.deepcopy(whole)
        transfer = halves["events"].pop()
        self.assertEqual(transfer["kind"], "atomic_transfer")
        # The first one to be applied closes the generator while the utility is still closed.
        halves["events"] += [
            _transfer("a-close", transfer["time_ms"], [], transfer["close_connection_ids"]),
            _transfer("b-open", transfer["time_ms"], transfer["open_connection_ids"], []),
        ]

        results = [simulate(snapshot, parse_scenario(data, snapshot)) for data in (whole, halves)]

        for key in ("metrics", "alarms", "telemetry"):
            self.assertEqual(results[0][key], results[1][key])

    def test_service_alarm_is_active_while_load_is_unserved_whatever_coincides(self) -> None:
        paths = ("utility-a", "utility-b", "ups-a", "ups-b")
        for seed in range(200):
            rng = seeded(seed)
            # The load empties a multiple of 8,000 mJ in a multiple of 100 ms, as the events come.
            batteries = rng.choices(range(1, 6), k=2)
            data = network_data(
                [
                    ("utility-a", "utility", 100),
                    ("utility-b", "utility", 100),
                    *(
                        (ups, "ups", 100, _BATTERY | {"usable_energy_mj": 8_000 * hundreds})
                        for ups, hundreds in zip(paths[2:], batteries, strict=True)
                    ),
                    ("bus", "switchgear", 100),
                    ("load", "load", 80),
                ],
                [
                    ("utility-a", "ups-a", 100),
                    ("utility-b", "ups-b", 100),
                    ("ups-a", "bus", 100),
                    ("ups-b", "bus", 100),
                    ("bus", "load", 100),
                ],
            )
            failed: set[str] = set()
            events = []
            for time_ms in range(0, 1_001, 100):
                for name in rng.sample(paths, rng.randint(0, 2)):
                    kind = "component_restore" if name in failed else "component_failure"
                    failed ^= {name}
                    event = status_event(time_ms, kind, name)
                    events.append(event | {"id": f"{kind}-{name}-{time_ms}"})

            result = self.run_events(data, *events)

            with self.subTest(seed=seed):
                applied = {item["event_id"] for item in result["transitions"]}
                self.assertLessEqual({event["id"] for event in events}, applied)
                unserved = {item["start_ms"]: item["unserved_w"] for item in result["timeline"]}
                # No step starts at the end of the study, which leaves the alarm as it was.
                unserved[1_000] = result["timeline"][-1]["unserved_w"]
                for time_ms, active in active_alarms(result).items():
                    changes = [
                        alarm_id
                        for item in result["transitions"]
                        if item["time_ms"] == time_ms
                        for alarm_id in (*item["alarms_raised"], *item["alarms_cleared"])
                        if alarm_id.endswith("load-unserved")
                    ]
                    self.assertLessEqual(len(changes), 1)
                    self.assertEqual(
                        ("load_unserved", None) in active, unserved[time_ms] > 0, time_ms
                    )
                raised = [
                    alarm["time_ms"]
                    for alarm in result["alarms"]
                    if alarm["code"] == "load_unserved"
                ]
                started = {item["start_ms"] for item in result["timeline"] if item["unserved_w"]}
                self.assertLessEqual(set(raised), started)
                self.assertEqual(len(raised), result["metrics"]["interruption_count"])


def _refs(
    *units: str, served_w: int, unserved_w: int = 0, transitions: int = 0, time_ms: int = 1_000
) -> list[str]:
    """Write what the entry on the end of a study has after the names of its two inputs."""
    return [
        f"end_of_study time_ms={time_ms} demand_w={served_w + unserved_w} served_w={served_w} "
        f"unserved_w={unserved_w} transitions={transitions} ups_units={len(units)}",
        *(f"component:{unit}" for unit in units),
    ]


def _with_battery(**fields: Any) -> dict[str, Any]:
    """Build the minimal design with a UPS of 72,000 mJ in the place of its bus."""
    data = minimal_snapshot_data()
    data["components"][1] |= _BATTERY | {"usable_energy_mj": 72_000} | fields
    return data


class EndOfStudyTests(unittest.TestCase):
    """What falls on the end of a study is recorded as state, and service is not judged there."""

    def run_reference(self, *events: dict[str, Any], **fields: Any) -> dict[str, Any]:
        snapshot = parse_snapshot(reference_snapshot_data())
        data = reference_scenario_data("healthy.scenario.json") | {"resolution_ms": 60_000}
        data |= {"events": [*events]} | fields
        return simulate(snapshot, parse_scenario(data, snapshot))

    def run_minimal(self, data: dict[str, Any], *events: dict[str, Any]) -> dict[str, Any]:
        snapshot = parse_snapshot(data)
        return simulate(snapshot, parse_scenario(minimal_scenario_data(events=[*events]), snapshot))

    def entry(self, result: dict[str, Any]) -> dict[str, Any]:
        self.assertIn("end_of_study", result["explanations"])
        entry: dict[str, Any] = result["explanations"]["end_of_study"]
        others = result["explanations"]["unserved_energy_mj"]["input_refs"]
        self.assertEqual(entry["input_refs"][:2], others)
        return entry

    def alarms_at_the_end(self, result: dict[str, Any]) -> list[tuple[str, str | None]]:
        horizon_ms = result["scenario"]["horizon_ms"]
        return [
            (alarm["code"], alarm["component_id"])
            for alarm in result["alarms"]
            if alarm["time_ms"] == horizon_ms
        ]

    def test_battery_that_empties_at_the_end_raises_no_service_alarm(self) -> None:
        expected = {
            59_000: (800_000_000, 1, 1_000, "partial_service", 599_000),
            60_000: (0, 0, 0, "single_path", None),
            61_000: (0, 0, 0, "single_path", None),
        }
        for failed_ms, (*metrics, raised_ms) in expected.items():
            with self.subTest(failed_ms=failed_ms):
                result = self.run_reference(*loss_of_utility_a(failed_ms)["events"])
                names = ("unserved_energy_mj", "interruption_count", "interruption_duration_ms")
                self.assertEqual(
                    [result["metrics"][name] for name in (*names, "modeled_redundancy_state")],
                    metrics,
                )
                raised = {alarm["code"]: alarm["time_ms"] for alarm in result["alarms"]}
                self.assertEqual(raised.get("load_unserved"), raised_ms)
                self.assertEqual(
                    raised.get("ups_energy_depleted"),
                    None if failed_ms == 61_000 else failed_ms + 540_000,
                )

    def test_loss_at_the_end_raises_the_alarm_of_the_equipment_alone(self) -> None:
        end = 600_000

        def step(load: str, time_ms: int, demand_w: int) -> dict[str, Any]:
            return {"id": f"{load}-{time_ms}", "time_ms": time_ms, "kind": "load_step"} | {
                "component_id": load,
                "demand_w": demand_w,
            }

        runs: dict[str, tuple[list[dict[str, Any]], list[tuple[str, str]], int]] = {
            "failure": (
                [status_event(end, "component_failure", "pdu-a")],
                [("component_failed", "pdu-a")],
                800_000,
            ),
            "maintenance": (
                [status_event(end, "maintenance_start", "pdu-a")],
                [("maintenance_active", "pdu-a")],
                800_000,
            ),
            "transfer": ([_transfer("open", end, ["pdu-a-to-load-1-normal"], [])], [], 400_000),
            # PDU B alone carries half of each load.
            "load step": (
                [
                    step("it-load-1", 0, 400_000),
                    step("it-load-2", 0, 400_000),
                    status_event(300_000, "component_failure", "pdu-a"),
                    step("it-load-1", end, 800_000),
                ],
                [],
                400_000,
            ),
        }
        for name, (events, alarms, unserved_w) in runs.items():
            with self.subTest(name):
                result = self.run_reference(*events)
                self.assertEqual(self.alarms_at_the_end(result), alarms)
                self.assertEqual(result["metrics"]["unserved_energy_mj"], 0)
                self.assertEqual(result["metrics"]["interruption_count"], 0)
                self.assertEqual(result["transitions"][-1]["event_id"], events[-1]["id"])
                self.assertIn(f" unserved_w={unserved_w} ", self.entry(result)["input_refs"][2])

    def test_supply_that_returns_at_the_end_leaves_the_service_alarm_active(self) -> None:
        for begins, ends, code in (
            ("component_failure", "component_restore", "component_failed"),
            ("maintenance_start", "maintenance_end", "maintenance_active"),
        ):
            with self.subTest(ends):
                result = self.run_reference(
                    status_event(300_000, begins, "pdu-a"), status_event(600_000, ends, "pdu-a")
                )
                active = active_alarms(result)
                self.assertCountEqual(active[300_000], [(code, "pdu-a"), ("load_unserved", None)])
                self.assertEqual(active[600_000], [("load_unserved", None)])
                self.assertEqual(result["metrics"]["interruption_duration_ms"], 300_000)
                self.assertEqual(result["timeline"][-1]["unserved_w"], 800_000)
                self.assertIn(" unserved_w=0 ", self.entry(result)["input_refs"][2])

    def test_entry_has_the_state_that_the_study_leaves_in_a_fixed_form(self) -> None:
        full = "ups-b energy_mj=432000000000 in_service=true battery_w=0"
        for failed_ms, unit, figures in (
            (
                59_000,
                "ups-a energy_mj=0 in_service=true battery_w=0",
                {"served_w": 800_000, "unserved_w": 800_000},
            ),
            (
                60_000,
                "ups-a energy_mj=0 in_service=true battery_w=0",
                {"served_w": 800_000, "unserved_w": 800_000, "transitions": 1},
            ),
            (
                61_000,
                "ups-a energy_mj=800000000 in_service=true battery_w=800000 remaining_ms=1000",
                {"served_w": 1_600_000},
            ),
        ):
            with self.subTest(failed_ms=failed_ms):
                result = self.run_reference(*loss_of_utility_a(failed_ms)["events"])
                entry = self.entry(result)
                self.assertEqual(
                    entry["input_refs"][2:], _refs(unit, full, time_ms=600_000, **figures)
                )
                self.assertEqual(
                    entry["event_refs"],
                    ["system.ups_depleted.ups-a.600000"] if failed_ms == 60_000 else [],
                )

    def test_entry_is_of_the_state_after_every_transition_at_the_end(self) -> None:
        full = "energy_mj=432000000000 in_service=true battery_w=0"
        result = self.run_reference(status_event(600_000, "component_failure", "pdu-a"))
        entry = self.entry(result)
        self.assertEqual(
            entry["input_refs"][2:],
            _refs(
                f"ups-a {full}",
                f"ups-b {full}",
                served_w=800_000,
                unserved_w=800_000,
                transitions=1,
                time_ms=600_000,
            ),
        )
        self.assertEqual(entry["event_refs"], ["component_failure-600000"])

        restored = self.run_minimal(
            _with_battery(),
            status_event(100, "component_failure", "source"),
            status_event(1_000, "component_restore", "source"),
        )
        entry = self.entry(restored)
        self.assertEqual(
            entry["input_refs"][2:],
            _refs("bus energy_mj=0 in_service=true battery_w=0", served_w=80, transitions=2),
        )
        self.assertEqual(
            entry["event_refs"], ["system.ups_depleted.bus.1000", "component_restore-1000"]
        )

    def test_judgement_of_the_end_leaves_the_last_step_and_the_metrics_as_they_were(self) -> None:
        # The same run of a longer study has the same steps until the end of the shorter one.
        loss = status_event(300_000, "component_failure", "pdu-a")
        for events in (loss_of_utility_a(60_000)["events"], [loss]):
            with self.subTest(events=events):
                short = self.run_reference(*events)
                long = self.run_reference(*events, horizon_ms=660_000)
                steps = len(short["timeline"])
                self.assertEqual(short["timeline"], long["timeline"][:steps])

    def test_transfer_that_would_parallel_two_inputs_at_the_end_stops_the_run(self) -> None:
        events = [_transfer("parallel", 600_000, [], ["generator-a-to-ats-a"])]
        with self.assertRaises(TopologyError) as raised:
            self.run_reference(*events)
        self.assertEqual(raised.exception.code, "topology.parallel_sources")

    def test_entry_says_which_stored_energy_cannot_be_used(self) -> None:
        for name, data, event, unit, figures in (
            (
                "failed",
                _with_battery(),
                status_event(400, "component_failure", "bus"),
                "bus energy_mj=72000 in_service=false battery_w=0",
                {"served_w": 0, "unserved_w": 80},
            ),
            (
                "maintenance at the end",
                _with_battery(),
                status_event(1_000, "maintenance_start", "bus"),
                "bus energy_mj=72000 in_service=false battery_w=0",
                {"served_w": 0, "unserved_w": 80, "transitions": 1},
            ),
            (
                "cut off from its load",
                _with_battery(),
                _transfer("open", 500, ["bus-load"], []),
                "bus energy_mj=72000 in_service=true battery_w=0",
                {"served_w": 0, "unserved_w": 80},
            ),
            (
                "supplies from its battery at the end alone",
                _with_battery(usable_energy_mj=8_050),
                status_event(1_000, "component_failure", "source"),
                "bus energy_mj=8050 in_service=true battery_w=80 remaining_ms=100",
                {"served_w": 80, "transitions": 1},
            ),
        ):
            with self.subTest(name):
                result = self.run_minimal(data, event)
                self.assertEqual(
                    self.entry(result)["input_refs"][2:],
                    _refs(unit, **figures),  # type: ignore[arg-type]
                )

    def test_entry_of_a_design_without_a_ups_has_the_service_alone(self) -> None:
        entry = self.entry(self.run_minimal(minimal_snapshot_data()))
        self.assertEqual(entry["input_refs"][2:], _refs(served_w=80))
        self.assertEqual(entry["event_refs"], [])
        self.assertEqual(
            entry["summary"],
            "At 1000 ms, the end of the study, the state that it leaves serves the whole demand "
            "of 80 W. The design has no UPS.",
        )

    def test_entry_says_its_figures_in_sentences(self) -> None:
        unserved = (
            "At 600000 ms, the end of the study, the state that it leaves would not serve "
            "800000 W of 1600000 W. The metrics stop at this time and do not count it. "
        )
        served = (
            "At 600000 ms, the end of the study, the state that it leaves serves the whole demand "
            "of 1600000 W. "
        )
        full = "ups-b holds 432000000000 mJ."
        end = 600_000
        for events, summary in (
            ([], f"{served}ups-a holds 432000000000 mJ. {full}"),
            (
                loss_of_utility_a(60_000)["events"],
                f"{unserved}ups-a has no stored energy left. {full}",
            ),
            (
                loss_of_utility_a(61_000)["events"],
                f"{served}ups-a holds 800000000 mJ and supplies 800000 W from its battery, which "
                f"lasts 1000 ms at that power. {full}",
            ),
            (
                [status_event(end, "maintenance_start", "ups-a")],
                f"{unserved}ups-a is out of service and cannot use the 432000000000 mJ that it "
                f"holds. {full}",
            ),
            (
                [
                    *loss_of_utility_a(60_000)["events"],
                    status_event(end, "component_failure", "ups-a"),
                ],
                f"{unserved}ups-a is out of service and has no stored energy left. {full}",
            ),
        ):
            with self.subTest(events=events):
                self.assertEqual(self.entry(self.run_reference(*events))["summary"], summary)
        idle = {"id": "off", "time_ms": 0, "kind": "load_step", "component_id": "load"}
        result = self.run_minimal(minimal_snapshot_data(), idle | {"demand_w": 0})
        self.assertEqual(
            self.entry(result)["summary"],
            "At 1000 ms, the end of the study, the state that it leaves has no demand. "
            "The design has no UPS.",
        )

    def test_summary_names_first_the_units_that_need_attention_and_counts_the_others(self) -> None:
        for extra, rest in (
            (8, " 1 more UPS unit is in input_refs."),
            (9, " 2 more UPS units are in input_refs."),
        ):
            names = [f"ups-{number}" for number in range(extra + 1)]
            data = network_data(
                [*((name, "ups", 100) for name in names), ("load", "load", 100)],
                [(name, "load", 100) for name in names],
            )
            last = names[-1]
            result = self.run_minimal(data, status_event(1_000, "component_failure", last))
            entry = self.entry(result)
            self.assertEqual(len(entry["input_refs"]), 3 + len(names))
            sentences = entry["summary"].split(". ")
            self.assertEqual(
                sentences[2],
                f"{last} is out of service and cannot use the 1000000 mJ that it holds",
            )
            self.assertTrue(entry["summary"].endswith(rest), entry["summary"])


SPLIT = "stored_split_not_unique"


class RenamingTests(unittest.TestCase):
    """What a load receives does not depend on names, unless the result reports the split."""

    def run_both(self, *documents: dict[str, Any]) -> dict[str, Any]:
        design, scenario = documents
        snapshot = parse_snapshot(design)
        return simulate(snapshot, parse_scenario(scenario, snapshot))

    def allocation_run(
        self, name: str, names: dict[str, str] | None = None, **fields: Any
    ) -> dict[str, Any]:
        design, scenario = (
            renamed(
                load_path_strict(ROOT / f"tests/fixtures/allocation/{name}.{kind}.json"),
                names or {},
            )
            for kind in ("snapshot", "scenario")
        )
        return self.run_both(design, scenario | fields)

    def served_energy(self, result: dict[str, Any]) -> dict[str, int]:
        energy: dict[str, int] = {}
        for segment in result["timeline"]:
            duration_ms = segment["end_ms"] - segment["start_ms"]
            for load, power_w in segment["load_service_w"].items():
                energy[load] = energy.get(load, 0) + power_w * duration_ms
        return energy

    def test_a_run_of_two_feeds_serves_both_loads_under_either_name(self) -> None:
        swap = {"utility-1": "utility-2", "utility-2": "utility-1"}
        for names in ({}, swap):
            metrics = self.allocation_run("two-feeds", names)["metrics"]
            self.assertEqual(metrics["served_energy_mj"], 200_000)
            self.assertEqual(metrics["unserved_energy_mj"], 0)
            self.assertEqual(metrics["peak_stranded_capacity_w"], 0)

    def test_three_feeds_lose_nothing_for_the_rest_of_a_run_when_a_path_is_lost(self) -> None:
        loss = status_event(60_000, "component_failure", "pdu-c")
        run = {"horizon_ms": 600_000, "resolution_ms": 600_000}
        result = self.run_both(three_feeds(), minimal_scenario_data(events=[loss]) | run)
        self.assertEqual(result["metrics"]["unserved_energy_mj"], 0)

    def test_whole_runs_serve_the_best_assignment_of_a_network(self) -> None:
        for cells in (
            (1, 1, 0, 1, 0, 0, 0, 0, 1),
            (1, 1, 1, 1, 0, 0, 0, 1, 0),
            (0, 1, 1, 1, 1, 0, 0, 1, 0),
            (1, 1, 1, 1, 0, 0, 1, 0, 0),
        ):
            best = best_assignment(cells)
            expected = {f"load-{column}": 1_000 * power_w for column, power_w in enumerate(best)}
            served = [
                self.served_energy(
                    self.run_both(three_by_three(cells, names), minimal_scenario_data())
                )
                for names in itertools.permutations((1, 2, 3))
            ]
            with self.subTest(cells=cells):
                self.assertEqual(served, [expected] * 6)

    def test_a_battery_stays_full_while_the_grid_can_serve_both_loads(self) -> None:
        for x, y in (("utility-1", "utility-2"), ("utility-2", "utility-1")):
            design = network_data(
                [
                    (x, "utility", 100),
                    (y, "utility", 100),
                    ("bus-x", "switchgear", 100),
                    ("bus-y", "switchgear", 100),
                    ("ups", "ups", 100, {"usable_energy_mj": 100_000}),
                    ("l1", "load", 100),
                    ("l2", "load", 100),
                ],
                [
                    (x, "bus-x", 100),
                    (y, "bus-y", 100),
                    ("bus-x", "l1", 100),
                    ("bus-y", "l1", 100),
                    ("bus-x", "l2", 100),
                    ("ups", "l2", 100),
                ],
            )
            losses = [
                status_event(1_000, "component_failure", utility) | {"id": f"loss-of-{utility}"}
                for utility in (x, y)
            ]
            result = self.run_both(
                design, minimal_scenario_data(events=losses) | {"horizon_ms": 2_000}
            )
            timeline = result["timeline"]
            before = [segment for segment in timeline if segment["end_ms"] <= 1_000]
            after = [segment for segment in timeline if segment["start_ms"] >= 1_000]
            with self.subTest(bus_x_is_fed_by=x):
                self.assertEqual({item["battery_energy_mj"]["ups"] for item in before}, {100_000})
                self.assertEqual({item["source_power_w"]["ups"] for item in after}, {100})
                self.assertEqual(result["metrics"]["unserved_energy_mj"], 100_000)
                self.assertEqual(after[-1]["battery_energy_mj"]["ups"], 0)

    def test_stored_split_names_change_per_load_energy_and_are_flagged(self) -> None:
        swap = {"ups-1": "ups-2", "ups-2": "ups-1"}
        first = self.allocation_run("stored-split")
        second = self.allocation_run("stored-split", swap)
        self.assertEqual(self.served_energy(first), {"load-l": 850_000, "load-m": 950_000})
        self.assertEqual(self.served_energy(second), {"load-l": 900_000, "load-m": 900_000})
        for result, ranges in (
            (first, ["component:ups-1 min_w=0 max_w=100", "component:ups-2 min_w=100 max_w=200"]),
            (second, ["component:ups-1 min_w=100 max_w=200", "component:ups-2 min_w=0 max_w=100"]),
        ):
            entry = result["explanations"][SPLIT]
            self.assertEqual(entry["input_refs"][2:], ranges)
            self.assertEqual(entry["event_refs"], ["system.initialized"])
            self.assertTrue(entry["summary"].startswith("From 0 ms on, "), entry["summary"])

    def test_split_is_reported_from_the_first_time_that_it_is_not_unique(self) -> None:
        # The unit of load L alone feeds it until 500 ms, when the other can feed it too.
        design = load_path_strict(ROOT / "tests/fixtures/allocation/stored-split.snapshot.json")
        for connection in design["connections"]:
            connection["initial_closed"] = connection["id"] != "ups-2-to-load-l"
        transfer = {
            "id": "close-ups-2-to-load-l",
            "time_ms": 500,
            "kind": "atomic_transfer",
            "open_connection_ids": [],
            "close_connection_ids": ["ups-2-to-load-l"],
        }
        fields = {"snapshot_id": "stored-split", "horizon_ms": 2_000}
        scenario = minimal_scenario_data(events=[transfer]) | fields
        entry = self.run_both(design, scenario)["explanations"][SPLIT]
        self.assertTrue(entry["summary"].startswith("From 500 ms on, "), entry["summary"])
        self.assertEqual(entry["event_refs"], ["close-ups-2-to-load-l"])
        without = self.run_both(design, scenario | {"events": []})
        self.assertNotIn(SPLIT, without["explanations"])

    def test_results_are_invariant_under_renaming(self) -> None:
        rng = seeded(20261107)
        wrong = []
        compared = 0
        for number in range(80):
            design = random_network(rng)
            scenario = minimal_scenario_data(events=self.random_events(rng, design))
            outcomes: list[Any] = []
            reported = False
            for names in ({}, *(shuffled_names(rng, design, scenario) for _ in range(3))):
                try:
                    result = self.run_both(renamed(design, names), renamed(scenario, names))
                except ContractError as error:
                    outcomes.append(error.code)
                    continue
                reported |= SPLIT in result["explanations"]
                outcomes.append(self.service(result, names))
            if reported:
                continue
            compared += isinstance(outcomes[0], list)
            if outcomes != [outcomes[0]] * 4:
                wrong.append((number, outcomes))
        self.assertEqual(len(wrong), 0, wrong[:1])
        self.assertGreater(compared, 40)

    def service(self, result: dict[str, Any], names: dict[str, str]) -> list[Any]:
        """Give what each load receives in each segment, and the energy left, by old name."""
        old = {new: name for name, new in names.items()}
        return [
            (
                segment["start_ms"],
                *(
                    {old.get(name, name): value for name, value in segment[field].items()}
                    for field in ("load_service_w", "battery_energy_mj")
                ),
            )
            for segment in result["timeline"]
        ]

    def random_events(self, rng: random.Random, design: dict[str, Any]) -> list[dict[str, Any]]:
        """Fail, restore and switch things, with several events at some of the times."""
        events: list[dict[str, Any]] = []
        names = [item["id"] for item in design["components"]]
        wires = [item["id"] for item in design["connections"]]
        for time_ms in (0, 200, 200, 500, 700):
            taken = {
                event["component_id"]
                for event in events
                if event["time_ms"] == time_ms and "component_id" in event
            }
            component = rng.choice([name for name in names if name not in taken])
            kind = rng.choice(["component_failure", "component_restore"])
            event = status_event(time_ms, kind, component)
            events.append(event | {"id": f"event-{len(events)}"})
        events.append(
            {
                "id": "switch",
                "time_ms": 500,
                "kind": "atomic_transfer",
                "open_connection_ids": [rng.choice(wires)],
                "close_connection_ids": [],
            }
        )
        return events


if __name__ == "__main__":
    unittest.main()
