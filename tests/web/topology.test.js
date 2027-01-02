// The state of each component at a step, run by Node without a document:
// node --test "tests/web/*.test.js"
//
// topology-cases.json has the state that the engine had at each step, so the page and the engine
// cannot drift apart unseen. scripts/update_topology_cases.py writes it.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

// The module is loaded inside each test, so a test fails on its own when the module is missing.
const load = () => import("../../web/topology.js");

const ROOT = new URL("../../", import.meta.url);
const readJson = (path) => JSON.parse(readFileSync(new URL(path, ROOT), "utf8"));
const CASES = readJson("tests/web/topology-cases.json").cases.map((item) => ({
  ...item,
  design: readJson(item.snapshot),
  result: { transitions: item.transitions, timeline: item.steps },
}));

const sum = (values) => values.reduce((total, value) => total + value, 0);

// Calls check with each step of each case, what the engine gave there, and its place in words.
async function eachStep(check) {
  const { stateAt } = await load();
  let steps = 0;
  for (const { scenario, design, result } of CASES) {
    result.timeline.forEach((entry, step) => {
      const where = `${scenario} at ${entry.start_ms} ms`;
      check({ design, result, entry, where, state: stateAt(design, result, step) });
      steps += 1;
    });
  }
  assert.ok(steps > 50);
}

test("the state of each step is the one that the engine had", async () => {
  await eachStep(({ design, entry, state, where }) => {
    const { component_status, generator_running, connection_closed } = entry.state;
    assert.deepEqual(
      state.boxes.map(({ id, failed, maintenance, running }) => ({
        id,
        failed,
        maintenance,
        running,
      })),
      design.components.map(({ id }) => ({
        id,
        failed: component_status[id].split("+").includes("failed"),
        maintenance: component_status[id].split("+").includes("maintenance"),
        running: generator_running.includes(id),
      })),
      where,
    );
    const inService = (id) => component_status[id] === "available";
    assert.deepEqual(
      state.lines.map(({ id, from, to, kind }) => ({ id, from, to, open: kind === "open" })),
      design.connections.map(({ id, from_component: from, to_component: to }) => ({
        id,
        from,
        to,
        open: !(connection_closed[id] && inService(from) && inService(to)),
      })),
      where,
    );
  });
});

test("the demand of each load is the one that the engine had, or is not known", async () => {
  const unknown = [];
  await eachStep(({ design, result, entry, state, where }) => {
    const loads = design.components.filter(({ kind }) => kind === "load").map(({ id }) => id);
    assert.deepEqual(Object.keys(entry.state.demand_w), [...loads].sort(), where);
    for (const box of state.boxes) {
      assert.equal(Object.hasOwn(box, "wanted"), loads.includes(box.id), `${box.id}, ${where}`);
    }
    const stepped = result.transitions
      .filter((item) => item.event_kind === "load_step" && item.time_ms <= entry.start_ms)
      .map((item) => item.target_id);
    const hidden = entry.unserved_w > 0 && new Set(stepped).size > 1;
    for (const { id, wanted } of state.boxes.filter((box) => loads.includes(box.id))) {
      const expected = hidden && stepped.includes(id) ? null : entry.state.demand_w[id];
      assert.equal(wanted, expected, `${id}, ${where}`);
      if (expected === null) {
        unknown.push(`${id} at ${entry.start_ms} ms`);
      }
    }
  });
  // So both ways are tested.
  assert.ok(unknown.length > 0);
});

test("the power into a component is the power out of it", async () => {
  await eachStep(({ design, entry, state, where }) => {
    const supplied = sum(Object.values(entry.source_power_w));
    const received = sum(
      design.components
        .filter(({ kind }) => kind === "load")
        .map(({ id }) => state.boxes.find((box) => box.id === id).watts),
    );
    assert.equal(supplied, received, where);
    for (const { id, kind } of design.components) {
      const { watts } = state.boxes.find((box) => box.id === id);
      const passed = (end) =>
        sum(state.lines.filter((line) => line[end] === id).map((line) => line.watts ?? 0));
      const expected = kind === "load" ? passed("to") : passed("from");
      assert.equal(watts, expected, `${id}, ${where}`);
    }
  });
});

// A step at 0 ms in which the component under test, c, is fed by a source, s, over one connection.
function single(kind, options = {}) {
  const { fed = 0, own, energy, status = "available", demand, served, unserved } = options;
  const component = { id: "c", label: "C", kind, path: "A", initial_status: status };
  return {
    design: {
      components: [
        { id: "s", label: "S", kind: "utility", path: "A", initial_status: "available" },
        demand === undefined ? component : { ...component, demand_w: demand },
      ],
      connections: [{ id: "s-to-c", from_component: "s", to_component: "c" }],
    },
    entry: {
      start_ms: 0,
      demand_w: demand ?? 0,
      unserved_w: unserved ?? 0,
      battery_energy_mj: energy === undefined ? {} : { c: energy },
      source_power_w: own === undefined ? { s: fed } : { s: fed, c: own },
      load_service_w: served === undefined ? {} : { c: served },
      connection_flow_w: { "s-to-c": fed },
    },
  };
}

const events = (...kinds) =>
  kinds.map((event_kind) => ({ time_ms: 0, event_kind, target_id: "c" }));

// Each row of the table of states: the component, what happened to it, the kind of its box, its
// state words, whether the box itself has them, and its power.
const ROWS = [
  ["a bus that failed", single("switchgear"), events("component_failure"),
    "unavailable", ["code.failed"], true, 0],
  ["a bus that failed before the run", single("switchgear", { status: "failed" }), [],
    "unavailable", ["code.failed"], true, 0],
  ["a bus in maintenance", single("switchgear"), events("maintenance_start"),
    "unavailable", ["code.maintenance"], true, 0],
  ["a bus in maintenance before the run", single("switchgear", { status: "maintenance" }), [],
    "unavailable", ["code.maintenance"], true, 0],
  ["a bus that fails in maintenance", single("switchgear"),
    events("maintenance_start", "component_failure"),
    "unavailable", ["code.failed", "code.maintenance"], true, 0],
  ["a bus whose maintenance ends while it is failed", single("switchgear"),
    events("maintenance_start", "component_failure", "maintenance_end"),
    "unavailable", ["code.failed"], true, 0],
  ["a bus that was restored while it is in maintenance", single("switchgear"),
    events("component_failure", "maintenance_start", "component_restore"),
    "unavailable", ["code.maintenance"], true, 0],
  ["a bus that was restored", single("switchgear", { fed: 5 }),
    events("component_failure", "component_restore"),
    "available", ["code.in_service"], false, 5],
  ["a load that failed", single("load", { demand: 9, served: 0, unserved: 9 }),
    events("component_failure"),
    "unavailable", ["code.failed"], true, 0],
  ["a load without a demand", single("load", { demand: 0, served: 0 }), [],
    "idle", ["code.no_demand"], false, 0],
  ["a load that receives nothing", single("load", { demand: 9, served: 0, unserved: 9 }), [],
    "unavailable", ["topology.badge.unavailable"], false, 0],
  ["a load that receives less than its demand",
    single("load", { fed: 4, demand: 9, served: 4, unserved: 5 }), [],
    "constrained", ["topology.badge.constrained"], false, 4],
  ["a load that receives its demand", single("load", { fed: 9, demand: 9, served: 9 }), [],
    "available", ["topology.badge.available"], false, 9],
  ["a UPS that failed with an empty battery", single("ups", { energy: 0 }),
    events("component_failure"),
    "unavailable", ["code.failed"], true, 0],
  ["a UPS that supplies", single("ups", { own: 7, energy: 100 }), [],
    "constrained", ["code.battery_backed"], true, 7],
  // The energy is that of the end of the step, and the power holds during it.
  ["a UPS that supplies until its battery is empty", single("ups", { own: 7, energy: 0 }), [],
    "constrained", ["code.battery_backed"], true, 7],
  ["a UPS with an empty battery", single("ups", { energy: 0 }), [],
    "constrained", ["code.ups_depleted"], true, 0],
  ["a UPS with an empty battery that passes power on", single("ups", { fed: 7, energy: 0 }), [],
    "constrained", ["code.ups_depleted"], true, 7],
  ["a UPS that passes power on", single("ups", { fed: 7, energy: 100 }), [],
    "available", ["code.in_service"], false, 7],
  ["a UPS that could supply", single("ups", { own: 0, energy: 100 }), [],
    "idle", ["code.in_service"], false, 0],
  ["a generator that runs", single("generator", { own: 7 }), events("generator_running"),
    "available", ["code.generator_running"], true, 7],
  ["a generator that runs without a load", single("generator", { own: 0 }),
    events("generator_running"),
    "available", ["code.generator_running"], true, 0],
  ["a generator whose start failed", single("generator"), events("generator_start_failure"),
    "unavailable", ["code.failed"], true, 0],
  ["a generator that runs after a start that failed", single("generator", { own: 7 }),
    events("generator_start_failure", "generator_running"),
    "available", ["code.generator_running"], true, 7],
  ["a generator that fails while it runs", single("generator"),
    events("generator_running", "component_failure"),
    "unavailable", ["code.failed"], true, 0],
  ["a generator that is restored and was not started again", single("generator"),
    events("generator_running", "component_failure", "component_restore"),
    "idle", ["code.in_service"], false, 0],
  ["a generator after its maintenance", single("generator"),
    events("generator_running", "maintenance_start", "maintenance_end"),
    "idle", ["code.in_service"], false, 0],
  ["a generator that does not run", single("generator"), [],
    "idle", ["code.in_service"], false, 0],
  ["a utility that supplies", single("utility", { own: 7 }), [],
    "available", ["code.in_service"], false, 7],
  ["a utility without a load", single("utility", { own: 0 }), [],
    "idle", ["code.in_service"], false, 0],
  ...["ats", "sts", "transformer", "switchgear", "pdu"].flatMap((kind) => [
    [`a component of the kind ${kind} with power`, single(kind, { fed: 7 }), [],
      "available", ["code.in_service"], false, 7],
    [`a component of the kind ${kind} without power`, single(kind), [],
      "idle", ["code.in_service"], false, 0],
  ]),
];

test("each kind of component follows the table of states", async () => {
  const { stateAt } = await load();
  for (const [name, { design, entry }, transitions, kind, states, inBox, watts] of ROWS) {
    const { boxes } = stateAt(design, { transitions, timeline: [entry] }, 0);
    const box = boxes.find(({ id }) => id === "c");
    assert.deepEqual(
      { kind: box.kind, states: box.states, inBox: box.inBox, watts: box.watts },
      { kind, states, inBox, watts },
      name,
    );
  }
});

test("a line carries power, is ready or is open, as the flow of the step says", async () => {
  const { stateAt } = await load();
  const { design, entry } = single("pdu", { fed: 7 });
  const line = (connection_flow_w) =>
    stateAt(design, { transitions: [], timeline: [{ ...entry, connection_flow_w }] }, 0).lines;
  const ends = { id: "s-to-c", from: "s", to: "c" };
  assert.deepEqual(line({ "s-to-c": 7 }), [{ ...ends, kind: "carrying", watts: 7 }]);
  assert.deepEqual(line({ "s-to-c": 0 }), [{ ...ends, kind: "ready", watts: 0 }]);
  assert.deepEqual(line({}), [{ ...ends, kind: "open", watts: null }]);
});

test("an event counts from its own time on", async () => {
  const { stateAt } = await load();
  const { design, entry } = single("pdu");
  const transitions = [
    { time_ms: 10, event_kind: "component_failure", target_id: "c" },
    { time_ms: 20, event_kind: "component_restore", target_id: "c" },
  ];
  const timeline = [0, 9, 10, 19, 20].map((start_ms) => ({ ...entry, start_ms }));
  assert.deepEqual(
    timeline.map((_, step) => stateAt(design, { transitions, timeline }, step).boxes[1].failed),
    [false, false, true, true, false],
  );
});

test("a demand that the result does not say is not known", async () => {
  const { stateAt } = await load();
  const loadOf = (id, demand_w) => ({ id, kind: "load", initial_status: "available", demand_w });
  const design = {
    components: [loadOf("a", 10), loadOf("b", 20), loadOf("c", 30)],
    connections: [],
  };
  const wanted = (stepped, demand_w, load_service_w) => {
    const served = sum(Object.values(load_service_w));
    const entry = {
      start_ms: 5,
      demand_w,
      unserved_w: demand_w - served,
      battery_energy_mj: {},
      source_power_w: {},
      load_service_w,
      connection_flow_w: {},
    };
    const transitions = stepped.map((target_id) => ({
      time_ms: 5,
      event_kind: "load_step",
      target_id,
    }));
    const { boxes } = stateAt(design, { transitions, timeline: [entry] }, 0);
    return boxes.map((box) => [box.wanted, box.kind, box.states[0]]);
  };
  const available = "topology.badge.available";
  const constrained = "topology.badge.constrained";
  // No demand changed: the design says each one.
  assert.deepEqual(wanted([], 60, { a: 10, b: 20, c: 5 }), [
    [10, "available", available],
    [20, "available", available],
    [30, "constrained", constrained],
  ]);
  // One changed: it is the rest of the demand of the step.
  assert.deepEqual(wanted(["b"], 75, { a: 10, b: 20, c: 5 }), [
    [10, "available", available],
    [35, "constrained", constrained],
    [30, "constrained", constrained],
  ]);
  // Two changed in a shortage: nothing says how the rest is divided.
  assert.deepEqual(wanted(["a", "b"], 75, { a: 10, b: 20, c: 5 }), [
    [null, "unknown", "topology.badge.unknown"],
    [null, "unknown", "topology.badge.unknown"],
    [30, "constrained", constrained],
  ]);
  // Two changed and everything is served: each one receives its demand.
  assert.deepEqual(wanted(["a", "b"], 75, { a: 0, b: 45, c: 30 }), [
    [0, "idle", "code.no_demand"],
    [45, "available", available],
    [30, "available", available],
  ]);
});

test("the ID of a component or of a connection can be any name", async () => {
  // An object of JavaScript answers to these two names without having them.
  const { stateAt } = await load();
  const design = {
    components: [
      { id: "toString", kind: "utility", initial_status: "available" },
      { id: "constructor", kind: "ups", initial_status: "available" },
    ],
    connections: [{ id: "valueOf", from_component: "toString", to_component: "constructor" }],
  };
  const entry = { ...single("ups").entry, source_power_w: {}, connection_flow_w: {} };
  const { boxes, lines } = stateAt(design, { transitions: [], timeline: [entry] }, 0);
  assert.deepEqual(
    boxes.map(({ kind, watts }) => [kind, watts]),
    [["idle", 0], ["idle", 0]],
  );
  assert.deepEqual([lines[0].kind, lines[0].watts], ["open", null]);
});

// What the five reference scenarios show, by the start of the step. Each text is the kind of the
// box, its state words and its power in kW, for a load what it receives and its demand.
const PATH_A = ["ats-a", "transformer-a", "switchgear-a", "ups-a", "pdu-a"];
const PATH_B = ["ats-b", "transformer-b", "switchgear-b", "ups-b", "pdu-b"];
const LOADS = ["it-load-1", "it-load-2"];
const without = (ids, ...left) => ids.filter((id) => !left.includes(id));
const SERVED = "available topology.badge.available 800/800";
const UNSERVED = "unavailable topology.badge.unavailable 0/800";
const PASSES = (kw) => `available code.in_service ${kw}`;
const IDLE = "idle code.in_service 0";
const FAILED = "unavailable [code.failed] 0";
const MAINTENANCE = "unavailable [code.maintenance] 0";
const BATTERY = (kw) => `constrained [code.battery_backed] ${kw}`;
const DEPLETED = (kw) => `constrained [code.ups_depleted] ${kw}`;

const BOTH_PATHS = {
  boxes: {
    [PASSES(800)]: ["utility-a", ...PATH_A, "utility-b", ...PATH_B],
    [IDLE]: ["generator-a", "generator-b"],
    [SERVED]: LOADS,
  },
  lines: [14, 0, 6],
};
const MAINTENANCE_B = {
  boxes: {
    [PASSES(1600)]: ["utility-a", ...PATH_A],
    [IDLE]: ["generator-a", "generator-b", "utility-b", ...without(PATH_B, "pdu-b")],
    [MAINTENANCE]: ["pdu-b"],
    [SERVED]: LOADS,
  },
  lines: [9, 4, 7],
};
const LOSS_OF_A = {
  boxes: {
    [FAILED]: ["utility-a"],
    [BATTERY(1600)]: ["ups-a"],
    [PASSES(1600)]: ["pdu-a"],
    [IDLE]: [
      "generator-a", "generator-b", "utility-b",
      ...without(PATH_A, "ups-a", "pdu-a"), ...without(PATH_B, "pdu-b"),
    ],
    [MAINTENANCE]: ["pdu-b"],
    [SERVED]: LOADS,
  },
  lines: [5, 7, 8],
};
const LOSS_OF_N = {
  boxes: {
    [FAILED]: ["utility-n"],
    [BATTERY(1000)]: ["ups-n"],
    [PASSES(1000)]: ["pdu-n"],
    [IDLE]: ["transformer-n", "switchgear-n"],
    "available topology.badge.available 1000/1000": ["it-load-n"],
  },
  lines: [2, 2, 1],
};
const SCENARIOS = {
  "examples/synthetic/scenarios/healthy.scenario.json": { 0: BOTH_PATHS },
  "examples/synthetic/scenarios/composite-failure.scenario.json": {
    0: BOTH_PATHS,
    62: MAINTENANCE_B,
    120: LOSS_OF_A,
    135: {
      boxes: {
        ...LOSS_OF_A.boxes,
        [FAILED]: ["utility-a", "generator-a"],
        [IDLE]: without(LOSS_OF_A.boxes[IDLE], "generator-a"),
      },
      lines: [5, 7, 8],
    },
    390: {
      boxes: {
        [FAILED]: ["utility-a", "generator-a"],
        [DEPLETED(0)]: ["ups-a"],
        [IDLE]: [
          "generator-b", "utility-b",
          ...without(PATH_A, "ups-a"), ...without(PATH_B, "pdu-b"),
        ],
        [MAINTENANCE]: ["pdu-b"],
        [UNSERVED]: LOADS,
      },
      lines: [0, 12, 8],
    },
    420: {
      boxes: {
        [FAILED]: ["utility-a", "generator-a"],
        [DEPLETED(0)]: ["ups-a"],
        [IDLE]: ["generator-b", "utility-b", ...without(PATH_A, "ups-a"), ...PATH_B],
        [UNSERVED]: LOADS,
      },
      lines: [0, 13, 7],
    },
    422: {
      boxes: {
        [FAILED]: ["utility-a", "generator-a"],
        [DEPLETED(0)]: ["ups-a"],
        [IDLE]: ["generator-b", ...without(PATH_A, "ups-a")],
        [PASSES(1600)]: ["utility-b", ...PATH_B],
        [SERVED]: LOADS,
      },
      lines: [9, 4, 7],
    },
  },
  "examples/synthetic/scenarios/generator-success.scenario.json": {
    0: BOTH_PATHS,
    62: MAINTENANCE_B,
    120: LOSS_OF_A,
    135: {
      boxes: {
        [FAILED]: ["utility-a"],
        "available [code.generator_running] 1600": ["generator-a"],
        [PASSES(1600)]: PATH_A,
        [IDLE]: ["generator-b", "utility-b", ...without(PATH_B, "pdu-b")],
        [MAINTENANCE]: ["pdu-b"],
        [SERVED]: LOADS,
      },
      lines: [9, 4, 7],
    },
  },
  "examples/synthetic/scenarios/n-plus-1-ups-failure.scenario.json": {
    0: {
      boxes: {
        [PASSES(1600)]: ["utility-r", "switchgear-r-in", "switchgear-r-out", "pdu-r"],
        [PASSES(800)]: ["ups-r1", "ups-r2"],
        [IDLE]: ["ups-r3"],
        [SERVED]: ["it-load-r1", "it-load-r2"],
      },
      lines: [8, 0, 2],
    },
    120: {
      boxes: {
        [PASSES(800)]: ["utility-r", "switchgear-r-in", "ups-r1"],
        [PASSES(1600)]: ["switchgear-r-out", "pdu-r"],
        [FAILED]: ["ups-r2"],
        [BATTERY(800)]: ["ups-r3"],
        [SERVED]: ["it-load-r1", "it-load-r2"],
      },
      lines: [7, 0, 3],
    },
    150: {
      boxes: {
        [PASSES(1600)]: ["utility-r", "switchgear-r-in", "switchgear-r-out", "pdu-r"],
        [PASSES(800)]: ["ups-r1", "ups-r3"],
        [FAILED]: ["ups-r2"],
        [SERVED]: ["it-load-r1", "it-load-r2"],
      },
      lines: [8, 0, 2],
    },
  },
  "examples/synthetic/scenarios/n-utility-loss.scenario.json": {
    0: {
      boxes: {
        [PASSES(1000)]: ["utility-n", "transformer-n", "switchgear-n", "ups-n", "pdu-n"],
        "available topology.badge.available 1000/1000": ["it-load-n"],
      },
      lines: [5, 0, 0],
    },
    120: LOSS_OF_N,
    // The battery supplies until the end of this step, at which it is empty.
    299: LOSS_OF_N,
    300: {
      boxes: {
        [FAILED]: ["utility-n"],
        [DEPLETED(0)]: ["ups-n"],
        [IDLE]: ["transformer-n", "switchgear-n", "pdu-n"],
        "unavailable topology.badge.unavailable 0/1000": ["it-load-n"],
      },
      lines: [0, 4, 1],
    },
    420: {
      boxes: {
        [PASSES(1000)]: ["utility-n", "transformer-n", "switchgear-n", "pdu-n"],
        [DEPLETED(1000)]: ["ups-n"],
        "available topology.badge.available 1000/1000": ["it-load-n"],
      },
      lines: [5, 0, 0],
    },
  },
};

function shown({ boxes, lines }) {
  const kw = (watts) => watts / 1_000;
  const found = {};
  for (const { id, kind, states, inBox, watts, wanted } of boxes) {
    const words = inBox ? `[${states.join(" ")}]` : states.join(" ");
    const power = wanted === undefined ? kw(watts) : `${kw(watts)}/${kw(wanted)}`;
    (found[`${kind} ${words} ${power}`] ??= []).push(id);
  }
  const count = (kind) => lines.filter((line) => line.kind === kind).length;
  return { boxes: sorted(found), lines: ["carrying", "ready", "open"].map(count) };
}

function sorted(groups) {
  return Object.fromEntries(Object.entries(groups).map(([text, ids]) => [text, [...ids].sort()]));
}

test("the five scenarios show their events", async () => {
  const { stateAt } = await load();
  for (const [scenario, steps] of Object.entries(SCENARIOS)) {
    const { design, result } = CASES.find((item) => item.scenario === scenario);
    for (const [seconds, { boxes, lines }] of Object.entries(steps)) {
      const step = result.timeline.findIndex((entry) => entry.start_ms === seconds * 1_000);
      assert.notEqual(step, -1, `${scenario} at ${seconds} s`);
      assert.deepEqual(
        shown(stateAt(design, result, step)),
        { boxes: sorted(boxes), lines },
        `${scenario} at ${seconds} s`,
      );
    }
  }
});
