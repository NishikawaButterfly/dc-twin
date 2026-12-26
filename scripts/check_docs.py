"""Check the hashes, links and paths in the Markdown documents.

docs/user-guide/fixtures/manifest.json lists runs: the snapshot and the scenario of each one, and
hashes that it gives. This script repeats them. A document can quote those hashes, whole or cut
short with an ellipsis, and another one only when docs/hash-allowlist.json gives the reason. A
relative link has to lead to a file or a directory of the repository, and to a heading when it
names one. A path cannot start at a drive, /home/ or /Users/, because it is then a path on
somebody's computer.
"""

from __future__ import annotations

import posixpath
import re
import sys
from collections import Counter
from collections.abc import Collection, Iterator, Mapping
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

from dc_twin.canonical import load_path_strict
from dc_twin.engine import simulate
from dc_twin.errors import DCTwinError
from dc_twin.validation import parse_scenario, parse_snapshot

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = "docs/user-guide/fixtures"
MANIFEST = f"{FIXTURES}/manifest.json"
ALLOWLIST = "docs/hash-allowlist.json"
REBASE = "uv run python scripts/rebase_doc_hashes.py"
# What builds and tests leave in a checkout, besides hidden directories such as .venv. The only
# hidden one that holds documents of the repository is .github.
GENERATED = frozenset(
    {"build", "dist", "htmlcov", "node_modules", "playwright-report", "results", "test-results"}
)
# The hashes that the manifest has of each run that completes, besides any other that it names.
RESULT_HASHES = ("run_id", "snapshot_hash", "scenario_hash", "computation_hash")
HASH_LENGTH = 64
# Git shortens a commit to seven digits, and 432e9 is a number.
SHORTEST_HASH = 8
# A UUID, or else a word that can be a hash: hexadecimal digits that are not the decimals of a
# number, perhaps after run-, and when they are cut short an ellipsis and perhaps the last ones.
# No hash has a letter after f, but a mistyped or a made-up one can. So a word of digits and any
# letters counts too, after run- or when it is at least as long as a hash.
WORD = re.compile(
    r"\b[0-9A-Fa-f]{8}(?:-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}\b"
    r"|(?<![0-9A-Za-z])(?<!\d\.)(?P<start>(?:run-)?[0-9A-Fa-f]{6,}"
    r"|run-(?=[A-Za-z]*\d)[0-9A-Za-z]{6,}|(?=[A-Za-z]*\d)[0-9A-Za-z]{64,})"
    r"(?:(?P<cut>…|\.{3})(?P<end>[0-9A-Fa-f]*))?(?![0-9A-Za-z])"
)
FENCED_CODE = re.compile(
    r"^ *(?P<fence>`{3,}|~{3,})[^\n]*\n.*?(?:^ *(?P=fence)[`~]*[ \t]*$|\Z)",
    re.MULTILINE | re.DOTALL,
)
CODE_SPAN = re.compile(
    r"(?<!`)(?P<ticks>`+)(?!`)(?:(?!\n[ \t]*\n).)+?(?<!`)(?P=ticks)(?!`)", re.DOTALL
)
LINK = re.compile(
    r"\]\(\s*(?:<(?P<angled>[^<>\n]+)>|(?P<inline>(?:[^\s()<>]|\([^\s()<>]*\))+))"
    r"|^ {0,3}\[(?!\^)[^\]\n]+\]:\s*<?(?P<defined>[^\s<>]+)"
    r"|\s(?:href|src)=[\"'](?P<html>[^\"']+)[\"']",
    re.MULTILINE,
)
HEADING = re.compile(r"^ {0,3}#{1,6}[ \t]+(.+?)(?:[ \t]+#+)?[ \t]*$", re.MULTILINE)
# A path from a drive, or from /home/ or /Users/, which other shells put after /c or /mnt/c. In an
# address or a relative path, /home/ comes after other characters.
ABSOLUTE_PATH = re.compile(
    r"(?:(?<![0-9A-Za-z])[A-Za-z]:[\\/]|(?<![\w.~])(?:/mnt)?(?:/[A-Za-z])?/(?:home|Users)/)"
    r"[^\s\"'`<>|;,)]*"
)


def committed_paths() -> set[str]:
    """The files and directories of the repository, without those that builds and tests leave."""
    paths = {"."}
    for directory, names, files in ROOT.walk():
        names[:] = [
            name
            for name in names
            if name == ".github" or not (name.startswith(".") or name in GENERATED)
        ]
        paths.update((directory / name).relative_to(ROOT).as_posix() for name in (*names, *files))
    return paths


def documents(paths: Collection[str]) -> list[str]:
    return sorted(path for path in paths if path.endswith(".md"))


def hashes_of(run: Mapping[str, Any]) -> tuple[dict[str, str], DCTwinError | None]:
    """Repeat a run, and return the hashes in its result and what stopped it.

    Each hash has the name of its place there, such as run_id or timeline.0.state_hash. A run that
    stops has the hashes of its inputs only.
    """
    hashes = {}
    try:
        snapshot = parse_snapshot(load_path_strict(ROOT / run["snapshot"]))
        hashes["snapshot_hash"] = snapshot.source_hash
        scenario = parse_scenario(load_path_strict(ROOT / run["scenario"]), snapshot)
        hashes["scenario_hash"] = scenario.source_hash
        result = simulate(snapshot, scenario)
    except DCTwinError as error:
        return hashes, error
    hashes = {name: result[name] for name in RESULT_HASHES}
    for part, items in result.items():
        for number, item in enumerate(items if isinstance(items, list) else ()):
            hashes |= {
                f"{part}.{number}.{name}": value
                for name, value in item.items()
                if name.endswith("_hash")
            }
    return hashes, None


def repeat(runs: Mapping[str, Mapping[str, Any]]) -> tuple[dict[str, dict[str, str]], list[str]]:
    """Return the hashes of each run, and a line for each run that is not as the manifest says.

    The manifest gives the error_code of a run that has to stop.
    """
    hashes = {}
    failures = []
    for name, run in runs.items():
        given, error = hashes_of(run)
        expected = run.get("error_code")
        if error and error.code != expected:
            failures.append(f"{MANIFEST}: run {name} stops with {error.code}: {error.message}")
        elif expected and not error:
            failures.append(f"{MANIFEST}: run {name} does not stop with {expected}.")
        else:
            hashes[name] = given
            missing = [key for key in run.get("hashes", {}) if key not in given]
            failures.extend(f"{MANIFEST}: run {name} has no {key}." for key in missing)
    return hashes, failures


def listed(run: Mapping[str, Any], given: Mapping[str, str]) -> dict[str, str]:
    """The hashes that the manifest has of a run, among all those that the run gives."""
    names = {*RESULT_HASHES, *run.get("hashes", {})}
    return {name: value for name, value in given.items() if name in names}


def is_quote(word: re.Match[str]) -> bool:
    """Whether a word quotes a hash or a run ID, and is not a UUID, a number or a plain word."""
    start = word["start"]
    if start is None:
        return False
    if word["cut"] or len(start) == HASH_LENGTH:
        return True
    return len(start) >= SHORTEST_HASH and not start.isdecimal() and not start.isalpha()


def quotes(text: str) -> list[re.Match[str]]:
    return list(filter(is_quote, WORD.finditer(text)))


def stands_for(word: re.Match[str], value: str) -> bool:
    """Whether a word is a hash or a run ID, or the same one cut short."""
    if word["cut"]:
        return value.startswith(word["start"]) and value.endswith(word["end"])
    return value == word["start"]


def line_of(match: re.Match[str]) -> int:
    return match.string.count("\n", 0, match.start()) + 1


def without(code: re.Pattern[str], text: str) -> str:
    """Take code out of a text, and leave its line breaks."""
    return code.sub(lambda found: "\n" * found[0].count("\n"), text)


def relative_links(text: str) -> Iterator[tuple[int, str]]:
    """The line and the target of each link that is not an address."""
    for link in LINK.finditer(without(CODE_SPAN, without(FENCED_CODE, text))):
        target = next(filter(None, link.groups()))
        if not urlsplit(target).scheme:
            yield line_of(link), target


def anchors(document: str) -> set[str]:
    """The names that GitHub gives to the headings of a document, to link to them."""
    text = without(FENCED_CODE, (ROOT / document).read_text(encoding="utf-8"))
    names: Counter[str] = Counter()
    found = set()
    for heading in HEADING.findall(text):
        words = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", heading)
        name = re.sub(r"[^\w\- ]", "", words.lower()).replace(" ", "-")
        found.add(f"{name}-{names[name]}" if names[name] else name)
        names[name] += 1
    return found


def leads_nowhere(document: str, target: str, paths: Collection[str]) -> bool:
    """Whether a relative link leads to no file, or to no heading of a document.

    Upper and lower case count in a path, as they do on GitHub.
    """
    parts = urlsplit(target)
    path = document
    if parts.path:
        folder = posixpath.dirname(document)
        path = posixpath.normpath(posixpath.join(folder, unquote(parts.path)))
    if path not in paths:
        return True
    anchor = parts.fragment
    return bool(anchor) and path.endswith(".md") and anchor not in anchors(path)


def not_listed(word: re.Match[str], hashes: Mapping[str, Mapping[str, str]]) -> str:
    """Say that no run gives a hash, or which name for it the manifest lacks."""
    for run, given in hashes.items():
        for name, value in given.items():
            if stands_for(word, value):
                return f"run {run} gives {word[0]} as {name}, which {MANIFEST} does not name."
    return f"no run of {MANIFEST} gives {word[0]}."


def check_document(
    document: str,
    paths: Collection[str],
    known: Collection[str],
    allowed: Collection[str],
    hashes: Mapping[str, Mapping[str, str]],
) -> tuple[list[str], Counter[str]]:
    """Return a line for each thing that is wrong in a document, and count what it quotes."""
    text = (ROOT / document).read_text(encoding="utf-8")
    counts: Counter[str] = Counter()
    found: list[tuple[int, str]] = []
    for word in quotes(text):
        if word[0] in allowed:
            counts["allowed"] += 1
        elif any(stands_for(word, value) for value in known):
            counts["known"] += 1
        else:
            found.append((line_of(word), not_listed(word, hashes)))
    for line, target in relative_links(text):
        counts["links"] += 1
        if leads_nowhere(document, target, paths):
            found.append((line, f"the link {target} leads nowhere."))
    found.extend(
        (line_of(path), f"{path[0]} is an absolute path.") for path in ABSOLUTE_PATH.finditer(text)
    )
    return [f"{document}:{line}: {what}" for line, what in dict.fromkeys(sorted(found))], counts


def check_allowlist(
    allowlist: Mapping[str, Mapping[str, str]], names: Collection[str]
) -> Iterator[str]:
    """Give a line for each hash that has no reason, and for each one that is not quoted."""
    for document, reasons in allowlist.items():
        text = (ROOT / document).read_text(encoding="utf-8") if document in names else ""
        quoted = {word[0] for word in quotes(text)}
        for value, reason in reasons.items():
            if value not in quoted:
                yield f"{ALLOWLIST}: {document} does not quote {value}."
            if not reason.strip():
                yield f"{ALLOWLIST}: {value} has no reason in {document}."


def main() -> int:
    paths = committed_paths()
    names = documents(paths)
    runs = load_path_strict(ROOT / MANIFEST)["runs"]
    allowlist = load_path_strict(ROOT / ALLOWLIST)
    hashes, failures = repeat(runs)
    known = set()
    moved = []
    for name, given in hashes.items():
        recorded = runs[name].get("hashes", {})
        for key, value in listed(runs[name], given).items():
            known.add(value)
            if value != recorded.get(key):
                old = f"not {recorded[key]}" if recorded.get(key) else "and the manifest has none"
                moved.append(f"{MANIFEST}: run {name} gives {key} {value}, {old}.")
    failures.extend(moved)
    used = {run[role] for run in runs.values() for role in ("snapshot", "scenario")}
    failures.extend(
        f"{path} is in no run of {MANIFEST}."
        for path in sorted(paths)
        if path.startswith(f"{FIXTURES}/") and path != MANIFEST and path not in used
    )
    failures.extend(check_allowlist(allowlist, names))
    counts: Counter[str] = Counter()
    for document in names:
        allowed = allowlist.get(document, {})
        found, quoted = check_document(document, paths, known, allowed, hashes)
        failures.extend(found)
        counts += quoted
    if failures:
        sys.stderr.write("Documentation checks failed:\n- " + "\n- ".join(failures) + "\n")
        if moved:
            sys.stderr.write(f"If the runs changed on purpose, write their hashes with: {REBASE}\n")
        return 1
    sys.stdout.write(
        f"Repeated {len(runs)} runs and checked {len(names)} documents: {counts['known']} hashes "
        f"of those runs, {counts['allowed']} with a reason in {ALLOWLIST}, and {counts['links']} "
        "relative links.\n"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
