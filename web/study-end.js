// What the result says of the instant at which the study ends, read from the figures of its entry
// "end_of_study". It needs no document: the page writes the sentences, and Node tests this file.
// docs/MODEL_SPECIFICATION.md has the form of the strings.

const SNAPSHOT = /^snapshot:/;
const SCENARIO = /^scenario:/;
const WHOLE = "(0|[1-9][0-9]*)";
const SERVICE = new RegExp(
  `^end_of_study time_ms=${WHOLE} demand_w=${WHOLE} served_w=${WHOLE} ` +
    `unserved_w=${WHOLE} transitions=${WHOLE} ups_units=${WHOLE}$`,
);
// The time left is there when the battery supplies power, and only then.
const UNIT = new RegExp(
  `^component:([A-Za-z0-9][A-Za-z0-9._:-]{0,63}) energy_mj=${WHOLE} in_service=(true|false) ` +
    `battery_w=(?:0|([1-9][0-9]*) remaining_ms=${WHOLE})$`,
);

function unitOf(text) {
  const found = UNIT.exec(text);
  if (found === null) {
    return null;
  }
  const [, id, energyMj, inService, batteryW = "0", remainingMs = null] = found;
  return {
    id,
    energyMj: Number(energyMj),
    inService: inService === "true",
    batteryW: Number(batteryW),
    remainingMs: remainingMs === null ? null : Number(remainingMs),
  };
}

// The figures of an entry, or null when one string of it is not in the fixed form, or when the
// strings do not agree: a page that showed a part of them would hide what it left out.
export function studyEndOf(entry) {
  const references = entry?.input_refs;
  if (!Array.isArray(references) || references.some((item) => typeof item !== "string")) {
    return null;
  }
  const [snapshot = "", scenario = "", head = "", ...rest] = references;
  const service = SERVICE.exec(head);
  if (!SNAPSHOT.test(snapshot) || !SCENARIO.test(scenario) || service === null) {
    return null;
  }
  const [timeMs, demandW, servedW, unservedW, transitions, count] = service.slice(1).map(Number);
  const units = rest.map(unitOf);
  if (servedW + unservedW !== demandW || units.length !== count || units.includes(null)) {
    return null;
  }
  return { timeMs, demandW, servedW, unservedW, transitions, units };
}

// What a UPS is at the end. A unit that is out of service cannot use what it holds.
export function unitKind({ energyMj, inService, batteryW }) {
  if (!inService) {
    return energyMj === 0 ? "out_empty" : "out";
  }
  if (energyMj === 0) {
    return "empty";
  }
  return batteryW > 0 ? "discharging" : "stored";
}

// The look of the block: power that would not be served, then a UPS that needs attention.
export function studyEndLook({ unservedW, units }) {
  if (unservedW > 0) {
    return "error";
  }
  return units.every((unit) => unitKind(unit) === "stored") ? "success" : "warning";
}
