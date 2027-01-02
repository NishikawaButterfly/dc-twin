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
    # The page does not read the designs, so their strings are not text that it may show.
    del catalog["designs"]
    found = strings_of(catalog)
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
