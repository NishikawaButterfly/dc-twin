"""Write the hashes that the quoted runs give now into the documents and the manifest.

Use it when a fixture or the engine changes on purpose. docs/user-guide/fixtures/manifest.json has
the hashes that each run gave before. This script repeats the runs, and replaces each hash that
moved wherever a document quotes it, whole or cut short, except where docs/hash-allowlist.json
gives a reason for it. A run that is new in the manifest needs no hashes there, and a new name
among the hashes of a run can have an empty value: this script writes them. It changes hashes
only, not the figures that a document quotes with them.
"""

from __future__ import annotations

import json
import re
import sys
from collections.abc import Collection, Mapping

from check_docs import (
    ALLOWLIST,
    MANIFEST,
    ROOT,
    committed_paths,
    documents,
    line_of,
    listed,
    quotes,
    repeat,
    stands_for,
)

from dc_twin.canonical import load_path_strict


def replacements(word: re.Match[str], moved: Mapping[str, Collection[str]]) -> set[str]:
    """What a document has to quote instead of a word, cut short as the word is.

    There is nothing for a word that stands for no hash of the manifest: check_docs.py names it.
    """
    values = {new for old, news in moved.items() if stands_for(word, old) for new in news}
    if word["cut"]:
        first, last = len(word["start"]), len(word["end"])
        values = {f"{new[:first]}{word['cut']}{new[len(new) - last :]}" for new in values}
    return values


def main() -> int:
    manifest = load_path_strict(ROOT / MANIFEST)
    allowlist = load_path_strict(ROOT / ALLOWLIST)
    hashes, failures = repeat(manifest["runs"])
    moved: dict[str, set[str]] = {}
    for name, given in hashes.items():
        run = manifest["runs"][name]
        for key, old in run.get("hashes", {}).items():
            if key in given:
                moved.setdefault(old, set()).add(given[key])
        run["hashes"] = listed(run, given)
    changed: dict[str, tuple[str, int]] = {}
    for document in documents(committed_paths()):
        # As it is, with its own line endings.
        with (ROOT / document).open(encoding="utf-8", newline="") as file:
            text = file.read()
        allowed = allowlist.get(document, {})
        count = 0
        for word in reversed(quotes(text)):
            values = set() if word[0] in allowed else replacements(word, moved)
            if len(values) > 1:
                either = " or ".join(sorted(values))
                failures.append(f"{document}:{line_of(word)}: {word[0]} can become {either}.")
            elif values - {word[0]}:
                text = text[: word.start()] + values.pop() + text[word.end() :]
                count += 1
        if count:
            changed[document] = (text, count)
    if failures:
        sys.stderr.write("No hash was written:\n- " + "\n- ".join(failures) + "\n")
        return 1
    for document, (text, count) in changed.items():
        with (ROOT / document).open("w", encoding="utf-8", newline="") as file:
            file.write(text)
        sys.stdout.write(f"{document}: {count}\n")
    # Last, because it has the old hashes: if something stops this script, it can start again.
    with (ROOT / MANIFEST).open("w", encoding="utf-8", newline="\n") as file:
        file.write(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
    total = sum(count for _text, count in changed.values())
    sys.stdout.write(f"Replaced in the documents: {total}. Runs in the manifest: {len(hashes)}.\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
