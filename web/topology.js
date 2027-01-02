// The state of a design at a step of its result, and the layout of its drawing, without the
// document. The Node tests load this module, and the page does not yet.
//
// It gives data and the names of entries of the language files, and no text.

// A design, a result and a scenario name their components freely, so a name such as "toString"
// must not reach what every object of JavaScript has.
function numberOf(record, id) {
  return Object.hasOwn(record, id) ? record[id] : null;
}

// What an event does to the component that it names, as the engine does it. An event of another
// kind, such as a transfer or an empty battery, changes none of these three.
function applyEvent(status, kind) {
  if (kind === "component_failure" || kind === "generator_start_failure") {
    status.failed = true;
  } else if (kind === "component_restore") {
    status.failed = false;
  } else if (kind === "maintenance_start") {
    status.maintenance = true;
  } else if (kind === "maintenance_end") {
    status.maintenance = false;
  } else if (kind === "generator_running") {
    status.failed = false;
    status.running = true;
  }
  if (status.failed || status.maintenance) {
    status.running = false;
  }
}

// The demand of each load, or null where the step does not say it. An event that changes a demand
// does not give the new one.
function demandsAt(design, entry, changed) {
  const demands = new Map();
  for (const { id, kind, demand_w } of design.components) {
    if (kind === "load") {
      demands.set(id, changed.has(id) ? null : demand_w);
    }
  }
  if (entry.unserved_w === 0) {
    // Every load receives its demand.
    for (const id of changed) {
      demands.set(id, numberOf(entry.load_service_w, id));
    }
  } else if (changed.size === 1) {
    const [id] = changed;
    const others = [...demands.values()].reduce((total, watts) => total + (watts ?? 0), 0);
    demands.set(id, entry.demand_w - others);
  }
  return demands;
}

// A connection that the step has no flow for is open, or a component at one of its ends is out of
// service. The step does not say which.
function lineOf(connection, entry) {
  const watts = numberOf(entry.connection_flow_w, connection.id);
  let kind = "open";
  if (watts !== null) {
    kind = watts > 0 ? "carrying" : "ready";
  }
  return {
    id: connection.id,
    from: connection.from_component,
    to: connection.to_component,
    kind,
    watts,
  };
}

// The first of these rules that applies gives the kind of a load.
function kindOfLoad(watts, wanted) {
  if (wanted === null) {
    return "unknown";
  }
  if (wanted === 0) {
    return "idle";
  }
  if (watts === 0) {
    return "unavailable";
  }
  return watts < wanted ? "constrained" : "available";
}

// The first of these rules that applies gives the kind of a box, its state words, and whether the
// box itself has the words. The words of a plain state are for the table alone.
function stateOf(component, status, { watts, wanted, own, energy }) {
  if (status.failed || status.maintenance) {
    const states = [];
    if (status.failed) {
      states.push("code.failed");
    }
    if (status.maintenance) {
      states.push("code.maintenance");
    }
    return { kind: "unavailable", states, inBox: true };
  }
  if (component.kind === "load") {
    const kind = kindOfLoad(watts, wanted);
    const state = kind === "idle" ? "code.no_demand" : `topology.badge.${kind}`;
    return { kind, states: [state], inBox: false };
  }
  // The energy is that of the end of the step, so a UPS can supply in the step that empties it.
  if (component.kind === "ups" && own > 0) {
    return { kind: "constrained", states: ["code.battery_backed"], inBox: true };
  }
  if (component.kind === "ups" && energy === 0) {
    return { kind: "constrained", states: ["code.ups_depleted"], inBox: true };
  }
  if (status.running) {
    return { kind: "available", states: ["code.generator_running"], inBox: true };
  }
  return { kind: watts > 0 ? "available" : "idle", states: ["code.in_service"], inBox: false };
}

// The state of a design at a step of its result, given by the place of the step in the timeline.
//
// boxes has a record for each component, in the order of the design:
//   id; failed, maintenance and running, each true or false;
//   watts, its power: what enters it and what it supplies itself, for a load what it receives;
//   wanted, for a load alone: its demand, or null when the step does not say it;
//   kind: available, constrained, unavailable, idle or unknown;
//   states, the names of its state words, and inBox, whether the box has them or the table alone.
// lines has a record for each connection, in the order of the design:
//   id; from and to, the components at its ends;
//   kind: carrying, ready or open; watts, its power, or null when it is open.
export function stateAt(design, result, step) {
  const entry = result.timeline[step];
  const statuses = new Map();
  for (const { id, initial_status } of design.components) {
    statuses.set(id, {
      failed: initial_status === "failed",
      maintenance: initial_status === "maintenance",
      running: false,
    });
  }
  const changed = new Set();
  // The transitions stand in the order in which the engine applied them.
  for (const { time_ms, event_kind, target_id } of result.transitions) {
    if (time_ms > entry.start_ms) {
      break;
    }
    const status = statuses.get(target_id);
    if (status) {
      applyEvent(status, event_kind);
      if (event_kind === "load_step") {
        changed.add(target_id);
      }
    }
  }
  const demands = demandsAt(design, entry, changed);

  const lines = design.connections.map((connection) => lineOf(connection, entry));
  const entering = new Map();
  for (const { to, watts } of lines) {
    entering.set(to, (entering.get(to) ?? 0) + (watts ?? 0));
  }

  const boxes = design.components.map((component) => {
    const { id } = component;
    const status = statuses.get(id);
    const own = numberOf(entry.source_power_w, id) ?? 0;
    const isLoad = component.kind === "load";
    const watts = isLoad
      ? numberOf(entry.load_service_w, id) ?? 0
      : own + (entering.get(id) ?? 0);
    const wanted = isLoad ? { wanted: demands.get(id) } : {};
    const energy = numberOf(entry.battery_energy_mj, id);
    return {
      id,
      ...status,
      watts,
      ...wanted,
      ...stateOf(component, status, { watts, ...wanted, own, energy }),
    };
  });
  return { boxes, lines };
}

// The layout of a design, from here to the end of the module. Every length is in whole pixels.

// The size of the box of a component.
export const BOX = Object.freeze({ width: 160, height: 66 });
// The edge of the drawing that stays free.
const MARGIN = 14;
// What stays free between boxes and lanes that stand side by side, and at each end of the side of a
// box, where no line leaves or enters unless its end had to move (SIDE_STEPS).
const GAP = 20;
// How far apart the lines that leave or enter a box are, and how far the ones of a lane.
const PORT_STEP = 16;
const LANE_STEP = 8;
// How far apart two levels are, and how far apart two rows are at least.
const LEVEL_STEP = 12;
const ROW_GAP = 36;
// Two stretches that are no further apart than this do not stand at one level.
const LEVEL_MARGIN = 8;
// Where the end of a line can move to, in the order in which the places are tried.
const SIDE_STEPS = [8, -8, 4, -4];
// How often the order of the rows, and the places in them, are made better.
const SWEEPS = 8;
const PULLS = 4;
// The paths of a design from left to right.
const PATHS = ["A", "shared", "B"];

// IDs are compared by code unit and not by the rules of a language, so the drawing is the same in
// every browser.
function byId(a, b) {
  if (a.id === b.id) {
    return 0;
  }
  return a.id < b.id ? -1 : 1;
}

// The sum of the two middle values: twice the median, and whole when the values are.
function doubleMedian(values) {
  const sorted = [...values].sort((a, b) => a - b);
  return sorted[(sorted.length - 1) >> 1] + sorted[sorted.length >> 1];
}

// The sort: by ID, so the order of the arrays of a design does not count.
function sortedById(items) {
  return [...items].sort(byId);
}

// The longest way to each component, in connections, from one that nothing feeds. A component
// passes its own on when all that feed it have passed theirs. In a cycle none does, so the walk
// ends there.
function longestWays(components, connections) {
  const ways = new Map(components.map(({ id }) => [id, 0]));
  const waiting = new Map(components.map(({ id }) => [id, 0]));
  for (const { to_component: to } of connections) {
    waiting.set(to, waiting.get(to) + 1);
  }
  const ready = components.map(({ id }) => id).filter((id) => waiting.get(id) === 0);
  // The list grows while the loop goes through it.
  for (const id of ready) {
    for (const { from_component: from, to_component: to } of connections) {
      if (from === id) {
        ways.set(to, Math.max(ways.get(to), ways.get(id) + 1));
        waiting.set(to, waiting.get(to) - 1);
        if (waiting.get(to) === 0) {
          ready.push(to);
        }
      }
    }
  }
  return ways;
}

// The rows: the longest way to a component gives its row, and the loads are all in the last one. A
// source, which feeds and is not fed, comes down to one row above the first one that it feeds.
function rowNumbers(components, connections) {
  const numbers = longestWays(components, connections);
  const last = Math.max(...numbers.values());
  for (const { id, kind } of components) {
    if (kind === "load") {
      numbers.set(id, last);
    }
  }
  const fed = new Set(connections.map((connection) => connection.to_component));
  for (const { id, kind } of components) {
    const below = connections
      .filter((connection) => connection.from_component === id)
      .map((connection) => numbers.get(connection.to_component));
    if (kind !== "load" && !fed.has(id) && below.length > 0) {
      numbers.set(id, Math.min(...below) - 1);
    }
  }
  return numbers;
}

// A member of a row, which is a box or a lane. half is half its width, and rank says how far to
// the right its path asks it to stand. up and down are its neighbours in the rows above and below.
function memberOf(id, row, half, rank, isLane) {
  return { id, row, half, rank, isLane, up: [], down: [] };
}

// The boxes, each in its row.
function placeInRows(components, connections) {
  const numbers = rowNumbers(components, connections);
  const rows = Array.from({ length: Math.max(...numbers.values()) + 1 }, () => []);
  for (const { id, path } of components) {
    const row = numbers.get(id);
    const rank = Math.max(0, PATHS.indexOf(path));
    rows[row].push(memberOf(id, row, BOX.width / 2, rank, false));
  }
  return rows;
}

// The lanes: connections with the same two ends go together, and have one lane in each row that
// they pass over. A lane is as wide as its lines need, and keeps the boxes of the row out of their
// way. Gives for each connection the members that its line passes, from the first to the last.
function addLanes(rows, connections) {
  const boxes = new Map(rows.flat().map((box) => [box.id, box]));
  const endsOf = ({ from_component, to_component }) =>
    JSON.stringify([from_component, to_component]);
  const counts = new Map();
  for (const connection of connections) {
    counts.set(endsOf(connection), (counts.get(endsOf(connection)) ?? 0) + 1);
  }
  const chains = new Map();
  for (const [ends, count] of counts) {
    const [from, to] = JSON.parse(ends).map((id) => boxes.get(id));
    const chain = [from];
    for (let row = from.row + 1; row < to.row; row += 1) {
      const half = (LANE_STEP * (count - 1)) / 2;
      const lane = memberOf(ends, row, half, (from.rank + to.rank) / 2, true);
      rows[row].push(lane);
      chain.push(lane);
    }
    chain.push(to);
    for (let next = 1; next < chain.length; next += 1) {
      chain[next - 1].down.push(chain[next]);
      chain[next].up.push(chain[next - 1]);
    }
    chains.set(ends, chain);
  }
  return connections.map((connection) => chains.get(endsOf(connection)));
}

// Writes the place of each member in its row.
function numberPlaces(row) {
  row.forEach((member, place) => {
    member.place = place;
  });
}

// How many pairs of ways between two rows cross.
function countCrossings(rows) {
  let crossings = 0;
  for (const row of rows) {
    const ways = row.flatMap((member) => member.down.map((next) => [member.place, next.place]));
    for (let i = 0; i < ways.length; i += 1) {
      for (let j = i + 1; j < ways.length; j += 1) {
        if ((ways[i][0] - ways[j][0]) * (ways[i][1] - ways[j][1]) < 0) {
          crossings += 1;
        }
      }
    }
  }
  return crossings;
}

// Sorts a row by the median place of the neighbours of each member on one side, up or down. The
// place of the member itself stands in when it has none there, and decides between equal ones.
function sortByNeighbours(row, side) {
  const wishes = new Map();
  for (const member of row) {
    const places = member[side].map(({ place }) => place);
    wishes.set(member, places.length > 0 ? doubleMedian(places) : 2 * member.place);
  }
  row.sort((a, b) => wishes.get(a) - wishes.get(b) || a.place - b.place);
  numberPlaces(row);
}

// The order in a row: by path and ID at first. Then sweeps down and up in turn sort each row by
// the one before it, and the first order with the fewest crossings is the one that stays.
function orderRows(rows) {
  for (const row of rows) {
    row.sort((a, b) => a.rank - b.rank || byId(a, b));
    numberPlaces(row);
  }
  let fewest = countCrossings(rows);
  let best = rows.map((row) => [...row]);
  for (let sweep = 0; sweep < SWEEPS && fewest > 0; sweep += 1) {
    if (sweep % 2 === 0) {
      rows.slice(1).forEach((row) => sortByNeighbours(row, "up"));
    } else {
      rows.slice(0, -1).reverse().forEach((row) => sortByNeighbours(row, "down"));
    }
    const crossings = countCrossings(rows);
    if (crossings < fewest) {
      fewest = crossings;
      best = rows.map((row) => [...row]);
    }
  }
  best.forEach(numberPlaces);
  return best;
}

// The least distance between the middles of two neighbours of a row.
function distanceOf(left, right) {
  return left.half + GAP + right.half;
}

// Moves the members of a row towards the median x of their neighbours on one side. Two that come
// too close could be parted by moving the right one alone, or the left one alone. Each member gets
// the middle between what the one way and the other would give.
function pullRow(row, side) {
  const wishes = row.map((member) => {
    const places = member[side].map(({ x }) => x);
    return places.length > 0 ? Math.floor(doubleMedian(places) / 2) : member.x;
  });
  const toRight = [...wishes];
  for (let i = 1; i < row.length; i += 1) {
    toRight[i] = Math.max(toRight[i], toRight[i - 1] + distanceOf(row[i - 1], row[i]));
  }
  const toLeft = [...wishes];
  for (let i = row.length - 2; i >= 0; i -= 1) {
    toLeft[i] = Math.min(toLeft[i], toLeft[i + 1] - distanceOf(row[i], row[i + 1]));
  }
  row.forEach((member, i) => {
    member.x = Math.floor((toRight[i] + toLeft[i]) / 2);
    // The rounding can take a pixel of the distance away.
    if (i > 0) {
      member.x = Math.max(member.x, row[i - 1].x + distanceOf(row[i - 1], member));
    }
  });
}

// x, the middle of each member: every row from the left at first, and then each row pulled towards
// the one below it, going up, and towards the one above it, going down. Gives the width of the
// drawing, whose leftmost member then stands at the margin.
function placeAcross(rows) {
  for (const row of rows) {
    row.forEach((member, i) => {
      member.x = i > 0 ? row[i - 1].x + distanceOf(row[i - 1], member) : 0;
    });
  }
  for (let pull = 0; pull < PULLS; pull += 1) {
    rows.slice(0, -1).reverse().forEach((row) => pullRow(row, "down"));
    rows.slice(1).forEach((row) => pullRow(row, "up"));
  }
  const members = rows.flat();
  const left = Math.min(...members.map(({ x, half }) => x - half));
  for (const member of members) {
    member.x += MARGIN - left;
  }
  return Math.max(...members.map(({ x, half }) => x + half)) + MARGIN;
}

// The pieces of a line, one between each two rows, from the member where it starts to the one
// where it ends. order is the place of the line among all.
function piecesOf(chain, order) {
  return chain.slice(1).map((to, i) => ({ order, from: chain[i], to }));
}

// The ports: the lines at one side of a member stand around its middle, in the order of the x of
// their other ends, and then of their IDs. Many lines at a box stand closer, to stay inside it;
// there is no pixel for each when they are more than 121, and they then have one port. startX and
// endX are the x of the two ends of a piece.
function placePorts(rows, pieces) {
  const leaving = new Map(rows.flat().map((member) => [member, []]));
  const entering = new Map(rows.flat().map((member) => [member, []]));
  for (const piece of pieces) {
    leaving.get(piece.from).push(piece);
    entering.get(piece.to).push(piece);
  }
  const spread = (member, own, other, name) => {
    own.sort((a, b) => a[other].x - b[other].x || a.order - b.order);
    const gaps = own.length - 1;
    const room = Math.floor((BOX.width - 2 * GAP) / Math.max(1, gaps));
    const step = member.isLane ? LANE_STEP : Math.min(PORT_STEP, room);
    own.forEach((piece, i) => {
      piece[name] = member.x + Math.floor(((2 * i - gaps) * step) / 2);
    });
  };
  leaving.forEach((own, member) => spread(member, own, "to", "startX"));
  entering.forEach((own, member) => spread(member, own, "from", "endX"));
}

// The pieces that are not straight, in the order in which they get a level: the ones that go to
// the right, from the rightmost start on, and then the ones to the left, from the leftmost on.
function turningPieces(pieces) {
  const right = pieces.filter(({ startX, endX }) => endX > startX);
  const left = pieces.filter(({ startX, endX }) => endX < startX);
  right.sort((a, b) => b.startX - a.startX || a.order - b.order);
  left.sort((a, b) => a.startX - b.startX || a.order - b.order);
  return [...right, ...left];
}

// Pieces can wait for each other, as two that each end at the x where the other starts. This one
// then moves its end to an x near by that no other piece has. It stays where it is when it ends in
// a lane, because the line goes on from there, and when none of the places near by is free, as
// with many lines at a box. Two lines can then share a stretch.
function moveEnd(piece, pieces) {
  if (piece.to.isLane) {
    return;
  }
  const others = pieces.filter((other) => other !== piece);
  const isFree = (x) => others.every(({ startX, endX }) => startX !== x && endX !== x);
  piece.endX += SIDE_STEPS.find((step) => isFree(piece.endX + step)) ?? 0;
}

// Whether two pieces would touch, or nearly, at one level.
function areNear(a, b) {
  return (
    Math.min(a.startX, a.endX) <= Math.max(b.startX, b.endX) + LEVEL_MARGIN &&
    Math.max(a.startX, a.endX) >= Math.min(b.startX, b.endX) - LEVEL_MARGIN
  );
}

// The levels of the pieces between two rows, from 1 at the top, and 0 for a straight piece. Each
// gets the first level under those of the pieces before it that it is near to. A piece that ends
// at the x where another one starts waits for that one, or the two would share a stretch. Gives
// the number of levels.
function placeLevels(pieces) {
  const placed = [];
  const open = turningPieces(pieces);
  for (const piece of pieces) {
    piece.level = 0;
  }
  while (open.length > 0) {
    const free = open.findIndex(
      (piece) => !open.some((other) => other !== piece && other.startX === piece.endX),
    );
    const [piece] = open.splice(Math.max(0, free), 1);
    if (free < 0) {
      moveEnd(piece, pieces);
    }
    const above = placed.filter((other) => areNear(other, piece)).map(({ level }) => level);
    piece.level = Math.max(0, ...above) + 1;
    placed.push(piece);
  }
  return Math.max(0, ...placed.map(({ level }) => level));
}

// y, from the first row down: the rows stand as far apart as the levels between them need, which
// are in the middle of that height. top and bottom are the y of the two ends of a piece, and
// levelY the one of its level. Gives the height of the drawing.
function placeDown(rows, pieces) {
  let y = MARGIN;
  let bottom = MARGIN;
  rows.forEach((row, number) => {
    for (const member of row) {
      member.y = y;
    }
    bottom = y + BOX.height;
    const below = pieces.filter(({ from }) => from.row === number);
    const levels = placeLevels(below);
    const height = Math.max(ROW_GAP, (levels + 1) * LEVEL_STEP);
    const first = bottom + Math.floor((height - (levels - 1) * LEVEL_STEP) / 2);
    for (const piece of below) {
      piece.top = bottom;
      piece.bottom = bottom + height;
      piece.levelY = first + (piece.level - 1) * LEVEL_STEP;
    }
    y = bottom + height;
  });
  return bottom + MARGIN;
}

// The path of a line: down its pieces, and along the level of each one that has a level.
function pathOf(pieces) {
  let path = `M${pieces[0].startX} ${pieces[0].top}`;
  pieces.forEach(({ level, levelY, endX, top, bottom }, i) => {
    if (i > 0) {
      path += `V${top}`;
    }
    if (level > 0) {
      path += `V${levelY}H${endX}`;
    }
    path += `V${bottom}`;
  });
  return path;
}

// The layout of a design: where the box of each component stands, and the way of the line of each
// connection. Power goes down, from the sources to the loads, which are all in the last row.
//
// width and height are the size of the drawing.
// boxes has a record for each component, in the order of the rows, and in a row from the left:
//   id; x and y, the top left corner of a box of the size BOX.
// lines has a record for each connection, in the order of the IDs:
//   id; d, its path, as the attribute d of a path in SVG: M, V and H alone.
//
// The validation has accepted the design: both ends of each connection are components of it, no
// load feeds anything, and there is no cycle. With a cycle there is a layout too, with a box for
// each component, but its lines can go through boxes.
export function layout(design) {
  const components = sortedById(design.components);
  const connections = sortedById(design.connections);

  const members = placeInRows(components, connections);
  const chains = addLanes(members, connections);
  const rows = orderRows(members);
  const width = placeAcross(rows);

  const pieces = chains.map(piecesOf);
  placePorts(rows, pieces.flat());
  const height = placeDown(rows, pieces.flat());

  const boxes = rows.flat().filter((member) => !member.isLane);
  return {
    width,
    height,
    boxes: boxes.map(({ id, half, x, y }) => ({ id, x: x - half, y })),
    lines: connections.map(({ id }, i) => ({ id, d: pathOf(pieces[i]) })),
  };
}
