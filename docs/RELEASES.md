# Releases

A release is a tag `vX.Y.Z` on `main` with a section in the [changelog](../CHANGELOG.md). Its [page](https://github.com/NishikawaButterfly/dc-twin/releases) has these files:

| File | What it is |
| --- | --- |
| `dc_twin-X.Y.Z.tar.gz` | The source archive: the package with the contracts, the examples, the tests, the scripts, the migrations and the documents |
| `dc_twin-X.Y.Z-py3-none-any.whl` | The package alone, with the reference designs and scenarios and the web page |
| `dc-twin-X.Y.Z-requirements.txt` | The packages that it needs, in the versions that CI tests, with their hashes |
| `dc-twin-X.Y.Z.cdx.json` | The same packages with their licenses: a software bill of materials in the CycloneDX format |
| `SHA256SUMS` | The SHA-256 of the other four |

The 0.2.0 release and the 0.1.0 release have none of them. A [workflow](../.github/workflows/release.yml) builds the files from the tagged commit, so they do not depend on anybody's computer.

## Install a release

It needs Python 3.12 or newer. Download the files into one directory, and put the number of the release in place of `X.Y.Z`:

```bash
python -m venv .venv
.venv/bin/python -m pip install --require-hashes --requirement dc-twin-X.Y.Z-requirements.txt
.venv/bin/python -m pip install --no-deps dc_twin-X.Y.Z-py3-none-any.whl
.venv/bin/dc-twin --version
```

On Windows the programs of the environment are in `.venv\Scripts`. The environment has the tested version of each package, and the command `dc-twin`.

`dc-twin serve` shows the web page with the reference scenarios at `http://127.0.0.1:8000/`. It keeps its runs in memory, as [Local in-memory operation](OPERATIONS.md#local-in-memory-operation) describes. The wheel does not have the migrations of the PostgreSQL store. They are in the source archive, with the Compose file that uses them.

The other commands read designs, scenarios and results from files. The designs and scenarios of the README and of the [user guide](user-guide/README.md) are in the source archive.

The package is not on PyPI.

## Check a release

The checksums show that a download is complete:

```bash
sha256sum --check SHA256SUMS
```

They come from the same page as the files, so they do not show who made them. The signed provenance does. With the [GitHub CLI](https://cli.github.com/):

```bash
gh attestation verify dc_twin-X.Y.Z.tar.gz --repo NishikawaButterfly/dc-twin
```

It passes only if a workflow of this repository built that very file, and it names the workflow and the tag. Each of the five files has one.

## Make a release

1. In a pull request, give the package and the engine their release versions in `src/dc_twin/version.py`, and do what [Versions](../CONTRIBUTING.md#versions) lists for a new version. Give the changelog section its version, date and link. `python scripts/check_versions.py` fails while they disagree.
2. Merge it, and wait for CI on `main`.
3. Push an annotated tag `vX.Y.Z` on the merge commit. The workflow refuses a tag that is not the version of the package. It builds the files with the build backend that `uv.lock` records, and installs them in an empty environment. There it runs the example scenarios, compares their computation hashes with `examples/synthetic/expected/golden-computations.json`, replays the results and starts the server. Then it leaves the files in a draft release.
4. Write the notes of the draft, with what a user of the earlier version has to know, and publish it.

A tag and its files do not change after that. A mistake gets a new version.
