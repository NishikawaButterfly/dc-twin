"""A run stops for a time between two milliseconds only when a battery gets there.

Each unit here feeds its own load, so the time at which its utility is away and the demand of that
load say what its battery supplies. The expected values come from those alone, as fractions, and
share no code with the engine.
"""

from __future__ import annotations

import random
import unittest
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction
from typing import Any

from dc_twin.engine import simulate
from dc_twin.errors import ContractError
from dc_twin.validation import parse_scenario, parse_snapshot
from tests.helpers import (
    minimal_scenario_data,
    network_data,
    reference_scenario_data,
    reference_snapshot_data,
    seeded,
    status_event,
)

LOW, EMPTY = "ups_low_energy", "ups_depleted"
LABELS = {LOW: "low-energy threshold", EMPTY: "depletion"}
# The battery of each unit of the 2N reference design: 120 kWh, with its threshold at 20%.
FULL_MJ = 432_000_000_000
THRESHOLD_MJ = 86_400_000_000


@dataclass(frozen=True)
class Span:
    """A time in which a battery has to supply a power."""

    start_ms: int
    end_ms: int
    power_w: int

    @property
    def energy_mj(self) -> int:
        return self.power_w * (self.end_ms - self.start_ms)


@dataclass(frozen=True)
class Battery:
    """What a battery does in its spans, at any time and not only at whole milliseconds."""

    usable_mj: int
    threshold_mj: int
    spans: Sequence[Span]

    def left_mj(self, time_ms: int) -> int:
        """Give what is stored at a time."""
        past = (Span(s.start_ms, min(s.end_ms, time_ms), s.power_w) for s in self.spans)
        return max(0, self.usable_mj - sum(s.energy_mj for s in past if s.end_ms > s.start_ms))

    def times(self) -> list[tuple[Fraction, Span, str]]:
        """Give when it would reach its threshold and be empty at the power of each span.

        The times that are not after the end of their span are the ones that come.
        """
        found = []
        for span in self.spans:
            left = self.left_mj(span.start_ms)
            for kind, level in ((LOW, self.threshold_mj), (EMPTY, 0)):
                if left > level:
                    found.append((span.start_ms + Fraction(left - level, span.power_w), span, kind))
        return found

    def milestones(self) -> list[tuple[Fraction, str]]:
        return [(time_ms, kind) for time_ms, span, kind in self.times() if time_ms <= span.end_ms]

    def passes_over_a_fraction(self) -> bool:
        """Say whether a time between two milliseconds belongs to a span that ends before it."""
        return any(
            time_ms > span.end_ms and time_ms.denominator > 1
            for time_ms, span, _kind in self.times()
        )


def stop_message(ups_id: str, kind: str) -> str:
    return (
        f"{ups_id} reaches {LABELS[kind]} between millisecond boundaries; "
        "v1 requires exact ms-grid milestones."
    )


def event(time_ms: int, kind: str, component_id: str) -> dict[str, Any]:
    return status_event(time_ms, kind, component_id) | {"id": f"{kind}-{component_id}-{time_ms}"}


def loss(time_ms: int, path: str = "a") -> dict[str, Any]:
    return event(time_ms, "component_failure", f"utility-{path}")


def restore(time_ms: int, path: str = "a") -> dict[str, Any]:
    return event(time_ms, "component_restore", f"utility-{path}")


def load_step(time_ms: int, load_id: str, demand_w: int) -> dict[str, Any]:
    return {
        "id": f"step-{load_id}-{time_ms}",
        "time_ms": time_ms,
        "kind": "load_step",
        "component_id": load_id,
        "demand_w": demand_w,
    }


def paths(batteries: Mapping[str, tuple[int, int]], demand_w: int = 80) -> dict[str, Any]:
    """Build a utility, a UPS and a load for each name, with (usable_energy_mj, threshold_pct)."""
    limit_w = 10**10
    return network_data(
        [
            unit
            for name, (usable_mj, threshold_pct) in batteries.items()
            for unit in (
                (f"utility-{name}", "utility", limit_w),
                (
                    f"ups-{name}",
                    "ups",
                    limit_w,
                    {"usable_energy_mj": usable_mj, "low_energy_threshold_pct": threshold_pct},
                ),
                (f"load-{name}", "load", limit_w, {"demand_w": demand_w}),
            )
        ],
        [
            (left, right, limit_w)
            for name in batteries
            for left, right in (
                (f"utility-{name}", f"ups-{name}"),
                (f"ups-{name}", f"load-{name}"),
            )
        ],
    )


class MilestoneTests(unittest.TestCase):
    maxDiff = None

    def run_events(
        self, design: dict[str, Any], *events: dict[str, Any], **fields: Any
    ) -> dict[str, Any]:
        snapshot = parse_snapshot(design)
        scenario = minimal_scenario_data(events=[*events]) | fields
        return simulate(snapshot, parse_scenario(scenario, snapshot))

    def run_reference(self, *events: dict[str, Any], **fields: Any) -> dict[str, Any]:
        """Run the 2N reference design, for 600 s unless the fields say another time."""
        healthy = reference_scenario_data("healthy.scenario.json")
        return self.run_events(
            reference_snapshot_data(), **healthy | {"events": [*events]} | fields
        )

    def assert_stops(
        self, ups_id: str, kind: str, design: dict[str, Any], *events: Any, **fields: Any
    ) -> None:
        with self.assertRaises(ContractError) as stopped:
            self.run_events(design, *events, **fields)
        self.assertEqual(
            (stopped.exception.code, stopped.exception.message),
            ("scenario.temporal_precision", stop_message(ups_id, kind)),
        )

    def milestones(self, result: dict[str, Any]) -> list[tuple[int, str, str]]:
        return [
            (item["time_ms"], item["event_kind"], item["target_id"])
            for item in result["transitions"]
            if item["event_kind"] in LABELS
        ]

    def assert_follows(self, result: dict[str, Any], batteries: Mapping[str, Battery]) -> None:
        """Compare the energy at the end of each step, the milestones and what is not served."""
        for segment in result["timeline"]:
            time_ms = segment["end_ms"]
            self.assertEqual(
                segment["battery_energy_mj"],
                {ups_id: battery.left_mj(time_ms) for ups_id, battery in batteries.items()},
                time_ms,
            )
        # At one time the thresholds come before the batteries that empty, each by UPS ID.
        expected = sorted(
            (time_ms, kind == EMPTY, ups_id)
            for ups_id, battery in batteries.items()
            for time_ms, kind in battery.milestones()
        )
        self.assertEqual(
            self.milestones(result),
            [(time_ms, EMPTY if empty else LOW, ups_id) for time_ms, empty, ups_id in expected],
        )
        horizon_ms = result["scenario"]["horizon_ms"]
        unserved_mj = sum(
            sum(span.energy_mj for span in battery.spans)
            - (battery.usable_mj - battery.left_mj(horizon_ms))
            for battery in batteries.values()
        )
        self.assertEqual(result["metrics"]["unserved_energy_mj"], unserved_mj)


class ThresholdThatNeverComesTests(MilestoneTests):
    """Runs that end, or whose supply returns, before a battery is low or empty."""

    def short_supply(self, demand_w: int, *, returns: bool) -> tuple[dict[str, Any], Battery]:
        """Supply load 1 from UPS A for 10 s, until utility A returns or the study ends."""
        events = [load_step(0, "it-load-1", demand_w), loss(60_000), restore(70_000)]
        span = Span(60_000, 70_000, demand_w)
        if not returns:
            events = [events[0], loss(590_000)]
            span = Span(590_000, 600_000, demand_w)
        return self.run_reference(*events), Battery(FULL_MJ, THRESHOLD_MJ, [span])

    def test_supply_that_returns_before_the_threshold_does_not_stop_the_run(self) -> None:
        result, battery = self.short_supply(700_000, returns=True)

        self.assertEqual(battery.times()[0][0] - 60_000, Fraction(345_600_000_000, 700_000))
        self.assertTrue(battery.passes_over_a_fraction())
        self.assert_follows(result, {"ups-a": battery, "ups-b": Battery(FULL_MJ, THRESHOLD_MJ, [])})
        self.assertEqual(
            result["timeline"][-1]["battery_energy_mj"],
            {"ups-a": 425_000_000_000, "ups-b": 432_000_000_000},
        )
        self.assertEqual(
            [(item["time_ms"], item["event_kind"]) for item in result["transitions"]],
            [
                (0, "system_initialization"),
                (0, "load_step"),
                (60_000, "component_failure"),
                (70_000, "component_restore"),
            ],
        )
        self.assertEqual([alarm["code"] for alarm in result["alarms"]], ["component_failed"])

    def test_study_that_ends_before_the_threshold_runs(self) -> None:
        result, battery = self.short_supply(700_000, returns=False)

        self.assertEqual(battery.times()[0][0] - 600_000, Fraction(3_386_000, 7))
        self.assertTrue(battery.passes_over_a_fraction())
        self.assert_follows(result, {"ups-a": battery, "ups-b": Battery(FULL_MJ, THRESHOLD_MJ, [])})
        self.assertEqual(
            result["timeline"][-1]["battery_energy_mj"],
            {"ups-a": 425_000_000_000, "ups-b": 432_000_000_000},
        )
        self.assertEqual([alarm["code"] for alarm in result["alarms"]], ["component_failed"])
        self.assertIn(
            "component:ups-a energy_mj=425000000000 in_service=true battery_w=700000 "
            "remaining_ms=607142",
            result["explanations"]["end_of_study"]["input_refs"],
        )

    def test_each_demand_of_a_sweep_runs(self) -> None:
        for returns in (True, False):
            for demand_w in range(700_000, 800_001, 5_000):
                with self.subTest(returns=returns, demand_w=demand_w):
                    result, battery = self.short_supply(demand_w, returns=returns)

                    self.assertEqual(battery.milestones(), [])
                    self.assertEqual(battery.left_mj(600_000), FULL_MJ - demand_w * 10_000)
                    self.assert_follows(
                        result, {"ups-a": battery, "ups-b": Battery(FULL_MJ, THRESHOLD_MJ, [])}
                    )

    def test_end_of_a_battery_that_never_comes_does_not_stop_the_run(self) -> None:
        # At 80 W the battery is low after 100 ms, and would be empty after 111.1 ms.
        battery = Battery(8_888, 888, [Span(200, 311, 80)])
        self.assertEqual(battery.times()[1][0], Fraction(3_111, 10))

        for name, events, fields in (
            ("the supply returns", [loss(200), restore(311)], {}),
            ("the study ends", [loss(200)], {"horizon_ms": 311}),
        ):
            with self.subTest(name):
                result = self.run_events(paths({"a": (8_888, 10)}), *events, **fields)

                self.assert_follows(result, {"ups-a": battery})
                self.assertEqual(self.milestones(result), [(300, LOW, "ups-a")])
                self.assertEqual(result["timeline"][-1]["battery_energy_mj"], {"ups-a": 8})

    def test_time_is_calculated_again_at_the_power_of_each_step(self) -> None:
        # At 70 W the threshold would come after 57.1 ms. The power is 80 W from 40 ms on, and
        # the 1,200 mJ that are then above the threshold last for 15 ms.
        design = paths({"a": (8_000, 50)}, demand_w=70)

        result = self.run_events(design, loss(0), load_step(40, "load-a", 80), horizon_ms=100)

        self.assertEqual(self.milestones(result), [(55, LOW, "ups-a")])
        self.assert_follows(
            result, {"ups-a": Battery(8_000, 4_000, [Span(0, 40, 70), Span(40, 100, 80)])}
        )


class TimeBetweenMillisecondsTests(MilestoneTests):
    """Runs in which a battery is low or empty between two milliseconds still stop."""

    def test_threshold_inside_a_step_stops_the_run(self) -> None:
        events = [load_step(0, "it-load-1", 700_000), loss(60_000)]
        fields = reference_scenario_data("healthy.scenario.json")
        # UPS A is low 493,714.3 ms after the loss, so at 553,714.3 ms.
        for name, more, horizon_ms in (
            ("until the end", [], 600_000),
            ("until the supply returns", [restore(580_000)], 600_000),
            ("until the next millisecond", [restore(553_715)], 600_000),
            ("until the end, one millisecond later", [], 553_715),
        ):
            with self.subTest(name):
                self.assert_stops(
                    "ups-a",
                    LOW,
                    reference_snapshot_data(),
                    **fields | {"events": [*events, *more], "horizon_ms": horizon_ms},
                )
        for name, more, horizon_ms in (
            ("the supply returns just before", [restore(553_714)], 600_000),
            ("the study ends just before", [], 553_714),
        ):
            with self.subTest(name):
                result = self.run_reference(*events, *more, horizon_ms=horizon_ms)
                self.assertEqual(self.milestones(result), [])

    def test_end_of_a_battery_inside_a_step_stops_the_run(self) -> None:
        design = paths({"a": (8_888, 10)})
        # Its threshold, at 300 ms, is whole. It would be empty at 311.1 ms.
        for name, events, fields in (
            ("until the end", [loss(200)], {}),
            ("until the next millisecond", [loss(200), restore(312)], {}),
            ("until the end, one millisecond later", [loss(200)], {"horizon_ms": 312}),
        ):
            with self.subTest(name):
                self.assert_stops("ups-a", EMPTY, design, *events, **fields)

    def test_a_step_of_the_output_resolution_changes_nothing(self) -> None:
        # The time lies in the first step for some of these, and in a later one for the others.
        for resolution_ms in (1, 7, 50, 51, 100, 1_000):
            with self.subTest(resolution_ms=resolution_ms):
                fields = {"resolution_ms": resolution_ms}
                design = paths({"a": (8_080, 50)})
                self.assert_stops("ups-a", LOW, design, loss(0), **fields)
                result = self.run_events(design, loss(0), restore(50), **fields)
                self.assert_follows(result, {"ups-a": Battery(8_080, 4_040, [Span(0, 50, 80)])})

    def test_a_billionth_of_a_millisecond_before_an_event_is_not_the_event(self) -> None:
        # The supply lasts for 400,000,000 ms. A floating-point number has no place for a billionth
        # of a millisecond beside that.
        start_ms, power_w = 1_000, 10**9
        end_ms = start_ms + 400_000_000
        above_mj = power_w * 400_000_000
        for name, events, horizon_ms in (
            ("the supply returns", [loss(start_ms), restore(end_ms)], end_ms + 1_000),
            ("the study ends", [loss(start_ms)], end_ms),
        ):
            fields = {"horizon_ms": horizon_ms, "resolution_ms": horizon_ms}
            for difference_mj, milestones in ((0, [(end_ms, LOW, "ups-a")]), (1, [])):
                with self.subTest(name, difference_mj=difference_mj):
                    usable_mj = 2 * (above_mj + difference_mj)
                    design = paths({"a": (usable_mj, 50)}, demand_w=power_w)
                    result = self.run_events(design, *events, **fields)
                    self.assertEqual(self.milestones(result), milestones)
                    self.assert_follows(
                        result,
                        {
                            "ups-a": Battery(
                                usable_mj, usable_mj // 2, [Span(start_ms, end_ms, power_w)]
                            )
                        },
                    )
            with self.subTest(name, difference_mj=-1):
                design = paths({"a": (2 * (above_mj - 1), 50)}, demand_w=power_w)
                self.assert_stops("ups-a", LOW, design, *events, **fields)


class WholeMilestoneTests(MilestoneTests):
    """What falls on a whole millisecond is recorded there, also with an event or at the end."""

    def test_supply_that_returns_around_a_whole_threshold(self) -> None:
        # UPS A carries 800 kW and is low 432 s after the loss.
        for restored_ms, milestones in (
            (491_999, []),
            (492_000, [(492_000, LOW, "ups-a")]),
            (492_001, [(492_000, LOW, "ups-a")]),
        ):
            with self.subTest(restored_ms=restored_ms):
                result = self.run_reference(loss(60_000), restore(restored_ms))

                self.assertEqual(self.milestones(result), milestones)
                span = Span(60_000, restored_ms, 800_000)
                self.assert_follows(
                    result,
                    {
                        "ups-a": Battery(FULL_MJ, THRESHOLD_MJ, [span]),
                        "ups-b": Battery(FULL_MJ, THRESHOLD_MJ, []),
                    },
                )

    def test_threshold_on_an_event_comes_before_it(self) -> None:
        result = self.run_reference(loss(60_000), restore(492_000))

        self.assertEqual(
            [item["event_id"] for item in result["transitions"] if item["time_ms"] == 492_000],
            ["system.ups_low_energy.ups-a.492000", "component_restore-utility-a-492000"],
        )
        [low] = [alarm for alarm in result["alarms"] if alarm["code"] == LOW]
        self.assertEqual((low["time_ms"], low["severity"]), (492_000, "warning"))

    def test_study_that_ends_around_a_whole_threshold(self) -> None:
        for horizon_ms, milestones in (
            (491_999, []),
            (492_000, [(492_000, LOW, "ups-a")]),
            (492_001, [(492_000, LOW, "ups-a")]),
        ):
            with self.subTest(horizon_ms=horizon_ms):
                result = self.run_reference(loss(60_000), horizon_ms=horizon_ms)

                self.assertEqual(self.milestones(result), milestones)
                self.assertEqual(result["timeline"][-1]["end_ms"], horizon_ms)
                left_mj = FULL_MJ - 800_000 * (horizon_ms - 60_000)
                self.assertEqual(result["timeline"][-1]["battery_energy_mj"]["ups-a"], left_mj)

    def test_supply_that_returns_around_a_whole_end_of_a_battery(self) -> None:
        for restored_ms, milestones, unserved_mj in (
            (299, [(250, LOW, "ups-a")], 0),
            (300, [(250, LOW, "ups-a"), (300, EMPTY, "ups-a")], 0),
            (301, [(250, LOW, "ups-a"), (300, EMPTY, "ups-a")], 80),
        ):
            with self.subTest(restored_ms=restored_ms):
                result = self.run_events(paths({"a": (8_000, 50)}), loss(200), restore(restored_ms))

                self.assertEqual(self.milestones(result), milestones)
                self.assertEqual(result["metrics"]["unserved_energy_mj"], unserved_mj)
                span = Span(200, restored_ms, 80)
                self.assert_follows(result, {"ups-a": Battery(8_000, 4_000, [span])})


class SeveralBatteriesTests(MilestoneTests):
    """The first milestone of all the units ends the step, and it alone has to be whole."""

    def test_later_fraction_that_never_comes_does_not_stop_the_run(self) -> None:
        # One unit is low at 50 ms and empty at 100 ms. The other would be low at 150.5 ms.
        whole, fraction = (8_000, 50), (24_080, 50)
        for first, second in (("a", "b"), ("b", "a")):
            with self.subTest(first=first):
                result = self.run_events(
                    paths({first: whole, second: fraction}),
                    loss(0, first),
                    loss(0, second),
                    restore(150, second),
                )

                self.assertEqual(
                    self.milestones(result),
                    [(50, LOW, f"ups-{first}"), (100, EMPTY, f"ups-{first}")],
                )
                self.assert_follows(
                    result,
                    {
                        f"ups-{first}": Battery(8_000, 4_000, [Span(0, 1_000, 80)]),
                        f"ups-{second}": Battery(24_080, 12_040, [Span(0, 150, 80)]),
                    },
                )

    def test_fraction_that_comes_first_stops_the_run(self) -> None:
        # One unit would be low at 50.5 ms, and the other is low at 100 ms.
        for first, second in (("a", "b"), ("b", "a")):
            with self.subTest(first=first):
                self.assert_stops(
                    f"ups-{first}",
                    LOW,
                    paths({first: (8_080, 50), second: (16_000, 50)}),
                    loss(0, first),
                    loss(0, second),
                )

    def test_later_fraction_stops_the_run_when_its_time_comes(self) -> None:
        for first, second in (("a", "b"), ("b", "a")):
            with self.subTest(first=first):
                self.assert_stops(
                    f"ups-{second}",
                    LOW,
                    paths({first: (8_000, 50), second: (24_080, 50)}),
                    loss(0, first),
                    loss(0, second),
                )

    def test_of_two_fractions_the_earlier_one_stops_the_run(self) -> None:
        # The times are 400,000,000 ms less 1 and less 2 billionths. A floating-point number has
        # no place for the difference.
        start_ms, power_w = 1_000, 10**9
        fields = {"horizon_ms": 400_002_000, "resolution_ms": 400_002_000}
        for first, second in (("a", "b"), ("b", "a")):
            above_mj = {first: power_w * 400_000_000 - 2, second: power_w * 400_000_000 - 1}
            with self.subTest(first=first):
                self.assert_stops(
                    f"ups-{first}",
                    LOW,
                    paths({name: (2 * above_mj[name], 50) for name in "ab"}, demand_w=power_w),
                    loss(start_ms, "a"),
                    loss(start_ms, "b"),
                    **fields,
                )

    def test_unit_that_empties_changes_the_time_of_the_other(self) -> None:
        # UPS A gives its 70 W to the load of 150 W, and is empty at 100 ms. UPS B gives 80 W, and
        # then 150 W. At 80 W it would be low at 476.9 ms. At 150 W it is low at 301 ms. The step
        # from 0 ms would last until 500 ms, so that the first of these times lies inside it.
        design = network_data(
            [
                ("utility", "utility", 200),
                ("ups-a", "ups", 70, {"usable_energy_mj": 7_000, "low_energy_threshold_pct": 50}),
                ("ups-b", "ups", 200, {"usable_energy_mj": 76_300, "low_energy_threshold_pct": 50}),
                ("load", "load", 150),
            ],
            [
                ("utility", "ups-a", 200),
                ("utility", "ups-b", 200),
                ("ups-a", "load", 200),
                ("ups-b", "load", 200),
            ],
        )

        result = self.run_events(
            design,
            event(0, "component_failure", "utility"),
            horizon_ms=500,
            resolution_ms=500,
        )

        self.assertEqual(
            self.milestones(result),
            [(50, LOW, "ups-a"), (100, EMPTY, "ups-a"), (301, LOW, "ups-b")],
        )
        self.assertEqual(
            result["timeline"][-1]["battery_energy_mj"],
            {"ups-a": 0, "ups-b": 76_300 - 80 * 100 - 150 * 400},
        )
        self.assertEqual(result["metrics"]["unserved_energy_mj"], 0)


class GeneratedRunTests(MilestoneTests):
    def test_a_run_stops_exactly_when_a_battery_reaches_a_fraction(self) -> None:
        stopped = ran_with_milestones = passed_over = 0
        for seed in range(400):
            rng = seeded(seed)
            design, scenario, batteries = self.made_up(rng)
            fractions = [
                (time_ms, ups_id, kind == EMPTY, kind)
                for ups_id, battery in batteries.items()
                for time_ms, kind in battery.milestones()
                if time_ms.denominator > 1
            ]
            with self.subTest(seed=seed):
                if fractions:
                    stopped += 1
                    _time_ms, ups_id, _empty, kind = min(fractions)
                    self.assert_stops(ups_id, kind, design, **scenario)
                else:
                    ran_with_milestones += any(b.milestones() for b in batteries.values())
                    passed_over += any(b.passes_over_a_fraction() for b in batteries.values())
                    self.assert_follows(self.run_events(design, **scenario), batteries)
        # Each kind of run is there, and often.
        self.assertGreater(stopped, 50)
        self.assertGreater(ran_with_milestones, 50)
        self.assertGreater(passed_over, 50)

    def made_up(
        self, rng: random.Random
    ) -> tuple[dict[str, Any], dict[str, Any], dict[str, Battery]]:
        """Build one to three units whose utilities fail and return, and whose loads change."""
        horizon_ms = rng.choice((1_000, rng.randint(200, 1_000)))
        # Round values give milestones on whole milliseconds, and the others between them.
        grid_ms = rng.choice((1, 50))
        watts = rng.choice(((40, 80), (30, 70, 90)))
        energies = {
            name: (rng.choice((8_000 * rng.randint(1, 6), rng.randint(1, 50_000))), pct)
            for name in "abc"[: rng.randint(1, 3)]
            for pct in (rng.choice((10, 50, rng.randint(1, 99))),)
        }
        events = []
        batteries = {}
        for name, (usable_mj, threshold_pct) in energies.items():
            demand_w, away, spans, since_ms = 80, False, [], 0
            times = rng.sample(range(0, horizon_ms + 1, grid_ms), rng.randint(1, 5))
            for time_ms in sorted(times):
                if away and demand_w and time_ms > since_ms:
                    spans.append(Span(since_ms, time_ms, demand_w))
                since_ms = time_ms
                if rng.random() < 0.3:
                    demand_w = rng.choice((0, *watts))
                    events.append(load_step(time_ms, f"load-{name}", demand_w))
                else:
                    away = not away
                    events.append(loss(time_ms, name) if away else restore(time_ms, name))
            if away and demand_w and horizon_ms > since_ms:
                spans.append(Span(since_ms, horizon_ms, demand_w))
            batteries[f"ups-{name}"] = Battery(usable_mj, usable_mj * threshold_pct // 100, spans)
        scenario = minimal_scenario_data(events=events) | {
            "horizon_ms": horizon_ms,
            "resolution_ms": rng.randint(1, horizon_ms),
        }
        return paths(energies), scenario, batteries


if __name__ == "__main__":
    unittest.main()
