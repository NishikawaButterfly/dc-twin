from __future__ import annotations

import itertools
import unittest
from collections import Counter
from typing import Any

from dc_twin import capacity
from dc_twin.canonical import load_path_strict
from dc_twin.capacity import initial_state, solve_capacity
from dc_twin.errors import InvariantError
from dc_twin.models import Availability
from dc_twin.validation import parse_snapshot
from tests.helpers import (
    ROOT,
    best_assignment,
    expected_power,
    minimal_snapshot_data,
    network_data,
    random_network,
    reference_snapshot_data,
    renamed,
    seeded,
    shuffled_names,
    three_by_three,
    three_feeds,
)

ALLOCATION = ROOT / "tests" / "fixtures" / "allocation"

_TRANSFER_CORDS = (
    "pdu-a-to-load-1-transfer",
    "pdu-a-to-load-2-transfer",
    "pdu-b-to-load-1-transfer",
    "pdu-b-to-load-2-transfer",
)


class CapacityAllocationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.snapshot = parse_snapshot(reference_snapshot_data())

    def test_healthy_reference_is_balanced_and_deterministic(self) -> None:
        state = initial_state(self.snapshot)
        first = solve_capacity(self.snapshot, state)
        second = solve_capacity(self.snapshot, state.clone())
        self.assertEqual(first, second)
        self.assertEqual(first.demand_w, 1_600_000)
        self.assertEqual(first.served_w, 1_600_000)
        self.assertEqual(first.unserved_w, 0)
        self.assertEqual(first.source_power_w, {"utility-a": 800_000, "utility-b": 800_000})
        self.assertEqual(first.load_service_w, {"it-load-1": 800_000, "it-load-2": 800_000})
        self.assertEqual(first.redundancy_state, "two_n")

    def test_ups_becomes_a_source_only_when_upstream_is_unavailable(self) -> None:
        state = initial_state(self.snapshot)
        state.out_of_service["utility-a"].add(Availability.FAILED)
        summary = solve_capacity(self.snapshot, state)
        self.assertEqual(summary.served_w, 1_600_000)
        self.assertEqual(summary.source_power_w["ups-a"], 800_000)
        self.assertEqual(summary.source_power_w["utility-b"], 800_000)
        self.assertEqual(summary.battery_source_ids, ("ups-a",))

    def test_live_utility_is_preferred_over_an_islanded_battery(self) -> None:
        state = initial_state(self.snapshot)
        for connection_id in _TRANSFER_CORDS:
            state.connection_closed[connection_id] = True
        state.out_of_service["utility-a"].add(Availability.FAILED)
        summary = solve_capacity(self.snapshot, state)
        self.assertEqual(summary.served_w, 1_600_000)
        self.assertEqual(summary.battery_source_ids, ("ups-a",))
        self.assertEqual(summary.source_power_w["utility-b"], 1_600_000)
        self.assertEqual(summary.source_power_w.get("ups-a", 0), 0)

    def test_stored_energy_covers_only_what_no_live_source_reaches(self) -> None:
        state = initial_state(self.snapshot)
        state.out_of_service["utility-a"].add(Availability.FAILED)
        state.connection_closed["pdu-b-to-load-1-transfer"] = True
        summary = solve_capacity(self.snapshot, state)
        self.assertEqual(summary.served_w, 1_600_000)
        self.assertEqual(summary.source_power_w["utility-b"], 1_200_000)
        self.assertEqual(summary.source_power_w["ups-a"], 400_000)
        self.assertEqual(summary.load_service_w, {"it-load-1": 800_000, "it-load-2": 800_000})

    def test_open_or_unavailable_path_never_carries_flow(self) -> None:
        state = initial_state(self.snapshot)
        state.out_of_service["pdu-b"].add(Availability.MAINTENANCE)
        summary = solve_capacity(self.snapshot, state)
        self.assertEqual(summary.served_w, 800_000)
        self.assertEqual(summary.unserved_w, 800_000)
        self.assertEqual(summary.redundancy_state, "partial_service")
        self.assertNotIn("ups-b-to-pdu-b", summary.connection_flow_w)

    def test_zero_demand_has_no_service_or_stranded_capacity(self) -> None:
        snapshot = parse_snapshot(minimal_snapshot_data())
        state = initial_state(snapshot)
        state.demand_w["load"] = 0
        summary = solve_capacity(snapshot, state)
        self.assertEqual(summary.demand_w, 0)
        self.assertEqual(summary.served_w, 0)
        self.assertEqual(summary.stranded_capacity_w, 0)
        self.assertEqual(summary.redundancy_state, "no_demand")

    def test_integral_max_flow_uses_residual_edges(self) -> None:
        network = capacity._Network(self.snapshot, initial_state(self.snapshot))
        network.edges_of = [[] for _ in range(4)]
        network.sink_edges = []
        source, sink = network.SOURCE, network.SINK
        edges = {
            pair: network.add_edge(*pair, watts)
            for pair, watts in {
                (source, 2): 3,
                (source, 3): 2,
                (2, 3): 2,
                (2, sink): 2,
                (3, sink): 3,
            }.items()
        }
        self.assertEqual(network.augment(), 5)
        self.assertEqual(
            {pair: network.residual_w[edge ^ 1] for pair, edge in edges.items()},
            {(source, 2): 3, (source, 3): 2, (2, 3): 1, (2, sink): 2, (3, sink): 3},
        )

    def test_negative_capacity_is_rejected_as_an_invariant_violation(self) -> None:
        network = capacity._Network(self.snapshot, initial_state(self.snapshot))
        with self.assertRaisesRegex(InvariantError, "negative"):
            network.add_edge(network.SOURCE, network.SINK, -1)

    def test_unavailable_load_is_never_served(self) -> None:
        snapshot = parse_snapshot(minimal_snapshot_data())
        state = initial_state(snapshot)
        state.out_of_service["load"].add(Availability.FAILED)
        summary = solve_capacity(snapshot, state)
        self.assertEqual(summary.load_service_w["load"], 0)
        self.assertEqual(summary.served_w, 0)
        self.assertEqual(summary.unserved_w, 80)
        self.assertEqual(summary.redundancy_state, "no_path")

    def test_exhausted_source_starves_the_lower_priority_load(self) -> None:
        data = minimal_snapshot_data()
        data["components"].append(
            {
                "id": "load-2",
                "label": "Synthetic secondary load",
                "kind": "load",
                "path": "shared",
                "capacity_w": 100,
                "initial_status": "available",
                "demand_w": 40,
                "priority": 2,
                "service_order": 2,
            }
        )
        data["connections"].append(
            {
                "id": "bus-load-2",
                "from_component": "bus",
                "to_component": "load-2",
                "capacity_w": 100,
                "initial_closed": True,
            }
        )
        snapshot = parse_snapshot(data)
        state = initial_state(snapshot)
        state.demand_w["load"] = 100
        summary = solve_capacity(snapshot, state)
        self.assertEqual(summary.load_service_w, {"load": 100, "load-2": 0})
        self.assertEqual(summary.demand_w, 140)
        self.assertEqual(summary.served_w, 100)
        self.assertEqual(summary.unserved_w, 40)
        self.assertEqual(summary.stranded_capacity_w, 0)
        self.assertEqual(summary.redundancy_state, "partial_service")


def solve(data: dict[str, Any]) -> capacity.CapacityFlowSummary:
    snapshot = parse_snapshot(data)
    return solve_capacity(snapshot, initial_state(snapshot))


class LexicographicAllocationTests(unittest.TestCase):
    def test_renaming_never_changes_what_a_load_receives(self) -> None:
        data = load_path_strict(ALLOCATION / "two-feeds.snapshot.json")
        swapped = renamed(data, {"utility-1": "utility-2", "utility-2": "utility-1"})
        for design in (data, swapped):
            summary = solve(design)
            self.assertEqual(summary.load_service_w, {"critical-load": 100, "lab-load": 100})
            self.assertEqual(summary.stranded_capacity_w, 0)

    def test_stored_energy_serves_a_load_so_a_live_source_can_serve_another(self) -> None:
        summary = solve(
            network_data(
                [
                    ("utility", "utility", 100),
                    ("ups", "ups", 100),
                    ("l1", "load", 100),
                    ("l2", "load", 100),
                ],
                [("utility", "l1", 100), ("utility", "l2", 100), ("ups", "l1", 100)],
            )
        )
        self.assertEqual(summary.load_service_w, {"l1": 100, "l2": 100})
        self.assertEqual(summary.source_power_w, {"ups": 100, "utility": 100})

    def test_three_feed_design_loses_nothing_when_a_path_is_lost(self) -> None:
        data = three_feeds()
        snapshot = parse_snapshot(data)
        state = initial_state(snapshot)
        state.out_of_service["pdu-c"].add(Availability.FAILED)
        summary = solve_capacity(snapshot, state)
        self.assertEqual(
            summary.load_service_w, {"load-1": 600_000, "load-2": 600_000, "load-3": 600_000}
        )

    def test_each_three_by_three_network_serves_its_best_assignment(self) -> None:
        networks = [
            cells
            for cells in itertools.product((0, 1), repeat=9)
            if all(any(cells[3 * line : 3 * line + 3]) for line in range(3))
            and all(any(cells[line::3]) for line in range(3))
        ]
        self.assertEqual(len(networks), 265)
        missed = []
        for cells in networks:
            best = best_assignment(cells)
            for names in itertools.permutations((1, 2, 3)):
                served = solve(three_by_three(cells, names)).load_service_w
                if [served[f"load-{column}"] for column in range(3)] != best:
                    missed.append((cells, names))
        self.assertEqual(len(missed), 0, missed[:5])

    def test_allocation_matches_an_independent_oracle(self) -> None:
        rng = seeded(20261107)
        wrong = []
        for number in range(300):
            data = random_network(rng)
            expected = expected_power(data).load_service_w
            for _ in range(3):
                names = shuffled_names(rng, data)
                served = solve(renamed(data, names)).load_service_w
                if [served[names[load]] for load in expected] != list(expected.values()):
                    wrong.append((number, names, served, expected))
        self.assertEqual(len(wrong), 0, wrong[:2])

    def test_stored_output_is_served_minus_maximum_live_flow(self) -> None:
        rng = seeded(20261107)
        wrong = []
        discharging = 0
        for number in range(300):
            data = random_network(rng)
            expected = expected_power(data)
            summary = solve(renamed(data, shuffled_names(rng, data)))
            stored_w = sum(summary.source_power_w[name] for name in summary.battery_source_ids)
            if (summary.served_w - stored_w, stored_w) != (expected.live_w, expected.stored_w):
                wrong.append((number, summary.served_w, stored_w, expected))
            discharging += expected.stored_w > 0
        self.assertEqual(len(wrong), 0, wrong[:2])
        self.assertGreater(discharging, 30)

    def test_ups_units_supply_in_the_order_of_their_ids(self) -> None:
        rng = seeded(20261110)
        wrong = []
        for number in range(200):
            data = random_network(rng)
            data = renamed(data, shuffled_names(rng, data))
            expected = expected_power(data).stored_power_w
            summary = solve(data)
            power = {name: summary.source_power_w[name] for name in summary.battery_source_ids}
            if power != expected:
                wrong.append((number, power, expected))
        self.assertEqual(len(wrong), 0, wrong[:2])

    def test_the_reported_flows_balance_at_each_component(self) -> None:
        rng = seeded(20261109)
        for _ in range(100):
            data = random_network(rng)
            summary = solve(data)
            entering = Counter(summary.source_power_w)
            leaving = Counter(summary.load_service_w)
            ratings = {item["id"]: item["capacity_w"] for item in data["components"]}
            for connection in data["connections"]:
                flow_w = summary.connection_flow_w.get(connection["id"], 0)
                self.assertLessEqual(flow_w, connection["capacity_w"])
                leaving[connection["from_component"]] += flow_w
                entering[connection["to_component"]] += flow_w
            for name, rating_w in ratings.items():
                flow_w = summary.component_flow_w.get(name, 0)
                self.assertLessEqual(flow_w, rating_w)
                self.assertEqual([entering[name], leaving[name]], [flow_w, flow_w])

    def test_ambiguous_stored_split_is_reported(self) -> None:
        snapshot = parse_snapshot(load_path_strict(ALLOCATION / "stored-split.snapshot.json"))
        state = initial_state(snapshot)
        self.assertFalse(solve_capacity(snapshot, state).stored_split_unique)
        self.assertEqual(
            capacity.stored_split_ranges(snapshot, state), {"ups-1": (0, 100), "ups-2": (100, 200)}
        )
        state.connection_closed["ups-2-to-load-l"] = False
        self.assertTrue(solve_capacity(snapshot, state).stored_split_unique)
        self.assertEqual(capacity.stored_split_ranges(snapshot, state), {})

    def test_stored_split_ranges_match_an_independent_oracle(self) -> None:
        rng = seeded(20261108)
        wrong = []
        ambiguous = 0
        for number in range(300):
            data = random_network(rng)
            names = shuffled_names(rng, data)
            expected = {
                names[ups]: limits for ups, limits in expected_power(data).stored_ranges_w.items()
            }
            snapshot = parse_snapshot(renamed(data, names))
            state = initial_state(snapshot)
            unique = solve_capacity(snapshot, state).stored_split_unique
            ranges = capacity.stored_split_ranges(snapshot, state)
            if (unique, ranges) != (not expected, expected):
                wrong.append((number, unique, ranges, expected))
            ambiguous += bool(expected)
        self.assertEqual(len(wrong), 0, wrong[:2])
        self.assertGreater(ambiguous, 20)

    def test_a_rating_that_two_loads_share_goes_to_the_first(self) -> None:
        components = [
            ("utility-a", "utility", 100),
            ("utility-b", "utility", 30),
            ("shared-bus", "switchgear", 70),
            ("l1", "load", 60),
            ("l2", "load", 60),
        ]
        connections = [
            ("utility-a", "shared-bus", 100),
            ("shared-bus", "l1", 100),
            ("shared-bus", "l2", 100),
            ("utility-b", "l1", 20),
        ]
        # l1 takes 20 W from utility-b, so that 30 W of the bus are left for l2 and not 10 W.
        summary = solve(network_data(components, connections))
        self.assertEqual(summary.load_service_w, {"l1": 60, "l2": 30})
        self.assertEqual(summary.component_flow_w["shared-bus"], 70)
        self.assertEqual(summary.connection_flow_w["utility-b-to-l1"], 20)

    def test_loads_of_one_priority_go_by_service_order_and_then_by_id(self) -> None:
        def served(first: dict[str, int], second: dict[str, int]) -> dict[str, int]:
            return solve(
                network_data(
                    [
                        ("utility", "utility", 100),
                        ("load-a", "load", 80, first),
                        ("load-b", "load", 80, second),
                    ],
                    [("utility", "load-a", 100), ("utility", "load-b", 100)],
                )
            ).load_service_w

        tied = {"priority": 1, "service_order": 1}
        later = {"priority": 1, "service_order": 2}
        self.assertEqual(served(tied, tied), {"load-a": 80, "load-b": 20})
        self.assertEqual(served(later, tied), {"load-a": 20, "load-b": 80})

    def test_each_connection_that_can_carry_power_is_reported(self) -> None:
        data = load_path_strict(ALLOCATION / "two-feeds.snapshot.json")
        snapshot = parse_snapshot(data)
        state = initial_state(snapshot)
        state.demand_w = {"critical-load": 0, "lab-load": 0}
        state.connection_closed["bus-x-to-lab-load"] = False
        state.out_of_service["bus-y"].add(Availability.FAILED)
        summary = solve_capacity(snapshot, state)
        self.assertEqual(
            summary.connection_flow_w, {"utility-1-to-bus-x": 0, "bus-x-to-critical-load": 0}
        )
        self.assertEqual(summary.source_power_w, {"utility-1": 0, "utility-2": 0})

    def test_a_path_serves_the_whole_demand_whatever_its_buses_are_called(self) -> None:
        # The load on both buses has to take bus Y for the other to fit on bus X.
        for x, y in (("bus-1", "bus-2"), ("bus-2", "bus-1")):
            summary = solve(
                network_data(
                    [
                        ("utility", "utility", 200, {"path": "A"}),
                        (x, "switchgear", 100, {"path": "A"}),
                        (y, "switchgear", 100, {"path": "A"}),
                        ("l1", "load", 100),
                        ("l2", "load", 100),
                    ],
                    [
                        ("utility", x, 100),
                        ("utility", y, 100),
                        (x, "l1", 100),
                        (y, "l1", 100),
                        (x, "l2", 100),
                    ],
                )
            )
            self.assertEqual(summary.redundancy_state, "single_path")


if __name__ == "__main__":
    unittest.main()
