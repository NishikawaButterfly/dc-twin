"""The page in a real browser, in each of its languages.

The other tests read the files of the page. These open it: the application is served on a port
of this machine, Chromium loads the page, and what the browser reports, an uncaught error, a
console error or a violation of the content security policy, fails the test.

Two kinds of test are here. The first kind asks for a language file as it is served, so it
fails for a language whose file is missing. The second kind answers the request for every
language file but the English one with a pseudo language, the English sentences between two
marks. A text of the page that is neither between the marks nor data did not come from a
language file.

The tests are marked ``browser`` and left out of the default run: they need the Chromium that
``playwright install`` downloads. Run them with ``pytest -m browser``.
"""

from __future__ import annotations

import ast
import json
import os
import re
import shutil
import socket
import threading
import time
import unittest
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
import pytest
import uvicorn

from dc_twin import engine
from dc_twin.api import app
from dc_twin.models import EventKind

# Set by the CI job that exists to run this module. Without it, a missing browser skips the
# module. With it, the import fails, because that job must not pass without running anything.
REQUIRE_BROWSER = os.environ.get("DC_TWIN_REQUIRE_BROWSER") == "1"
# The folder that takes a picture of the page in each language, for a person to look at. CI
# sets it and uploads the folder. Without it the pictures go to a folder that pytest removes.
SCREENSHOTS = os.environ.get("DC_TWIN_SCREENSHOTS")

try:
    from playwright.sync_api import Browser, ConsoleMessage, Error, Page, Route, sync_playwright
except ImportError:
    if REQUIRE_BROWSER:
        raise
    raise unittest.SkipTest(
        "playwright is not installed; install the 'browser' group to run the page in a browser"
    ) from None

pytestmark = pytest.mark.browser

LANGUAGES = {
    "en": ("English", "ltr"),
    "es": ("Español", "ltr"),
    "zh-Hans": ("简体中文", "ltr"),
    "ar": ("العربية", "rtl"),
    "de": ("Deutsch", "ltr"),
    "hi": ("हिन्दी", "ltr"),
    "th": ("ไทย", "ltr"),
    "pl": ("Polski", "ltr"),
    "fr": ("Français", "ltr"),
    "ru": ("Русский", "ltr"),
    "ja": ("日本語", "ltr"),
}
CODES = list(LANGUAGES)
STORAGE_KEY = "dc-twin.lang"

WIDE = {"width": 1280, "height": 900}
NARROW = {"width": 375, "height": 800}
TIMEOUT_MS = 15_000

SCENARIO = "REF-DC-2N-001"
OTHER_SCENARIO = "REF-DC-N-001"

OPEN, CLOSE = "\u27e6", "\u27e7"

# What the page may show outside the marks without a language file: marks of the drawing and
# of the brand, units, and the letters of the two paths.
SYMBOLS = {"DT", "A", "B", "i", "kW", "kWh", "dc-twin"}
ELAPSED = re.compile(r"T\+\d\d:\d\d(:\d\d)?")
PLACEHOLDER = re.compile(r"\{[A-Za-z][A-Za-z0-9]*\}")

REFUSAL = {
    "type": "https://github.com/NishikawaButterfly/dc-twin/blob/main/docs/API.md#problem-details",
    "title": "Reference scenario not found",
    "status": 404,
    "detail": "No allowlisted synthetic scenario is named 'REF-DC-2N-001'.",
    "instance": "/api/v1/reference-scenarios/REF-DC-2N-001/runs",
    "error_code": "reference.scenario_not_found",
    "request_id": "00000000-0000-4000-8000-000000000000",
}

WATCH_POLICY = """
window.__violations = [];
document.addEventListener("securitypolicyviolation", (event) => {
  window.__violations.push(`${event.violatedDirective} ${event.blockedURI}`);
});
"""

# Every text of the document in its order, and every attribute that a reader sees or hears.
COLLECT = """
() => {
  const pieces = [];
  const name = (element) =>
    `<${element.tagName.toLowerCase()}${element.id ? "#" + element.id : ""}>`;
  const add = (where, text, kind) => {
    const value = (text || "").replace(/\\s+/g, " ").trim();
    if (value) {
      pieces.push({ where, text: value, kind });
    }
  };
  const walker = document.createTreeWalker(document.documentElement, NodeFilter.SHOW_TEXT);
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    const parent = node.parentElement;
    if (!parent || parent.closest("script, style")) {
      continue;
    }
    let kind = "own";
    if (parent.closest("#language-select")) {
      kind = "language";
    } else if (parent.closest('[dir="auto"], bdi, code')) {
      kind = "received";
    }
    add(`text of ${name(parent)}`, node.nodeValue, kind);
  }
  const attributes = [
    "title", "aria-label", "aria-valuetext", "aria-description", "alt", "placeholder", "label",
  ];
  for (const element of document.querySelectorAll("*")) {
    for (const attribute of attributes) {
      if (element.hasAttribute(attribute)) {
        add(`${attribute} of ${name(element)}`, element.getAttribute(attribute), "attribute");
      }
    }
  }
  add("title of the document", document.title, "attribute");
  const description = document.querySelector('meta[name="description"]');
  add("description of the document", description?.getAttribute("content"), "attribute");
  return pieces;
}
"""

# Each element that is drawn and reaches past an edge of the window. A table scrolls in its own
# frame, and the drawing is scaled as a whole.
OVERFLOW = """
() => {
  const width = document.documentElement.clientWidth;
  const past = [];
  for (const element of document.body.querySelectorAll("*")) {
    if (element.closest(".table-scroll, svg, .sr-only, .skip-link, [hidden]")) {
      continue;
    }
    const box = element.getBoundingClientRect();
    if (box.width === 0 || box.height === 0) {
      continue;
    }
    if (box.left < -1 || box.right > width + 1) {
      past.push(`${element.tagName.toLowerCase()}#${element.id}.${element.className}`);
    }
  }
  return {
    past,
    scroll: document.documentElement.scrollWidth,
    client: width,
  };
}
"""

# Where the browser draws the closing mark of the name and the count that follows it in the
# sentence of a finished run.
NAME_AND_COUNT = """
() => {
  const node = [...document.querySelector("#status-detail").childNodes].find(
    (child) => child.nodeType === Node.TEXT_NODE,
  );
  const text = node.nodeValue;
  const mark = text.indexOf("\u00bb");
  const digits = /[0-9]+/.exec(text.slice(mark));
  const box = (start, end) => {
    const range = document.createRange();
    range.setStart(node, start);
    range.setEnd(node, end);
    const found = range.getBoundingClientRect();
    return { left: found.left, right: found.right, top: found.top, bottom: found.bottom };
  };
  const start = mark + digits.index;
  return {
    text,
    count: digits[0],
    mark: box(mark, mark + 1),
    number: box(start, start + digits[0].length),
  };
}
"""

# The cells of the table of events and alarms that hold a sentence of the server.
SERVER_SENTENCES = """
() => [...document.querySelectorAll("#evidence-body td:last-child > span")].map((span) => ({
  dir: span.getAttribute("dir"),
  lang: span.getAttribute("lang"),
  text: span.textContent,
}))
"""

STYLE = """
(selector) => {
  const element = document.querySelector(selector);
  const style = getComputedStyle(element);
  return {
    transform: style.textTransform,
    spacing: style.letterSpacing === "normal" ? 0 : parseFloat(style.letterSpacing),
    leading: parseFloat(style.lineHeight) / parseFloat(style.fontSize),
    align: style.textAlign,
    direction: style.direction,
    italic: style.fontStyle,
  };
}
"""


# --------------------------------------------------------------------------------------------
# The application on a port, and a browser
# --------------------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def site() -> Iterator[str]:
    """Serve the application on a free port of this machine, in a thread."""
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", 0))
    port = int(listener.getsockname()[1])
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
    thread.start()
    deadline = time.monotonic() + 20
    while not server.started:
        if not thread.is_alive():
            raise RuntimeError("The server stopped before it served.")
        if time.monotonic() > deadline:
            raise RuntimeError("The server did not start in 20 seconds.")
        time.sleep(0.02)
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(timeout=20)
        listener.close()


@pytest.fixture(scope="module")
def chromium() -> Iterator[Browser]:
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            yield browser
        finally:
            browser.close()


@pytest.fixture(scope="module")
def english(site: str) -> dict[str, str]:
    return sentences(site, "en")


def sentences(site: str, code: str) -> dict[str, str]:
    """The language file as the application serves it."""
    response = httpx.get(f"{site}/locales/{code}.json", timeout=10)
    assert response.status_code == 200, f"The file of {code} is not served."
    values = response.json()
    assert isinstance(values, dict)
    return values


def strings_of(value: Any) -> set[str]:
    """Every string of a JSON answer, the names of its fields included."""
    if isinstance(value, str):
        return {value}
    if isinstance(value, dict):
        found = set(value)
        for item in value.values():
            found |= strings_of(item)
        return found
    if isinstance(value, list):
        found = set()
        for item in value:
            found |= strings_of(item)
        return found
    return set()


@pytest.fixture(scope="module")
def answered(site: str) -> set[str]:
    """What the API answers to the requests of these tests: the page may show it as it is."""
    catalog = httpx.get(f"{site}/api/v1/reference-scenarios", timeout=10).json()
    # Of a design the page shows the labels of the components, and their IDs.
    designs = catalog.pop("designs").values()
    found = strings_of(catalog)
    for design in designs:
        for component in design["components"]:
            found |= {component["id"], component["label"]}
    for scenario in (SCENARIO, OTHER_SCENARIO):
        run = httpx.post(f"{site}/api/v1/reference-scenarios/{scenario}/runs", timeout=30)
        found |= strings_of(run.json())
    found |= strings_of(REFUSAL)
    found.add("404 Not Found")
    return found


@dataclass
class Screen:
    """A page, and what the browser reported about it."""

    page: Page
    complaints: list[str] = field(default_factory=list)
    requests: list[str] = field(default_factory=list)

    def assert_quiet(self) -> None:
        violations = self.page.evaluate("window.__violations")
        assert violations == [], f"The content security policy was violated: {violations}"
        assert self.complaints == [], f"The browser reported: {self.complaints}"


@contextmanager
def opened(
    browser: Browser,
    *,
    viewport: dict[str, int] | None = None,
    locale: str = "en-US",
    stored: str | None = None,
    pseudo: dict[str, str] | None = None,
) -> Iterator[Screen]:
    """A page in a new context. With ``pseudo``, every language but English is the pseudo one."""
    context = browser.new_context(viewport=viewport or WIDE, locale=locale)
    context.set_default_timeout(TIMEOUT_MS)
    try:
        context.add_init_script(WATCH_POLICY)
        if stored is not None:
            context.add_init_script(
                f"window.localStorage.setItem({json.dumps(STORAGE_KEY)}, {json.dumps(stored)});"
            )
        page = context.new_page()
        screen = Screen(page=page)

        def uncaught(error: Error) -> None:
            screen.complaints.append(f"{error.name}: {error.message}")

        def logged(message: ConsoleMessage) -> None:
            if message.type == "error":
                screen.complaints.append(message.text)

        page.on("pageerror", uncaught)
        page.on("console", logged)
        page.on("request", lambda request: screen.requests.append(request.url))
        if pseudo is not None:
            body = json.dumps(pseudo, ensure_ascii=False)

            def answer(route: Route) -> None:
                if route.request.url.endswith("/locales/en.json"):
                    route.continue_()
                else:
                    route.fulfill(status=200, content_type="application/json", body=body)

            page.route("**/locales/*.json", answer)
        yield screen
    finally:
        context.close()


def marked(english: dict[str, str]) -> dict[str, str]:
    return {key: f"{OPEN}{value}{CLOSE}" for key, value in english.items()}


def load(screen: Screen, address: str) -> None:
    """Open the address and wait until the page has its catalog."""
    screen.page.goto(address, wait_until="load")
    screen.page.wait_for_selector("#status-panel.status-success")


def wait_for(page: Page, expression: str) -> None:
    """Wait until an expression holds in the page.

    The test asks from outside, again and again. Playwright waits for a function by evaluating
    a string inside the page, which the content security policy of the page forbids.
    """
    deadline = time.monotonic() + 30
    while not page.evaluate(expression):
        assert time.monotonic() < deadline, expression
        page.wait_for_timeout(50)


def wait_for_language(page: Page, code: str) -> None:
    page.wait_for_selector(f'html[lang="{code}"]', state="attached")


def wait_until_idle(page: Page) -> None:
    page.wait_for_selector('#run-button[aria-busy="false"]', state="attached")


def run_scenario(page: Page, scenario: str = SCENARIO) -> None:
    page.select_option("#scenario-select", scenario)
    page.click("#run-button")
    page.wait_for_selector("#results:not([hidden])")
    wait_until_idle(page)
    page.focus("#timeline-slider")
    page.keyboard.press("End")
    wait_for(page, "document.querySelector('#timeline-slider').value !== '0'")


def compare_scenarios(page: Page, other: str = OTHER_SCENARIO) -> None:
    page.select_option("#compare-select-a", SCENARIO)
    page.select_option("#compare-select-b", other)
    page.click("#compare-button")
    page.wait_for_selector("#comparison:not([hidden])")
    wait_until_idle(page)


def ready_for_a_picture(page: Page) -> None:
    """Take the focus away and stand at the top of the page, with nothing in motion.

    A full-page picture of a scrolled page draws the hidden skip link over the text. A scroll
    that is still on its way can move the page again, so the place must hold for a moment.
    """
    page.evaluate("document.activeElement instanceof HTMLElement && document.activeElement.blur()")
    deadline = time.monotonic() + 30
    while True:
        page.evaluate("window.scrollTo(0, 0)")
        page.wait_for_timeout(100)
        scrolled, skip_link = page.evaluate(
            "[window.scrollY, document.querySelector('.skip-link').getBoundingClientRect().bottom]"
        )
        if scrolled == 0 and skip_link <= 0:
            return
        assert time.monotonic() < deadline, (scrolled, skip_link)


def is_data(token: str, answered: set[str]) -> bool:
    if not any(character.isalpha() for character in token):
        return True
    return token in SYMBOLS or token in answered or ELAPSED.fullmatch(token) is not None


def unmarked(pieces: list[dict[str, str]], answered: set[str]) -> list[str]:
    """The texts that are neither between the marks nor data, each with its place."""
    wrong = []
    depth = 0
    for piece in pieces:
        if piece["kind"] == "language":
            continue
        if piece["kind"] == "attribute":
            # The attributes come after the texts, and each one is a sentence of its own.
            assert depth == 0, f"A mark stays open before {piece['where']}."
        inside = depth > 0
        outside = []
        for character in piece["text"]:
            if character == OPEN:
                depth += 1
            elif character == CLOSE:
                depth -= 1
                assert depth >= 0, f"A mark closes too often in {piece['where']}."
            elif depth == 0:
                outside.append(character)
        if piece["kind"] == "attribute":
            assert depth == 0, f"A mark stays open in {piece['where']}."
        rest = "".join(outside).strip()
        if piece["kind"] == "received" and not inside and rest in answered:
            continue
        for known in sorted(answered, key=len, reverse=True):
            if len(known) > 3 and known in rest:
                rest = rest.replace(known, " ")
        tokens = [token.strip(".,;:()'\"") for token in rest.split()]
        if not all(is_data(token, answered) for token in tokens if token):
            wrong.append(f"{piece['where']}: {piece['text']}")
    assert depth == 0, "A mark stays open at the end of the document."
    return wrong


def assert_marked(screen: Screen, answered: set[str], view: str) -> None:
    pieces = screen.page.evaluate(COLLECT)
    assert any(OPEN in piece["text"] for piece in pieces), f"{view}: no text has the marks."
    wrong = unmarked(pieces, answered)
    assert wrong == [], f"{view}: text that no language file gave: {wrong}"


def assert_no_overflow(page: Page, view: str) -> None:
    found = page.evaluate(OVERFLOW)
    assert found["past"] == [], f"{view}: past an edge of the window: {found['past']}"
    assert found["scroll"] <= found["client"], f"{view}: the document is wider than the window."


def left_in_english(
    pieces: list[dict[str, str]], english: dict[str, str], language: dict[str, str]
) -> list[str]:
    """The texts that read as an English sentence that the language writes in another way."""
    patterns = []
    for key, value in english.items():
        if language.get(key, value) == value:
            continue
        parts = PLACEHOLDER.split(value)
        patterns.append(re.compile(".+".join(re.escape(part) for part in parts)))
        # A sentence that holds elements is drawn in parts, one text for each.
        patterns.extend(
            re.compile(re.escape(part.strip()))
            for part in parts[1:] + parts[:1]
            if len(parts) > 1 and len(part.split()) > 3
        )
    return [
        f"{piece['where']}: {piece['text']}"
        for piece in pieces
        if piece["kind"] in ("own", "attribute")
        and any(pattern.fullmatch(piece["text"]) for pattern in patterns)
    ]


# --------------------------------------------------------------------------------------------
# Each language, from the file that is served
# --------------------------------------------------------------------------------------------


@pytest.mark.parametrize("code", CODES)
def test_page_opens_in_the_language_of_the_address(chromium: Browser, site: str, code: str) -> None:
    language = sentences(site, code)
    name, direction = LANGUAGES[code]
    with opened(chromium) as screen:
        load(screen, f"{site}/?lang={code}")
        page = screen.page
        assert page.evaluate("document.documentElement.lang") == code
        assert page.evaluate("document.documentElement.dir") == direction
        assert page.input_value("#language-select") == code
        assert page.locator("#language-select option:checked").inner_text() == name
        assert (
            page.locator('label[for="language-select"]').inner_text().strip()
            == (language["language.label"])
        )
        assert page.locator("h1").inner_text() == language["hero.title"]
        assert page.title() == language["document.title"]
        assert (
            page.locator("#status-title").inner_text() == (language["status.catalog.ready.title"])
        )
        screen.assert_quiet()


@pytest.mark.parametrize("code", [code for code in CODES if code != "en"])
def test_no_english_sentence_is_left_on_any_view(
    chromium: Browser, site: str, english: dict[str, str], code: str
) -> None:
    language = sentences(site, code)
    with opened(chromium) as screen:
        load(screen, f"{site}/?lang={code}")
        page = screen.page
        found = left_in_english(page.evaluate(COLLECT), english, language)
        run_scenario(page)
        found += left_in_english(page.evaluate(COLLECT), english, language)
        compare_scenarios(page)
        found += left_in_english(page.evaluate(COLLECT), english, language)
        assert found == []
        screen.assert_quiet()


@pytest.mark.parametrize("code", CODES)
def test_choice_is_kept_after_a_reload(chromium: Browser, site: str, code: str) -> None:
    sentences(site, code)
    # The browser asks for another language than the chosen one, so the choice is what holds.
    # For English that other language is the pseudo one, which needs no file.
    locale, pseudo = ("es-MX", marked(sentences(site, "en"))) if code == "en" else ("en-US", None)
    with opened(chromium, locale=locale, pseudo=pseudo) as screen:
        load(screen, f"{site}/")
        page = screen.page
        assert page.evaluate("document.documentElement.lang") == locale.split("-")[0]
        page.select_option("#language-select", code)
        wait_for_language(page, code)
        assert page.evaluate(f"window.localStorage.getItem({json.dumps(STORAGE_KEY)})") == code
        load(screen, f"{site}/")
        assert page.evaluate("document.documentElement.lang") == code
        assert page.input_value("#language-select") == code
        screen.assert_quiet()


@pytest.mark.parametrize("code", CODES)
def test_address_wins_over_the_stored_choice(chromium: Browser, site: str, code: str) -> None:
    sentences(site, code)
    other = "es" if code == "de" else "de"
    with opened(chromium, stored=other) as screen:
        load(screen, f"{site}/?lang={code}")
        assert screen.page.evaluate("document.documentElement.lang") == code
        assert screen.page.input_value("#language-select") == code
        screen.assert_quiet()


# A language of a browser that is not the code of the page: a region, or another way to write it.
BROWSER_LOCALES = {
    "zh-Hans": "zh-CN",
    "en": "en-GB",
    "es": "es-MX",
    "pl": "pl-PL",
    "fr": "fr-CA",
    "ru": "ru-RU",
    "ja": "ja-JP",
}


@pytest.mark.parametrize("code", CODES)
def test_language_of_the_browser_is_used_when_nothing_else_is_chosen(
    chromium: Browser, site: str, code: str
) -> None:
    sentences(site, code)
    locale = BROWSER_LOCALES.get(code, code)
    with opened(chromium, locale=locale) as screen:
        load(screen, f"{site}/")
        assert screen.page.evaluate("document.documentElement.lang") == code
        screen.assert_quiet()


@pytest.mark.parametrize("viewport", [WIDE, NARROW], ids=["1280", "375"])
def test_arabic_has_no_horizontal_overflow(
    chromium: Browser, site: str, viewport: dict[str, int]
) -> None:
    sentences(site, "ar")
    with opened(chromium, viewport=viewport) as screen:
        load(screen, f"{site}/?lang=ar")
        page = screen.page
        assert page.evaluate("document.documentElement.dir") == "rtl"
        assert_no_overflow(page, "first view")
        run_scenario(page)
        assert_no_overflow(page, "result")
        compare_scenarios(page)
        assert_no_overflow(page, "comparison")
        screen.assert_quiet()


def test_value_in_an_arabic_sentence_is_drawn_in_its_place(chromium: Browser, site: str) -> None:
    """The name of the scenario ends with the Latin letter B, and the count follows it.

    Without the isolation of each value the browser draws the letter, the closing mark and the
    count as one run from left to right, and the count stands inside the name.
    """
    arabic = sentences(site, "ar")
    assert arabic[f"scenario.{SCENARIO}.name"].endswith(" B")
    sentence = "\u00ab{scenario}\u00bb {count} \u0645\u0642\u0637\u0639."
    for key in arabic:
        if key.startswith("status.run.complete.detail#"):
            arabic[key] = sentence
    with opened(chromium, pseudo=arabic) as screen:
        load(screen, f"{site}/?lang=ar")
        page = screen.page
        run_scenario(page)
        found = page.evaluate(NAME_AND_COUNT)
        assert "\u2068" in found["text"] and "\u2069" in found["text"], found["text"]
        mark, number = found["mark"], found["number"]
        below = number["top"] >= mark["bottom"] - 1
        # In a line that reads from right to left, what comes after stands to the left.
        assert below or number["right"] <= mark["left"] + 1, found
        screen.assert_quiet()


@pytest.mark.parametrize("code", CODES)
def test_sentence_of_the_server_is_marked_as_english(
    chromium: Browser, site: str, code: str
) -> None:
    sentences(site, code)
    with opened(chromium) as screen:
        load(screen, f"{site}/?lang={code}")
        run_scenario(screen.page)
        cells = screen.page.evaluate(SERVER_SENTENCES)
        assert cells, "The table of events and alarms has no sentence of the server."
        for cell in cells:
            assert (cell["dir"], cell["lang"]) == ("auto", "en"), cell
        screen.assert_quiet()


@pytest.mark.parametrize("code", CODES)
def test_picture_of_the_page_is_taken_for_a_person_to_look_at(
    chromium: Browser, site: str, code: str, tmp_path: Path
) -> None:
    """Two full-page pictures at 1280 pixels: the page with a result, then with a comparison.

    The comparison takes the place of the result, so one picture cannot hold both.
    """
    sentences(site, code)
    folder = Path(SCREENSHOTS) if SCREENSHOTS else tmp_path
    folder.mkdir(parents=True, exist_ok=True)
    with opened(chromium, viewport=WIDE) as screen:
        # The page scrolls smoothly to what takes the focus, unless the reader asks for less
        # motion. A picture must not be taken on the way.
        screen.page.emulate_media(reduced_motion="reduce")
        load(screen, f"{site}/?lang={code}")
        page = screen.page
        run_scenario(page)
        pictures = [folder / f"page-{code}-result-1280.png", folder / f"page-{code}-1280.png"]
        ready_for_a_picture(page)
        page.screenshot(path=str(pictures[0]), full_page=True)
        compare_scenarios(page)
        ready_for_a_picture(page)
        page.screenshot(path=str(pictures[1]), full_page=True)
        for target in pictures:
            assert target.stat().st_size > 10_000, target.name
        screen.assert_quiet()
    if not SCREENSHOTS:
        shutil.rmtree(tmp_path, ignore_errors=True)


# --------------------------------------------------------------------------------------------
# The machinery, with a pseudo language in place of the files
# --------------------------------------------------------------------------------------------


def test_every_text_comes_from_the_language_file_or_is_data(
    chromium: Browser, site: str, english: dict[str, str], answered: set[str]
) -> None:
    with opened(chromium, pseudo=marked(english)) as screen:
        load(screen, f"{site}/?lang=ar")
        page = screen.page
        assert page.locator("h1").inner_text() == f"{OPEN}{english['hero.title']}{CLOSE}"
        assert_marked(screen, answered, "first view")

        run_scenario(page)
        page.click("#metric-unserved ~ details > summary")
        assert_marked(screen, answered, "result")
        # A number has Latin digits, also in a language that has digits of its own.
        digits = page.evaluate("document.body.innerText.match(/\\p{Nd}/gu) || []")
        assert digits
        assert set(digits) <= set("0123456789"), sorted(set(digits))

        page.click("#replay-button")
        wait_until_idle(page)
        page.wait_for_selector("#status-panel.status-success")
        assert_marked(screen, answered, "replay")

        compare_scenarios(page)
        assert_marked(screen, answered, "comparison")
        screen.assert_quiet()


def test_refusal_shows_a_translated_heading_and_the_sentence_of_the_server(
    chromium: Browser, site: str, english: dict[str, str], answered: set[str]
) -> None:
    with opened(chromium, pseudo=marked(english)) as screen:
        load(screen, f"{site}/?lang=de")
        page = screen.page
        page.route(
            "**/api/v1/reference-scenarios/*/runs",
            lambda route: route.fulfill(
                status=404, content_type="application/problem+json", body=json.dumps(REFUSAL)
            ),
        )
        page.select_option("#scenario-select", SCENARIO)
        page.click("#run-button")
        page.wait_for_selector("#status-panel.status-error")
        heading = page.locator("#status-title").inner_text()
        assert heading == f"{OPEN}{english['status.run.failed.title']}{CLOSE}"
        detail = page.locator("#status-detail [dir='auto']")
        assert detail.inner_text() == f"404 Not Found: {REFUSAL['detail']}"
        assert detail.get_attribute("lang") == "en"
        assert_marked(screen, answered, "refusal")
        # The browser logs the answer 404 as an error of its own, and nothing else.
        assert all("404" in complaint for complaint in screen.complaints), screen.complaints
        assert page.evaluate("window.__violations") == []


def test_answer_that_is_not_json_is_reported_in_the_language(
    chromium: Browser, site: str, english: dict[str, str], answered: set[str]
) -> None:
    with opened(chromium, pseudo=marked(english)) as screen:
        load(screen, f"{site}/?lang=de")
        page = screen.page
        page.route(
            "**/api/v1/reference-scenarios/*/runs",
            lambda route: route.fulfill(status=200, content_type="text/plain", body="plain"),
        )
        page.select_option("#scenario-select", SCENARIO)
        page.click("#run-button")
        page.wait_for_selector("#status-panel.status-error")
        assert page.locator("#status-detail").inner_text() == (
            f"{OPEN}{english['error.api.not_json']}{CLOSE}"
        )
        assert_marked(screen, answered, "answer that is not JSON")
        screen.assert_quiet()


def test_empty_catalog_is_reported_in_the_language(
    chromium: Browser, site: str, english: dict[str, str], answered: set[str]
) -> None:
    with opened(chromium, pseudo=marked(english)) as screen:
        load(screen, f"{site}/?lang=de")
        page = screen.page
        page.route(
            "**/api/v1/reference-scenarios",
            lambda route: route.fulfill(
                status=200, content_type="application/json", body='{"scenarios": []}'
            ),
        )
        page.click("#refresh-button")
        page.wait_for_selector("#status-panel.status-warning")
        assert_marked(screen, answered, "empty catalog")
        screen.assert_quiet()


UNREADABLE = {
    "404": lambda route: route.fulfill(
        status=404, content_type="application/json", body='{"detail": "Not Found"}'
    ),
    "not JSON": lambda route: route.fulfill(
        status=200, content_type="application/json", body="<html>"
    ),
    "failed": lambda route: route.abort(),
}
TEXT_UNAVAILABLE = "The text of the page could not be loaded. Reload the page."


def asked_for(screen: Screen, name: str) -> int:
    return len([address for address in screen.requests if address.endswith(f"/locales/{name}")])


def wait_until_asked(screen: Screen, name: str, times: int) -> None:
    deadline = time.monotonic() + 30
    while asked_for(screen, name) < times:
        assert time.monotonic() < deadline, name
        screen.page.wait_for_timeout(50)


def assert_only_the_failed_request_is_reported(screen: Screen) -> None:
    for complaint in screen.complaints:
        assert "Failed to load resource" in complaint, screen.complaints
    assert screen.page.evaluate("window.__violations") == []


@pytest.mark.parametrize("fault", list(UNREADABLE))
def test_language_whose_file_cannot_be_read_leaves_the_page_in_the_language_in_use(
    chromium: Browser, site: str, fault: str
) -> None:
    spanish = sentences(site, "es")
    stored = f"window.localStorage.getItem({json.dumps(STORAGE_KEY)})"
    with opened(chromium, stored="es") as screen:
        page = screen.page
        page.route("**/locales/ar.json", UNREADABLE[fault])
        load(screen, f"{site}/")
        wait_for_language(page, "es")
        assert page.is_hidden("#language-note")

        page.select_option("#language-select", "ar")
        page.wait_for_selector("#language-note:not([hidden])")
        assert page.locator("#language-note").inner_text() == spanish["language.unavailable"]
        assert page.evaluate("document.documentElement.lang") == "es"
        assert page.evaluate("document.documentElement.dir") == "ltr"
        assert page.input_value("#language-select") == "es"
        assert page.evaluate(stored) == "es"
        assert asked_for(screen, "ar.json") == 1

        # The failure is not kept: the same choice asks for the file again.
        page.select_option("#language-select", "ar")
        wait_until_asked(screen, "ar.json", 2)
        wait_for(page, "document.querySelector('#language-select').value === 'es'")
        assert page.evaluate(stored) == "es"

        page.unroute("**/locales/ar.json")
        page.select_option("#language-select", "ar")
        wait_for_language(page, "ar")
        assert page.is_hidden("#language-note")
        assert page.evaluate("document.documentElement.dir") == "rtl"
        assert page.evaluate(stored) == "ar"
        assert_only_the_failed_request_is_reported(screen)


def test_language_of_the_address_whose_file_cannot_be_read_gives_the_page_in_english(
    chromium: Browser, site: str, english: dict[str, str]
) -> None:
    with opened(chromium) as screen:
        page = screen.page
        page.route("**/locales/de.json", lambda route: route.fulfill(status=503, body=""))
        load(screen, f"{site}/?lang=de")
        page.wait_for_selector("#language-note:not([hidden])")
        assert page.locator("#language-note").inner_text() == english["language.unavailable"]
        assert page.evaluate("document.documentElement.lang") == "en"
        assert page.evaluate("document.documentElement.dir") == "ltr"
        assert page.input_value("#language-select") == "en"
        assert page.evaluate(f"window.localStorage.getItem({json.dumps(STORAGE_KEY)})") is None
        assert_only_the_failed_request_is_reported(screen)


def test_english_file_that_cannot_be_read_is_said_in_plain_words_and_a_reload_recovers(
    chromium: Browser, site: str, english: dict[str, str]
) -> None:
    with opened(chromium) as screen:
        page = screen.page
        page.route("**/locales/en.json", lambda route: route.fulfill(status=503, body=""))
        page.goto(f"{site}/", wait_until="load")
        page.wait_for_selector("#language-note:not([hidden])")
        assert page.locator("#language-note").inner_text() == TEXT_UNAVAILABLE
        assert page.is_disabled("#language-select")
        assert page.is_disabled("#refresh-button")
        assert page.is_disabled("#run-button")
        # Nothing that a reader can see in this state can be used.
        live = "button:enabled:visible, select:enabled:visible, input:enabled:visible"
        assert page.locator(live).count() == 0
        shown = page.locator("body").inner_text()
        assert [key for key in english if key in shown] == []

        page.unroute("**/locales/en.json")
        page.reload(wait_until="load")
        page.wait_for_selector("#status-panel.status-success")
        assert page.is_hidden("#language-note")
        assert page.is_enabled("#language-select")
        assert page.is_enabled("#refresh-button")
        assert page.locator("#results-title").text_content() == english["results.title"]
        assert_only_the_failed_request_is_reported(screen)


def test_selector_is_in_the_header_and_lists_the_eleven_languages(
    chromium: Browser, site: str, english: dict[str, str]
) -> None:
    with opened(chromium) as screen:
        load(screen, f"{site}/")
        page = screen.page
        options = page.locator("header #language-select option")
        listed = [
            (option.get_attribute("value"), option.inner_text(), option.get_attribute("lang"))
            for option in options.all()
        ]
        assert listed == [(code, name, code) for code, (name, _) in LANGUAGES.items()]
        assert listed[-3:] == [
            ("fr", "Français", "fr"),
            ("ru", "Русский", "ru"),
            ("ja", "日本語", "ja"),
        ]
        label = page.locator('header label[for="language-select"]')
        assert label.is_visible()
        assert label.inner_text().strip() == english["language.label"]
        assert label.locator("svg[aria-hidden='true']").count() == 1
        screen.assert_quiet()


def test_selector_is_used_with_the_keyboard_alone(
    chromium: Browser, site: str, english: dict[str, str]
) -> None:
    with opened(chromium, pseudo=marked(english)) as screen:
        load(screen, f"{site}/")
        page = screen.page
        for _ in range(4):
            page.keyboard.press("Tab")
            if page.evaluate("document.activeElement.id") == "language-select":
                break
        assert page.evaluate("document.activeElement.id") == "language-select"
        page.keyboard.press("ArrowDown")
        wait_for_language(page, "es")
        assert page.locator("h1").inner_text() == f"{OPEN}{english['hero.title']}{CLOSE}"
        assert page.evaluate("document.activeElement.id") == "language-select"
        screen.assert_quiet()


def test_change_of_language_redraws_the_page_and_keeps_what_the_reader_had(
    chromium: Browser, site: str, english: dict[str, str]
) -> None:
    with opened(chromium, pseudo=marked(english)) as screen:
        load(screen, f"{site}/")
        page = screen.page
        run_scenario(page)
        page.click("#metric-unserved ~ details > summary")
        page.evaluate("window.__same_document = true")
        position = page.input_value("#timeline-slider")
        before = page.locator("#timeline-output").inner_text()
        assert OPEN not in before

        page.select_option("#language-select", "ar")
        wait_for_language(page, "ar")

        assert page.evaluate("window.__same_document") is True
        assert page.evaluate("document.documentElement.dir") == "rtl"
        assert page.is_visible("#results")
        assert page.input_value("#scenario-select") == SCENARIO
        assert page.input_value("#timeline-slider") == position
        assert page.evaluate("document.querySelector('#metric-unserved ~ details').open") is True
        after = page.locator("#timeline-output").inner_text()
        # In a page that reads from right to left each value of the sentence is isolated.
        assert "\u2068" in after and "\u2069" in after
        assert after.replace("\u2068", "").replace("\u2069", "") == f"{OPEN}{before}{CLOSE}"
        assert page.locator("#results-title").inner_text() == (
            f"{OPEN}{english['results.title']}{CLOSE}"
        )
        assert page.locator("#provenance-run").inner_text().startswith("run-")

        page.select_option("#language-select", "en")
        wait_for_language(page, "en")
        assert page.locator("#timeline-output").inner_text() == before
        assert page.evaluate("document.documentElement.dir") == "ltr"
        screen.assert_quiet()


def test_nothing_about_the_language_is_sent_to_the_server(
    chromium: Browser, site: str, english: dict[str, str]
) -> None:
    with opened(chromium, pseudo=marked(english)) as screen:
        load(screen, f"{site}/")
        page = screen.page
        page.select_option("#language-select", "th")
        wait_for_language(page, "th")
        run_scenario(page)
        sent = [address.removeprefix(site) for address in screen.requests]
        assert "/locales/th.json" in sent
        assert f"/api/v1/reference-scenarios/{SCENARIO}/runs" in sent
        for address in sent:
            if not address.startswith("/locales/"):
                assert "th" not in address.split("/") and "lang" not in address, address
        screen.assert_quiet()


def test_page_in_english_is_laid_out_as_before(chromium: Browser, site: str) -> None:
    with opened(chromium) as screen:
        load(screen, f"{site}/")
        page = screen.page
        kicker = page.evaluate(STYLE, ".section-kicker")
        assert kicker["transform"] == "uppercase"
        assert kicker["spacing"] > 0
        assert kicker["direction"] == "ltr"
        assert abs(page.evaluate(STYLE, "h1")["leading"] - 1.08) < 0.01
        assert abs(page.evaluate(STYLE, ".hero-copy")["leading"] - 1.5) < 0.01
        screen.assert_quiet()


@pytest.mark.parametrize("code", ["ar", "hi", "th", "zh-Hans", "ja"])
def test_script_that_is_not_latin_has_no_capitals_and_no_letter_spacing(
    chromium: Browser, site: str, english: dict[str, str], code: str
) -> None:
    with opened(chromium, pseudo=marked(english)) as screen:
        load(screen, f"{site}/?lang={code}")
        page = screen.page
        run_scenario(page)
        for selector in (".section-kicker", ".kpi-label", "th", "h1", ".provenance-grid dt"):
            style = page.evaluate(STYLE, selector)
            assert style["transform"] == "none", selector
            assert style["spacing"] == 0, selector
            assert style["italic"] == "normal", selector
        if code not in ("zh-Hans", "ja"):
            for selector in ("h1", "h2", ".hero-copy", ".button", ".state-badge", ".kpi-value"):
                assert page.evaluate(STYLE, selector)["leading"] >= 1.59, selector
        screen.assert_quiet()


@pytest.mark.parametrize(
    ("code", "own", "foreign"),
    [("ja", "Noto Sans JP", "Noto Sans SC"), ("zh-Hans", "Noto Sans SC", "Noto Sans JP")],
)
def test_japanese_and_chinese_pages_ask_for_fonts_of_their_own_letter_shapes(
    chromium: Browser, site: str, code: str, own: str, foreign: str
) -> None:
    sentences(site, code)
    with opened(chromium) as screen:
        load(screen, f"{site}/?lang={code}")
        page = screen.page
        wait_for_language(page, code)
        for selector in ("body", "h1", ".button"):
            fonts = page.evaluate(
                "(selector) => getComputedStyle(document.querySelector(selector)).fontFamily",
                selector,
            )
            assert own in fonts, (selector, fonts)
            assert foreign not in fonts, (selector, fonts)
        screen.assert_quiet()


@pytest.mark.parametrize("code", ["fr", "ru"])
def test_language_in_letters_with_capitals_keeps_the_labels_of_english(
    chromium: Browser, site: str, code: str
) -> None:
    sentences(site, code)
    with opened(chromium) as screen:
        load(screen, f"{site}/?lang={code}")
        page = screen.page
        wait_for_language(page, code)
        kicker = page.evaluate(STYLE, ".section-kicker")
        assert kicker["transform"] == "uppercase"
        assert kicker["spacing"] > 0
        assert kicker["italic"] == "normal"
        assert abs(page.evaluate(STYLE, "h1")["leading"] - 1.08) < 0.01
        assert abs(page.evaluate(STYLE, ".hero-copy")["leading"] - 1.5) < 0.01
        screen.assert_quiet()


@pytest.mark.parametrize("viewport", [WIDE, NARROW], ids=["1280", "375"])
def test_page_is_mirrored_from_right_to_left_without_overflow(
    chromium: Browser, site: str, english: dict[str, str], viewport: dict[str, int]
) -> None:
    with opened(chromium, viewport=viewport, pseudo=marked(english)) as screen:
        load(screen, f"{site}/?lang=ar")
        page = screen.page
        assert page.evaluate("document.documentElement.dir") == "rtl"
        assert_no_overflow(page, "first view")
        run_scenario(page)
        assert_no_overflow(page, "result")
        assert page.evaluate(STYLE, "th")["direction"] == "rtl"
        assert page.evaluate(STYLE, "th")["align"] in ("start", "right")
        # The drawing, the timeline, the bars and the values keep left to right.
        for selector in (
            ".topology-frame",
            "#timeline-slider",
            ".timeline-axis",
            ".chart-track",
            "#ups-meter",
            "#metric-demanded",
            "#provenance-computation",
        ):
            assert page.evaluate(STYLE, selector)["direction"] == "ltr", selector
        heading = page.locator("#results-title").bounding_box()
        assert heading is not None
        assert heading["x"] + heading["width"] > viewport["width"] / 2
        compare_scenarios(page)
        assert_no_overflow(page, "comparison")
        screen.assert_quiet()


BOXES = """
[...document.querySelectorAll('#topology-diagram g')].map((group) => {
  const frame = group.querySelector('rect');
  const edges = (element) => {
    const box = element.getBoundingClientRect();
    return { left: box.left, right: box.right, top: box.top, bottom: box.bottom };
  };
  return {
    name: group.querySelector('.topology-label').textContent,
    scale: frame.getBoundingClientRect().width / Number(frame.getAttribute('width')),
    box: edges(frame),
    symbol: edges(group.querySelector('.topology-symbol')),
    label: edges(group.querySelector('.topology-label')),
  };
})
"""

MOVE_TIMELINE = """
(() => {
  const slider = document.querySelector('#timeline-slider');
  slider.value = String(Math.round(Number(slider.max) * %s));
  slider.dispatchEvent(new Event('input', { bubbles: true }));
  return true;
})()
"""


@pytest.mark.parametrize("code", CODES)
def test_symbol_and_name_of_a_box_of_the_drawing_do_not_meet(
    chromium: Browser, site: str, code: str
) -> None:
    """In each box the state symbol and the name stand apart, and both lie inside the box."""
    with opened(chromium) as screen:
        load(screen, f"{site}/?lang={code}")
        page = screen.page
        wait_for_language(page, code)
        run_scenario(page)
        for share in (0, 0.3, 0.62, 0.9):
            page.evaluate(MOVE_TIMELINE % share)
            boxes = page.evaluate(BOXES)
            assert len(boxes) == 5, boxes
            for found in boxes:
                where = f"{code} at {share}: {found}"
                box, symbol, label = found["box"], found["symbol"], found["label"]
                gap = 4 * found["scale"]
                assert symbol["right"] > symbol["left"] and label["right"] > label["left"], where
                apart = (
                    symbol["right"] + gap <= label["left"] or label["right"] + gap <= symbol["left"]
                )
                assert apart, where
                for text in (symbol, label):
                    assert text["left"] >= box["left"] - 0.5, where
                    assert text["right"] <= box["right"] + 0.5, where
                    assert text["top"] >= box["top"] - 0.5, where
                    assert text["bottom"] <= box["bottom"] + 0.5, where
        screen.assert_quiet()


# A share of the scenario as each language writes it: German and Spanish put a space that does
# not break before the sign, and English none. Polish has a decimal comma and no space. French
# and Russian have a decimal comma and a space that does not break, which can be the narrow one.
# Japanese writes it as English does.
PERCENTAGES = {
    "de": r"[0-9]+(,[0-9]+)?\u00a0%",
    "en": r"[0-9]+(\.[0-9]+)?%",
    "es": r"[0-9]+(,[0-9]+)?\u00a0%",
    "pl": r"[0-9]+(,[0-9]+)?%",
    "fr": r"[0-9]+(,[0-9]+)?[\u00a0\u202f]%",
    "ru": r"[0-9]+(,[0-9]+)?[\u00a0\u202f]%",
    "ja": r"[0-9]+(\.[0-9]+)?%",
}


@pytest.mark.parametrize("code", sorted(PERCENTAGES))
def test_share_of_the_scenario_is_written_as_the_language_writes_a_percentage(
    chromium: Browser, site: str, code: str
) -> None:
    with opened(chromium) as screen:
        load(screen, f"{site}/?lang={code}")
        page = screen.page
        wait_for_language(page, code)
        run_scenario(page)
        shown = page.locator("#metric-ratio").text_content() or ""
        assert re.fullmatch(PERCENTAGES[code], shown), (code, shown)
        screen.assert_quiet()


NAMES_OF_THE_BOXES = """
[...document.querySelectorAll('#topology-diagram .topology-line')].map((line) => {
  const text = line.textContent;
  const last = (pattern) => {
    for (let index = text.length - 1; index >= 0; index -= 1) {
      if (pattern.test(text[index])) {
        return index;
      }
    }
    return -1;
  };
  const edges = (index) => {
    if (index < 0) {
      return null;
    }
    const box = line.getExtentOfChar(index);
    return { left: box.x, right: box.x + box.width };
  };
  return {
    text,
    symbol: edges(0),
    word: edges(text.search(/[\\u0600-\\u06FF]/)),
    letter: edges(last(/[A-Za-z]/)),
  };
})
"""


def test_name_of_a_box_in_arabic_is_drawn_in_its_reading_order(
    chromium: Browser, site: str
) -> None:
    """The name of a source or of a path ends with the Latin letter of the path.

    The drawing keeps left to right. Without an isolation of the name the browser draws that
    letter at the right of the Arabic word, where the name begins, and it reads as "A source".
    """
    with opened(chromium) as screen:
        load(screen, f"{site}/?lang=ar")
        page = screen.page
        wait_for_language(page, "ar")
        run_scenario(page)
        names = [
            found
            for found in page.evaluate(NAMES_OF_THE_BOXES)
            if found["word"] and found["letter"]
        ]
        assert names, "No name of the drawing has an Arabic word and a Latin letter."
        for found in names:
            # In a name that reads from right to left, what comes later stands to the left.
            assert found["letter"]["right"] <= found["word"]["left"] + 0.5, found
            # The state symbol keeps its place, at the left of the whole name.
            assert found["symbol"]["right"] <= found["letter"]["left"] + 0.5, found
        screen.assert_quiet()


# What the drawing shows of the two paths: the kind in the class of each box and of each line,
# the symbol and the second line of each box, the badge of the load and the step of the timeline.
DRAWING = """
(() => {
  const kind = (element) =>
    [...element.classList]
      .filter((name) => name.startsWith('is-'))
      .map((name) => name.slice(3))
      .join(' ');
  const boxes = [...document.querySelectorAll('#topology-diagram g')].map((group) => ({
    kind: kind(group.querySelector('rect')),
    symbol: group.querySelector('.topology-symbol').textContent,
    detail: group.querySelector('.topology-detail').textContent,
  }));
  const lines = [...document.querySelectorAll('#topology-diagram .topology-edge')].map(kind);
  const slider = document.querySelector('#timeline-slider');
  return {
    source_a: boxes[0],
    path_a: boxes[1],
    source_b: boxes[2],
    path_b: boxes[3],
    lines_a: lines.slice(0, 2),
    lines_b: lines.slice(2, 4),
    badge: document.querySelector('#topology-status').textContent,
    step: Number(slider.value),
    steps: Number(slider.max) + 1,
  };
})()
"""

SYMBOL = {"available": "\u2713", "constrained": "!", "unavailable": "\u00d7", "unknown": "\u2014"}

# A text that a result can give as the state of a path, and the kind that the drawing gives it.
KIND_OF_A_STATE = [
    # The words that the page has always known.
    ("available", "available"),
    ("online", "available"),
    ("energized", "available"),
    ("closed", "available"),
    ("active", "available"),
    ("serving", "available"),
    ("healthy", "available"),
    ("normal", "available"),
    ("constrained", "constrained"),
    ("limited", "constrained"),
    ("degraded", "constrained"),
    ("warning", "constrained"),
    ("transfer", "constrained"),
    ("partial", "constrained"),
    ("unavailable", "unavailable"),
    ("offline", "unavailable"),
    ("failed", "unavailable"),
    ("open", "unavailable"),
    ("maintenance", "unavailable"),
    ("isolated", "unavailable"),
    ("tripped", "unavailable"),
    ("fault", "unavailable"),
    # A word that says the contrary of a word for an available path.
    ("inactive", "unavailable"),
    ("unhealthy", "unavailable"),
    ("abnormal", "unavailable"),
    ("de-energized", "unavailable"),
    ("deenergized", "unavailable"),
    ("de_energized", "unavailable"),
    ("not available", "unavailable"),
    ("not_available", "unavailable"),
    # Capitals, and a word among others.
    ("Unavailable", "unavailable"),
    ("ONLINE", "available"),
    ("source_unavailable", "unavailable"),
    ("path_online", "available"),
    # Words of more than one kind: the most severe kind is drawn.
    ("available, transfer in progress", "constrained"),
    ("closed after a fault", "unavailable"),
    ("degraded and tripped", "unavailable"),
    ("online, limited, isolated", "unavailable"),
    # A known word inside a longer word says nothing, and neither does an unknown or a missing one.
    ("interactive", "unknown"),
    ("pending", "unknown"),
    ("", "unknown"),
]


def run_of_the_scenario(site: str, scenario: str = SCENARIO) -> httpx.Response:
    return httpx.post(f"{site}/api/v1/reference-scenarios/{scenario}/runs", timeout=30)


def test_kind_of_a_state_is_decided_by_its_whole_words(chromium: Browser, site: str) -> None:
    """The box of a path, its lines and the box of its source follow the words of its state.

    The page gets the result of the scenario with other steps: each one gives path A a text of
    the table as its state. So the table goes through the drawing, as a reader sees it.
    """
    answer = run_of_the_scenario(site)
    result = answer.json()
    step = result["timeline"][0]
    result["timeline"] = [
        {**step, "path_states": {"A": text, "B": "available"}} for text, _ in KIND_OF_A_STATE
    ]
    with opened(chromium) as screen:
        load(screen, f"{site}/?lang=en")
        page = screen.page
        page.route(
            "**/api/v1/reference-scenarios/*/runs",
            lambda route: route.fulfill(
                status=answer.status_code, content_type="application/json", body=json.dumps(result)
            ),
        )
        run_scenario(page)
        last = len(KIND_OF_A_STATE) - 1
        wrong = []
        for index, (text, kind) in enumerate(KIND_OF_A_STATE):
            page.evaluate(MOVE_TIMELINE % (index / last))
            drawn = page.evaluate(DRAWING)
            assert (drawn["step"], drawn["steps"]) == (index, last + 1), drawn
            found = {
                "box": drawn["path_a"]["kind"],
                "symbol": drawn["path_a"]["symbol"],
                "lines": drawn["lines_a"],
                "source": drawn["source_a"]["kind"],
            }
            expected = {"box": kind, "symbol": SYMBOL[kind], "lines": [kind, kind], "source": kind}
            if found != expected:
                wrong.append((text, kind, found))
            assert drawn["path_b"]["kind"] == "available", drawn
        assert wrong == [], f"States drawn as another kind: {wrong}"
        screen.assert_quiet()


@pytest.mark.parametrize("code", CODES)
def test_path_that_the_last_step_leaves_without_power_is_drawn_as_unavailable(
    chromium: Browser, site: str, code: str
) -> None:
    """At its last step the scenario has one path left: source B alone feeds the whole load.

    The box of path A, its two lines and the box of source A say so with their class, their
    symbol and their text. Path B and its source stay available, and the load is fully served.
    """
    last = run_of_the_scenario(site).json()["timeline"][-1]
    assert last["redundancy_state"] == "single_path", last
    assert last["source_power_w"] == {"utility-b": 1_600_000}, last
    words = sentences(site, code)
    unavailable = {
        "kind": "unavailable",
        "symbol": SYMBOL["unavailable"],
        "detail": words["path.state.unavailable"],
    }
    available = {
        "kind": "available",
        "symbol": SYMBOL["available"],
        "detail": words["path.state.available"],
    }
    with opened(chromium) as screen:
        load(screen, f"{site}/?lang={code}")
        page = screen.page
        wait_for_language(page, code)
        run_scenario(page)
        drawn = page.evaluate(DRAWING)
        assert drawn["step"] == drawn["steps"] - 1, drawn
        assert drawn["path_a"] == unavailable, drawn
        assert drawn["lines_a"] == ["unavailable", "unavailable"], drawn
        assert drawn["source_a"] == unavailable, drawn
        assert (drawn["path_b"]["kind"], drawn["path_b"]["symbol"]) == (
            "available",
            SYMBOL["available"],
        ), drawn
        assert drawn["lines_b"] == ["available", "available"], drawn
        assert drawn["source_b"] == available, drawn
        fully_served = f"{SYMBOL['available']} {words['topology.badge.available']}"
        assert drawn["badge"] == fully_served, drawn
        screen.assert_quiet()


def test_both_paths_are_drawn_as_available_at_the_first_step(
    chromium: Browser, site: str, english: dict[str, str]
) -> None:
    available = {
        "kind": "available",
        "symbol": SYMBOL["available"],
        "detail": english["path.state.available"],
    }
    with opened(chromium) as screen:
        load(screen, f"{site}/?lang=en")
        page = screen.page
        run_scenario(page)
        page.evaluate(MOVE_TIMELINE % 0)
        drawn = page.evaluate(DRAWING)
        assert drawn["step"] == 0, drawn
        for path in ("path_a", "path_b"):
            assert (drawn[path]["kind"], drawn[path]["symbol"]) == (
                "available",
                SYMBOL["available"],
            ), drawn
        assert drawn["source_a"] == available, drawn
        assert drawn["source_b"] == available, drawn
        assert drawn["lines_a"] + drawn["lines_b"] == ["available"] * 4, drawn
        fully_served = f"{SYMBOL['available']} {english['topology.badge.available']}"
        assert drawn["badge"] == fully_served, drawn
        screen.assert_quiet()


# The part of the identifier of a source that names path A or path B, between hyphens.
PART_OF_A_PATH = re.compile(r"(^|-)[ab](-|$)")


@pytest.mark.parametrize("scenario", ["REF-DC-N-001", "REF-DC-NP1-001"])
def test_path_of_a_design_whose_source_belongs_to_neither_path_is_drawn_as_unknown(
    chromium: Browser, site: str, english: dict[str, str], scenario: str
) -> None:
    """A design that is not 2N serves its whole load from a source of neither path.

    The result says nothing of path A or of path B at that step. So the drawing does not say
    that they are without power: the four boxes and the four lines are unknown, and the load is
    fully served.
    """
    answer = run_of_the_scenario(site, scenario)
    result = answer.json()
    first = result["timeline"][0]
    assert first["redundancy_state"] == "single_path", first
    assert first["served_w"] == first["demand_w"] > 0, first
    with_power = [name for name, watts in first["source_power_w"].items() if watts > 0]
    assert with_power, first
    assert not [name for name in with_power if PART_OF_A_PATH.search(name.lower())], first
    with opened(chromium) as screen:
        load(screen, f"{site}/?lang=en")
        page = screen.page
        page.route(
            "**/api/v1/reference-scenarios/*/runs",
            lambda route: route.fulfill(
                status=answer.status_code, content_type="application/json", body=json.dumps(result)
            ),
        )
        run_scenario(page)
        page.evaluate(MOVE_TIMELINE % 0)
        drawn = page.evaluate(DRAWING)
        assert drawn["step"] == 0, drawn
        for box in ("source_a", "path_a", "source_b", "path_b"):
            assert (drawn[box]["kind"], drawn[box]["symbol"]) == (
                "unknown",
                SYMBOL["unknown"],
            ), drawn
        assert drawn["lines_a"] + drawn["lines_b"] == ["unknown"] * 4, drawn
        fully_served = f"{SYMBOL['available']} {english['topology.badge.available']}"
        assert drawn["badge"] == fully_served, drawn
        screen.assert_quiet()


LOAD_AND_EVENTS = """
({
  description: document.querySelector('#topology-svg-description').textContent,
  badge: document.querySelector('#topology-status').textContent,
  events: [...document.querySelectorAll('#evidence-body .record-badge')].map(
    (badge) => badge.className,
  ),
})
"""


def test_load_without_power_and_event_of_a_loss_are_not_shown_as_available(
    chromium: Browser, site: str, english: dict[str, str]
) -> None:
    """The kind of a state also words the description of the drawing.

    The page gets the result of the scenario with two steps that serve nothing, and with one
    event, whose kind names a source that is unavailable. The contract does not know that kind,
    so the event has the neutral class.
    """
    answer = run_of_the_scenario(site)
    result = answer.json()
    step = result["timeline"][0]
    assert step["demand_w"] > 0, step
    result["timeline"] = [{**step, "served_w": 0, "unserved_w": step["demand_w"]}] * 2
    result["transitions"] = [{**result["transitions"][0], "event_kind": "source_unavailable"}]
    result["alarms"] = []
    sentence = re.escape(english["topology.svg.description"])
    sentence = sentence.replace(r"\{load\}", rf"\W*{english['path.state.unavailable']}\W*")
    description = re.compile(re.sub(r"\\\{[a-z]+\\\}", ".*", sentence))
    with opened(chromium) as screen:
        load(screen, f"{site}/?lang=en")
        page = screen.page
        page.route(
            "**/api/v1/reference-scenarios/*/runs",
            lambda route: route.fulfill(
                status=answer.status_code, content_type="application/json", body=json.dumps(result)
            ),
        )
        run_scenario(page)
        shown = page.evaluate(LOAD_AND_EVENTS)
        assert shown["badge"] == f"{SYMBOL['unavailable']} {english['topology.badge.unavailable']}"
        found = (description.fullmatch(shown["description"]) is not None, shown["events"])
        assert found == (True, ["record-badge record-transition"]), shown
        screen.assert_quiet()


ROOT = Path(__file__).resolve().parents[1]
CONTRACT = ROOT / "contracts" / "result" / "v1" / "schema.json"

# The class that the table of events and alarms gives each kind of event and each alarm. The
# tests take the kinds and the alarms from the engine and from the contract, so one that is
# missing here fails them.
CLASS_OF_AN_EVENT = {
    "system_initialization": "transition",
    "component_failure": "transition",
    "component_restore": "cleared",
    "maintenance_start": "transition",
    "maintenance_end": "cleared",
    "generator_running": "transition",
    "generator_start_failure": "transition",
    "atomic_transfer": "transition",
    "load_step": "transition",
    "ups_low_energy": "transition",
    "ups_depleted": "transition",
}
CLASS_OF_AN_ALARM = {
    "component_failed": "critical",
    "generator_start_failed": "critical",
    "maintenance_active": "info",
    "load_unserved": "critical",
    "ups_low_energy": "warning",
    "ups_energy_depleted": "critical",
}
# Kinds and severities that the contract does not have. Most hold a word, or a part of a word,
# that says something of a state.
UNKNOWN_VALUES = [
    "supply_restored",
    "alarm_cleared",
    "nuclear_start",
    "path_online",
    "source_available",
    "source_unavailable",
    "maintenance_postponed",
    "transfer_planned",
    "error",
    "constructor",
    "pending",
    "",
]


def text_of(node: ast.expr | None) -> str:
    """A string that the engine writes as it is."""
    assert isinstance(node, ast.Constant), ast.dump(node) if node else node
    assert isinstance(node.value, str), node.value
    return node.value


def given_by_the_engine(results: list[dict[str, Any]]) -> tuple[set[str], dict[str, str]]:
    """Each kind of event that the engine can give, and each alarm with its severity.

    A run has only some of them. So the kinds come from the enumeration of the events, from the
    kinds that the source of the engine names for itself, from the contract and from the results.
    The alarms come from each place of that source that raises one, and from the results.
    """
    kinds = {kind.value for kind in EventKind}
    alarms: dict[str, str] = {}
    for node in ast.walk(ast.parse(Path(engine.__file__).read_text(encoding="utf-8"))):
        if isinstance(node, ast.Call):
            named = {keyword.arg: keyword.value for keyword in node.keywords}
            if isinstance(named.get("event_kind"), ast.Constant):
                kinds.add(text_of(named["event_kind"]))
            if isinstance(node.func, ast.Attribute) and node.func.attr == "raise_alarm":
                code, severity = text_of(named.get("code")), text_of(named.get("severity"))
                assert alarms.setdefault(code, severity) == severity, code
        elif isinstance(node, ast.Compare) and ast.unparse(node.left) == "kind":
            kinds |= {text_of(value) for value in node.comparators}
    schema = json.loads(CONTRACT.read_text(encoding="utf-8"))["$defs"]
    kinds |= set(schema["transition"]["properties"]["event_kind"]["enum"])
    for result in results:
        kinds |= {record["event_kind"] for record in result["transitions"]}
        for record in result["alarms"]:
            assert alarms.get(record["code"]) == record["severity"], record
    assert set(alarms.values()) == set(schema["alarm"]["properties"]["severity"]["enum"]), alarms
    return kinds, alarms


def results_of_the_catalog(site: str) -> dict[str, dict[str, Any]]:
    """The result of each of the five reference scenarios, by the ID of its scenario."""
    catalog = httpx.get(f"{site}/api/v1/reference-scenarios", timeout=10).json()["scenarios"]
    assert len(catalog) == 5, catalog
    names = [entry["scenario_id"] for entry in catalog]
    return {name: run_of_the_scenario(site, name).json() for name in names}


def classes_in_the_table(
    browser: Browser, site: str, kinds: list[str], alarms: list[tuple[str, str]]
) -> list[str]:
    """The class of each record, for a result with one event of each kind and then each alarm."""
    answer = run_of_the_scenario(site)
    result = answer.json()
    event, alarm = result["transitions"][0], result["alarms"][0]
    result["transitions"] = [{**event, "time_ms": 0, "event_kind": kind} for kind in kinds]
    result["alarms"] = [
        {**alarm, "time_ms": 0, "code": code, "severity": severity} for code, severity in alarms
    ]
    with opened(browser) as screen:
        load(screen, f"{site}/?lang=en")
        page = screen.page
        page.route(
            "**/api/v1/reference-scenarios/*/runs",
            lambda route: route.fulfill(
                status=answer.status_code, content_type="application/json", body=json.dumps(result)
            ),
        )
        run_scenario(page)
        shown = page.evaluate(LOAD_AND_EVENTS)["events"]
        screen.assert_quiet()
    assert len(shown) == len(kinds) + len(alarms), shown
    return [name.removeprefix("record-badge record-") for name in shown]


def test_each_kind_of_event_and_each_alarm_of_the_engine_has_a_decided_class(
    chromium: Browser, site: str
) -> None:
    """The end of a maintenance clears, as a restore does, and its start is neutral."""
    given, severities = given_by_the_engine(list(results_of_the_catalog(site).values()))
    assert given == set(CLASS_OF_AN_EVENT), "A kind of event has no decided class."
    assert set(severities) == set(CLASS_OF_AN_ALARM), "An alarm has no decided class."
    kinds, alarms = sorted(given), sorted(severities.items())
    shown = classes_in_the_table(chromium, site, kinds, alarms)
    assert dict(zip(kinds, shown, strict=False)) == CLASS_OF_AN_EVENT
    found = dict(zip([code for code, _ in alarms], shown[len(kinds) :], strict=True))
    assert found == CLASS_OF_AN_ALARM


def test_no_kind_of_event_of_the_engine_has_the_class_of_a_severity(
    chromium: Browser, site: str
) -> None:
    """A severity comes from the engine, which gives one to an alarm and none to an event.

    The kinds come from the engine and not from the list above. So a new kind with the class of
    a severity fails here, whatever that list says of it.
    """
    given, _ = given_by_the_engine(list(results_of_the_catalog(site).values()))
    kinds = sorted(given)
    shown = dict(zip(kinds, classes_in_the_table(chromium, site, kinds, []), strict=True))
    severe = {kind: name for kind, name in shown.items() if name not in {"transition", "cleared"}}
    assert severe == {}, f"Kinds of event with a severity that no result holds: {severe}"
    cleared = {kind for kind, name in shown.items() if name == "cleared"}
    assert cleared == {"component_restore", "maintenance_end"}


# The rows of the table of events and alarms, as a reader sees them, with the class of each.
ROWS = """
[...document.querySelectorAll('#evidence-body tr')].map((row) => ({
  category: row.cells[1].textContent,
  status: row.cells[2].textContent,
  message: row.cells[4].textContent,
  name: row.querySelector('.record-badge').className.replace('record-badge record-', ''),
}))
"""


def test_severity_in_the_table_of_a_reference_scenario_is_the_one_of_an_alarm(
    chromium: Browser, site: str, english: dict[str, str]
) -> None:
    """The results are the ones that the server gives the page, without a change.

    The row of an alarm has the class of the severity that the result gives the alarm, and no
    row of an event has the class of a severity.
    """
    severity_of = {english[f"code.{name}"]: name for name in ("info", "warning", "critical")}
    alarm, event = english["evidence.category.alarm"], english["evidence.category.transition"]
    wrong = []
    found: dict[str, set[str]] = {
        "maintenance_start": set(),
        "atomic_transfer": set(),
        "maintenance_active": set(),
    }
    for scenario, result in results_of_the_catalog(site).items():
        with opened(chromium) as screen:
            load(screen, f"{site}/?lang=en")
            run_scenario(screen.page, scenario)
            rows = screen.page.evaluate(ROWS)
            screen.assert_quiet()
        assert Counter(row["category"] for row in rows) == Counter(
            {event: len(result["transitions"]), alarm: len(result["alarms"])}
        ), (scenario, rows)
        alarms = [(row["status"], row["message"]) for row in rows if row["category"] == alarm]
        assert Counter((severity_of[status], message) for status, message in alarms) == Counter(
            (record["severity"], record["message"]) for record in result["alarms"]
        ), (scenario, rows)
        planned = {
            record["message"]
            for record in result["alarms"]
            if record["code"] == "maintenance_active"
        }
        for row in rows:
            is_alarm = row["category"] == alarm
            allowed = {severity_of[row["status"]]} if is_alarm else {"transition", "cleared"}
            if row["name"] not in allowed:
                wrong.append((scenario, row["category"], row["status"], row["name"]))
            if is_alarm and row["message"] in planned:
                found["maintenance_active"].add(row["name"])
            for kind in ("maintenance_start", "atomic_transfer"):
                if not is_alarm and row["status"] == english[f"code.{kind}"]:
                    found[kind].add(row["name"])
    assert wrong == [], f"Rows with a class that the result does not give them: {wrong}"
    assert found == {
        "maintenance_start": {"transition"},
        "atomic_transfer": {"transition"},
        "maintenance_active": {"info"},
    }


def test_value_that_the_contract_does_not_know_has_the_neutral_class(
    chromium: Browser, site: str
) -> None:
    alarms = [("unknown_alarm", value) for value in UNKNOWN_VALUES]
    shown = classes_in_the_table(chromium, site, UNKNOWN_VALUES, alarms)
    expected = ["transition"] * len(UNKNOWN_VALUES) + ["info"] * len(UNKNOWN_VALUES)
    records = [("event", value) for value in UNKNOWN_VALUES]
    records += [("alarm", value) for value in UNKNOWN_VALUES]
    wrong = [
        (record, name)
        for record, name, neutral in zip(records, shown, expected, strict=True)
        if name != neutral
    ]
    assert wrong == [], f"Unknown values with a class of a known one: {wrong}"


# The rows of the milestones of a comparison, with the symbol that the styles draw.
MILESTONES = """
[...document.querySelectorAll('#comparison-milestones-body tr')].map((row) => {
  const badge = row.querySelector('.record-badge');
  return [badge.textContent, getComputedStyle(badge, '::before').content];
})
"""


def test_milestone_that_matches_in_both_runs_has_the_check_mark(
    chromium: Browser, site: str, english: dict[str, str]
) -> None:
    """A scenario compared with itself has the same milestones at the same times.

    The page builds the class of this mark from parts, so a search for the whole name of the
    class in the files does not find its use. The test reads the symbol that is drawn.
    """
    with opened(chromium) as screen:
        load(screen, f"{site}/?lang=en")
        compare_scenarios(screen.page, SCENARIO)
        rows = screen.page.evaluate(MILESTONES)
        screen.assert_quiet()
    assert rows == [[english["comparison.alignment.matches"], '"\u2713"']] * 2


# --------------------------------------------------------------------------------------------
# The table with the state of each component, under the drawing
# --------------------------------------------------------------------------------------------


# What the engine gives at the steps of the reference scenarios, by the ID of the scenario, and
# the recorded layout of each design, whose boxes have the order of the rows.
CASES = {
    json.loads((ROOT / case["scenario"]).read_text(encoding="utf-8"))["scenario_id"]: case
    for case in json.loads(
        (ROOT / "tests" / "web" / "topology-cases.json").read_text(encoding="utf-8")
    )["cases"]
    if case["scenario"].startswith("examples/synthetic/scenarios/")
}
LAYOUTS = json.loads(
    (ROOT / "tests" / "web" / "topology-layouts.json").read_text(encoding="utf-8")
)["layouts"]

PATH_A = ["ats-a", "transformer-a", "switchgear-a", "ups-a", "pdu-a"]
PATH_B = ["ats-b", "transformer-b", "switchgear-b", "ups-b", "pdu-b"]
LOADS = ["it-load-1", "it-load-2"]
LOADS_R = ["it-load-r1", "it-load-r2"]

# The state of a component, by the name of its entry, and its power, as English writes it.
IDLE = ("code.in_service", "0 kW")
FAILED = ("code.failed", "0 kW")
MAINTENANCE = ("code.maintenance", "0 kW")
DEPLETED = ("code.ups_depleted", "0 kW")
PASSES_800 = ("code.in_service", "800 kW")
PASSES_1000 = ("code.in_service", "1,000 kW")
PASSES_1600 = ("code.in_service", "1,600 kW")
SERVED = ("topology.badge.available", "800 / 800 kW")
UNSERVED = ("topology.badge.unavailable", "0 / 800 kW")

BOTH_PATHS = {
    IDLE: ["generator-a", "generator-b"],
    PASSES_800: ["utility-a", "utility-b", *PATH_A, *PATH_B],
    SERVED: LOADS,
}
MAINTENANCE_OF_B = {
    PASSES_1600: ["utility-a", *PATH_A],
    IDLE: ["generator-a", "generator-b", "utility-b", *PATH_B[:-1]],
    MAINTENANCE: ["pdu-b"],
    SERVED: LOADS,
}
LOSS_OF_A = {
    FAILED: ["utility-a"],
    ("code.battery_backed", "1,600 kW"): ["ups-a"],
    PASSES_1600: ["pdu-a"],
    IDLE: ["generator-a", *PATH_A[:3], "generator-b", "utility-b", *PATH_B[:-1]],
    MAINTENANCE: ["pdu-b"],
    SERVED: LOADS,
}
LOSS_OF_N = {
    FAILED: ["utility-n"],
    IDLE: ["transformer-n", "switchgear-n"],
    ("code.battery_backed", "1,000 kW"): ["ups-n"],
    PASSES_1000: ["pdu-n"],
    ("topology.badge.available", "1,000 / 1,000 kW"): ["it-load-n"],
}
# What each of the five reference scenarios shows, by the second at which a step starts.
STATES: dict[str, dict[int, dict[tuple[str, str], list[str]]]] = {
    "REF-DC-2N-HEALTHY": {0: BOTH_PATHS},
    "REF-DC-2N-001": {
        0: BOTH_PATHS,
        62: MAINTENANCE_OF_B,
        120: LOSS_OF_A,
        135: {
            FAILED: ["utility-a", "generator-a"],
            ("code.battery_backed", "1,600 kW"): ["ups-a"],
            PASSES_1600: ["pdu-a"],
            IDLE: [*PATH_A[:3], "generator-b", "utility-b", *PATH_B[:-1]],
            MAINTENANCE: ["pdu-b"],
            SERVED: LOADS,
        },
        390: {
            FAILED: ["utility-a", "generator-a"],
            DEPLETED: ["ups-a"],
            IDLE: [*PATH_A[:3], "pdu-a", "generator-b", "utility-b", *PATH_B[:-1]],
            MAINTENANCE: ["pdu-b"],
            UNSERVED: LOADS,
        },
        420: {
            FAILED: ["utility-a", "generator-a"],
            DEPLETED: ["ups-a"],
            IDLE: [*PATH_A[:3], "pdu-a", "generator-b", "utility-b", *PATH_B],
            UNSERVED: LOADS,
        },
        422: {
            FAILED: ["utility-a", "generator-a"],
            DEPLETED: ["ups-a"],
            IDLE: [*PATH_A[:3], "pdu-a", "generator-b"],
            PASSES_1600: ["utility-b", *PATH_B],
            SERVED: LOADS,
        },
    },
    "REF-DC-2N-GEN-SUCCESS": {
        0: BOTH_PATHS,
        62: MAINTENANCE_OF_B,
        120: LOSS_OF_A,
        135: {
            FAILED: ["utility-a"],
            ("code.generator_running", "1,600 kW"): ["generator-a"],
            PASSES_1600: PATH_A,
            IDLE: ["generator-b", "utility-b", *PATH_B[:-1]],
            MAINTENANCE: ["pdu-b"],
            SERVED: LOADS,
        },
    },
    "REF-DC-NP1-001": {
        0: {
            PASSES_1600: ["utility-r", "switchgear-r-in", "switchgear-r-out", "pdu-r"],
            PASSES_800: ["ups-r1", "ups-r2"],
            IDLE: ["ups-r3"],
            SERVED: LOADS_R,
        },
        120: {
            PASSES_800: ["utility-r", "switchgear-r-in", "ups-r1"],
            PASSES_1600: ["switchgear-r-out", "pdu-r"],
            FAILED: ["ups-r2"],
            ("code.battery_backed", "800 kW"): ["ups-r3"],
            SERVED: LOADS_R,
        },
        150: {
            PASSES_1600: ["utility-r", "switchgear-r-in", "switchgear-r-out", "pdu-r"],
            PASSES_800: ["ups-r1", "ups-r3"],
            FAILED: ["ups-r2"],
            SERVED: LOADS_R,
        },
    },
    "REF-DC-N-001": {
        0: {
            PASSES_1000: ["utility-n", "transformer-n", "switchgear-n", "ups-n", "pdu-n"],
            ("topology.badge.available", "1,000 / 1,000 kW"): ["it-load-n"],
        },
        120: LOSS_OF_N,
        # The battery supplies until the end of this step, at which it is empty.
        299: LOSS_OF_N,
        300: {
            FAILED: ["utility-n"],
            IDLE: ["transformer-n", "switchgear-n", "pdu-n"],
            DEPLETED: ["ups-n"],
            ("topology.badge.unavailable", "0 / 1,000 kW"): ["it-load-n"],
        },
        420: {
            PASSES_1000: ["utility-n", "transformer-n", "switchgear-n", "pdu-n"],
            ("code.ups_depleted", "1,000 kW"): ["ups-n"],
            ("topology.badge.available", "1,000 / 1,000 kW"): ["it-load-n"],
        },
    },
}

# The rows of the table. Fed by is a list with the ID and the rest of each line, or the text of
# a cell without lines.
COMPONENTS = """
() => [...document.querySelectorAll('#topology-table tbody tr')].map((row) => {
  const [name, state, power, fed] = row.cells;
  const label = name.querySelector('[lang="en"]');
  return {
    cells: row.cells.length,
    header: `${name.tagName} ${name.getAttribute('scope')}`,
    id: name.querySelector('bdi').textContent,
    label: label.textContent,
    state: state.textContent,
    power: power.textContent,
    direction: power.getAttribute('dir'),
    fed_by: fed.children.length === 0 ? fed.textContent : [...fed.children].map((line) => {
      const id = line.querySelector('bdi').textContent;
      return [id, line.textContent.slice(id.length).trim()];
    }),
  };
})
"""

STAND_AT = """
(step) => {
  const slider = document.querySelector('#timeline-slider');
  slider.value = String(step);
  slider.dispatchEvent(new Event('input', { bubbles: true }));
}
"""

IS_OPEN = "document.querySelector('#topology-details').open"


def assert_table_exists(page: Page) -> None:
    assert page.locator("#topology-details").count() == 1, "The page has no table of components."


def open_table(page: Page) -> None:
    """Open the table under the drawing, as a reader does."""
    assert_table_exists(page)
    page.click("#topology-details > summary")
    assert page.evaluate(IS_OPEN) is True
    assert page.is_visible("#topology-table")


def stand_at(page: Page, scenario: str, seconds: int, site: str) -> None:
    """Move the timeline to the step that starts at a second of the scenario."""
    timeline = run_of_the_scenario(site, scenario).json()["timeline"]
    page.evaluate(STAND_AT, [entry["start_ms"] for entry in timeline].index(seconds * 1_000))


def expected_rows(scenario: str, seconds: int, words: dict[str, str]) -> list[dict[str, Any]]:
    """The rows of a step: states and powers from STATES, and lines from what the engine gave."""
    case = CASES[scenario]
    design = json.loads((ROOT / case["snapshot"]).read_text(encoding="utf-8"))
    step = next(entry for entry in case["steps"] if entry["start_ms"] == seconds * 1_000)
    flows = step["connection_flow_w"]
    labels = {component["id"]: component["label"] for component in design["components"]}
    groups = STATES[scenario][seconds].items()
    shown = {name: group for group, names in groups for name in names}
    rows = []
    for box in LAYOUTS[case["snapshot"]]["boxes"]:
        entry, power = shown[box["id"]]
        entering = [item for item in design["connections"] if item["to_component"] == box["id"]]
        lines = [
            [
                item["from_component"],
                f"{flows[item['id']] / 1_000:,g} kW"
                if item["id"] in flows
                else words["topology.line.none"],
            ]
            for item in sorted(entering, key=lambda item: item["id"])
        ]
        rows.append(
            {
                "cells": 4,
                "header": "TH row",
                "id": box["id"],
                "label": labels[box["id"]],
                "state": words[entry],
                "power": power,
                "direction": "ltr",
                "fed_by": lines or "\u2014",
            }
        )
    assert len(rows) == len(shown) == len(labels), scenario
    assert sum(len(row["fed_by"]) for row in rows if row["fed_by"] != "\u2014") == len(
        design["connections"]
    ), scenario
    return rows


def answer_with(page: Page, address: str, document: dict[str, Any], status: int = 200) -> None:
    """Answer the requests for an address with a document in place of the server."""
    page.route(
        address,
        lambda route: route.fulfill(
            status=status, content_type="application/json", body=json.dumps(document)
        ),
    )


CATALOG = "**/api/v1/reference-scenarios"
RUNS = "**/api/v1/reference-scenarios/*/runs"


@pytest.mark.parametrize("scenario", list(STATES))
def test_table_says_the_state_of_each_component_of_a_reference_scenario(
    chromium: Browser, site: str, english: dict[str, str], scenario: str
) -> None:
    """A row for each component in the order of the layout, and a line for each connection."""
    with opened(chromium) as screen:
        load(screen, f"{site}/?lang=en")
        page = screen.page
        run_scenario(page, scenario)
        open_table(page)
        for seconds in STATES[scenario]:
            stand_at(page, scenario, seconds, site)
            expected = expected_rows(scenario, seconds, english)
            assert page.evaluate(COMPONENTS) == expected, (scenario, seconds)
        screen.assert_quiet()


# Steps that together have every state word of the reference scenarios.
STEPS_IN_EACH_LANGUAGE = [
    ("REF-DC-2N-001", 135),
    ("REF-DC-2N-001", 390),
    ("REF-DC-2N-GEN-SUCCESS", 135),
]


def in_digits(text: str) -> str:
    """A power without the separators of its language, and any other text as it is."""
    return re.sub(r"[.,\s]", "", text) if text.endswith(" kW") else text


def without_separators(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            **row,
            "power": in_digits(row["power"]),
            "fed_by": row["fed_by"]
            if isinstance(row["fed_by"], str)
            else [[name, in_digits(text)] for name, text in row["fed_by"]],
        }
        for row in rows
    ]


@pytest.mark.parametrize("code", CODES)
def test_table_is_in_the_language_of_the_page(
    chromium: Browser, site: str, english: dict[str, str], code: str
) -> None:
    """Every word is the one of the language file, but for the labels, which are data."""
    words = sentences(site, code)
    with opened(chromium) as screen:
        load(screen, f"{site}/?lang={code}")
        page = screen.page
        wait_for_language(page, code)
        run_scenario(page)
        open_table(page)
        for scenario, seconds in STEPS_IN_EACH_LANGUAGE:
            run_scenario(page, scenario)
            stand_at(page, scenario, seconds, site)
            shown = without_separators(page.evaluate(COMPONENTS))
            expected = without_separators(expected_rows(scenario, seconds, words))
            assert shown == expected, (code, scenario, seconds)
        title = words["topology.table.title"]
        assert page.locator("#topology-details > summary").text_content() == title
        assert page.locator("#topology-details .table-scroll").get_attribute("aria-label") == title
        assert page.locator("#topology-table thead th").all_text_contents() == [
            words["evidence.column.component"],
            words["topology.table.state"],
            words["topology.table.power"],
            words["topology.table.fed_by"],
        ]
        if code != "en":
            assert left_in_english(page.evaluate(COLLECT), english, words) == []
        screen.assert_quiet()


def test_table_says_two_states_and_a_demand_that_is_not_known(
    chromium: Browser, site: str, english: dict[str, str]
) -> None:
    """What no reference scenario has: the page gets a result with two steps that were made up.

    In the first one a component is failed and in maintenance at once, and the demands of both
    loads have changed in a shortage, so the step does not say them. In the second one a load has
    no demand, and the other one is failed.
    """
    result = run_of_the_scenario(site).json()
    step, event = result["timeline"][0], result["transitions"][0]
    result["timeline"] = [
        {
            **step,
            "served_w": 300_500,
            "unserved_w": 1_000_000,
            "demand_w": 1_300_500,
            "load_service_w": {"it-load-1": 300_500, "it-load-2": 0},
        },
        {
            **step,
            "start_ms": 1_000,
            "served_w": 0,
            "unserved_w": 0,
            "demand_w": 0,
            "load_service_w": {"it-load-1": 0, "it-load-2": 0},
        },
    ]
    result["transitions"] = [
        {**event, "time_ms": time_ms, "event_kind": kind, "target_id": target}
        for time_ms, kind, target in (
            (0, "component_failure", "utility-a"),
            (0, "maintenance_start", "utility-a"),
            (0, "load_step", "it-load-1"),
            (0, "load_step", "it-load-2"),
            (1_000, "component_failure", "it-load-2"),
        )
    ]
    with opened(chromium) as screen:
        load(screen, f"{site}/?lang=en")
        page = screen.page
        answer_with(page, RUNS, result)
        run_scenario(page)
        open_table(page)
        both = f"{english['code.failed']} \u00b7 {english['code.maintenance']}"
        unknown = english["topology.badge.unknown"]
        expected = [
            {
                "utility-a": (both, "0 kW"),
                "it-load-1": (unknown, "300.5 kW"),
                "it-load-2": (unknown, "0 kW"),
            },
            {
                "utility-a": (both, "0 kW"),
                "it-load-1": (english["code.no_demand"], "0 / 0 kW"),
                "it-load-2": (english["code.failed"], "0 kW"),
            },
        ]
        for index, wanted in enumerate(expected):
            page.evaluate(STAND_AT, index)
            rows = {row["id"]: (row["state"], row["power"]) for row in page.evaluate(COMPONENTS)}
            assert {name: rows[name] for name in wanted} == wanted, index
        screen.assert_quiet()


# How the table is drawn: where each column starts, the left edge of each character of the texts
# that read from left to right in every language, and the right edges of the last heading and of
# the IDs under it.
DRAWN_TABLE = """
() => {
  const characters = (element) => {
    const node = element.firstChild;
    const lefts = [];
    for (let index = 0; index < node.length; index += 1) {
      if (node.nodeValue[index].trim()) {
        const range = document.createRange();
        range.setStart(node, index);
        range.setEnd(node, index + 1);
        lefts.push(range.getBoundingClientRect().left);
      }
    }
    return { text: element.textContent, lefts };
  };
  const all = (selector) =>
    [...document.querySelectorAll(`#topology-table ${selector}`)].map(characters);
  const rightOf = (element) => {
    const range = document.createRange();
    range.selectNodeContents(element);
    return range.getBoundingClientRect().right;
  };
  return {
    columns: [...document.querySelectorAll('#topology-table thead th')].map(
      (cell) => cell.getBoundingClientRect().left,
    ),
    names: all('bdi'),
    powers: [...all('td[dir="ltr"]'), ...all('td [dir="ltr"]')],
    heading: rightOf(document.querySelector('#topology-table thead th:last-child')),
    feeders: [...document.querySelectorAll('#topology-table td bdi')].map(rightOf),
  };
}
"""


def test_table_in_arabic_is_mirrored_and_keeps_identifiers_and_powers(
    chromium: Browser, site: str
) -> None:
    with opened(chromium) as screen:
        load(screen, f"{site}/?lang=ar")
        page = screen.page
        wait_for_language(page, "ar")
        run_scenario(page)
        open_table(page)
        stand_at(page, SCENARIO, 62, site)
        assert page.evaluate(STYLE, "#topology-table th")["direction"] == "rtl"
        drawn = page.evaluate(DRAWN_TABLE)
        assert len(drawn["columns"]) == 4, drawn["columns"]
        assert drawn["columns"] == sorted(drawn["columns"], reverse=True), drawn["columns"]
        # An ID in each of the 16 rows and for each of the 20 connections. A power in each row
        # and for each of the 13 connections that are not open.
        assert (len(drawn["names"]), len(drawn["powers"])) == (36, 29), drawn
        for text in drawn["names"] + drawn["powers"]:
            assert len(text["lefts"]) > 2, text
            assert text["lefts"] == sorted(text["lefts"]), text
        # What feeds a component starts at the right, under the heading of its column.
        assert len(drawn["feeders"]) == 20, drawn["feeders"]
        for right in drawn["feeders"]:
            assert abs(right - drawn["heading"]) < 1, (right, drawn["heading"])
        screen.assert_quiet()


FRAME_OF_THE_TABLE = """
() => {
  const frame = document.querySelector('#topology-details .table-scroll');
  const table = document.querySelector('#topology-table');
  return {
    scroll: frame.scrollWidth,
    client: frame.clientWidth,
    least: getComputedStyle(table).minWidth,
    styles: document.querySelectorAll('#topology-details [style]').length,
  };
}
"""


@pytest.mark.parametrize("code", CODES)
def test_table_scrolls_in_its_frame_and_not_the_page(
    chromium: Browser, site: str, code: str
) -> None:
    with opened(chromium, viewport=NARROW) as screen:
        load(screen, f"{site}/?lang={code}")
        page = screen.page
        wait_for_language(page, code)
        run_scenario(page)
        open_table(page)
        stand_at(page, SCENARIO, 390, site)
        assert_no_overflow(page, "open table")
        frame = page.evaluate(FRAME_OF_THE_TABLE)
        assert frame["scroll"] > frame["client"], frame
        assert frame["least"] == "460px", frame
        assert frame["styles"] == 0, frame
        screen.assert_quiet()


def test_table_is_opened_and_reached_with_the_keyboard_alone(chromium: Browser, site: str) -> None:
    summary = "document.activeElement.matches('#topology-details > summary')"
    frame = "document.activeElement.matches('#topology-details .table-scroll')"
    with opened(chromium, viewport=NARROW) as screen:
        load(screen, f"{site}/?lang=en")
        page = screen.page
        run_scenario(page)
        assert page.evaluate("document.activeElement.id") == "timeline-slider"
        assert_table_exists(page)
        page.keyboard.press("Tab")
        assert page.evaluate(summary) is True
        assert page.evaluate(IS_OPEN) is False
        page.keyboard.press("Enter")
        assert page.evaluate(IS_OPEN) is True
        page.keyboard.press("Tab")
        assert page.evaluate(frame) is True
        page.keyboard.press("ArrowRight")
        wait_for(page, "document.activeElement.scrollLeft > 0")
        page.keyboard.press("Shift+Tab")
        assert page.evaluate(summary) is True
        page.keyboard.press("Enter")
        assert page.evaluate(IS_OPEN) is False
        screen.assert_quiet()


def test_table_stays_open_or_closed_as_the_reader_left_it(chromium: Browser, site: str) -> None:
    german = sentences(site, "de")
    with opened(chromium) as screen:
        load(screen, f"{site}/?lang=en")
        page = screen.page
        run_scenario(page)
        open_table(page)
        for is_open in (True, False):
            if not is_open:
                page.click("#topology-details > summary")
            stand_at(page, SCENARIO, 120, site)
            assert page.evaluate(IS_OPEN) is is_open, "slider"
            assert len(page.evaluate(COMPONENTS)) == 16

            page.select_option("#language-select", "de")
            wait_for_language(page, "de")
            assert page.evaluate(IS_OPEN) is is_open, "language"
            rows = {row["id"]: row["state"] for row in page.evaluate(COMPONENTS)}
            assert rows["ups-a"] == german["code.battery_backed"], rows

            run_scenario(page, OTHER_SCENARIO)
            assert page.evaluate(IS_OPEN) is is_open, "scenario"
            assert len(page.evaluate(COMPONENTS)) == 6

            page.select_option("#language-select", "en")
            wait_for_language(page, "en")
            run_scenario(page)
        screen.assert_quiet()


def test_table_is_in_no_live_region(chromium: Browser, site: str) -> None:
    """A move of the timeline must not make a screen reader read every row."""
    regions = "[aria-live], [role='status'], [role='alert'], [role='log'], output"
    with opened(chromium) as screen:
        load(screen, f"{site}/?lang=en")
        page = screen.page
        run_scenario(page)
        open_table(page)
        around = f'document.querySelector("#topology-table").closest("{regions}") === null'
        assert page.evaluate(around) is True
        assert page.locator("#topology-details").locator(regions).count() == 0
        screen.assert_quiet()


def test_table_is_of_the_design_that_the_result_names(
    chromium: Browser, site: str, english: dict[str, str]
) -> None:
    """The snapshot hash of a result finds its design, and not the scenario that was asked for."""
    with opened(chromium) as screen:
        load(screen, f"{site}/?lang=en")
        page = screen.page
        answer_with(page, RUNS, run_of_the_scenario(site, OTHER_SCENARIO).json())
        run_scenario(page, SCENARIO)
        open_table(page)
        stand_at(page, OTHER_SCENARIO, 120, site)
        assert page.evaluate(COMPONENTS) == expected_rows(OTHER_SCENARIO, 120, english)
        screen.assert_quiet()


# Ways in which the page has no design for a result.
WITHOUT_A_DESIGN = ["no designs", "a list of designs", "other designs", "a made-up hash"]


@pytest.mark.parametrize("fault", WITHOUT_A_DESIGN)
def test_result_without_its_design_has_no_table_and_keeps_its_numbers(
    chromium: Browser, site: str, fault: str
) -> None:
    catalog = httpx.get(f"{site}/api/v1/reference-scenarios", timeout=10).json()
    result = run_of_the_scenario(site).json()
    if fault == "no designs":
        del catalog["designs"]
    elif fault == "a list of designs":
        catalog["designs"] = list(catalog["designs"].values())
    elif fault == "other designs":
        del catalog["designs"][result["snapshot_hash"]]
    else:
        # Every object of JavaScript has a member with this name.
        result["snapshot_hash"] = "constructor"
    with opened(chromium) as screen:
        page = screen.page
        answer_with(page, CATALOG, catalog)
        answer_with(page, RUNS, result)
        load(screen, f"{site}/?lang=en")
        run_scenario(page)
        assert_table_exists(page)
        assert page.is_hidden("#topology-details")
        assert page.evaluate(COMPONENTS) == []
        stand_at(page, SCENARIO, 390, site)
        assert page.is_hidden("#topology-details")
        assert page.locator("#metric-served").inner_text() == "252.44 kWh"
        assert page.locator("#unserved-now").inner_text() == "1,600 kW"
        assert len(page.evaluate(BOXES)) == 5
        assert page.is_visible("#evidence-body")

        # With an answer that has the design, a new run has its table.
        page.unroute(CATALOG)
        page.unroute(RUNS)
        page.click("#refresh-button")
        wait_for(page, "document.querySelector('#refresh-button').disabled === false")
        run_scenario(page)
        assert page.is_visible("#topology-details")
        assert len(page.evaluate(COMPONENTS)) == 16
        screen.assert_quiet()


def test_failed_refresh_of_the_catalog_leaves_the_table(
    chromium: Browser, site: str, english: dict[str, str]
) -> None:
    with opened(chromium) as screen:
        load(screen, f"{site}/?lang=en")
        page = screen.page
        run_scenario(page)
        open_table(page)
        answer_with(page, CATALOG, {}, status=503)
        page.click("#refresh-button")
        page.wait_for_selector("#status-panel.status-error")
        stand_at(page, SCENARIO, 120, site)
        assert page.evaluate(COMPONENTS) == expected_rows(SCENARIO, 120, english)
        assert page.is_visible("#topology-table")
        assert_only_the_failed_request_is_reported(screen)


@pytest.mark.parametrize("code", CODES)
def test_picture_of_the_open_table_is_taken_for_a_person_to_look_at(
    chromium: Browser, site: str, code: str, tmp_path: Path
) -> None:
    """The panel of the drawing with the table open, at a step with five of the state words."""
    folder = Path(SCREENSHOTS) if SCREENSHOTS else tmp_path
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"table-{code}-1280.png"
    with opened(chromium, viewport=WIDE) as screen:
        screen.page.emulate_media(reduced_motion="reduce")
        load(screen, f"{site}/?lang={code}")
        page = screen.page
        wait_for_language(page, code)
        run_scenario(page)
        open_table(page)
        stand_at(page, SCENARIO, 390, site)
        ready_for_a_picture(page)
        # A picture of an element that is higher than the window draws the hidden skip link over
        # it. So this is a part of the picture of the full page.
        panel = page.locator(".topology-panel").bounding_box()
        assert panel is not None
        page.screenshot(path=str(target), full_page=True, clip=panel)
        assert target.stat().st_size > 10_000
        screen.assert_quiet()
