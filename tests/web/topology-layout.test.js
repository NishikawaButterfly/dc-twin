// The layout of a design, run by Node without a document: node --test "tests/web/*.test.js"
//
// topology-layouts.json has the recorded layouts of four designs. CONTRIBUTING.md says how to
// renew them when the drawing changes on purpose.
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readdirSync, readFileSync } from "node:fs";
import test from "node:test";

// The module is loaded inside each test, so a test fails on its own when the module is missing.
const load = () => import("../../web/topology.js");

const ROOT = new URL("../../", import.meta.url);
const readJson = (path) => JSON.parse(readFileSync(new URL(path, ROOT), "utf8"));

// The SHA-256 of each recorded layout, as the text that JSON.stringify gives for it. Nothing
// writes them here: a person changes them by hand after looking at the new drawing.
const SHA256 = {
  "examples/synthetic/reference-2n.snapshot.json":
    "baa9c483e047b9a061389ce613c65af6137c676b01d60488915b3fa0803f37f7",
  "examples/synthetic/reference-n-plus-1.snapshot.json":
    "595253ba0c47e058959146a73d9a31c0e832d4c971937f629c81fda37ac50897",
  "examples/synthetic/reference-n.snapshot.json":
    "807d6eecaf0d369f5e3941d454c8554dbad39961cd8b5866f88d52fcd6463a7c",
  "tests/fixtures/legacy/proof-independent.snapshot.json":
    "d7ad00a2426df5d8ddb7ac4bbd82a66403b98b4b14047866e492946e07b17860",
};

// The SHA-256 of the layouts of the 60 generated designs, as one text. Some rules of the layout
// move nothing in the four designs above, and move something in these. It also changes when
// generatedDesign gives other designs.
const GENERATED_SHA256 = "55782e050533d61bb1f7229f503c5bf7ed4ba4d363368e0b138ccc59a9981e59";

// The SHA-256 of a text in UTF-8.
const sha256Of = (text) => createHash("sha256").update(text, "utf8").digest("hex");

// Every design file of the repository, as [path, design].
const DESIGNS = ["docs", "examples", "tests"]
  .flatMap((directory) =>
    readdirSync(new URL(directory, ROOT), { recursive: true }).map(
      (name) => `${directory}/${name.replaceAll("\\", "/")}`,
    ),
  )
  .filter((path) => path.endsWith(".snapshot.json"))
  .sort()
  .map((path) => [path, readJson(path)]);

// Numbers from 0 up to 1 that are the same in each run: the generator mulberry32.
function randomFrom(seed) {
  let state = seed;
  return () => {
    state = (state + 0x6d2b79f5) | 0;
    let mixed = Math.imul(state ^ (state >>> 15), state | 1);
    mixed = (mixed + Math.imul(mixed ^ (mixed >>> 7), mixed | 61)) ^ mixed;
    return ((mixed ^ (mixed >>> 14)) >>> 0) / 2 ** 32;
  };
}

function shuffled(items, random) {
  const mixed = [...items];
  for (let i = mixed.length - 1; i > 0; i -= 1) {
    const j = Math.floor(random() * (i + 1));
    [mixed[i], mixed[j]] = [mixed[j], mixed[i]];
  }
  return mixed;
}

const KINDS = ["utility", "generator", "ats", "sts", "transformer", "switchgear", "ups", "pdu"];

// A design with what the layout reads. Each component is fed by some of those before it, so there
// is no cycle, and no load feeds anything. Some components are fed by nothing, some lines pass
// over rows, and some pairs of components have more than one connection.
function generatedDesign(seed) {
  const random = randomFrom(seed);
  const pick = (items) => items[Math.floor(random() * items.length)];
  const count = 3 + Math.floor(random() * 30);
  const components = [];
  const connections = [];
  for (let i = 0; i < count; i += 1) {
    const kind = i > 1 && random() < 0.25 ? "load" : pick(KINDS);
    const feeders = components.filter((component) => component.kind !== "load");
    const id = `${pick(["b", "a", "B", "c-"])}${i}`;
    components.push({ id, kind, path: pick(["A", "B", "shared"]) });
    const ways = i > 0 && (i === 1 || random() < 0.85) ? 1 + Math.floor(random() * 3) : 0;
    for (let way = 0; way < ways; way += 1) {
      const from = random() < 0.6 ? pick(feeders.slice(-4)) : pick(feeders);
      const lines = random() < 0.2 ? 2 + Math.floor(random() * 2) : 1;
      for (let line = 0; line < lines; line += 1) {
        const number = connections.length;
        connections.push({
          id: `${pick(["y", "x", "Z"])}${number}`,
          from_component: from.id,
          to_component: id,
        });
      }
    }
  }
  return {
    components: shuffled(components, random),
    connections: shuffled(connections, random),
  };
}

const GENERATED = Array.from({ length: 60 }, (_, i) => [
  `the generated design ${i + 1}`,
  generatedDesign(i + 1),
]);

// The stretches of a path, each as the smallest rectangle that holds it. A path starts with M and
// goes on with V and H alone.
function stretchesOf(path) {
  assert.match(path, /^M\d+ \d+(?:[VH]\d+)+$/);
  const [start, ...moves] = path.match(/M\d+ \d+|[VH]\d+/g);
  let [x, y] = start.slice(1).split(" ").map(Number);
  return moves.map((move) => {
    const from = { x, y };
    if (move.startsWith("V")) {
      y = Number(move.slice(1));
    } else {
      x = Number(move.slice(1));
    }
    return {
      left: Math.min(from.x, x),
      right: Math.max(from.x, x),
      top: Math.min(from.y, y),
      bottom: Math.max(from.y, y),
      goesUp: y < from.y,
    };
  });
}

// How far two rectangles reach into each other, across and down. A negative number is a distance.
const sharedWidth = (a, b) => Math.min(a.right, b.right) - Math.max(a.left, b.left);
const sharedHeight = (a, b) => Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top);

// Calls check with each pair of items.
function eachPair(items, check) {
  items.forEach((item, i) => items.slice(i + 1).forEach((other) => check(item, other)));
}

test("the layout of each reference design is the recorded one", async () => {
  const { layout } = await load();
  const recorded = readJson("tests/web/topology-layouts.json").layouts;
  assert.deepEqual(Object.keys(recorded), Object.keys(SHA256));
  for (const [path, sha256] of Object.entries(SHA256)) {
    const text = JSON.stringify(layout(readJson(path)));
    assert.equal(text, JSON.stringify(recorded[path]), path);
    assert.equal(sha256Of(text), sha256, path);
  }
});

test("the layouts of the generated designs are the ones that the SHA-256 was taken from", async () => {
  const { layout } = await load();
  const text = JSON.stringify(GENERATED.map(([, design]) => layout(design)));
  assert.equal(sha256Of(text), GENERATED_SHA256);
});

test("the order of the arrays does not move the drawing", async () => {
  const { layout } = await load();
  const random = randomFrom(165);
  for (const [name, design] of [...DESIGNS, ...GENERATED]) {
    const expected = JSON.stringify(layout(design));
    for (let time = 0; time < 3; time += 1) {
      const mixed = {
        ...design,
        components: shuffled(design.components, random),
        connections: shuffled(design.connections, random),
      };
      assert.equal(JSON.stringify(layout(mixed)), expected, name);
    }
  }
});

// A design in which each text, as "a-b", is a connection of that ID from a to b.
function designOf(components, ways) {
  return {
    components,
    connections: ways.map((id) => {
      const [from_component, to_component] = id.split("-");
      return { id, from_component, to_component };
    }),
  };
}

test("each load is in the last row, and each source right above what it feeds", async () => {
  const { layout } = await load();
  const kinds = {
    first: "utility",
    second: "transformer",
    third: "switchgear",
    far: "load",
    near: "load",
    alone: "load",
    late: "generator",
    spare: "generator",
  };
  const { boxes } = layout(
    designOf(
      Object.entries(kinds).map(([id, kind]) => ({ id, kind, path: "A" })),
      ["first-second", "second-third", "third-far", "first-near", "late-third"],
    ),
  );
  const rows = Map.groupBy(boxes, ({ y }) => y);
  assert.deepEqual(
    [...rows.values()].map((row) => row.map(({ id }) => id).sort()),
    [["first", "spare"], ["late", "second"], ["third"], ["alone", "far", "near"]],
  );
});

test("boxes stand by path, and then by the code units of their IDs", async () => {
  const { layout } = await load();
  const paths = {
    a: "B",
    b: "shared",
    load2: "A",
    load10: "A",
    loada: "A",
    loadB: "A",
    Loadc: "A",
    C: "B",
  };
  const loads = Object.entries(paths).map(([id, path]) => ({ id, kind: "load", path }));
  const { boxes, lines } = layout(
    designOf(
      [{ id: "feed", kind: "utility", path: "A" }, ...loads],
      loads.map(({ id }) => `feed-${id}`),
    ),
  );
  assert.deepEqual(
    boxes.map(({ id }) => id),
    ["feed", "Loadc", "load10", "load2", "loadB", "loada", "b", "C", "a"],
  );
  assert.deepEqual(
    lines.map(({ id }) => id.slice("feed-".length)),
    ["C", "Loadc", "a", "b", "load10", "load2", "loadB", "loada"],
  );
});

test("no box is over a box, no line runs through a box, and no two lines share a stretch", async () => {
  const { layout, BOX } = await load();
  assert.ok(DESIGNS.length >= 12);
  assert.equal(GENERATED.length, 60);
  for (const [name, design] of [...DESIGNS, ...GENERATED]) {
    const drawing = layout(design);
    const boxes = drawing.boxes.map(({ id, x, y }) => ({
      id,
      left: x,
      right: x + BOX.width,
      top: y,
      bottom: y + BOX.height,
    }));
    const stretches = drawing.lines.flatMap(({ id, d }) =>
      stretchesOf(d).map((stretch) => ({ id, ...stretch })),
    );
    for (const { id, left, right, top, bottom } of [...boxes, ...stretches]) {
      const isInside =
        left >= 0 && top >= 0 && right <= drawing.width && bottom <= drawing.height;
      assert.ok(isInside, `${id} is past an edge, ${name}`);
    }
    eachPair(boxes, (a, b) => {
      const isOver = sharedWidth(a, b) > 0 && sharedHeight(a, b) > 0;
      assert.ok(!isOver, `${a.id} is over ${b.id}, ${name}`);
    });
    for (const box of boxes) {
      for (const stretch of stretches) {
        const isIn =
          stretch.left < box.right &&
          stretch.right > box.left &&
          stretch.top < box.bottom &&
          stretch.bottom > box.top;
        assert.ok(!isIn, `${stretch.id} runs through ${box.id}, ${name}`);
      }
    }
    eachPair(stretches, (a, b) => {
      // Two lines that cross, or that meet at a right angle, have one point in common.
      const width = sharedWidth(a, b);
      const height = sharedHeight(a, b);
      const isShared = a.id !== b.id && Math.min(width, height) >= 0 && width + height > 0;
      assert.ok(!isShared, `${a.id} and ${b.id} share a stretch, ${name}`);
    });
  }
});

test("every component has one box and every connection one line, and each line goes down", async () => {
  const { layout, BOX } = await load();
  let parallel = 0;
  let passing = 0;
  let unfed = 0;
  for (const [name, design] of [...DESIGNS, ...GENERATED]) {
    const { boxes, lines } = layout(design);
    const idsOf = (items) => items.map(({ id }) => id);
    assert.deepEqual(idsOf(boxes).sort(), idsOf(design.components).sort(), name);
    assert.deepEqual(idsOf(lines), idsOf(design.connections).sort(), name);
    // Row by row, and from left to right.
    const inOrder = [...boxes].sort((a, b) => a.y - b.y || a.x - b.x);
    assert.deepEqual(idsOf(boxes), idsOf(inOrder), name);

    const rows = [...new Set(boxes.map(({ y }) => y))];
    const boxOf = new Map(boxes.map((box) => [box.id, box]));
    const pairs = new Set();
    for (const { id, from_component, to_component } of design.connections) {
      const where = `${id}, ${name}`;
      const from = boxOf.get(from_component);
      const to = boxOf.get(to_component);
      const stretches = stretchesOf(lines.find((line) => line.id === id).d);
      const first = stretches[0];
      const last = stretches.at(-1);
      // The first stretch and the last one are vertical.
      assert.equal(first.left, first.right, where);
      assert.equal(last.left, last.right, where);
      assert.equal(first.top, from.y + BOX.height, where);
      assert.equal(last.bottom, to.y, where);
      assert.ok(first.left > from.x && first.left < from.x + BOX.width, where);
      assert.ok(last.left > to.x && last.left < to.x + BOX.width, where);
      assert.ok(stretches.every(({ goesUp }) => !goesUp), where);
      pairs.add(JSON.stringify([from_component, to_component]));
      passing += rows.indexOf(to.y) - rows.indexOf(from.y) > 1 ? 1 : 0;
    }
    parallel += design.connections.length - pairs.size;
    const fed = new Set(design.connections.map(({ to_component }) => to_component));
    unfed += design.components.filter(({ id }) => !fed.has(id)).length;
  }
  // So each of these is tested.
  assert.ok(parallel > 20, "connections with the same two ends");
  assert.ok(passing > 20, "lines that pass over a row");
  assert.ok(unfed > DESIGNS.length + GENERATED.length, "components that nothing feeds");
});

test("a design with a cycle still gets a layout", async () => {
  const { layout } = await load();
  const cases = {
    "two that feed each other": ["a-b", "b-a"],
    "a cycle that a source feeds, and that feeds a load": ["s-a", "a-b", "b-c", "c-a", "c-load"],
    "a cycle under a longer way": ["s-t", "t-u", "u-a", "s-b", "a-b", "b-a", "b-load"],
    "a component that feeds itself": ["s-a", "a-a", "a-load"],
  };
  for (const [name, ways] of Object.entries(cases)) {
    const ids = [...new Set(ways.flatMap((way) => way.split("-")))].sort();
    const design = designOf(
      ids.map((id) => ({ id, kind: id === "load" ? "load" : "switchgear", path: "shared" })),
      ways,
    );
    const { width, height, boxes, lines } = layout(design);
    assert.deepEqual(boxes.map(({ id }) => id).sort(), ids, name);
    assert.deepEqual(lines.map(({ id }) => id), [...ways].sort(), name);
    const numbers = [width, height, ...boxes.flatMap(({ x, y }) => [x, y])];
    assert.ok(numbers.every(Number.isInteger), name);
  }
});

function frozen(value) {
  if (typeof value === "object" && value !== null) {
    Object.values(value).forEach(frozen);
    Object.freeze(value);
  }
  return value;
}

test("the layout does not change the design", async () => {
  const { layout } = await load();
  for (const [name, design] of [...DESIGNS, ...GENERATED]) {
    const text = JSON.stringify(design);
    // A write to a frozen object is an error in a module.
    const drawing = layout(frozen(JSON.parse(text)));
    assert.deepEqual(drawing, layout(JSON.parse(text)), name);
  }
});

test("the smallest design that the validation accepts has two boxes and a line", async () => {
  const { layout, BOX } = await load();
  // A design has a connection, which needs two components.
  const components = [
    { id: "load", kind: "load", path: "A" },
    { id: "feed", kind: "utility", path: "A" },
  ];
  assert.deepEqual(layout(designOf(components, ["feed-load"])), {
    width: 188,
    height: 196,
    boxes: [
      { id: "feed", x: 14, y: 14 },
      { id: "load", x: 14, y: 116 },
    ],
    lines: [{ id: "feed-load", d: "M94 80V116" }],
  });
  assert.deepEqual(BOX, { width: 160, height: 66 });
});
