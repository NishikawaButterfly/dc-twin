// Writes topology-layouts.json, which topology-layout.test.js compares the layouts with:
// node tests/web/update-topology-layouts.js
//
// No test runs this file. After it, look at the new drawing, and then write the new SHA-256 values
// into the test by hand.
import { readFileSync, writeFileSync } from "node:fs";

import { layout } from "../../web/topology.js";

const ROOT = new URL("../../", import.meta.url);
// The three reference designs, and one where two lines each end at the x where the other starts.
const DESIGNS = [
  "examples/synthetic/reference-2n.snapshot.json",
  "examples/synthetic/reference-n-plus-1.snapshot.json",
  "examples/synthetic/reference-n.snapshot.json",
  "tests/fixtures/legacy/proof-independent.snapshot.json",
];
const DESCRIPTION =
  "The layouts that web/topology.js gives for four designs, written by " +
  "tests/web/update-topology-layouts.js. tests/web/topology-layout.test.js reads it.";

// One line for each record, so that a change shows the boxes and the lines that moved.
const recordsOf = (records) =>
  `[\n${records.map((record) => `        ${JSON.stringify(record)}`).join(",\n")}\n      ]`;

const entries = DESIGNS.map((path) => {
  const design = JSON.parse(readFileSync(new URL(path, ROOT), "utf8"));
  const fields = Object.entries(layout(design)).map(([name, value]) => {
    const text = Array.isArray(value) ? recordsOf(value) : JSON.stringify(value);
    return `      ${JSON.stringify(name)}: ${text}`;
  });
  return `    ${JSON.stringify(path)}: {\n${fields.join(",\n")}\n    }`;
});
writeFileSync(
  new URL("tests/web/topology-layouts.json", ROOT),
  `{\n  "description": ${JSON.stringify(DESCRIPTION)},\n` +
    `  "layouts": {\n${entries.join(",\n")}\n  }\n}\n`,
);
