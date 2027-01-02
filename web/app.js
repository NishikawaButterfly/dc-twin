import {
  FALLBACK_LANGUAGE,
  LANGUAGES,
  chooseLanguage,
  createTranslator,
  humanizeCode,
  isolated,
  piecesOf,
  readStoredLanguage,
  storeLanguage,
} from "./i18n.js";
import { layout, stateAt } from "./topology.js";

const API = Object.freeze({
  scenarios: "/api/v1/reference-scenarios",
  run: (scenarioId) =>
    `/api/v1/reference-scenarios/${encodeURIComponent(scenarioId)}/runs`,
});

const REQUEST_TIMEOUT_MS = 20_000;
const SVG_NS = "http://www.w3.org/2000/svg";
const SEPARATOR = " · ";
// The name of a downloaded file when the result has no run ID.
const UNNAMED_RUN = "not-reported";
// The codes that the page has written as names of designs, whatever their case.
const DESIGN_CODES = ["two_n", "n_plus_one", "n"];
// The order of the milestones of a comparison at one time, and the place in it of a milestone
// without a component. Both are as they were when the page sorted its English labels.
const MILESTONE_ORDER = ["restoration", "depletion", "low_energy"];
const UNNAMED_COMPONENT_ORDER = "System";

const state = {
  scenarios: [],
  // The designs of the catalog, each under the snapshot hash of its results.
  designs: {},
  catalogLoaded: false,
  result: null,
  normalizedResult: null,
  resultScenarioId: "",
  timelineIndex: 0,
  comparison: null,
  busy: false,
  status: null,
  languageUnavailable: false,
};

// The sentences of each language file that was fetched, and the ones in use.
const languageFiles = new Map();
// The one sentence that the script holds: without the English file no entry can be read.
const TEXT_UNAVAILABLE = "The text of the page could not be loaded. Reload the page.";
let english = {};
let translator = createTranslator(FALLBACK_LANGUAGE, {}, {});
let languageRequests = 0;

const elements = {
  languageSelect: document.querySelector("#language-select"),
  languageNote: document.querySelector("#language-note"),
  description: document.querySelector('meta[name="description"]'),
  scenarioSelect: document.querySelector("#scenario-select"),
  scenarioDescription: document.querySelector("#scenario-description"),
  refreshButton: document.querySelector("#refresh-button"),
  runButton: document.querySelector("#run-button"),
  replayButton: document.querySelector("#replay-button"),
  compareSelectA: document.querySelector("#compare-select-a"),
  compareSelectB: document.querySelector("#compare-select-b"),
  compareButton: document.querySelector("#compare-button"),
  comparison: document.querySelector("#comparison"),
  comparisonTitle: document.querySelector("#comparison-title"),
  comparisonSummary: document.querySelector("#comparison-summary"),
  comparisonMetricsHeadA: document.querySelector("#comparison-metrics-head-a"),
  comparisonMetricsHeadB: document.querySelector("#comparison-metrics-head-b"),
  comparisonMetricsBody: document.querySelector("#comparison-metrics-body"),
  comparisonMilestonesHeadA: document.querySelector("#comparison-milestones-head-a"),
  comparisonMilestonesHeadB: document.querySelector("#comparison-milestones-head-b"),
  comparisonMilestonesBody: document.querySelector("#comparison-milestones-body"),
  comparisonMilestonesEmpty: document.querySelector("#comparison-milestones-empty"),
  statusPanel: document.querySelector("#status-panel"),
  statusSymbol: document.querySelector("#status-symbol"),
  statusTitle: document.querySelector("#status-title"),
  statusDetail: document.querySelector("#status-detail"),
  emptyState: document.querySelector("#empty-state"),
  results: document.querySelector("#results"),
  resultSummary: document.querySelector("#result-summary"),
  metricDemanded: document.querySelector("#metric-demanded"),
  metricServed: document.querySelector("#metric-served"),
  metricUnserved: document.querySelector("#metric-unserved"),
  metricRatio: document.querySelector("#metric-ratio"),
  metricRedundancy: document.querySelector("#metric-redundancy"),
  explainDemanded: document.querySelector("#explain-demanded"),
  explainServed: document.querySelector("#explain-served"),
  explainUnserved: document.querySelector("#explain-unserved"),
  explainRatio: document.querySelector("#explain-ratio"),
  explainRedundancy: document.querySelector("#explain-redundancy"),
  timelineSlider: document.querySelector("#timeline-slider"),
  timelineOutput: document.querySelector("#timeline-output"),
  timelineState: document.querySelector("#timeline-state"),
  topologyDiagram: document.querySelector("#topology-diagram"),
  topologyStatus: document.querySelector("#topology-status"),
  topologyDetails: document.querySelector("#topology-details"),
  topologyTableBody: document.querySelector("#topology-table-body"),
  loadChart: document.querySelector("#load-chart"),
  servedBar: document.querySelector("#served-bar"),
  unservedBar: document.querySelector("#unserved-bar"),
  servedNow: document.querySelector("#served-now"),
  unservedNow: document.querySelector("#unserved-now"),
  demandedNow: document.querySelector("#demanded-now"),
  upsNow: document.querySelector("#ups-now"),
  upsMinimum: document.querySelector("#ups-minimum"),
  upsMeter: document.querySelector("#ups-meter"),
  upsFill: document.querySelector("#ups-fill"),
  evidenceBody: document.querySelector("#evidence-body"),
  evidenceCount: document.querySelector("#evidence-count"),
  evidenceEmpty: document.querySelector("#evidence-empty"),
  provenanceRun: document.querySelector("#provenance-run"),
  provenanceEngine: document.querySelector("#provenance-engine"),
  provenanceComputation: document.querySelector("#provenance-computation"),
  provenanceSnapshot: document.querySelector("#provenance-snapshot"),
  provenanceScenario: document.querySelector("#provenance-scenario"),
  downloadJson: document.querySelector("#download-json"),
  downloadCsv: document.querySelector("#download-csv"),
};

function isRecord(value) {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

function firstDefined(...values) {
  return values.find((value) => value !== undefined && value !== null);
}

function asArray(value) {
  return Array.isArray(value) ? value : [];
}

function asText(value, fallback = "") {
  if (typeof value === "string") {
    const trimmed = value.trim();
    return trimmed || fallback;
  }
  if (typeof value === "number" || typeof value === "boolean") {
    return String(value);
  }
  return fallback;
}

function asNumber(value) {
  if (typeof value === "number" && Number.isFinite(value)) {
    return value;
  }
  if (typeof value === "string" && value.trim() !== "") {
    const parsed = Number(value);
    return Number.isFinite(parsed) ? parsed : null;
  }
  return null;
}

function valueFrom(records, keys) {
  for (const record of records) {
    if (!isRecord(record)) {
      continue;
    }
    for (const key of keys) {
      if (record[key] !== undefined && record[key] !== null) {
        return record[key];
      }
    }
  }
  return undefined;
}

function arrayFrom(records, keys) {
  const value = valueFrom(records, keys);
  if (Array.isArray(value)) {
    return value;
  }
  if (isRecord(value)) {
    for (const nestedKey of ["items", "segments", "records", "values"]) {
      if (Array.isArray(value[nestedKey])) {
        return value[nestedKey];
      }
    }
  }
  return [];
}

// ---------------------------------------------------------------------------------------------
// Sentences. Each one comes from the language file, by the name of its entry.
// ---------------------------------------------------------------------------------------------

function t(key, values) {
  return translator.t(key, values);
}

// A sentence of the page that is drawn again when the language changes. A value can be a
// function, for a part that has a translation of its own.
function own(key, values = {}) {
  return { key, values };
}

function counted(key, count, values = {}) {
  return { key, count, values };
}

// A text that the server, the data or the browser wrote. It is shown as it was received.
function received(text, language = null) {
  return { received: text, language };
}

function textOf(message) {
  const values = {};
  for (const [name, value] of Object.entries(message.values)) {
    values[name] = typeof value === "function" ? value() : value;
  }
  return message.count === undefined
    ? t(message.key, values)
    : translator.plural(message.key, message.count, values);
}

function showOwn(element, text) {
  element.textContent = text;
}

// The direction of a received text follows its first letter, whatever the page has.
function receivedText(text, language = null) {
  const span = document.createElement("span");
  span.dir = "auto";
  if (language) {
    span.lang = language;
  }
  span.textContent = text;
  return span;
}

function showReceived(element, text, language = null) {
  element.replaceChildren(receivedText(text, language));
}

// An identifier inside a sentence keeps its own direction.
function identifier(text) {
  const element = document.createElement("bdi");
  element.textContent = text;
  return element;
}

// The answer of the server when it refuses: its status and its sentence, as it wrote them.
function showRefusal(element, refusal) {
  const line = `${refusal.status} ${refusal.statusText}`;
  if (refusal.detail !== null) {
    showReceived(element, `${line}: ${refusal.detail}`, refusal.fromApi ? "en" : null);
    return;
  }
  const status = identifier(line);
  status.lang = "en";
  element.replaceChildren(status, `: ${t("error.api.response")}`);
}

function showMessage(element, message) {
  if (message.refusal !== undefined) {
    showRefusal(element, message.refusal);
  } else if (message.received !== undefined) {
    showReceived(element, message.received, message.language);
  } else {
    showOwn(element, textOf(message));
  }
}

// A sentence that holds code: the entry has a placeholder where each piece of code stands.
function showWithCode(element, template, pairs) {
  const codes = Object.fromEntries(pairs.split(/\s+/).map((pair) => pair.split(":")));
  const nodes = piecesOf(template).map((piece) => {
    if (piece.name === undefined) {
      return piece.text;
    }
    const code = document.createElement("code");
    code.dir = "ltr";
    code.textContent = codes[piece.name] ?? `{${piece.name}}`;
    return code;
  });
  element.replaceChildren(...nodes);
}

// A code of the API reads through the language file, and as its own words without an entry.
function codeText(value, fallback) {
  const text = asText(value);
  if (!text) {
    return fallback;
  }
  if (translator.has(`code.${text}`)) {
    return t(`code.${text}`);
  }
  const lowered = text.toLowerCase();
  if (DESIGN_CODES.includes(lowered) && translator.has(`code.${lowered}`)) {
    return t(`code.${lowered}`);
  }
  return humanizeCode(text);
}

// The redundancy that the catalog names for a scenario. Without an entry, the code as it is.
function catalogRedundancyText(code) {
  if (!code) {
    return t("value.not_reported");
  }
  return translator.has(`catalog.redundancy.${code}`) ? t(`catalog.redundancy.${code}`) : code;
}

function hasOwnName(scenario) {
  return !translator.has(`scenario.${scenario.scenarioId}.name`);
}

// The scenarios of the package are named in the language file. Another one shows its own text.
function nameOf(scenario) {
  return hasOwnName(scenario) ? scenario.name : t(`scenario.${scenario.scenarioId}.name`);
}

function descriptionOf(scenario) {
  const key = `scenario.${scenario.scenarioId}.description`;
  if (translator.has(key)) {
    return t(key);
  }
  return scenario.description || t("scenario.description.default");
}

function formatDecimal(value, maximumFractionDigits = 2) {
  if (value === null || value === undefined || !Number.isFinite(value)) {
    return "—";
  }
  return translator.number(value, { maximumFractionDigits, minimumFractionDigits: 0 });
}

function formatEnergy(value) {
  return value === null ? "—" : `${formatDecimal(value)} kWh`;
}

function formatPower(value) {
  return value === null ? "—" : `${formatDecimal(value)} kW`;
}

function formatPercent(value) {
  if (value === null) {
    return "—";
  }
  // The language places the sign: German and Spanish put a space before it.
  const ratio = value >= 0 && value <= 1 ? value : value / 100;
  return translator.number(ratio, { style: "percent", maximumFractionDigits: 2 });
}

function energyKwhFrom(records, kwhKeys, milliJouleKeys) {
  const kwh = asNumber(valueFrom(records, kwhKeys));
  if (kwh !== null) {
    return kwh;
  }
  const milliJoules = asNumber(valueFrom(records, milliJouleKeys));
  return milliJoules === null ? null : milliJoules / 3_600_000_000;
}

function powerKwFrom(records, kwKeys, wattKeys) {
  const kilowatts = asNumber(valueFrom(records, kwKeys));
  if (kilowatts !== null) {
    return kilowatts;
  }
  const watts = asNumber(valueFrom(records, wattKeys));
  return watts === null ? null : watts / 1_000;
}

function formatDuration(seconds) {
  if (seconds === null || seconds === undefined || !Number.isFinite(seconds)) {
    return "—";
  }
  return formatTime(seconds).replace("T+", "");
}

function formatTime(value) {
  const numeric = asNumber(value);
  if (numeric !== null && numeric >= 0) {
    const wholeSeconds = Math.round(numeric);
    const hours = Math.floor(wholeSeconds / 3600);
    const minutes = Math.floor((wholeSeconds % 3600) / 60);
    const seconds = wholeSeconds % 60;
    if (hours > 0) {
      return `T+${String(hours).padStart(2, "0")}:${String(minutes).padStart(2, "0")}:${String(seconds).padStart(2, "0")}`;
    }
    return `T+${String(minutes).padStart(2, "0")}:${String(seconds).padStart(2, "0")}`;
  }
  const text = asText(value);
  return text ? text.slice(0, 80) : t("time.not_reported");
}

function safeFilename(value, fallback) {
  const safe = asText(value, fallback)
    .toLowerCase()
    .replace(/[^a-z0-9._-]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 80);
  return safe || fallback;
}

function setText(element, value, fallback = "—") {
  element.textContent = asText(value, fallback);
}

const STATUS_KINDS = {
  loading: { className: "status-loading", symbol: "…" },
  success: { className: "status-success", symbol: "✓" },
  warning: { className: "status-warning", symbol: "!" },
  error: { className: "status-error", symbol: "×" },
  idle: { className: "", symbol: "—" },
};

function renderStatus() {
  if (!state.status) {
    return;
  }
  const selected = STATUS_KINDS[state.status.kind] || STATUS_KINDS.idle;
  elements.statusPanel.className = `status-panel ${selected.className}`.trim();
  elements.statusSymbol.textContent = selected.symbol;
  showMessage(elements.statusTitle, state.status.title);
  showMessage(elements.statusDetail, state.status.detail);
}

function setStatus(kind, title, detail) {
  state.status = { kind, title, detail };
  renderStatus();
}

function setBusy(busy) {
  state.busy = busy;
  const hasScenarios = state.scenarios.length > 0;
  elements.scenarioSelect.disabled = busy || !hasScenarios;
  elements.runButton.disabled = busy || !hasScenarios || !elements.scenarioSelect.value;
  elements.replayButton.disabled =
    busy || !state.result || state.resultScenarioId !== elements.scenarioSelect.value;
  elements.refreshButton.disabled = busy;
  elements.compareSelectA.disabled = busy || !hasScenarios;
  elements.compareSelectB.disabled = busy || !hasScenarios;
  elements.compareButton.disabled =
    busy || !elements.compareSelectA.value || !elements.compareSelectB.value;
  elements.runButton.setAttribute("aria-busy", String(busy));
  elements.replayButton.setAttribute("aria-busy", String(busy));
  elements.compareButton.setAttribute("aria-busy", String(busy));
}

// A sentence of the page as the reason of a failure, by the name of its entry.
class PageError extends Error {
  constructor(key) {
    super(key);
    this.key = key;
  }
}

// An answer with an error status. The detail is null when the answer has no sentence, and
// the sentence is known to be English when it is in a document of the API.
class Refusal extends Error {
  constructor(status, statusText, detail, fromApi) {
    super(`${status} ${statusText}`);
    this.status = status;
    this.statusText = statusText;
    this.detail = detail;
    this.fromApi = fromApi;
  }
}

// An answer in JSON: `application/json`, or a type that ends in `+json`, as the problem
// document of an error answer has.
function isJsonType(contentType) {
  return /^application\/(?:[\w.-]+\+)?json(?:\s*;|$)/i.test(contentType.trim());
}

// The sentence of the server in an error answer, or null when it gave none.
function summarizeApiDetail(value) {
  if (typeof value === "string") {
    return value.slice(0, 300);
  }
  if (Array.isArray(value)) {
    const messages = value
      .map((item) => (isRecord(item) ? asText(item.msg || item.message) : asText(item)))
      .filter(Boolean);
    return messages.join("; ").slice(0, 300);
  }
  if (isRecord(value)) {
    const text = asText(value.message || value.error);
    return text ? text.slice(0, 300) : null;
  }
  return null;
}

// What a failure shows under its heading: the answer of the server, a sentence of the page, or
// the words of the browser.
function reasonOf(error, fallbackKey) {
  if (error instanceof Refusal) {
    return { refusal: error };
  }
  if (error instanceof PageError) {
    return own(error.key);
  }
  return error instanceof Error ? received(error.message) : own(fallbackKey);
}

async function requestJson(url, options = {}) {
  const controller = new AbortController();
  const timeoutId = window.setTimeout(() => controller.abort(), REQUEST_TIMEOUT_MS);
  try {
    const response = await fetch(url, {
      ...options,
      headers: {
        Accept: "application/json",
        ...(options.headers || {}),
      },
      signal: controller.signal,
    });

    const contentType = response.headers.get("content-type") || "";
    const payload = isJsonType(contentType) ? await response.json() : await response.text();

    if (!response.ok) {
      const detail = isRecord(payload)
        ? firstDefined(payload.detail, payload.error, payload.message)
        : payload;
      throw new Refusal(
        response.status,
        response.statusText,
        summarizeApiDetail(detail),
        isRecord(payload),
      );
    }
    if (!isRecord(payload) && !Array.isArray(payload)) {
      throw new PageError("error.api.not_json");
    }
    return payload;
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") {
      throw new PageError("error.api.timeout");
    }
    throw error;
  } finally {
    window.clearTimeout(timeoutId);
  }
}

function normalizeScenario(raw, index) {
  if (!isRecord(raw)) {
    return null;
  }
  const scenarioId = asText(
    firstDefined(raw.scenario_id, raw.id, raw.slug, raw.key),
    `scenario-${index + 1}`,
  );
  return {
    raw,
    scenarioId,
    name: asText(firstDefined(raw.name, raw.title, raw.label), scenarioId),
    description: asText(firstDefined(raw.description, raw.summary)),
    redundancy: asText(
      firstDefined(
        raw.modeled_redundancy,
        raw.redundancy_model,
        raw.redundancy,
        raw.architecture,
      ),
    ),
    durationSeconds:
      asNumber(firstDefined(raw.duration_seconds, raw.duration_s)) ??
      (asNumber(raw.horizon_ms) === null ? null : asNumber(raw.horizon_ms) / 1_000),
    eventCount:
      asNumber(firstDefined(raw.event_count, raw.events_count)) ??
      (Array.isArray(raw.events) ? raw.events.length : null),
  };
}

function scenarioListFrom(payload) {
  if (Array.isArray(payload)) {
    return payload;
  }
  if (!isRecord(payload)) {
    return [];
  }
  return arrayFrom([payload], ["scenarios", "items", "data", "reference_scenarios"]);
}

function fillScenarioSelect(select, selectedId, placeholder = "") {
  select.replaceChildren();
  if (state.scenarios.length === 0) {
    const option = document.createElement("option");
    option.value = "";
    option.textContent = t("scenario.none");
    select.append(option);
    return;
  }

  if (placeholder) {
    const option = document.createElement("option");
    option.value = "";
    option.textContent = placeholder;
    select.append(option);
  }
  for (const scenario of state.scenarios) {
    const option = document.createElement("option");
    option.value = scenario.scenarioId;
    option.textContent = [nameOf(scenario), catalogRedundancyText(scenario.redundancy)].join(
      SEPARATOR,
    );
    if (hasOwnName(scenario)) {
      option.dir = "auto";
    }
    select.append(option);
  }
  if (state.scenarios.some((scenario) => scenario.scenarioId === selectedId)) {
    select.value = selectedId;
  }
}

function renderScenarioOptions(selectedId = "") {
  fillScenarioSelect(elements.scenarioSelect, selectedId);
  fillScenarioSelect(
    elements.compareSelectA,
    elements.compareSelectA.value,
    t("compare.a.placeholder"),
  );
  fillScenarioSelect(
    elements.compareSelectB,
    elements.compareSelectB.value,
    t("compare.b.placeholder"),
  );
  updateScenarioDescription();
}

function scenarioById(scenarioId) {
  return state.scenarios.find((scenario) => scenario.scenarioId === scenarioId);
}

function selectedScenario() {
  return scenarioById(elements.scenarioSelect.value);
}

function updateScenarioDescription() {
  const scenario = selectedScenario();
  if (!scenario) {
    elements.scenarioDescription.textContent = t("scenario.unavailable");
    return;
  }
  const details = [descriptionOf(scenario)];
  if (scenario.durationSeconds !== null) {
    details.push(
      t("scenario.duration", { duration: formatTime(scenario.durationSeconds).replace("T+", "") }),
    );
  }
  if (scenario.eventCount !== null) {
    details.push(
      translator.plural("scenario.events", scenario.eventCount, {
        count: formatDecimal(scenario.eventCount, 0),
      }),
    );
  }
  elements.scenarioDescription.textContent = details.join(" ");
}

async function loadScenarios() {
  const previousSelection = elements.scenarioSelect.value;
  setBusy(true);
  setStatus(
    "loading",
    own("status.catalog.loading.title"),
    own("status.catalog.loading.detail"),
  );
  try {
    const payload = await requestJson(API.scenarios);
    state.scenarios = scenarioListFrom(payload)
      .map(normalizeScenario)
      .filter((scenario) => scenario !== null);
    state.designs = isRecord(payload.designs) ? payload.designs : {};
    state.catalogLoaded = true;
    renderScenarioOptions(previousSelection);

    if (state.scenarios.length === 0) {
      setStatus(
        "warning",
        own("status.catalog.empty.title"),
        own("status.catalog.empty.detail"),
      );
    } else {
      setStatus(
        "success",
        own("status.catalog.ready.title"),
        counted("status.catalog.ready.detail", state.scenarios.length),
      );
    }
  } catch (error) {
    state.scenarios = [];
    state.catalogLoaded = true;
    renderScenarioOptions();
    setStatus(
      "error",
      own("status.catalog.failed.title"),
      reasonOf(error, "status.catalog.failed.detail"),
    );
  } finally {
    setBusy(false);
  }
}

function unwrapResult(payload) {
  if (!isRecord(payload)) {
    return null;
  }
  for (const key of ["result", "run", "simulation_result", "data"]) {
    if (isRecord(payload[key])) {
      return payload[key];
    }
  }
  return payload;
}

function metricValue(metrics, result, keys) {
  return asNumber(valueFrom([metrics, result], keys));
}

function normalizeResult(raw, catalogScenario = selectedScenario()) {
  const selected = catalogScenario;
  const scenario = isRecord(raw.scenario) ? raw.scenario : selected?.raw || {};
  const metrics = isRecord(raw.metrics)
    ? raw.metrics
    : isRecord(raw.summary?.metrics)
      ? raw.summary.metrics
      : isRecord(raw.summary)
        ? raw.summary
        : {};
  const simulation = isRecord(raw.simulation) ? raw.simulation : {};

  const demandedEnergy = energyKwhFrom(
    [metrics, raw],
    ["demanded_energy_kwh", "energy_demanded_kwh", "demand_energy_kwh"],
    ["demanded_energy_mj"],
  );
  const servedEnergy = energyKwhFrom(
    [metrics, raw],
    ["served_energy_kwh", "energy_served_kwh"],
    ["served_energy_mj"],
  );
  let unservedEnergy = energyKwhFrom(
    [metrics, raw],
    ["unserved_energy_kwh", "energy_unserved_kwh"],
    ["unserved_energy_mj"],
  );
  if (unservedEnergy === null && demandedEnergy !== null && servedEnergy !== null) {
    unservedEnergy = Math.max(0, demandedEnergy - servedEnergy);
  }
  let serviceRatio = metricValue(metrics, raw, [
    "service_ratio",
    "scenario_service_ratio",
    "served_ratio",
  ]);
  const serviceRatioPpm = metricValue(metrics, raw, ["service_ratio_ppm"]);
  if (serviceRatio === null && serviceRatioPpm !== null) {
    serviceRatio = serviceRatioPpm / 1_000_000;
  }
  if (serviceRatio === null && demandedEnergy !== null && demandedEnergy > 0 && servedEnergy !== null) {
    serviceRatio = servedEnergy / demandedEnergy;
  }
  const interruptionMs = metricValue(metrics, raw, [
    "interruption_duration_ms",
    "interruption_ms",
  ]);
  const interruptionSeconds =
    interruptionMs !== null
      ? interruptionMs / 1_000
      : metricValue(metrics, raw, ["interruption_duration_seconds", "interruption_seconds"]);

  const timeline = arrayFrom([raw, simulation], [
    "timeline",
    "timeline_segments",
    "segments",
    "intervals",
  ]).filter(isRecord);
  const transitions = arrayFrom([raw, simulation], [
    "transitions",
    "events",
    "state_transitions",
  ]).filter(isRecord);
  const alarms = arrayFrom([raw, simulation], ["alarms", "alerts"]).filter(isRecord);
  const telemetry = arrayFrom([raw, simulation], [
    "telemetry",
    "telemetry_records",
    "telemetry_samples",
  ]).filter(isRecord);
  const snapshotHash = asText(valueFrom([raw], ["snapshot_hash", "design_hash"]), "");
  // The design stays with its result, whatever the catalog answers later.
  const design = Object.hasOwn(state.designs, snapshotHash) ? state.designs[snapshotHash] : null;

  return {
    raw,
    scenario,
    catalogScenario: selected || null,
    metrics,
    timeline,
    transitions,
    alarms,
    telemetry,
    demandedEnergy,
    servedEnergy,
    unservedEnergy,
    serviceRatio,
    interruptionSeconds,
    redundancy: asText(
      valueFrom([scenario, raw, metrics], [
        "modeled_redundancy",
        "redundancy_model",
        "redundancy",
        "architecture",
        "modeled_redundancy_state",
      ]),
    ),
    runId: asText(valueFrom([raw], ["run_id", "id"])),
    engineVersion: asText(valueFrom([raw], ["engine_version", "model_version", "version"])),
    computationHash: asText(
      valueFrom([raw], ["computation_hash", "result_hash", "output_hash"]),
      "",
    ),
    snapshotHash,
    design,
    layout: design === null ? null : layout(design),
    scenarioHash: asText(valueFrom([raw], ["scenario_hash", "input_hash"]), ""),
    explanations: isRecord(raw.explanations)
      ? raw.explanations
      : isRecord(metrics.explanations)
        ? metrics.explanations
        : {},
    minimumUpsEnergy: energyKwhFrom(
      [metrics, raw],
      ["minimum_ups_energy_kwh", "min_ups_energy_kwh"],
      ["minimum_ups_energy_mj", "min_ups_energy_mj"],
    ),
  };
}

// The redundancy of a result: its code through the language file, or what the catalog names.
function redundancyText(result) {
  return codeText(
    result.redundancy,
    catalogRedundancyText(result.catalogScenario?.redundancy || ""),
  );
}

// The explanation that the result gives for a metric, as it is, or the sentence of the page.
function showExplanation(element, normalized, keys, fallbackKey) {
  const value = valueFrom([normalized.explanations], keys);
  const text = isRecord(value)
    ? asText(firstDefined(value.summary, value.explanation, value.description, value.formula))
    : asText(value);
  if (text) {
    showReceived(element, text, "en");
  } else {
    showOwn(element, t(fallbackKey));
  }
}

function renderMetrics(result) {
  elements.metricDemanded.textContent = formatEnergy(result.demandedEnergy);
  elements.metricServed.textContent = formatEnergy(result.servedEnergy);
  elements.metricUnserved.textContent = formatEnergy(result.unservedEnergy);
  elements.metricRatio.textContent = formatPercent(result.serviceRatio);
  elements.metricRedundancy.textContent = redundancyText(result);

  showExplanation(
    elements.explainDemanded,
    result,
    ["demanded_energy_kwh", "demanded_energy_mj", "demanded_energy", "demand"],
    "kpi.demanded.explanation",
  );
  showExplanation(
    elements.explainServed,
    result,
    ["served_energy_kwh", "served_energy_mj", "served_energy", "served"],
    "kpi.served.explanation",
  );
  showExplanation(
    elements.explainUnserved,
    result,
    ["unserved_energy_kwh", "unserved_energy_mj", "unserved_energy", "unserved"],
    "kpi.unserved.explanation",
  );
  showExplanation(
    elements.explainRatio,
    result,
    ["service_ratio", "service_ratio_ppm", "scenario_service_ratio"],
    "kpi.ratio.explanation",
  );
  showExplanation(
    elements.explainRedundancy,
    result,
    [
      "modeled_redundancy",
      "modeled_redundancy_state",
      "redundancy_model",
      "redundancy",
    ],
    "kpi.redundancy.explanation",
  );
}

function renderProvenance(result) {
  const missing = t("value.not_reported");
  setText(elements.provenanceRun, result.runId, missing);
  setText(elements.provenanceEngine, result.engineVersion, missing);
  setText(elements.provenanceComputation, result.computationHash, missing);
  setText(elements.provenanceSnapshot, result.snapshotHash, missing);
  setText(elements.provenanceScenario, result.scenarioHash, missing);
}

// The name of the scenario of a result: the one of the language file, then the one in the
// result, then the one of the scenario that was run.
function scenarioName(result) {
  const scenarioId = asText(valueFrom([result.scenario], ["scenario_id", "id"]));
  if (scenarioId && translator.has(`scenario.${scenarioId}.name`)) {
    return t(`scenario.${scenarioId}.name`);
  }
  const selected = scenarioById(state.resultScenarioId);
  return asText(
    valueFrom([result.scenario], ["name", "title", "label", "scenario_id", "id"]),
    selected ? nameOf(selected) : t("results.scenario.default"),
  );
}

// Everything that a result shows, drawn again from the result in the language in use.
function renderResultView() {
  const result = state.normalizedResult;
  renderMetrics(result);
  renderProvenance(result);

  elements.resultSummary.textContent = [
    scenarioName(result),
    translator.plural("results.summary.segments", result.timeline.length),
    t("results.summary.engine", {
      version: result.engineVersion || t("value.not_reported"),
    }),
  ].join(SEPARATOR);
  elements.downloadCsv.title = result.telemetry.length === 0 ? t("download.csv.empty") : "";
  renderSelectedTimepoint();
}

// What the hidden result panels hold before the first run.
function renderIdleResult() {
  elements.topologyStatus.textContent = `${stateSymbol("unknown")} ${t("topology.badge.initial")}`;
  elements.evidenceCount.textContent = translator.plural("evidence.count", 0);
  elements.upsMinimum.textContent = t("ups.minimum", { value: "—" });
}

function renderResult(raw) {
  const result = normalizeResult(raw);
  state.result = raw;
  state.normalizedResult = result;
  state.resultScenarioId = elements.scenarioSelect.value;
  state.timelineIndex = 0;

  elements.timelineSlider.min = "0";
  elements.timelineSlider.max = String(Math.max(0, result.timeline.length - 1));
  elements.timelineSlider.value = "0";
  elements.timelineSlider.disabled = result.timeline.length <= 1;

  elements.downloadJson.disabled = false;
  elements.downloadCsv.disabled = result.telemetry.length === 0;

  elements.emptyState.hidden = true;
  elements.comparison.hidden = true;
  elements.results.hidden = false;
  renderResultView();
}

async function runScenario({ replay = false } = {}) {
  const scenario = selectedScenario();
  if (
    !scenario ||
    state.busy ||
    (replay && state.resultScenarioId !== scenario.scenarioId)
  ) {
    return;
  }

  const baselineHash = replay ? state.normalizedResult?.computationHash || "" : "";
  setBusy(true);
  setStatus(
    "loading",
    own(replay ? "status.replay.loading.title" : "status.run.loading.title"),
    own("status.run.loading.detail", { scenario: () => nameOf(scenario) }),
  );

  try {
    const payload = await requestJson(API.run(scenario.scenarioId), { method: "POST" });
    const raw = unwrapResult(payload);
    if (!raw) {
      throw new PageError("error.run.no_result");
    }
    renderResult(raw);
    const replayHash = state.normalizedResult?.computationHash || "";

    if (replay) {
      if (baselineHash && replayHash && baselineHash === replayHash) {
        setStatus(
          "success",
          own("status.replay.verified.title"),
          own("status.replay.verified.detail"),
        );
      } else if (baselineHash && replayHash) {
        setStatus(
          "warning",
          own("status.replay.mismatch.title"),
          own("status.replay.mismatch.detail"),
        );
      } else {
        setStatus(
          "warning",
          own("status.replay.unverified.title"),
          own("status.replay.unverified.detail"),
        );
      }
    } else {
      setStatus(
        "success",
        own("status.run.complete.title"),
        counted("status.run.complete.detail", state.normalizedResult.timeline.length, {
          scenario: () => nameOf(scenario),
        }),
      );
    }
  } catch (error) {
    setStatus(
      "error",
      own(replay ? "status.replay.failed.title" : "status.run.failed.title"),
      reasonOf(error, "status.request.failed.detail"),
    );
  } finally {
    setBusy(false);
  }
}

function timeFromRecord(record) {
  const milliseconds = asNumber(
    valueFrom([record], ["time_ms", "start_ms", "timestamp_ms", "at_ms"]),
  );
  if (milliseconds !== null) {
    return milliseconds / 1_000;
  }
  return valueFrom([record], [
    "at_seconds",
    "start_seconds",
    "timestamp_seconds",
    "time_seconds",
    "at",
    "timestamp",
    "time",
    "t",
  ]);
}

function timelinePower(entry, kilowattKeys, wattKeys) {
  const metrics = isRecord(entry?.metrics) ? entry.metrics : {};
  const load = isRecord(entry?.load) ? entry.load : {};
  const current = isRecord(entry?.current) ? entry.current : {};
  return powerKwFrom([entry, metrics, load, current], kilowattKeys, wattKeys);
}

function selectedEntry() {
  const timeline = state.normalizedResult?.timeline || [];
  return timeline[state.timelineIndex] || null;
}

function currentLoadValues(entry) {
  const result = state.normalizedResult;
  const demanded = timelinePower(entry, [
    "demanded_kw",
    "demand_kw",
    "load_kw",
    "requested_kw",
  ], ["demand_w"]);
  const served = timelinePower(
    entry,
    ["served_kw", "supplied_kw", "allocated_kw"],
    ["served_w"],
  );
  let unserved = timelinePower(
    entry,
    ["unserved_kw", "shed_kw", "deficit_kw"],
    ["unserved_w"],
  );
  if (unserved === null && demanded !== null && served !== null) {
    unserved = Math.max(0, demanded - served);
  }

  return {
    demanded:
      demanded ??
      powerKwFrom(
        [result?.metrics || {}, result?.raw || {}],
        ["peak_demand_kw"],
        ["peak_demand_w"],
      ),
    served:
      served ??
      powerKwFrom(
        [result?.metrics || {}, result?.raw || {}],
        ["peak_served_kw"],
        ["peak_served_w"],
      ),
    unserved,
  };
}

// What the selected step says: where it is, and then the words of the result or its state.
function showEntryNarrative(element, entry, index, length) {
  if (!entry) {
    showOwn(element, t("timeline.no_segments"));
    return;
  }
  const narrative = asText(
    valueFrom([entry], ["explanation", "description", "message", "state_description"]),
  );
  const stateLabel = asText(
    valueFrom([entry], ["state", "status", "mode", "redundancy_state"]),
  );
  const prefix = t("timeline.step", {
    index: index + 1,
    total: length,
    time: formatTime(timeFromRecord(entry)),
  });
  if (narrative) {
    element.replaceChildren(`${prefix} `, receivedText(narrative, "en"));
  } else if (stateLabel) {
    showOwn(element, `${prefix} ${t("timeline.step.state", { state: codeText(stateLabel, "") })}`);
  } else {
    showOwn(element, `${prefix} ${t("timeline.step.unexplained")}`);
  }
}

function renderSelectedTimepoint() {
  const result = state.normalizedResult;
  if (!result) {
    return;
  }
  const timeline = result.timeline;
  const entry = selectedEntry();
  if (timeline.length === 0) {
    elements.timelineOutput.textContent = t("timeline.none");
  } else {
    elements.timelineOutput.textContent = t("timeline.position", {
      time: formatTime(timeFromRecord(entry)),
      index: state.timelineIndex + 1,
      total: timeline.length,
    });
  }
  showEntryNarrative(elements.timelineState, entry, state.timelineIndex, timeline.length);
  renderTopology(entry);
  renderComponentTable(result, entry);
  renderLoadChart(entry);
  renderUps(entry);
  renderEvidence(result, entry);
}

// The words that say the kind of a state, from the most severe kind to the least.
const STATE_WORDS = {
  unavailable: [
    "unavailable",
    "offline",
    "failed",
    "open",
    "maintenance",
    "isolated",
    "tripped",
    "fault",
    "inactive",
    "unhealthy",
    "abnormal",
    "deenergized",
  ],
  constrained: ["constrained", "limited", "degraded", "warning", "transfer", "partial"],
  available: [
    "available",
    "online",
    "energized",
    "closed",
    "active",
    "serving",
    "healthy",
    "normal",
  ],
};

// A word that turns the word after it into its contrary, as in "not available" and "de-energized".
const STATE_NEGATIONS = ["not", "non", "de", "un"];

// The kind of a state, from the whole words of its text: "unavailable" is not "available". A
// text with words of more than one kind has the most severe of them, so that the drawing never
// hides a problem.
function stateKind(value) {
  const words = asText(value).toLowerCase().split(/[^\p{L}\p{N}]+/u);
  const kinds = Object.keys(STATE_WORDS);
  const found = words.map((word, index) => {
    const kind = kinds.find((name) => STATE_WORDS[name].includes(word));
    const negated = kind === "available" && STATE_NEGATIONS.includes(words[index - 1]);
    return negated ? "unavailable" : kind;
  });
  return kinds.find((kind) => found.includes(kind)) ?? "unknown";
}

function sumPathMap(rawMap, pathId) {
  if (!isRecord(rawMap)) {
    return null;
  }
  const pathToken = pathId.toLowerCase();
  const matchingValues = Object.entries(rawMap)
    .filter(([identifier]) => {
      const normalized = identifier.toLowerCase();
      return (
        normalized.endsWith(`-${pathToken}`) ||
        normalized.includes(`-${pathToken}-`) ||
        normalized.startsWith(`${pathToken}-`)
      );
    })
    .map(([, value]) => asNumber(value))
    .filter((value) => value !== null);
  return matchingValues.length === 0
    ? null
    : matchingValues.reduce((total, value) => total + value, 0);
}

function pathRecord(entry, pathId) {
  const result = state.normalizedResult;
  const current = isRecord(entry?.current)
    ? entry.current
    : isRecord(result?.raw.current)
      ? result.raw.current
      : isRecord(result?.raw.current_state)
        ? result.raw.current_state
        : {};
  const pathStates = firstDefined(entry?.path_states, current.path_states, result?.raw.path_states);
  const pathLists = [entry?.paths, current.paths, result?.raw.paths].filter(Array.isArray);
  let value;

  if (isRecord(pathStates)) {
    value = firstDefined(
      pathStates[pathId],
      pathStates[pathId.toLowerCase()],
      pathStates[`path_${pathId.toLowerCase()}`],
      pathStates[`Path ${pathId}`],
    );
  }
  if (value === undefined) {
    for (const list of pathLists) {
      const match = list.find((item) => {
        if (!isRecord(item)) {
          return false;
        }
        const identifier = asText(
          firstDefined(item.path_id, item.id, item.name, item.label),
        ).toLowerCase();
        return identifier === pathId.toLowerCase() || identifier.endsWith(` ${pathId.toLowerCase()}`);
      });
      if (match) {
        value = match;
        break;
      }
    }
  }

  const activePaths = asArray(firstDefined(entry?.active_paths, current.active_paths));
  const isExplicitlyActive = activePaths.some(
    (path) => asText(isRecord(path) ? firstDefined(path.id, path.path_id, path.name) : path).toLowerCase() === pathId.toLowerCase(),
  );
  const record = isRecord(value) ? value : {};
  let rawState = firstDefined(
    record.state,
    record.status,
    record.availability,
    typeof value === "string" ? value : undefined,
    isExplicitlyActive ? "available" : undefined,
  );
  let capacity = asNumber(
    firstDefined(record.available_capacity_kw, record.capacity_kw, record.served_kw),
  );
  const sourcePower = firstDefined(entry?.source_power_w, current.source_power_w);
  const sourcePowerWatts = sumPathMap(sourcePower, pathId);
  if (capacity === null && sourcePowerWatts !== null) {
    capacity = sourcePowerWatts / 1_000;
  }
  if (rawState === undefined) {
    const redundancyState = asText(
      firstDefined(entry?.redundancy_state, current.redundancy_state),
    ).toLowerCase();
    if (sourcePowerWatts !== null && sourcePowerWatts > 0) {
      rawState = "available";
    } else if (redundancyState === "fully_redundant") {
      rawState = "available";
    } else if (redundancyState === "degraded") {
      rawState = "constrained";
    } else if (redundancyState === "unserved") {
      rawState = "unavailable";
    } else if (redundancyState === "single_path") {
      // One path serves the whole load. This path is the one without power only when the other
      // of the two has it: a source of neither path says nothing of path A or of path B.
      const otherPowerWatts = sumPathMap(sourcePower, pathId === "A" ? "B" : "A");
      if (otherPowerWatts !== null && otherPowerWatts > 0) {
        rawState = "unavailable";
      }
    }
  }
  const kind = stateKind(rawState);
  return {
    kind,
    state: asText(rawState, kind === "unknown" ? "" : kind),
    capacity,
  };
}

// The state of a path in words: an entry of the language file, or the text of the result.
function pathStateText(code) {
  if (!code) {
    return t("value.not_reported");
  }
  return translator.has(`path.state.${code}`) ? t(`path.state.${code}`) : code;
}

function svgElement(name, attributes = {}) {
  const element = document.createElementNS(SVG_NS, name);
  for (const [key, value] of Object.entries(attributes)) {
    element.setAttribute(key, String(value));
  }
  return element;
}

function svgText(x, y, text, className) {
  const element = svgElement("text", { x, y, class: className });
  element.textContent = text;
  return element;
}

function drawEdge(svg, x1, y1, x2, y2, kind) {
  svg.append(
    svgElement("line", {
      x1,
      y1,
      x2,
      y2,
      class: `topology-edge is-${kind}`,
      "aria-hidden": "true",
    }),
  );
}

function stateSymbol(kind) {
  return { available: "✓", constrained: "!", unavailable: "×", unknown: "—" }[kind];
}

// The type of the line of a box, the smallest it is drawn in, and the room left at each side.
const NODE_TYPE = 16;
const NODE_TYPE_FLOOR = 11;
const NODE_MARGIN = 10;

// A line wider than its box takes smaller type; at the smallest type it is pressed into the
// width. So a name is never cut, and never meets its symbol or the edge of the box.
function fitNodeLine(line, room) {
  let length = line.getComputedTextLength();
  if (length > room) {
    const size = Math.max(NODE_TYPE_FLOOR, Math.floor((NODE_TYPE * room) / length));
    line.setAttribute("font-size", size);
    length = line.getComputedTextLength();
  }
  if (length > room) {
    line.setAttribute("textLength", room);
    line.setAttribute("lengthAdjust", "spacingAndGlyphs");
  }
}

function drawNode(svg, { x, y, width, height, label, detail, kind }) {
  const group = svgElement("g");
  const title = svgElement("title");
  title.textContent = `${label}: ${detail}`;
  group.append(title);
  group.append(
    svgElement("rect", {
      x,
      y,
      width,
      height,
      rx: 9,
      class: `topology-node is-${kind}`,
    }),
  );
  // One centred line: the symbol, a gap as wide as half the type, and the name.
  const line = svgElement("text", {
    x: x + width / 2,
    y: y + 31,
    class: "topology-line",
    "font-size": NODE_TYPE,
  });
  const symbol = svgElement("tspan", { class: "topology-symbol" });
  symbol.textContent = stateSymbol(kind);
  const name = svgElement("tspan", { class: "topology-label" });
  // The drawing keeps left to right. A name that reads from right to left is isolated, so
  // that the letter of its path stands after the word, in the reading order of the name.
  name.textContent = isolated(label);
  line.append(symbol, "\u2002", name);
  group.append(line);
  group.append(svgText(x + width / 2, y + 54, detail.slice(0, 30), "topology-detail"));
  svg.append(group);
  fitNodeLine(line, width - 2 * NODE_MARGIN);
}

function sourceDetail(path) {
  return path.kind === "unknown" ? t("topology.node.unknown") : t(`path.state.${path.kind}`);
}

function renderTopology(entry) {
  const load = currentLoadValues(entry);
  const pathA = pathRecord(entry, "A");
  const pathB = pathRecord(entry, "B");
  const loadKind =
    load.demanded !== null && load.demanded > 0 && load.served === 0
      ? "unavailable"
      : load.unserved !== null && load.unserved > 0.000001
        ? "constrained"
        : load.served !== null
          ? "available"
          : "unknown";

  elements.topologyDiagram.replaceChildren();
  const title = svgElement("title", { id: "topology-svg-title" });
  title.textContent = t("topology.svg.title");
  const description = svgElement("desc", { id: "topology-svg-description" });
  description.textContent = t("topology.svg.description", {
    a: pathStateText(pathA.state),
    b: pathStateText(pathB.state),
    load: t(`path.state.${stateKind(loadKind)}`),
    served: formatPower(load.served),
  });
  elements.topologyDiagram.append(title, description);

  drawEdge(elements.topologyDiagram, 145, 78, 270, 78, pathA.kind);
  drawEdge(elements.topologyDiagram, 450, 78, 610, 125, pathA.kind);
  drawEdge(elements.topologyDiagram, 145, 222, 270, 222, pathB.kind);
  drawEdge(elements.topologyDiagram, 450, 222, 610, 175, pathB.kind);

  drawNode(elements.topologyDiagram, {
    x: 15,
    y: 43,
    width: 130,
    height: 70,
    label: t("topology.node.source_a"),
    detail: sourceDetail(pathA),
    kind: pathA.kind,
  });
  drawNode(elements.topologyDiagram, {
    x: 270,
    y: 43,
    width: 180,
    height: 70,
    label: t("topology.node.path_a"),
    detail: pathA.capacity === null ? pathStateText(pathA.state) : formatPower(pathA.capacity),
    kind: pathA.kind,
  });
  drawNode(elements.topologyDiagram, {
    x: 15,
    y: 187,
    width: 130,
    height: 70,
    label: t("topology.node.source_b"),
    detail: sourceDetail(pathB),
    kind: pathB.kind,
  });
  drawNode(elements.topologyDiagram, {
    x: 270,
    y: 187,
    width: 180,
    height: 70,
    label: t("topology.node.path_b"),
    detail: pathB.capacity === null ? pathStateText(pathB.state) : formatPower(pathB.capacity),
    kind: pathB.kind,
  });
  drawNode(elements.topologyDiagram, {
    x: 610,
    y: 110,
    width: 155,
    height: 80,
    label: t("topology.node.load"),
    detail: `${formatDecimal(load.served)} / ${formatDecimal(load.demanded)} kW`,
    kind: loadKind,
  });

  elements.topologyStatus.className = `state-badge state-${loadKind}`;
  elements.topologyStatus.textContent = `${stateSymbol(loadKind)} ${t(`topology.badge.${loadKind}`)}`;
}

// The power of a component. A load has what it receives and its demand, when the step says it.
function componentPowerText({ failed, maintenance, watts, wanted }) {
  if (failed || maintenance) {
    return formatPower(0);
  }
  if (wanted === undefined || wanted === null) {
    return formatPower(watts / 1_000);
  }
  return `${formatDecimal(watts / 1_000)} / ${formatPower(wanted / 1_000)}`;
}

// A line of a cell that has more than one.
function appendLine(cell, ...parts) {
  const line = document.createElement("div");
  line.append(...parts);
  cell.append(line);
}

// What a connection brings: its power, or the words for one that cannot carry any.
function linePower({ kind, watts }) {
  if (kind === "open") {
    return t("topology.line.none");
  }
  const power = document.createElement("span");
  power.dir = "ltr";
  power.textContent = formatPower(watts / 1_000);
  return power;
}

// The state of each component at the selected step, in the order of the layout. A result whose
// design the catalog does not have has no table.
function renderComponentTable(result, entry) {
  const isMissing = result.design === null || entry === null;
  elements.topologyDetails.hidden = isMissing;
  elements.topologyTableBody.replaceChildren();
  if (isMissing) {
    return;
  }
  const { boxes, lines } = stateAt(result.design, result, state.timelineIndex);
  const boxOf = new Map(boxes.map((box) => [box.id, box]));
  const lineOf = new Map(lines.map((line) => [line.id, line]));
  const labelOf = new Map(result.design.components.map(({ id, label }) => [id, label]));
  // The layout has the connections in the order of their IDs.
  const ordered = result.layout.lines.map(({ id }) => lineOf.get(id));

  for (const { id } of result.layout.boxes) {
    const box = boxOf.get(id);
    const row = document.createElement("tr");
    const header = appendRowHeader(row, "");
    appendLine(header, identifier(id));
    appendLine(header, receivedText(labelOf.get(id), "en"));
    appendCell(row, box.states.map((name) => t(name)).join(SEPARATOR));
    appendValueCell(row, componentPowerText(box));
    const feeders = ordered.filter((line) => line.to === id);
    const fedBy = appendCell(row, feeders.length === 0 ? "—" : "");
    for (const line of feeders) {
      appendLine(fedBy, identifier(line.from), " ", linePower(line));
    }
    elements.topologyTableBody.append(row);
  }
}

function renderLoadChart(entry) {
  const load = currentLoadValues(entry);
  const demanded = Math.max(0, load.demanded ?? 0);
  const served = Math.max(0, load.served ?? 0);
  const unserved = Math.max(0, load.unserved ?? Math.max(0, demanded - served));
  const servedPercent = demanded > 0 ? Math.min(100, (served / demanded) * 100) : 0;
  const unservedPercent = demanded > 0 ? Math.min(100 - servedPercent, (unserved / demanded) * 100) : 0;

  elements.servedBar.style.width = `${servedPercent}%`;
  elements.unservedBar.style.width = `${unservedPercent}%`;
  elements.servedNow.textContent = formatPower(load.served);
  elements.unservedNow.textContent = formatPower(load.unserved);
  elements.demandedNow.textContent = formatPower(load.demanded);
  elements.loadChart.setAttribute(
    "aria-label",
    t("chart.label", {
      demanded: formatPower(load.demanded),
      served: formatPower(load.served),
      unserved: formatPower(load.unserved),
    }),
  );
}

function upsEnergyFromEntry(entry) {
  const metrics = isRecord(entry?.metrics) ? entry.metrics : {};
  const ups = isRecord(entry?.ups) ? entry.ups : {};
  const direct = asNumber(
    valueFrom([entry, metrics, ups], [
      "ups_energy_kwh",
      "stored_energy_kwh",
      "energy_kwh",
      "state_of_energy_kwh",
    ]),
  );
  if (direct !== null) {
    return direct;
  }
  const batteryEnergy = firstDefined(entry?.battery_energy_mj, metrics.battery_energy_mj);
  if (!isRecord(batteryEnergy)) {
    return null;
  }
  const milliJoules = Object.values(batteryEnergy)
    .map(asNumber)
    .filter((value) => value !== null)
    .reduce((total, value) => total + value, 0);
  return milliJoules / 3_600_000_000;
}

function renderUps(entry) {
  const result = state.normalizedResult;
  const current = upsEnergyFromEntry(entry);
  const reportedCapacity = metricValue(result.metrics, result.raw, [
    "ups_energy_capacity_kwh",
    "ups_capacity_kwh",
  ]);
  const timelineValues = result.timeline.map(upsEnergyFromEntry).filter((value) => value !== null);
  const observedMaximum = timelineValues.length > 0 ? Math.max(...timelineValues) : null;
  const observedMinimum = timelineValues.length > 0 ? Math.min(...timelineValues) : null;
  const scaleMaximum = Math.max(reportedCapacity ?? 0, observedMaximum ?? 0, current ?? 0, 0);
  const percent = current !== null && scaleMaximum > 0 ? Math.min(100, (current / scaleMaximum) * 100) : 0;

  elements.upsNow.textContent = formatEnergy(current);
  elements.upsMinimum.textContent = t("ups.minimum", {
    value: formatEnergy(result.minimumUpsEnergy ?? observedMinimum),
  });
  elements.upsFill.style.width = `${percent}%`;
  elements.upsMeter.setAttribute("aria-valuemin", "0");
  elements.upsMeter.setAttribute("aria-valuemax", String(scaleMaximum));
  elements.upsMeter.setAttribute("aria-valuenow", String(current ?? 0));
  elements.upsMeter.setAttribute(
    "aria-valuetext",
    current === null ? t("ups.not_reported") : formatEnergy(current),
  );
}

// The class of a record of the table: for an event by its kind, and for an alarm by its severity.
// Each value of the result contract is here, those without a mark of their own too. A severity
// comes from the engine, which gives one to an alarm and none to an event. So an event has the
// neutral class, but for the two kinds that only end a failure or a maintenance: "cleared".
const RECORD_CLASSES = {
  transition: new Map([
    ["system_initialization", "transition"],
    ["component_failure", "transition"],
    ["component_restore", "cleared"],
    ["maintenance_start", "transition"],
    ["maintenance_end", "cleared"],
    ["generator_running", "transition"],
    ["generator_start_failure", "transition"],
    ["atomic_transfer", "transition"],
    ["load_step", "transition"],
    ["ups_low_energy", "transition"],
    ["ups_depleted", "transition"],
  ]),
  alarm: new Map([
    ["info", "info"],
    ["warning", "warning"],
    ["critical", "critical"],
  ]),
};

// A value that the contract does not know has the neutral class, whatever words it holds.
function recordStatusClass(status, kind) {
  const neutral = kind === "transition" ? "transition" : "info";
  return RECORD_CLASSES[kind]?.get(status) ?? neutral;
}

// The transitions and the alarms of a result in the order of their times. A field that the
// result leaves out is empty here, and the table writes the words of the page for it.
function normalizeEvidence(result) {
  const transitions = result.transitions.map((record, index) => ({
    sequence: index,
    kind: "transition",
    time: timeFromRecord(record),
    status: asText(
      valueFrom(
        [record],
        ["event_kind", "event_type", "transition_type", "state", "status", "type"],
      ),
    ),
    component: asText(
      valueFrom([record], ["component_id", "component", "asset_id", "target_id"]),
    ),
    message: asText(valueFrom([record], ["description", "explanation", "message", "reason"])),
  }));
  const alarms = result.alarms.map((record, index) => ({
    sequence: transitions.length + index,
    kind: "alarm",
    time: timeFromRecord(record),
    status: asText(valueFrom([record], ["severity", "status", "level"])),
    component: asText(
      valueFrom([record], ["component_id", "component", "asset_id", "source_id"]),
    ),
    message: asText(valueFrom([record], ["message", "description", "explanation", "code"])),
  }));
  return [...transitions, ...alarms].sort((left, right) => {
    const leftTime = asNumber(left.time);
    const rightTime = asNumber(right.time);
    if (leftTime !== null && rightTime !== null && leftTime !== rightTime) {
      return leftTime - rightTime;
    }
    if (leftTime !== null && rightTime === null) {
      return -1;
    }
    if (leftTime === null && rightTime !== null) {
      return 1;
    }
    return left.sequence - right.sequence;
  });
}

function appendCell(row, value) {
  const cell = document.createElement("td");
  cell.textContent = value;
  row.append(cell);
  return cell;
}

// A time and a figure are written from left to right in every language.
function appendValueCell(row, value) {
  const cell = appendCell(row, value);
  cell.dir = "ltr";
  return cell;
}

function appendRowHeader(row, value) {
  const cell = document.createElement("th");
  cell.setAttribute("scope", "row");
  cell.textContent = value;
  row.append(cell);
  return cell;
}

function renderEvidence(result, selectedTimelineEntry) {
  const records = normalizeEvidence(result);
  const selectedTime = asNumber(timeFromRecord(selectedTimelineEntry));
  elements.evidenceBody.replaceChildren();
  elements.evidenceCount.textContent = translator.plural("evidence.count", records.length);
  elements.evidenceEmpty.hidden = records.length !== 0;

  for (const record of records) {
    const row = document.createElement("tr");
    const recordTime = asNumber(record.time);
    if (selectedTime !== null && recordTime !== null) {
      if (recordTime > selectedTime) {
        row.classList.add("is-future");
      } else if (Math.abs(recordTime - selectedTime) < 0.000001) {
        row.classList.add("is-current");
      }
    }
    appendValueCell(row, formatTime(record.time));
    appendCell(row, t(`evidence.category.${record.kind}`));
    const statusCell = appendCell(row, "");
    const badge = document.createElement("span");
    badge.className = `record-badge record-${recordStatusClass(record.status, record.kind)}`;
    badge.textContent = codeText(record.status, t(`evidence.status.${record.kind}`));
    statusCell.append(badge);
    const componentCell = appendCell(row, "");
    componentCell.append(
      record.component ? identifier(record.component) : t("evidence.component.system"),
    );
    const messageCell = appendCell(row, "");
    messageCell.append(
      record.message
        ? receivedText(record.message, "en")
        : t(`evidence.message.${record.kind}`),
    );
    elements.evidenceBody.append(row);
  }
}

function csvCell(value) {
  let text = value === null || value === undefined ? "" : String(value);
  text = text.replace(/\r\n|\r|\n/g, " ");
  if (/^[=+\-@]/.test(text)) {
    text = `'${text}`;
  }
  return `"${text.replace(/"/g, '""')}"`;
}

function telemetryCsv(records) {
  const columns = [
    "sequence",
    "time_ms",
    "component_id",
    "metric",
    "value",
    "unit",
    "quality",
    "state_hash",
  ];
  const aliases = {
    sequence: ["sequence", "index"],
    time_ms: ["time_ms", "timestamp_ms", "at_ms"],
    component_id: ["component_id", "component", "asset_id", "source_id"],
    metric: ["metric", "measurement", "name", "tag"],
    value: ["value", "reading"],
    unit: ["unit", "engineering_unit"],
    quality: ["quality", "status"],
    state_hash: ["state_hash"],
  };
  const rows = [columns.map(csvCell).join(",")];
  for (const record of records) {
    rows.push(
      columns
        .map((column) => {
          let value = valueFrom([record], aliases[column]);
          if (column === "time_ms" && value === undefined) {
            const seconds = asNumber(
              valueFrom([record], ["timestamp_seconds", "at_seconds", "time_seconds"]),
            );
            value = seconds === null ? undefined : Math.round(seconds * 1_000);
          }
          return csvCell(value);
        })
        .join(","),
    );
  }
  return `${rows.join("\r\n")}\r\n`;
}

function downloadBlob(content, contentType, filename) {
  const blob = new Blob([content], { type: contentType });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  anchor.hidden = true;
  document.body.append(anchor);
  anchor.click();
  anchor.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 0);
}

// The files are the same in every language: their names and their content are not translated.
function downloadJson() {
  if (!state.result) {
    return;
  }
  const id = safeFilename(state.normalizedResult?.runId, UNNAMED_RUN);
  downloadBlob(`${JSON.stringify(state.result, null, 2)}\n`, "application/json", `${id}.json`);
}

function downloadTelemetry() {
  const result = state.normalizedResult;
  if (!result || result.telemetry.length === 0) {
    setStatus(
      "warning",
      own("status.telemetry.unavailable.title"),
      own("status.telemetry.unavailable.detail"),
    );
    return;
  }
  const id = safeFilename(result.runId, UNNAMED_RUN);
  downloadBlob(telemetryCsv(result.telemetry), "text/csv;charset=utf-8", `${id}-telemetry.csv`);
}

function milestoneCode(value) {
  const text = asText(value).toLowerCase();
  if (text.includes("low_energy") || text.includes("low-energy")) {
    return "low_energy";
  }
  if (text.includes("deplet")) {
    return "depletion";
  }
  if (text.includes("restor")) {
    return "restoration";
  }
  return null;
}

function runMilestones(result) {
  const milestones = new Map();
  const sources = [
    { records: result.alarms, kindKeys: ["code", "kind", "type"] },
    {
      records: result.transitions,
      kindKeys: ["event_kind", "event_type", "transition_type", "type"],
    },
  ];
  for (const source of sources) {
    for (const record of source.records) {
      const code = milestoneCode(valueFrom([record], source.kindKeys));
      if (!code) {
        continue;
      }
      const component = asText(
        valueFrom([record], ["component_id", "component", "target_id", "asset_id"]),
      );
      const key = JSON.stringify([code, component]);
      const time = asNumber(timeFromRecord(record));
      const existing = milestones.get(key);
      if (existing === undefined || (time !== null && (existing === null || time < existing))) {
        milestones.set(key, time);
      }
    }
  }
  return milestones;
}

function mergedMilestones(resultA, resultB) {
  const milestonesA = runMilestones(resultA);
  const milestonesB = runMilestones(resultB);
  const keys = [...new Set([...milestonesA.keys(), ...milestonesB.keys()])];
  return keys
    .map((key) => {
      const [code, component] = JSON.parse(key);
      const timeA = milestonesA.has(key) ? milestonesA.get(key) : undefined;
      const timeB = milestonesB.has(key) ? milestonesB.get(key) : undefined;
      const matches =
        timeA !== undefined &&
        timeB !== undefined &&
        timeA !== null &&
        timeB !== null &&
        Math.abs(timeA - timeB) < 0.000001;
      return { code, component, timeA, timeB, diverges: !matches };
    })
    .sort((left, right) => {
      const leftTime = Math.min(
        left.timeA ?? Number.POSITIVE_INFINITY,
        left.timeB ?? Number.POSITIVE_INFINITY,
      );
      const rightTime = Math.min(
        right.timeA ?? Number.POSITIVE_INFINITY,
        right.timeB ?? Number.POSITIVE_INFINITY,
      );
      if (leftTime !== rightTime) {
        return leftTime - rightTime;
      }
      // The same order in every language: by the kind of milestone, then by the component.
      const kinds = MILESTONE_ORDER.indexOf(left.code) - MILESTONE_ORDER.indexOf(right.code);
      return kinds !== 0
        ? kinds
        : (left.component || UNNAMED_COMPONENT_ORDER).localeCompare(
            right.component || UNNAMED_COMPONENT_ORDER,
          );
    });
}

function milestoneTimeText(time) {
  return time === undefined ? t("comparison.milestone.not_reached") : formatTime(time);
}

// The comparison, drawn again from its two results in the language in use.
function renderComparisonView() {
  const comparison = state.comparison;
  const resultA = comparison.a.result;
  const resultB = comparison.b.result;
  const nameA = nameOf(comparison.a.scenario);
  const nameB = nameOf(comparison.b.scenario);
  const labelA = ["A", nameA].join(SEPARATOR);
  const labelB = ["B", nameB].join(SEPARATOR);
  elements.comparisonMetricsHeadA.textContent = labelA;
  elements.comparisonMetricsHeadB.textContent = labelB;
  elements.comparisonMilestonesHeadA.textContent = labelA;
  elements.comparisonMilestonesHeadB.textContent = labelB;
  elements.comparisonSummary.textContent = t("comparison.summary", { a: nameA, b: nameB });

  const metricRows = [
    [
      t("kpi.demanded.label"),
      formatEnergy(resultA.demandedEnergy),
      formatEnergy(resultB.demandedEnergy),
    ],
    [t("kpi.served.label"), formatEnergy(resultA.servedEnergy), formatEnergy(resultB.servedEnergy)],
    [
      t("kpi.unserved.label"),
      formatEnergy(resultA.unservedEnergy),
      formatEnergy(resultB.unservedEnergy),
    ],
    [
      t("kpi.ratio.label"),
      formatPercent(resultA.serviceRatio),
      formatPercent(resultB.serviceRatio),
    ],
    [t("kpi.redundancy.label"), redundancyText(resultA), redundancyText(resultB), "text"],
    [
      t("comparison.metric.interruption"),
      formatDuration(resultA.interruptionSeconds),
      formatDuration(resultB.interruptionSeconds),
    ],
    [
      t("comparison.metric.alarms"),
      formatDecimal(resultA.alarms.length, 0),
      formatDecimal(resultB.alarms.length, 0),
    ],
  ];
  elements.comparisonMetricsBody.replaceChildren();
  for (const [label, valueA, valueB, kind] of metricRows) {
    const row = document.createElement("tr");
    appendRowHeader(row, label);
    const append = kind === "text" ? appendCell : appendValueCell;
    append(row, valueA);
    append(row, valueB);
    elements.comparisonMetricsBody.append(row);
  }

  const milestones = mergedMilestones(resultA, resultB);
  elements.comparisonMilestonesBody.replaceChildren();
  elements.comparisonMilestonesEmpty.hidden = milestones.length !== 0;
  for (const milestone of milestones) {
    const row = document.createElement("tr");
    if (milestone.diverges) {
      row.classList.add("is-divergent");
    }
    const header = appendRowHeader(row, "");
    header.append(
      `${t(`comparison.milestone.${milestone.code}`)}${SEPARATOR}`,
      milestone.component ? identifier(milestone.component) : t("evidence.component.system"),
    );
    for (const time of [milestone.timeA, milestone.timeB]) {
      const append = time === undefined ? appendCell : appendValueCell;
      append(row, milestoneTimeText(time));
    }
    const alignmentCell = appendCell(row, "");
    const badge = document.createElement("span");
    badge.className = `record-badge record-${milestone.diverges ? "warning" : "ok"}`;
    badge.textContent = t(
      milestone.diverges ? "comparison.alignment.diverges" : "comparison.alignment.matches",
    );
    alignmentCell.append(badge);
    elements.comparisonMilestonesBody.append(row);
  }
}

function renderComparison() {
  if (!state.comparison) {
    return;
  }
  renderComparisonView();
  elements.emptyState.hidden = true;
  elements.results.hidden = true;
  elements.comparison.hidden = false;
  elements.comparisonTitle.focus();
}

async function runComparisonScenario(scenario, position) {
  setStatus(
    "loading",
    own("status.compare.loading.title"),
    own("status.compare.loading.detail", { scenario: () => nameOf(scenario), position }),
  );
  const payload = await requestJson(API.run(scenario.scenarioId), { method: "POST" });
  const raw = unwrapResult(payload);
  if (!raw) {
    throw new PageError("error.run.no_result");
  }
  return normalizeResult(raw, scenario);
}

async function runComparison() {
  const scenarioA = scenarioById(elements.compareSelectA.value);
  const scenarioB = scenarioById(elements.compareSelectB.value);
  if (!scenarioA || !scenarioB || state.busy) {
    return;
  }

  setBusy(true);
  try {
    const resultA = await runComparisonScenario(scenarioA, 1);
    const resultB = await runComparisonScenario(scenarioB, 2);
    state.comparison = {
      a: { scenario: scenarioA, result: resultA },
      b: { scenario: scenarioB, result: resultB },
    };
    renderComparison();
    setStatus(
      "success",
      own("status.compare.complete.title"),
      own("status.compare.complete.detail", {
        a: () => nameOf(scenarioA),
        b: () => nameOf(scenarioB),
      }),
    );
  } catch (error) {
    setStatus(
      "error",
      own("status.compare.failed.title"),
      reasonOf(error, "status.request.failed.detail"),
    );
  } finally {
    setBusy(false);
  }
}

function updateCompareButton() {
  elements.compareButton.disabled =
    state.busy || !elements.compareSelectA.value || !elements.compareSelectB.value;
}

// ---------------------------------------------------------------------------------------------
// The language of the page
// ---------------------------------------------------------------------------------------------

// Write every sentence again in the language in use, and keep what the reader has on the page:
// the selected scenarios, the result, the position in its timeline and the comparison.
function applyLanguage() {
  document.documentElement.lang = translator.code;
  document.documentElement.dir = translator.dir;
  document.title = t("document.title");
  elements.description.setAttribute("content", t("document.description"));
  for (const element of document.querySelectorAll("[data-i18n]")) {
    if (element.dataset.i18nCode) {
      showWithCode(element, t(element.dataset.i18n), element.dataset.i18nCode);
    } else {
      element.textContent = t(element.dataset.i18n);
    }
  }
  for (const element of document.querySelectorAll("[data-i18n-attr]")) {
    for (const pair of element.dataset.i18nAttr.split(/\s+/)) {
      const [attribute, key] = pair.split(":");
      element.setAttribute(attribute, t(key));
    }
  }
  elements.languageSelect.value = translator.code;
  elements.languageNote.hidden = !state.languageUnavailable;
  elements.languageNote.textContent = state.languageUnavailable ? t("language.unavailable") : "";

  renderStatus();
  if (state.catalogLoaded) {
    renderScenarioOptions(elements.scenarioSelect.value);
  }
  if (state.normalizedResult) {
    renderResultView();
  } else {
    renderIdleResult();
  }
  if (state.comparison) {
    renderComparisonView();
  }
}

// The sentences of a language, from its file on this server. Nothing else is sent for it.
async function languageFile(code) {
  if (!languageFiles.has(code)) {
    const response = await fetch(`./locales/${code}.json`, {
      headers: { Accept: "application/json" },
    });
    const sentences = response.ok ? await response.json() : null;
    if (!isRecord(sentences)) {
      throw new Error(code);
    }
    languageFiles.set(code, sentences);
  }
  return languageFiles.get(code);
}

// Put the page in a language. When its file cannot be read, the page stays as it is and says so.
async function useLanguage(code) {
  const request = ++languageRequests;
  let sentences = null;
  try {
    sentences = await languageFile(code);
  } catch {
    sentences = null;
  }
  if (request !== languageRequests) {
    return false;
  }
  state.languageUnavailable = sentences === null;
  if (sentences !== null) {
    translator = createTranslator(code, sentences, english);
  }
  applyLanguage();
  return sentences !== null;
}

function browserStorage() {
  return window.localStorage;
}

async function start() {
  for (const language of LANGUAGES) {
    const option = document.createElement("option");
    option.value = language.code;
    option.lang = language.code;
    option.textContent = language.name;
    elements.languageSelect.append(option);
  }
  try {
    english = await languageFile(FALLBACK_LANGUAGE);
  } catch {
    // Nothing is kept, so a reload asks for the file again.
    elements.languageSelect.disabled = true;
    // The list of scenarios would be drawn with the names of the entries.
    elements.refreshButton.disabled = true;
    elements.languageNote.hidden = false;
    elements.languageNote.textContent = TEXT_UNAVAILABLE;
    return;
  }
  translator = createTranslator(FALLBACK_LANGUAGE, english, english);
  const chosen = chooseLanguage({
    search: window.location.search,
    stored: readStoredLanguage(browserStorage),
    preferred: navigator.languages,
  });
  if (chosen === FALLBACK_LANGUAGE) {
    applyLanguage();
  } else {
    await useLanguage(chosen);
  }
  loadScenarios();
}

elements.languageSelect.addEventListener("change", async () => {
  const code = elements.languageSelect.value;
  if (await useLanguage(code)) {
    storeLanguage(browserStorage, code);
  }
});

elements.scenarioSelect.addEventListener("change", () => {
  updateScenarioDescription();
  elements.runButton.disabled = state.busy || !elements.scenarioSelect.value;
  elements.replayButton.disabled =
    state.busy || !state.result || state.resultScenarioId !== elements.scenarioSelect.value;
});

elements.refreshButton.addEventListener("click", loadScenarios);
elements.runButton.addEventListener("click", () => runScenario());
elements.replayButton.addEventListener("click", () => runScenario({ replay: true }));
elements.compareSelectA.addEventListener("change", updateCompareButton);
elements.compareSelectB.addEventListener("change", updateCompareButton);
elements.compareButton.addEventListener("click", runComparison);
elements.timelineSlider.addEventListener("input", () => {
  const index = Number.parseInt(elements.timelineSlider.value, 10);
  state.timelineIndex = Number.isFinite(index) ? index : 0;
  renderSelectedTimepoint();
});
elements.downloadJson.addEventListener("click", downloadJson);
elements.downloadCsv.addEventListener("click", downloadTelemetry);

start();
