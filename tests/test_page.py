"""The files of the page: where its sentences are, and how the language files are served."""

from __future__ import annotations

import importlib.util
import json
import re
import unittest
from html.parser import HTMLParser
from typing import Any

from tests.helpers import ROOT

HAS_API = importlib.util.find_spec("fastapi") is not None

if HAS_API:
    from fastapi.testclient import TestClient

    from dc_twin.api import app

WEB = ROOT / "web"
LOCALES = WEB / "locales"
POLICY = (
    "default-src 'self'; connect-src 'self'; img-src 'self' data:; style-src 'self'; "
    "script-src 'self'; object-src 'none'; base-uri 'self'; form-action 'none'"
)
# What the page writes without a language file: the marks of the brand and of the drawings,
# and the name of the product in the title, which the script replaces.
MARKS = {"DT", "A", "B", "i", "dc-twin"}
# The attributes that a reader sees or hears.
SPOKEN = ("title", "aria-label", "aria-description", "aria-valuetext", "alt", "placeholder")
PLACEHOLDER = re.compile(r"\{[A-Za-z][A-Za-z0-9]*\}")
# The ways of a script to write markup into the page. A sentence is written as text.
# A comment, or a string or template literal, of a script.
LITERAL_OR_COMMENT = re.compile(
    r"""//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'|`(?:\\.|[^`\\])*`""",
    re.DOTALL,
)
FILLED = re.compile(r"\$\{[^}]*\}")
WORD = re.compile(r"[^\W\d_]+[.,;:!?]?")
# Literals of two words or more that are not entries of a language file, each with its reason.
SENTENCES_OF_THE_SCRIPT = {
    # Shown when the English file itself cannot be read, so no entry can say it.
    "The text of the page could not be loaded. Reload the page.",
}
MARKUP_WRITERS = ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "DOMParser")
# The entries that the script names by a code or an identifier of the data.
BY_CODE = (
    "scenario.",
    "code.",
    "catalog.redundancy.",
    "topology.badge.",
    "comparison.milestone.",
    "evidence.category.",
    "evidence.status.",
    "evidence.message.",
)


def english() -> dict[str, str]:
    values = json.loads((LOCALES / "en.json").read_text(encoding="utf-8"))
    assert isinstance(values, dict)
    return values


class Markup(HTMLParser):
    """The texts of a document, its spoken attributes and the entries that it asks for."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.texts: list[str] = []
        self.spoken: list[tuple[str, str, str]] = []
        self.keys: list[str] = []
        self.scripts: list[dict[str, str | None]] = []
        self.skipped = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        if tag in ("script", "style"):
            self.skipped += 1
        if tag == "script":
            self.scripts.append(values)
        for name in SPOKEN:
            if values.get(name):
                self.spoken.append((tag, name, str(values[name])))
        if tag == "meta" and values.get("name") == "description" and values.get("content"):
            self.spoken.append((tag, "content", str(values["content"])))
        if values.get("data-i18n"):
            self.keys.append(str(values["data-i18n"]))
        for pair in (values.get("data-i18n-attr") or "").split():
            self.keys.append(pair.split(":", 1)[1])

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style"):
            self.skipped -= 1

    def handle_data(self, data: str) -> None:
        if not self.skipped and data.strip():
            self.texts.append(" ".join(data.split()))


def markup() -> Markup:
    parser = Markup()
    parser.feed((WEB / "index.html").read_text(encoding="utf-8"))
    return parser


def enums(value: Any, names: tuple[str, ...]) -> set[str]:
    """The values that a JSON Schema allows for the properties with these names."""
    found: set[str] = set()
    if isinstance(value, dict):
        for name, item in value.items():
            if name in names and isinstance(item, dict):
                found |= set(item.get("enum", []))
            found |= enums(item, names)
    elif isinstance(value, list):
        for item in value:
            found |= enums(item, names)
    return found


class PageSentenceTests(unittest.TestCase):
    def test_english_file_is_a_flat_list_of_sentences(self) -> None:
        values = english()
        self.assertGreater(len(values), 100)
        for key, value in values.items():
            self.assertIsInstance(value, str, key)
            self.assertTrue(value.strip(), key)

    def test_page_holds_no_sentence_of_its_own(self) -> None:
        page = markup()
        words = [
            (text, token)
            for text in page.texts
            for token in text.split()
            if any(character.isalpha() for character in token) and token not in MARKS
        ]
        self.assertEqual(words, [])
        self.assertEqual(page.spoken, [])

    def test_no_english_sentence_is_written_in_the_page_or_in_its_scripts(self) -> None:
        sources = {
            name: " ".join((WEB / name).read_text(encoding="utf-8").split())
            for name in ("index.html", "app.js", "i18n.js", "study-end.js", "topology.js")
        }
        written = []
        for key, value in english().items():
            for part in PLACEHOLDER.split(value):
                sentence = part.strip(" .,;:·")
                if len(sentence.split()) < 3:
                    continue
                written += [(name, key) for name, text in sources.items() if sentence in text]
        self.assertEqual(written, [])

    def test_scripts_hold_no_sentence_but_the_listed_one(self) -> None:
        found = []
        for name in ("app.js", "i18n.js", "study-end.js", "topology.js"):
            script = (WEB / name).read_text(encoding="utf-8")
            for token in LITERAL_OR_COMMENT.findall(script):
                if token.startswith(("//", "/*")):
                    continue
                text = FILLED.sub("", token[1:-1])
                words = [word for word in text.split(" ") if WORD.fullmatch(word)]
                if len(words) >= 2 and text not in SENTENCES_OF_THE_SCRIPT:
                    found.append((name, text))
        self.assertEqual(found, [])

    def test_search_for_sentences_in_a_script_finds_one(self) -> None:
        script = 'const a = "is-open"; // Two words here\nfail(`No answer from ${host} yet`);'
        literals = [
            token
            for token in LITERAL_OR_COMMENT.findall(script)
            if not token.startswith(("//", "/*"))
        ]
        self.assertEqual(literals, ['"is-open"', "`No answer from ${host} yet`"])
        words = [
            word for word in FILLED.sub("", literals[1][1:-1]).split(" ") if WORD.fullmatch(word)
        ]
        self.assertEqual(words, ["No", "answer", "from", "yet"])

    def test_scripts_write_text_and_never_markup(self) -> None:
        for name in ("app.js", "i18n.js", "study-end.js", "topology.js"):
            script = (WEB / name).read_text(encoding="utf-8")
            for writer in MARKUP_WRITERS:
                with self.subTest(script=name, writer=writer):
                    self.assertNotIn(writer, script)

    def test_styles_load_no_font_and_name_fonts_of_the_system_for_each_script(self) -> None:
        styles = (WEB / "styles.css").read_text(encoding="utf-8")
        for loader in ("@font-face", "@import", "url("):
            with self.subTest(loader=loader):
                self.assertNotIn(loader, styles)
        for code in ("ar", "hi", "th", "zh-Hans", "ja"):
            with self.subTest(language=code):
                rules = re.findall(rf":root:lang\({code}\) \{{([^}}]*)\}}", styles)
                self.assertEqual(len(rules), 1)
                self.assertIn("--font-sans:", rules[0])

    def test_japanese_and_chinese_each_name_fonts_of_their_own_letter_shapes(self) -> None:
        # The two languages share many characters and draw them in different shapes. A font of
        # one language in the list of the other would draw its page in the wrong shapes.
        styles = (WEB / "styles.css").read_text(encoding="utf-8")
        own = {
            "ja": ("Hiragino Sans", "Yu Gothic UI", "Meiryo", "Noto Sans CJK JP", "Noto Sans JP"),
            "zh-Hans": ("PingFang SC", "Microsoft YaHei", "Noto Sans CJK SC", "Noto Sans SC"),
        }
        for code, other in (("ja", "zh-Hans"), ("zh-Hans", "ja")):
            with self.subTest(language=code):
                lists = re.findall(
                    rf":root:lang\({code}\) \{{[^}}]*?--font-sans:([^;}}]*);", styles
                )
                self.assertEqual(len(lists), 1)
                fonts = [font.strip().strip('"') for font in lists[0].split(",")]
                for font in own[code]:
                    self.assertIn(font, fonts)
                for font in own[other]:
                    self.assertNotIn(font, fonts)
                self.assertEqual(fonts[-1], "sans-serif")
                if code != "ja":
                    continue
                # The font of a system in Chinese holds the characters of Japanese and draws
                # them in Chinese shapes. The Japanese fonts stand before it, so that it is
                # never reached.
                for system in ("ui-sans-serif", "system-ui", "-apple-system", "BlinkMacSystemFont"):
                    if system in fonts:
                        for font in own[code]:
                            self.assertLess(fonts.index(font), fonts.index(system), system)

    def test_check_of_the_built_package_asks_for_the_file_of_each_language(self) -> None:
        # A language left out of the check would be served from the checkout and never looked
        # for in the package.
        logic = (WEB / "i18n.js").read_text(encoding="utf-8")
        check = (ROOT / ".github" / "try-package.sh").read_text(encoding="utf-8")
        loops = re.findall(r"^for code in ([^;\n]*); do$", check, flags=re.MULTILINE)
        self.assertEqual(len(loops), 1)
        self.assertEqual(loops[0].split(), re.findall(r'\{ code: "([A-Za-z-]+)"', logic))

    def test_each_script_is_named_where_the_scripts_are_checked_one_by_one(self) -> None:
        names = sorted(path.name for path in WEB.glob("*.js"))
        self.assertIn("app.js", names)
        for document in (".github/workflows/ci.yml", "CONTRIBUTING.md", "README.md"):
            text = (ROOT / document).read_text(encoding="utf-8")
            with self.subTest(document=document):
                self.assertEqual(sorted(re.findall(r"node --check web/(\S+)", text)), names)
        # app.js is the script that the page itself asks for.
        check = (ROOT / ".github" / "try-package.sh").read_text(encoding="utf-8")
        loops = re.findall(r"^for module in ([^;\n]*); do$", check, flags=re.MULTILINE)
        self.assertEqual(len(loops), 1)
        self.assertEqual(sorted([*loops[0].split(), "app.js"]), names)

    def test_rule_without_italics_names_each_script_that_has_none(self) -> None:
        styles = (WEB / "styles.css").read_text(encoding="utf-8")
        rules = re.findall(
            r":is\(([^{}]*)\) :is\(i, em, cite, dfn, var, address\) \{\s*font-style: normal;\s*\}",
            styles,
        )
        self.assertEqual(len(rules), 1)
        named = re.findall(r":lang\(([A-Za-z-]+)\)", rules[0])
        self.assertEqual(sorted(named), ["ar", "hi", "ja", "th", "zh-Hans"])

    def test_no_button_and_no_label_has_a_fixed_width(self) -> None:
        styles = re.sub(
            r"/\*.*?\*/", "", (WEB / "styles.css").read_text(encoding="utf-8"), flags=re.DOTALL
        )
        fixed = [
            (" ".join(selectors.split()), declaration.strip())
            for selectors, body in re.findall(r"([^{}]+)\{([^{}]*)\}", styles)
            if re.search(r"\b(button|label)\b", selectors)
            for declaration in body.split(";")
            if re.match(r"\s*width\s*:\s*[0-9.]+(px|rem|em|ch)\b", declaration)
        ]
        self.assertEqual(fixed, [])

    def test_each_entry_that_the_page_asks_for_is_in_the_english_file(self) -> None:
        values = english()
        known = {key.split("#")[0] for key in values}
        asked = set(markup().keys)
        # topology.js names the state words of a component, and app.js writes them.
        script = "\n".join(
            (WEB / name).read_text(encoding="utf-8") for name in ("app.js", "topology.js")
        )
        asked |= set(re.findall(r'"([a-z][a-z0-9_]*(?:\.[A-Za-z0-9_#-]+)+)"', script))
        asked -= {name for name in asked if name.endswith((".js", ".json", ".csv"))}
        self.assertEqual(sorted(asked - known), [])

    def test_each_entry_of_the_english_file_is_used(self) -> None:
        asked = set(markup().keys)
        script = (WEB / "app.js").read_text(encoding="utf-8")
        unused = [
            key
            for key in {name.split("#")[0] for name in english()}
            if key not in asked and f'"{key}"' not in script and not key.startswith(BY_CODE)
        ]
        self.assertEqual(sorted(unused), [])
        for prefix in BY_CODE:
            self.assertIn(f"`{prefix}${{", script, prefix)

    def test_codes_of_a_result_have_an_english_text(self) -> None:
        schema = json.loads(
            (ROOT / "contracts" / "result" / "v1" / "schema.json").read_text(encoding="utf-8")
        )
        codes = enums(
            schema, ("redundancy_state", "modeled_redundancy_state", "event_kind", "severity")
        )
        self.assertIn("battery_backed", codes)
        self.assertIn("ups_depleted", codes)
        self.assertIn("critical", codes)
        values = english()
        self.assertEqual(sorted(code for code in codes if f"code.{code}" not in values), [])

    def test_page_loads_its_script_as_a_module_from_its_own_origin(self) -> None:
        page = markup()
        self.assertEqual(page.scripts, [{"type": "module", "src": "./app.js"}])
        script = (WEB / "app.js").read_text(encoding="utf-8")
        for module in ("i18n.js", "study-end.js", "topology.js"):
            self.assertIn(f'from "./{module}";', script)
        self.assertIn(f'content="{POLICY}"', (WEB / "index.html").read_text(encoding="utf-8"))


@unittest.skipUnless(HAS_API, "FastAPI test dependencies are not installed")
class PageServingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.client_context = TestClient(app)
        self.client = self.client_context.__enter__()

    def tearDown(self) -> None:
        self.client_context.__exit__(None, None, None)

    def test_language_files_are_served_as_the_checkout_has_them(self) -> None:
        files = sorted(LOCALES.glob("*.json"))
        self.assertIn("en.json", [path.name for path in files])
        for path in files:
            with self.subTest(file=path.name):
                response = self.client.get(f"/locales/{path.name}")
                self.assertEqual(response.status_code, 200)
                self.assertIn("json", response.headers["content-type"])
                self.assertEqual(response.content, path.read_bytes())
                self.assertEqual(response.headers["x-content-type-options"], "nosniff")

    def test_language_file_that_the_page_does_not_have_is_not_found(self) -> None:
        response = self.client.get("/locales/xx.json")
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()["error_code"], "api.route_not_found")

    def test_each_module_of_the_page_is_served_as_a_script(self) -> None:
        for name in ("i18n.js", "study-end.js", "topology.js"):
            with self.subTest(script=name):
                response = self.client.get(f"/{name}")
                self.assertEqual(response.status_code, 200)
                self.assertIn("javascript", response.headers["content-type"])

    def test_content_security_policy_is_the_one_before_the_languages(self) -> None:
        for path in ("/", "/app.js", "/locales/en.json", "/api/v1/reference-scenarios"):
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(
                    response.headers["content-security-policy"],
                    f"{POLICY}; frame-ancestors 'none'",
                )

    def test_bundled_scenarios_are_named_as_the_catalog_names_them(self) -> None:
        values = english()
        scenarios = self.client.get("/api/v1/reference-scenarios").json()["scenarios"]
        for scenario in scenarios:
            with self.subTest(scenario=scenario["scenario_id"]):
                prefix = f"scenario.{scenario['scenario_id']}"
                self.assertEqual(values[f"{prefix}.name"], scenario["label"])
                self.assertEqual(values[f"{prefix}.description"], scenario["description"])
                self.assertIn(f"catalog.redundancy.{scenario['modeled_redundancy']}", values)
        named = {key.split(".")[1] for key in values if key.startswith("scenario.REF-")}
        self.assertEqual(named, {scenario["scenario_id"] for scenario in scenarios})

    def test_nothing_about_the_language_reaches_the_api(self) -> None:
        plain = self.client.get("/api/v1/reference-scenarios")
        asked = self.client.get(
            "/api/v1/reference-scenarios?lang=ar", headers={"Accept-Language": "ar"}
        )
        self.assertEqual(asked.json(), plain.json())
        self.assertNotIn("content-language", asked.headers)
        self.assertNotIn("vary", asked.headers)


if __name__ == "__main__":
    unittest.main()
