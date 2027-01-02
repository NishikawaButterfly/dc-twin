# Read-only simulation UI

This directory contains the dependency-free web interface for the Data Center Electrical Digital Twin. Serve it from the same origin as the API so the strict content-security policy and relative API routes work without cross-origin configuration.

The interface is intentionally read-only: it lists synthetic reference scenarios, requests a deterministic run, replays it for hash comparison, and downloads evidence already returned by the API. It has no topology editor, uploads, live telemetry, or control commands.

## API contract used by the client

- `GET /api/v1/reference-scenarios`
- `POST /api/v1/reference-scenarios/{scenario_id}/runs` with no request body

Preferred scenario-list response:

```json
{
  "scenarios": [
    {
      "scenario_id": "n-plus-one-generator-loss",
      "label": "N+1 generator loss",
      "description": "Synthetic reference scenario.",
      "modeled_redundancy": "N+1",
      "horizon_ms": 900000,
      "event_count": 3
    }
  ]
}
```

The API also answers with `designs`, the document of each reference design under its snapshot hash. The page finds the design of a result there by the `snapshot_hash` of the result, and never by the name of a scenario. It reads `id`, `label`, `kind`, `path`, `initial_status` and `demand_w` of each component, and `id`, `from_component` and `to_component` of each connection, for the drawing of the design and for the table under it with the state of each component. A result whose design is not there has its numbers, and a note in the place of the drawing and of the table.

Preferred run response fields are:

- Provenance: `run_id`, `computation_hash`, `snapshot_hash`, `scenario_hash`, and `engine_version`.
- Context: `scenario` with `scenario_id`, `label`, and `horizon_ms`.
- Scenario metrics: `metrics.demanded_energy_mj`, `served_energy_mj`, `unserved_energy_mj`, `service_ratio_ppm`, `peak_demand_w`, `peak_served_w`, and `modeled_redundancy_state`.
- Timeline: `timeline[]` with `start_ms`, `end_ms`, `demand_w`, `served_w`, `unserved_w`, `redundancy_state`, `battery_energy_mj`, `source_power_w`, `load_service_w`, `connection_flow_w`, `state_hash`, and `causal_event_ids`.
- Evidence: `transitions[]`, `alarms[]`, and `telemetry[]`.
- Metric rationale: optional `explanations` keyed by metric name.
- End of the study: optional `explanations.end_of_study`, whose `input_refs` have a [fixed form](../docs/MODEL_SPECIFICATION.md#57-the-end-of-the-study).

The client converts the contract's integer `W`, `mJ`, and `ms` values to human-readable `kW`, `kWh`, and elapsed time. It also tolerates common aliases and missing optional fields. Missing evidence is shown explicitly; it is never invented. Telemetry rows follow the result contract's `sequence`, `time_ms`, `component_id`, `metric`, `value`, `unit`, `quality`, and `state_hash` shape. The JSON and CSV downloads are built locally from the exact run response.

The block "At the close of the study", under the cards of the metrics, is built from the figures of `explanations.end_of_study` and not from its summary. It says whether the state that the study leaves would serve the whole load, and what each UPS holds. Its look is a symbol and a colour: `×` when load would not be served, `!` when all load is served and a UPS is empty, out of service or on its battery, and `✓` otherwise. A result without the entry, from an older engine, has no block. When a string of the entry is not in the fixed form, the block shows the summary of the server, marked as English, with the symbol `—`.

## Languages

The page can be read in English, Spanish, simplified Chinese, Arabic, German, Hindi, Thai, Polish, French, Russian and Japanese. A selector in the header changes the language without loading the page again, and keeps the result on the page. At load, the page takes `?lang=<code>` from the address, then the choice that the browser keeps under `dc-twin.lang`, then the first language of the browser that it has, then English. Nothing about the language is sent to the API. The server sees the request for the language file, and `?lang=` when the address has it. A language whose file cannot be read leaves the page as it is, with a note under the selector. Without the English file the page shows one English sentence that asks for a reload, which is the one sentence that the script holds.

| File | What it holds |
| --- | --- |
| `locales/en.json` | Every sentence of the page, under a name that says where it is used, as `run.button`. The other languages are translated from it. |
| `locales/<code>.json` | The same entries in one other language: `es`, `zh-Hans`, `ar`, `de`, `hi`, `th`, `pl`, `fr`, `ru` and `ja`. |
| `i18n.js` | The language logic, which needs no document: the list of the languages, the choice among them, placeholders, plural forms and numbers. The page and the Node tests load the same module. |
| `topology.js` | The state of each component and of each connection of a design at one step of a result, and the layout of the design: where the box of each component stands, and the path of the line of each connection. It needs no document, and gives data and names of entries, and no text. The page and the Node tests load the same module. The page draws the layout and the state at the selected step, and takes the rows of its table from both. |
| `study-end.js` | The figures of the end of the study, read from the strings of the result, with the kind of each UPS and the look of the block. It needs no document and gives no text. The page and the Node tests load the same module. |
| `app.js` | The page. It loads `i18n.js`, `study-end.js` and `topology.js` as modules and fetches the language files from its own origin. |

`index.html` holds no sentence. An element names the entry of its text in `data-i18n`, and the entry of an attribute in `data-i18n-attr`, as `aria-label:timeline.slider.label`. An entry is text, without markup, and the page writes it with `textContent` or as an attribute. A value that changes is a placeholder such as `{count}`. A sentence with a count has one entry for each plural form of the language, as `evidence.count#one` and `evidence.count#other`: the forms that `Intl.PluralRules` names for the language, which are six for Arabic, four for Polish and Russian, three for Spanish and French, and one for Chinese, Thai and Japanese.

The names and descriptions of the reference scenarios are entries, by the ID of the scenario, and another scenario shows its own text. A code of a result, such as `single_path`, reads through the entry `code.single_path`, and a code without an entry reads as its English words. Text that the server wrote, such as the explanation of a metric, the message of an alarm or the sentence of an error answer, is shown as it was received, under a translated heading. Identifiers, hashes and file names are shown as they are, and the downloads are the same in every language.

Numbers have Latin digits in every language, and the separators of the language, also the count of a counted sentence. Units are SI symbols and are not translated.

A value that the page puts into a sentence keeps its own direction. `fill` in `i18n.js` writes U+2068 before the value and U+2069 after it when the page reads from right to left, or when the value has a letter of a right-to-left script. Otherwise a name that ends with a Latin letter and a number after it are drawn as one run, and the number moves into the name. A value with an element of its own is isolated by the element, a `bdi`. English is written as before.

To add a language, add it at the end of `LANGUAGES` in `i18n.js` with its code, its own name and its direction, and add `locales/<code>.json` with the entries of `locales/en.json` and the plural forms of the language. Add the code to the lists of `tests/web/i18n.test.js`, `tests/web/locales.test.js`, `tests/web/same-as-english.js` and `tests/test_page_browser.py`, and to the loop of `.github/try-package.sh`, which checks that the built package serves the file. Test what is new in the language, such as its plural forms and the way it writes a number and a percentage. The tests of a language that the page does not have name one: when it is the new language, give them another. Then name the language where the documents list the languages: `README.md`, this file, `CONTRIBUTING.md`, `CHANGELOG.md`, `docs/TEST_MATRIX.md` and chapter 10 of the user guide. The page loads no font: `styles.css` names fonts of the system for each script, and a language in Latin or Cyrillic letters needs no rule there. Another script needs a rule on `:root:lang(<code>)` with its fonts. A script without capitals, letter spacing or italics also sets `--tracking` and `--label-case` there, joins the rule without italics, and is named in the tests of the styles in `tests/test_page.py` and in the test of the scripts that are not Latin in `tests/test_page_browser.py`. Japanese and Chinese share characters that each draws in its own shapes, so neither list names a font of the other.

### Limits

- In Arabic the page is laid out from right to left. The drawing of the design, the timeline and its slider, the bars, the values, the identifiers and the hashes keep left to right in every language. A state word in the drawing reads in its own direction.
- The drawing keeps its size, and a wide one scrolls in its frame. On paper it is made as narrow as the frame.
- No mark of a button is mirrored. The triangle of "Run scenario" is the mark for play, which points along the timeline.
- The documents, the reports, the command line, and text from the server and from data are in English. In the table of events and alarms, the sentence of each row is written by the server and reads in English in every language, as "pdu-b entered planned maintenance." The page marks it with `lang="en"` and `dir="auto"`.
- The translations were written without a review by native speakers of each language. If a sentence is wrong or awkward, open an issue with the language, the English text and a better wording.

## Local serving

The production application should mount this directory as static assets and serve `index.html` for `/`. For a visual-only check, serve the repository root with any static HTTP server; API calls will show the designed error state until a compatible same-origin API is available. Opening `index.html` directly as a `file:` URL is not supported.

## Product boundary

The UI describes only a deterministic synthetic active-power capacity model. It does not claim AC power-flow accuracy, protection or coordination analysis, equipment certification, design approval, site availability, SLA compliance, or live operational control.

Accessibility features include semantic landmarks and tables, keyboard-native controls, visible focus, text and symbols in addition to color, responsive layouts, reduced-motion support, high-contrast support, and assistive-technology status announcements. API-provided text and the sentences of the language files are inserted with `textContent`; they are not interpreted as HTML.
