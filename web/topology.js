// The state of a design at a step of its result, without the document. The Node tests load this
// module, and the page does not yet.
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
