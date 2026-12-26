from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import re
import runpy
import shutil
import sys
import tempfile
import tomllib
import unittest
import zipfile
from collections.abc import Mapping, Sequence
from importlib import metadata
from pathlib import Path
from typing import Any
from unittest import mock

from dc_twin import ENGINE_VERSION, simulate
from dc_twin.canonical import load_path_strict
from dc_twin.cli import main
from dc_twin.validation import parse_scenario, parse_snapshot
from tests.helpers import ROOT

HAS_API = importlib.util.find_spec("fastapi") is not None

if HAS_API:
    from dc_twin.api import app

SOURCE = "src/dc_twin/version.py"
CHECK = Path("scripts", "check_versions.py")
CONTRACT = "contracts/openapi/v1/openapi.json"
API_REFERENCE = "docs/API.md"
GUIDE = "docs/user-guide/01-introduction.md"
LEGACY = "tests/fixtures/legacy"
# The versions of the made-up build that the tests of the check run it on, and one that is
# neither of them.
PACKAGE = "3.2.0.dev4"
ENGINE = "7.1.0-dev.2"
OTHER = "3.0.9"
# The names under which a build holds its versions, and whose version each one is.
BUILD = {
    "dc_twin.version.__version__": "package",
    "dc_twin.version.ENGINE_VERSION": "engine",
    "dc_twin.__version__": "package",
    "dc_twin.ENGINE_VERSION": "engine",
    "dc_twin.api.app.version": "package",
    "dc_twin.api.ENGINE_VERSION": "engine",
    "dc_twin.cli.__version__": "package",
    "dc_twin.cli.ENGINE_VERSION": "engine",
    "dc_twin.engine.ENGINE_VERSION": "engine",
}
UNRELEASED = "### Fixed\n\n- Made up.\n\n"
CHANGELOG = (
    f"# Changelog\n\n## [Unreleased]\n\n{UNRELEASED}"
    f"## [3.1.4] - 2026-01-31\n\n- Made up.\n\n## [{OTHER}] - 2026-01-01\n\n- Made up.\n"
)


def made_up_documents(package: str, engine: str) -> dict[str, str]:
    return {
        SOURCE: f'__version__ = "{package}"\nENGINE_VERSION = "{engine}"\n',
        "CHANGELOG.md": CHANGELOG,
        "README.md": "# Made up\n",
        CONTRACT: json.dumps({"info": {"version": package}}),
        API_REFERENCE: f'```json\n{{"status":"live","engine_version":"{engine}"}}\n```\n',
        GUIDE: f"The runs in this guide are from engine version `{engine}`.\n",
    }


def made_up_wheels(directory: str) -> dict[str, Path]:
    """Write a wheel whose metadata says PACKAGE and one whose metadata says OTHER.

    The names of both say PACKAGE.
    """
    wheels = {}
    for build, version in enumerate((PACKAGE, OTHER), 1):
        wheels[version] = Path(directory, f"dc_twin-{PACKAGE}-{build}-py3-none-any.whl")
        with zipfile.ZipFile(wheels[version], "w") as archive:
            archive.writestr(
                f"dc_twin-{PACKAGE}.dist-info/METADATA",
                f"Metadata-Version: 2.5\nName: dc-twin\nVersion: {version}\n",
            )
    return wheels


class VersionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.package = metadata.version("dc-twin")

    def test_released_version_matches_the_changelog(self) -> None:
        changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
        released = re.findall(r"^## \[(\d+)\.(\d+)\.(\d+)\] - ", changelog, re.MULTILINE)
        major, minor, patch = map(int, released[0])
        latest = f"{major}.{minor}.{patch}"
        following = (f"{major}.{minor}.{patch + 1}", f"{major}.{minor + 1}.0", f"{major + 1}.0.0")
        development = re.fullmatch(r"(.+)\.dev\d+", self.package)
        self.assertTrue(
            development[1] in following if development else self.package == latest,
            f"The package is {self.package}: neither {latest}, the latest release in "
            f"CHANGELOG.md, nor a .dev version of {' or '.join(following)}.",
        )

    def test_engine_version_reflects_the_allocation_change(self) -> None:
        # The same inputs before #49, when a battery served loads that a live utility reached.
        before = load_path_strict(ROOT / LEGACY / "feed-loss.before-49.result.json")
        snapshot = parse_snapshot(
            load_path_strict(ROOT / "examples/synthetic/reference-2n.snapshot.json")
        )
        scenario = load_path_strict(ROOT / LEGACY / "feed-loss.scenario.json")
        now = simulate(snapshot, parse_scenario(scenario, snapshot))
        for key in ("snapshot_hash", "scenario_hash"):
            self.assertEqual(now[key], before[key])
        stored = [result["timeline"][-1]["battery_energy_mj"]["ups-a"] for result in (before, now)]
        self.assertEqual(stored, [0, 432_000_000_000])
        major, earlier = (int(result["engine_version"].split(".")[0]) for result in (now, before))
        self.assertGreater(major, earlier, now["engine_version"])

    def test_api_reference_states_the_build_engine_version(self) -> None:
        reference = (ROOT / API_REFERENCE).read_text(encoding="utf-8")
        stated = {
            f"{API_REFERENCE}:{number}": field[1]
            for number, line in enumerate(reference.splitlines(), 1)
            if (field := re.search(r'"engine_version": ?"([^"]*)"', line))
        }
        self.assertTrue(stated, f"{API_REFERENCE} states no engine version.")
        others = {place: version for place, version in stated.items() if version != ENGINE_VERSION}
        self.assertFalse(others, f"The engine is {ENGINE_VERSION}.")

    def test_cli_prints_package_and_engine_versions(self) -> None:
        printed, errors = io.StringIO(), io.StringIO()
        with (
            # argparse folds text to the width of the terminal; this must stay on one line.
            mock.patch.dict(os.environ, {"COLUMNS": "20"}),
            contextlib.redirect_stdout(printed),
            contextlib.redirect_stderr(errors),
            self.assertRaises(SystemExit) as raised,
        ):
            main(["--version"])
        self.assertEqual(raised.exception.code, 0, errors.getvalue())
        self.assertEqual(printed.getvalue(), f"dc-twin {self.package} (engine {ENGINE_VERSION})\n")

    def test_package_version_has_one_source(self) -> None:
        project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
        locked = next(item for item in lock["package"] if item["name"] == "dc-twin")
        sources = [
            name
            for name, table in (("pyproject.toml", project["project"]), ("uv.lock", locked))
            if "version" in table
        ]
        sources += [
            path.relative_to(ROOT).as_posix()
            for path in sorted((ROOT / "src").rglob("*.py"))
            if f'"{self.package}"' in path.read_text(encoding="utf-8")
        ]
        self.assertEqual(sources, [SOURCE])


@unittest.skipUnless(HAS_API, "FastAPI test dependencies are not installed")
class CheckVersionsTests(unittest.TestCase):
    maxDiff = None

    def test_check_passes_on_this_repository(self) -> None:
        status, _printed, errors = self.run_script(ROOT / CHECK)
        self.assertEqual((status, errors), (0, ""))

    def test_check_prints_what_it_has_read(self) -> None:
        self.assertEqual(
            self.check(),
            (
                0,
                f"dc_twin.__version__: package {PACKAGE}\n"
                f"dc_twin.ENGINE_VERSION: engine {ENGINE}\n"
                f"the installed package: package {PACKAGE}\n"
                f"dc-twin --version: package {PACKAGE}\n"
                f"dc-twin --version: engine {ENGINE}\n"
                f"GET /api/v1/openapi.json: package {PACKAGE}\n"
                f"GET /health/live: engine {ENGINE}\n"
                f"GET /health/ready: engine {ENGINE}\n"
                f"GET /api/v1/reference-scenarios: engine {ENGINE}\n"
                f"the result of a run: engine {ENGINE}\n"
                f"{CONTRACT}: package {PACKAGE}\n"
                f"{API_REFERENCE}:2: engine {ENGINE}\n"
                f"{GUIDE}:1: engine {ENGINE}\n"
                f"These 13 statements match {SOURCE}.\n",
                "",
            ),
        )

    def test_check_names_the_part_of_a_build_that_states_another_version(self) -> None:
        package = f"states package version {OTHER}, not {PACKAGE}."
        engine = f"states engine version {OTHER}, not {ENGINE}."
        self.assert_fails([f"the installed package {package}"], installed=OTHER)
        parts = {
            "dc_twin.__version__": [f"dc_twin.__version__ {package}"],
            "dc_twin.ENGINE_VERSION": [f"dc_twin.ENGINE_VERSION {engine}"],
            "dc_twin.api.app.version": [f"GET /api/v1/openapi.json {package}"],
            "dc_twin.api.ENGINE_VERSION": [
                f"GET /health/live {engine}",
                f"GET /health/ready {engine}",
                f"GET /api/v1/reference-scenarios {engine}",
            ],
            "dc_twin.cli.__version__": [f"dc-twin --version {package}"],
            "dc_twin.cli.ENGINE_VERSION": [f"dc-twin --version {engine}"],
            "dc_twin.engine.ENGINE_VERSION": [f"the result of a run {engine}"],
        }
        for name, failures in parts.items():
            self.assert_fails(failures, build={name: OTHER})

    def test_check_reads_what_is_printed_served_and_given(self) -> None:
        # The names of BUILD hold the right versions here, but these answers do not.
        async def serve(_scope: Any, _receive: Any, send: Any) -> None:
            body = json.dumps({"engine_version": OTHER, "info": {"version": OTHER}})
            await send({"type": "http.response.body", "body": body.encode()})

        package = f"states package version {OTHER}, not {PACKAGE}."
        engine = f"states engine version {OTHER}, not {ENGINE}."
        self.assert_fails(
            [
                f"dc-twin --version {package}",
                f"dc-twin --version {engine}",
                f"GET /api/v1/openapi.json {package}",
                f"GET /health/live {engine}",
                f"GET /health/ready {engine}",
                f"GET /api/v1/reference-scenarios {engine}",
                f"the result of a run {engine}",
            ],
            build={
                "dc_twin.cli.main": lambda _: sys.stdout.write(f"dc-twin {OTHER} (engine {OTHER})"),
                "dc_twin.api.app": mock.AsyncMock(
                    side_effect=serve, router=app.router, state=app.state
                ),
                "dc_twin.simulate": lambda *_: {"engine_version": OTHER},
            },
        )

    def test_check_names_an_install_that_is_older_than_the_source(self) -> None:
        # Installed without -e, the package that Python imports can be older than the file.
        package = f"states package version {OTHER}, not {PACKAGE}."
        engine = f"states engine version {OTHER}, not {ENGINE}."
        self.assert_fails(
            [
                f"dc_twin.__version__ {package}",
                f"dc_twin.ENGINE_VERSION {engine}",
                f"the installed package {package}",
                f"dc-twin --version {package}",
                f"dc-twin --version {engine}",
                f"GET /api/v1/openapi.json {package}",
                f"GET /health/live {engine}",
                f"GET /health/ready {engine}",
                f"GET /api/v1/reference-scenarios {engine}",
                f"the result of a run {engine}",
            ],
            installed=OTHER,
            build=dict.fromkeys(BUILD, OTHER),
        )

    def test_check_reads_the_metadata_of_the_wheels_it_is_given(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            wheels = made_up_wheels(directory)
            status, printed, _errors = self.check(str(wheels[PACKAGE]))
            self.assertEqual(status, 0)
            self.assertIn(f"\n{wheels[PACKAGE].name}: package {PACKAGE}\n", printed)
            self.assert_fails(
                [f"{wheels[OTHER].name} states package version {OTHER}, not {PACKAGE}."],
                *map(str, wheels.values()),
            )

    def test_check_finds_the_wheels_of_a_pattern(self) -> None:
        # PowerShell and cmd.exe pass a pattern on as it is.
        with tempfile.TemporaryDirectory() as directory:
            wheels = made_up_wheels(directory)
            status, printed, _errors = self.check(str(Path(directory, "*-1-*.whl")))
            self.assertEqual(status, 0)
            self.assertIn(f"\n{wheels[PACKAGE].name}: package {PACKAGE}\n", printed)
            self.assert_fails(
                [f"{wheels[OTHER].name} states package version {OTHER}, not {PACKAGE}."],
                str(Path(directory, "*.whl")),
            )
            # One that finds nothing is an error, or the check would pass without a wheel.
            pattern = str(Path(directory, "*.tar.gz"))
            status, printed, errors = self.check(pattern)
            self.assertEqual((status, printed), (2, ""))
            self.assertIn(f"no file at {pattern}", errors)

    def test_check_does_not_use_the_database_of_the_environment(self) -> None:
        # Nothing listens there, so /health/ready would answer 503, without a version.
        database = {"DC_TWIN_DATABASE_URL": "postgresql+psycopg://nobody@127.0.0.1:1/none"}
        with mock.patch.dict(os.environ, database):
            self.assertEqual(self.check()[::2], (0, ""))

    def test_check_names_the_contract_that_states_another_version(self) -> None:
        self.assert_fails(
            [f"{CONTRACT} states package version {OTHER}, not {PACKAGE}."],
            documents={CONTRACT: json.dumps({"info": {"version": OTHER}})},
        )

    def test_check_names_the_lines_of_a_document_that_state_another_version(self) -> None:
        text = (
            f'{{"status":"live","engine_version":"{OTHER}"}}\n'
            f'{{"status": "ready", "engine_version": "{OTHER}"}}\n'
            f"The runs are from engine version `{OTHER}`, and reproducible on engine\n"
            f"{OTHER}.\n"
            "- They are from engine\n"
            f"  version {OTHER}.\n"
            f"dc-twin {OTHER} (engine {ENGINE})\n"
            f"Version {OTHER} deletes nothing. No run is deleted in version {OTHER}.\n"
            "Version 3.2.0.dev3 deletes nothing.\n"
            f"Run dc-twin v{OTHER}.\n"
            f"| `engine_version` | `{OTHER}` |\n"
        )
        engine = f"states engine version {OTHER}, not {ENGINE}."
        package = f"states package version {OTHER}, not {PACKAGE}."
        failures = [
            f"1 {engine}",
            f"2 {engine}",
            f"3 {engine}",
            f"4 {engine}",
            f"6 {engine}",
            f"7 {package}",
            f"8 {package}",
            f"8 {package}",
            f"9 states package version 3.2.0.dev3, not {PACKAGE}.",
            f"10 {package}",
            f"11 {engine}",
        ]
        for name in ("README.md", API_REFERENCE, "docs/user-guide/07-events.md"):
            self.assert_fails([f"{name}:{failure}" for failure in failures], documents={name: text})
        # Any other document can speak of an earlier engine, and so only of the current package.
        name = "docs/OPERATIONS.md"
        self.assert_fails(
            [f"{name}:{failure}" for failure in failures if engine not in failure],
            documents={name: text},
        )

    def test_check_compares_the_whole_of_a_version(self) -> None:
        text = (
            f"dc-twin {PACKAGE}+x (engine {ENGINE}+x)\n"
            "dc-twin 3.2.0rc1 (engine 7.1.0rc1)\n"
            f'{{"status":"live","engine_version":"{ENGINE}+x"}}\n'
            f'{{"status":"live","engine_version":"v{ENGINE}"}}\n'
            '{"status":"live","engine_version": "7.1"}\n'
            '{"status":"live","engine_version" : "latest"}\n'
            '{"status":"live","engine_version":\n""}\n'
            "dc-twin 3.10.0 (engine 10.1.0)\n"
        )
        failures = [
            f"1 states package version {PACKAGE}+x, not {PACKAGE}.",
            f"1 states engine version {ENGINE}+x, not {ENGINE}.",
            f"2 states package version 3.2.0rc1, not {PACKAGE}.",
            f"2 states engine version 7.1.0rc1, not {ENGINE}.",
            f"3 states engine version {ENGINE}+x, not {ENGINE}.",
            f"4 states engine version v{ENGINE}, not {ENGINE}.",
            f"5 states engine version 7.1, not {ENGINE}.",
            f"6 states engine version latest, not {ENGINE}.",
            f"8 states engine version , not {ENGINE}.",
            f"9 states package version 3.10.0, not {PACKAGE}.",
            f"9 states engine version 10.1.0, not {ENGINE}.",
        ]
        self.assert_fails(
            [f"{API_REFERENCE}:{failure}" for failure in failures], documents={API_REFERENCE: text}
        )

    def test_check_leaves_other_version_numbers_alone(self) -> None:
        text = (
            f'{{"schema_version": "{OTHER}", "design_revision": "{OTHER}"}}\n'
            "Only version 1.0.0 of the contract is supported, on Python 3.14.7.\n"
            f"Open http://127.0.0.1:8000. The engine-{OTHER} results are from the {OTHER} release\n"
            f"and its engine. {OTHER} had no other.\n"
        )
        status, printed, errors = self.check(documents={"README.md": text})
        self.assertEqual((status, errors), (0, ""))
        self.assertNotIn("README.md", printed)

    def test_check_leaves_an_earlier_engine_alone(self) -> None:
        name = "docs/DATA_PROVENANCE.md"
        text = f"Written by engine {OTHER}, to compare a later engine version with `{OTHER}`.\n"
        status, printed, errors = self.check(documents={name: text})
        self.assertEqual((status, errors), (0, ""))
        self.assertNotIn(name, printed)

    def test_check_fails_where_a_version_has_to_be_stated_and_is_not(self) -> None:
        self.assert_fails(
            [
                "dc-twin --version states no package version.",
                "dc-twin --version states no engine version.",
                f"{API_REFERENCE} states no engine version.",
                f"{GUIDE} states no engine version.",
            ],
            build={"dc_twin.cli.__version__": "unknown", "dc_twin.cli.ENGINE_VERSION": "unknown"},
            documents={API_REFERENCE: "# Made up\n", GUIDE: "# Made up\n"},
        )

    def test_check_accepts_a_release_and_the_versions_that_can_follow_it(self) -> None:
        released = {"CHANGELOG.md": CHANGELOG.replace(UNRELEASED, "")}
        self.assertEqual(self.check(package="3.1.4", engine="7.1.0", documents=released)[0], 0)
        for package in ("3.1.5.dev0", "3.2.0.dev12", "4.0.0.dev0"):
            self.assertEqual(self.check(package=package)[::2], (0, ""), package)

    def test_check_refuses_a_package_version_that_does_not_fit_the_changelog(self) -> None:
        released = {"CHANGELOG.md": CHANGELOG.replace(UNRELEASED, "")}
        for package in ("3.1.4.dev0", "3.3.0.dev0", "5.0.0.dev0", "3.2.0.devel"):
            self.assert_fails(
                [
                    f"{package} cannot follow 3.1.4, the latest release in CHANGELOG.md. "
                    "A .dev version of 3.1.5 or 3.2.0 or 4.0.0 can."
                ],
                package=package,
            )
        # A heading alone is no entry.
        for section in ("", "### Fixed\n\n"):
            self.assert_fails(
                [f"{PACKAGE} is a .dev version, but [Unreleased] in CHANGELOG.md is empty."],
                documents={"CHANGELOG.md": CHANGELOG.replace(UNRELEASED, section)},
            )
        self.assert_fails(
            [f"{OTHER} is not the latest release in CHANGELOG.md, 3.1.4."],
            package=OTHER,
            engine="7.1.0",
            documents=released,
        )
        # A heading without a date is no release yet.
        undated = released["CHANGELOG.md"].replace("[3.1.4] - 2026-01-31", "[3.1.4] (unreleased)")
        self.assert_fails(
            [f"3.1.4 is not the latest release in CHANGELOG.md, {OTHER}."],
            package="3.1.4",
            engine="7.1.0",
            documents={"CHANGELOG.md": undated},
        )
        self.assert_fails(
            ["3.1.4 is a release, but [Unreleased] in CHANGELOG.md is not empty."],
            package="3.1.4",
            engine="7.1.0",
        )

    def test_check_refuses_a_development_engine_in_a_release(self) -> None:
        self.assert_fails(
            [f"3.1.4 is a release, but its engine, {ENGINE}, is not."],
            package="3.1.4",
            documents={"CHANGELOG.md": CHANGELOG.replace(UNRELEASED, "")},
        )

    def assert_fails(
        self,
        failures: Sequence[str],
        *wheels: str,
        package: str = PACKAGE,
        engine: str = ENGINE,
        installed: str | None = None,
        build: Mapping[str, Any] | None = None,
        documents: Mapping[str, str] | None = None,
    ) -> None:
        self.assertEqual(
            self.check(
                *wheels,
                package=package,
                engine=engine,
                installed=installed,
                build=build,
                documents=documents,
            ),
            (1, "", "Version checks failed:\n" + "".join(f"- {line}\n" for line in failures)),
        )

    def check(
        self,
        *wheels: str,
        package: str = PACKAGE,
        engine: str = ENGINE,
        installed: str | None = None,
        build: Mapping[str, Any] | None = None,
        documents: Mapping[str, str] | None = None,
    ) -> tuple[object, str, str]:
        """Run a copy of the check on a made-up build, its source file and made-up documents.

        They state `package` and `engine`, except for the installed metadata, the names of the
        build and the documents that the other arguments replace.
        """
        versions = {"package": package, "engine": engine}
        with tempfile.TemporaryDirectory() as directory, contextlib.ExitStack() as patches:
            script = Path(directory, CHECK)
            script.parent.mkdir()
            shutil.copyfile(ROOT / CHECK, script)
            for name, text in {**made_up_documents(**versions), **(documents or {})}.items():
                document = Path(directory, name)
                document.parent.mkdir(parents=True, exist_ok=True)
                document.write_text(text, encoding="utf-8")
            # The API generates its document once and keeps it.
            patches.enter_context(mock.patch.object(app, "openapi_schema", None))
            names = {name: versions[whose] for name, whose in BUILD.items()}
            for name, value in {**names, **(build or {})}.items():
                patches.enter_context(mock.patch(name, value))
            patches.enter_context(
                mock.patch("importlib.metadata.version", return_value=installed or package)
            )
            return self.run_script(script, *wheels)

    def run_script(self, script: Path, *arguments: str) -> tuple[object, str, str]:
        """Run a script in this process; return its exit status, stdout and stderr."""
        printed, errors = io.StringIO(), io.StringIO()
        with (
            mock.patch.object(sys, "argv", [str(script), *arguments]),
            contextlib.redirect_stdout(printed),
            contextlib.redirect_stderr(errors),
            self.assertRaises(SystemExit) as raised,
        ):
            runpy.run_path(str(script), run_name="__main__")
        return raised.exception.code, printed.getvalue(), errors.getvalue()


if __name__ == "__main__":
    unittest.main()
