from __future__ import annotations

import tomllib
import unittest
from importlib.metadata import distribution

from tests.helpers import ROOT


class LicenseMetadataTests(unittest.TestCase):
    def setUp(self) -> None:
        self.installed = distribution("dc-twin")

    def test_license_is_declared_as_an_spdx_expression(self) -> None:
        metadata = self.installed.metadata
        self.assertEqual(metadata.get("License-Expression"), "MIT")
        self.assertIsNone(metadata.get("License"))
        classifiers = metadata.get_all("Classifier") or []
        self.assertEqual([item for item in classifiers if item.startswith("License ::")], [])

    def test_license_file_ships_identical_to_the_repository_copy(self) -> None:
        self.assertEqual(self.installed.metadata.get_all("License-File"), ["LICENSE"])
        marker = ".dist-info/licenses/"
        shipped = {
            path.as_posix().split(marker, 1)[1]: path
            for path in self.installed.files or []
            if marker in path.as_posix()
        }
        self.assertEqual(sorted(shipped), ["LICENSE"])
        self.assertEqual(shipped["LICENSE"].read_binary(), (ROOT / "LICENSE").read_bytes())


class BuildBackendTests(unittest.TestCase):
    def test_the_build_group_names_what_the_build_asks_for(self) -> None:
        # uv.lock records the packages of the build group with their hashes, and the files of
        # a release are built against that list. A group that named another backend than
        # [build-system] asks for would leave the backend in use out of the list.
        project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        self.assertEqual(
            project.get("dependency-groups", {}).get("build"),
            project["build-system"]["requires"],
        )


if __name__ == "__main__":
    unittest.main()
