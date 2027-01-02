// The figures of the end of a study, read by Node without a document:
// node --test "tests/web/*.test.js"
import assert from "node:assert/strict";
import test from "node:test";

// The module is loaded inside each test, so a test fails on its own when the module is missing.
const load = () => import("../../web/study-end.js");

const INPUTS = ["snapshot:reference-2n", "scenario:made-up"];
const HEAD =
  "end_of_study time_ms=600000 demand_w=1600000 served_w=800000 unserved_w=800000 " +
  "transitions=1 ups_units=2";
const EMPTY = "component:ups-a energy_mj=0 in_service=true battery_w=0";
const FULL = "component:ups-b energy_mj=432000000000 in_service=true battery_w=0";
const DISCHARGING =
  "component:ups-a energy_mj=800000000 in_service=true battery_w=800000 remaining_ms=1000";

const entryOf = (...references) => ({
  formula: "made up",
  input_refs: [...INPUTS, ...references],
  event_refs: [],
  summary: "Made up.",
});

const unit = (fields = {}) => ({
  id: "ups-a",
  energyMj: 432000000000,
  inService: true,
  batteryW: 0,
  remainingMs: null,
  ...fields,
});

test("the figures of an entry are read", async () => {
  const { studyEndOf } = await load();
  assert.deepEqual(studyEndOf(entryOf(HEAD, EMPTY, FULL)), {
    timeMs: 600000,
    demandW: 1600000,
    servedW: 800000,
    unservedW: 800000,
    transitions: 1,
    units: [unit({ energyMj: 0 }), unit({ id: "ups-b" })],
  });
});

test("a battery that supplies has its power and the time that it lasts", async () => {
  const { studyEndOf } = await load();
  const [first] = studyEndOf(entryOf(HEAD, DISCHARGING, FULL)).units;
  assert.deepEqual(first, unit({ energyMj: 800000000, batteryW: 800000, remainingMs: 1000 }));
  const spent = DISCHARGING.replace("remaining_ms=1000", "remaining_ms=0");
  assert.equal(studyEndOf(entryOf(HEAD, spent, FULL)).units[0].remainingMs, 0);
});

test("a unit that is out of service and a design without a UPS are read", async () => {
  const { studyEndOf } = await load();
  const out = EMPTY.replace("in_service=true", "in_service=false");
  assert.equal(studyEndOf(entryOf(HEAD, out, FULL)).units[0].inService, false);
  assert.deepEqual(studyEndOf(entryOf(HEAD.replace("ups_units=2", "ups_units=0"))).units, []);
});

test("an entry with a string that is not in the form is refused as a whole", async () => {
  const { studyEndOf } = await load();
  const refused = [
    [HEAD],
    [HEAD, EMPTY],
    [HEAD, EMPTY, FULL, FULL],
    [EMPTY, HEAD, FULL],
    [EMPTY, FULL],
    [],
    [HEAD.replace("served_w=800000", "served_w=800001"), EMPTY, FULL],
    [HEAD.replace("time_ms=600000", "time_ms=600,000"), EMPTY, FULL],
    [HEAD.replace("time_ms=600000", "time_ms=-1"), EMPTY, FULL],
    [HEAD.replace("transitions=1", "transitions=01"), EMPTY, FULL],
    [HEAD.replace("transitions=1", "events=1"), EMPTY, FULL],
    [HEAD.replace(" served_w=800000 unserved_w=800000", " unserved_w=800000 served_w=800000"), EMPTY, FULL],
    [`${HEAD} more=1`, EMPTY, FULL],
    [`${HEAD}\n`, EMPTY, FULL],
    [HEAD.replace(" demand_w", "  demand_w"), EMPTY, FULL],
    [HEAD, EMPTY.replace("ups-a", "-ups"), FULL],
    [HEAD, EMPTY.replace("ups-a", "u".repeat(65)), FULL],
    [HEAD, EMPTY.replace("component:", ""), FULL],
    [HEAD, EMPTY.replace("energy_mj=0", "energy_mj=0.5"), FULL],
    [HEAD, EMPTY.replace("energy_mj=0", "energy_mj="), FULL],
    [HEAD, EMPTY.replace("in_service=true", "in_service=yes"), FULL],
    [HEAD, `${EMPTY} remaining_ms=1000`, FULL],
    [HEAD, DISCHARGING.replace(" remaining_ms=1000", ""), FULL],
    [HEAD, `${EMPTY} `, FULL],
    [HEAD, null, FULL],
    [HEAD, 7, FULL],
  ];
  for (const references of refused) {
    assert.equal(studyEndOf(entryOf(...references)), null, JSON.stringify(references));
  }
  for (const [snapshot, scenario] of [["made-up", INPUTS[1]], [INPUTS[0], "made-up"]]) {
    const entry = { ...entryOf(), input_refs: [snapshot, scenario, HEAD, EMPTY, FULL] };
    assert.equal(studyEndOf(entry), null);
  }
});

test("an entry without a list of strings is refused", async () => {
  const { studyEndOf } = await load();
  for (const entry of [undefined, null, {}, { input_refs: null }, { input_refs: HEAD }, "text", 7]) {
    assert.equal(studyEndOf(entry), null);
  }
});

test("each unit is of one kind", async () => {
  const { unitKind } = await load();
  assert.equal(unitKind(unit()), "stored");
  assert.equal(unitKind(unit({ energyMj: 0 })), "empty");
  assert.equal(unitKind(unit({ batteryW: 800000, remainingMs: 540000 })), "discharging");
  assert.equal(unitKind(unit({ inService: false })), "out");
  assert.equal(unitKind(unit({ inService: false, energyMj: 0 })), "out_empty");
});

test("the look is that of the most severe thing that the study leaves", async () => {
  const { studyEndLook } = await load();
  const look = (unservedW, ...units) => studyEndLook({ unservedW, units });
  const discharging = unit({ batteryW: 1, remainingMs: 1 });
  assert.equal(look(0), "success");
  assert.equal(look(0, unit(), unit()), "success");
  for (const other of [unit({ energyMj: 0 }), unit({ inService: false }), discharging]) {
    assert.equal(look(0, unit(), other), "warning");
    assert.equal(look(1, unit(), other), "error");
  }
  assert.equal(look(1), "error");
  assert.equal(look(1, unit()), "error");
});
