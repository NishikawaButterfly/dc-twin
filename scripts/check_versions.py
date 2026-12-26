"""Check that what states a version of dc-twin states the one in src/dc_twin/version.py.

That file sets the version of the package and the version of the engine. This script reads the
package's in dc_twin.__version__, the metadata of the installed package and of the wheels it is
given, `dc-twin --version`, the API's OpenAPI document, the committed one, README.md and docs/. It
reads the engine's in dc_twin.ENGINE_VERSION, `dc-twin --version`, the API's health and catalog
answers, the result of a run, README.md, docs/API.md and docs/user-guide/. It also checks that the
two fit the releases in CHANGELOG.md.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import dataclasses
import io
import json
import re
import runpy
import sys
import zipfile
from collections.abc import Collection, Iterable, Iterator, MutableMapping, Sequence
from email import message_from_bytes
from importlib import metadata
from itertools import chain
from pathlib import Path
from typing import Any, NamedTuple

import dc_twin
from dc_twin.api import app
from dc_twin.cli import main as run_command
from dc_twin.reference import ReferenceCatalog
from dc_twin.storage import MemoryRunStore

ROOT = Path(__file__).resolve().parents[1]
SOURCE = "src/dc_twin/version.py"
CONTRACT = "contracts/openapi/v1/openapi.json"
COMMAND = "dc-twin --version"
API_DOCUMENT = "/api/v1/openapi.json"
API_ENGINE = ("/health/live", "/health/ready", "/api/v1/reference-scenarios")
# What describes the current engine. Any other document can speak of an earlier one, such as the
# engine that wrote a result kept to compare with.
CURRENT_ENGINE = ("README.md", "docs/API.md", "docs/user-guide/")
# Each of these has to state a version, so that none passes because the check found none in it.
REQUIRED = (
    (COMMAND, "package"),
    (COMMAND, "engine"),
    ("docs/API.md", "engine"),
    ("docs/user-guide/01-introduction.md", "engine"),
)
# The string of an "engine_version" field, whatever it is, or a version number and the words
# before it, which say whose it is. Between those there may be quotes, a colon, spaces or a line
# break, as in "engine version `1.0.0`".
STATED = re.compile(
    r'"engine_version"\s*:\s*"(?P<field>[^"]*)"'
    r"|\b(?P<whose>engine(?:(?:_|[^\w.-]+)version)?|dc-twin|version)"
    r"[^\w.-]+v?(?P<version>\d+\.\d+\.\d+(?:[.+-]?[0-9A-Za-z]+)*)",
    re.IGNORECASE,
)
RELEASE = re.compile(r"^## \[(\d+\.\d+\.\d+)\] - ", re.MULTILINE)


class Statement(NamedTuple):
    place: str
    whose: str
    version: str


def source_versions() -> dict[str, str]:
    """Read the versions from the file, not from the dc_twin that Python imports.

    Unless that is an editable install, it can be older than the file.
    """
    source = runpy.run_path(str(ROOT / SOURCE))
    return {"package": source["__version__"], "engine": source["ENGINE_VERSION"]}


def stated_in(text: str, releases: Collection[str]) -> Iterator[tuple[int, str, str]]:
    """Find the versions of the package and of the engine in a text, and their lines.

    After "version" alone, a number can be the version of a contract or of other software. There
    it counts when it is a release in CHANGELOG.md or a .dev version.
    """
    for match in STATED.finditer(text):
        group = "version" if match["field"] is None else "field"
        whose, version = (match["whose"] or "engine").lower(), match[group]
        if whose == "version" and version not in releases and ".dev" not in version:
            continue
        line = text.count("\n", 0, match.start(group)) + 1
        yield line, "engine" if whose.startswith("engine") else "package", version


def wheels_at(pattern: str) -> list[Path]:
    """Find the wheels that an argument names. PowerShell and cmd.exe leave a pattern as it is."""
    path = Path(pattern)
    wheels = sorted(path.parent.glob(path.name))
    if not wheels:
        raise argparse.ArgumentTypeError(f"no file at {pattern}")
    return wheels


def wheel_version(wheel: Path) -> str:
    with zipfile.ZipFile(wheel) as archive:
        name = next(name for name in archive.namelist() if name.endswith(".dist-info/METADATA"))
        return str(message_from_bytes(archive.read(name))["Version"])


def command_output() -> str:
    output = io.StringIO()
    with contextlib.redirect_stdout(output), contextlib.suppress(SystemExit):
        run_command(["--version"])
    return output.getvalue()


async def get(path: str) -> Any:
    """Ask the API for a path in process, without a server or an HTTP client."""
    body = bytearray()

    async def receive() -> dict[str, str]:
        return {"type": "http.disconnect"}

    async def send(message: MutableMapping[str, Any]) -> None:
        body.extend(message.get("body", b""))

    scope = {"type": "http", "method": "GET", "path": path, "query_string": b"", "headers": []}
    await app(scope, receive, send)
    return json.loads(body)


async def api_answers(paths: Iterable[str]) -> dict[str, Any]:
    async with app.router.lifespan_context(app):
        # Not the database that DC_TWIN_DATABASE_URL may name.
        app.state.store = MemoryRunStore()
        return {path: await get(path) for path in paths}


def short_result() -> dict[str, Any]:
    """Run the first second of a bundled scenario, without its events."""
    catalog = ReferenceCatalog.load()
    scenario = next(iter(catalog.scenarios.values())).scenario
    first_second = dataclasses.replace(scenario, horizon_ms=1_000, events=())
    return dc_twin.simulate(catalog.snapshot_for(scenario).snapshot, first_second)


def statements(wheels: Iterable[Path], releases: Collection[str]) -> Iterator[Statement]:
    yield Statement("dc_twin.__version__", "package", dc_twin.__version__)
    yield Statement("dc_twin.ENGINE_VERSION", "engine", dc_twin.ENGINE_VERSION)
    yield Statement("the installed package", "package", metadata.version("dc-twin"))
    for wheel in wheels:
        yield Statement(wheel.name, "package", wheel_version(wheel))
    for _line, whose, version in stated_in(command_output(), releases):
        yield Statement(COMMAND, whose, version)
    answers = asyncio.run(api_answers((API_DOCUMENT, *API_ENGINE)))
    yield Statement(f"GET {API_DOCUMENT}", "package", answers[API_DOCUMENT]["info"]["version"])
    for path in API_ENGINE:
        yield Statement(f"GET {path}", "engine", str(answers[path].get("engine_version")))
    yield Statement("the result of a run", "engine", short_result()["engine_version"])
    contract = json.loads((ROOT / CONTRACT).read_text(encoding="utf-8"))
    yield Statement(CONTRACT, "package", contract["info"]["version"])
    for document in (ROOT / "README.md", *sorted((ROOT / "docs").rglob("*.md"))):
        name = document.relative_to(ROOT).as_posix()
        for line, whose, version in stated_in(document.read_text(encoding="utf-8"), releases):
            if whose == "package" or name.startswith(CURRENT_ENGINE):
                yield Statement(f"{name}:{line}", whose, version)


def release_failures(
    changelog: str, releases: Sequence[str], package: str, engine: str
) -> Iterator[str]:
    """Say how the two versions do not fit CHANGELOG.md, which lists the latest release first.

    With an entry under [Unreleased], the package has a .dev version of a release that can come
    next. With none, it has the version of the latest release, and a released engine. A later
    build has that version too while no change has an entry, and this does not tell them apart.
    """
    latest = releases[0]
    major, minor, patch = map(int, latest.split("."))
    following = (f"{major}.{minor}.{patch + 1}", f"{major}.{minor + 1}.0", f"{major + 1}.0.0")
    section = changelog.partition("\n## [Unreleased]\n")[2].partition("\n## ")[0]
    unreleased = "\n- " in section
    base, development, number = package.partition(".dev")
    if development:
        if base not in following or not number.isdecimal():
            yield (
                f"{package} cannot follow {latest}, the latest release in CHANGELOG.md. "
                f"A .dev version of {' or '.join(following)} can."
            )
        if not unreleased:
            yield f"{package} is a .dev version, but [Unreleased] in CHANGELOG.md is empty."
    else:
        if package != latest:
            yield f"{package} is not the latest release in CHANGELOG.md, {latest}."
        if unreleased:
            yield f"{package} is a release, but [Unreleased] in CHANGELOG.md is not empty."
        if "-dev" in engine:
            yield f"{package} is a release, but its engine, {engine}, is not."


def main() -> int:
    parser = argparse.ArgumentParser(
        description=f"Compare what states a version of dc-twin with {SOURCE}."
    )
    parser.add_argument("wheels", nargs="*", type=wheels_at, help="built wheels to check as well")
    wheels = chain.from_iterable(parser.parse_args().wheels)
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    releases = RELEASE.findall(changelog)
    stated = list(statements(wheels, releases))
    expected = source_versions()
    failures = [
        f"{place} states {whose} version {version}, not {expected[whose]}."
        for place, whose, version in stated
        if version != expected[whose]
    ]
    found = {(place.partition(":")[0], whose) for place, whose, _version in stated}
    failures.extend(
        f"{place} states no {whose} version."
        for place, whose in REQUIRED
        if (place, whose) not in found
    )
    failures.extend(release_failures(changelog, releases, **expected))
    if failures:
        sys.stderr.write("Version checks failed:\n- " + "\n- ".join(failures) + "\n")
        return 1
    for place, whose, version in stated:
        sys.stdout.write(f"{place}: {whose} {version}\n")
    sys.stdout.write(f"These {len(stated)} statements match {SOURCE}.\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
