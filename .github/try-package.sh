#!/usr/bin/env bash
# Install the built package in an environment with nothing else, and use it there.
#
# try-package.sh <directory with the wheel and its *-requirements.txt> <new directory> <version>
#
# Run it from the root of the checkout. The designs, the scenarios and the hashes that the
# installed package has to give are those of the checkout, not the copies inside the package.
set -euo pipefail
root="$(pwd)"
dist="$(realpath "$1")"
version="$3"
mkdir "$2"
cd "$2"

python -m venv --without-pip .venv
install() { python -m pip --python .venv install --disable-pip-version-check --quiet "$@"; }
install --require-hashes --requirement "${dist}"/*-requirements.txt
install --no-deps --no-index "${dist}"/*.whl
python -m pip --python .venv check
# Windows keeps the programs of an environment in Scripts.
bin=.venv/bin
test -d "${bin}" || bin=.venv/Scripts

stated="$("${bin}/dc-twin" --version)"
echo "${stated}"
test "${stated%% (engine *}" = "dc-twin ${version}"

# Each example scenario that runs to its end has to give the computation hash that the checkout
# records for it, and its result has to pass a replay.
"${bin}/python" - "${root}" <<'PYTHON'
import json
import shutil
import subprocess
import sys
from pathlib import Path

root = Path(sys.argv[1])
# The command of this environment, whatever the system calls its file.
command = shutil.which("dc-twin", path=str(Path(sys.executable).parent))
if command is None:
    sys.exit("The environment has no dc-twin command.")
recorded = json.loads(
    (root / "examples/synthetic/expected/golden-computations.json").read_text(encoding="utf-8")
)["computations"]
count = 0
for scenario, expected in sorted(recorded.items()):
    if not scenario.startswith("examples/") or "computation_hash" not in expected:
        continue
    inputs = [str(root / expected["snapshot"]), str(root / scenario)]
    output = f"result-{count}.json"
    subprocess.run(
        [command, "run", *inputs, "--output", output], check=True, stdout=subprocess.DEVNULL
    )
    given = json.loads(Path(output).read_text(encoding="utf-8"))["computation_hash"]
    if given != expected["computation_hash"]:
        sys.exit(f"{scenario} gives {given}, and the checkout records {expected['computation_hash']}.")
    subprocess.run([command, "replay", *inputs, output], check=True, stdout=subprocess.DEVNULL)
    count += 1
if not count:
    sys.exit("No example scenario ran.")
print(f"{count} example scenarios give the recorded computation hashes and pass a replay.")
PYTHON

"${bin}/dc-twin" serve &
server=$!
trap 'kill "${server}"' EXIT
get() { curl --fail --show-error --silent "$@"; }
get --retry 30 --retry-delay 1 --retry-connrefused http://127.0.0.1:8000/health/ready
echo
get http://127.0.0.1:8000/api/v1/openapi.json \
  | "${bin}/python" -c "import json, sys; assert json.load(sys.stdin)['info']['version'] == sys.argv[1]" "${version}"
get http://127.0.0.1:8000/ | grep --fixed-strings '<title>'
# A monitor, a link checker or a proxy can ask with HEAD.
for path in / /health/live; do
  get --head "http://127.0.0.1:8000${path}"
done
# The server offers the modules of the page and each of its eleven language files as the
# checkout has them, from the copies in the package. The languages are named here, so that a
# file that is missing in the checkout fails as one that is missing in the package does.
for module in i18n.js study-end.js topology.js; do
  get "http://127.0.0.1:8000/${module}" | cmp - "${root}/web/${module}"
done
for code in en es zh-Hans ar de hi th pl fr ru ja; do
  get "http://127.0.0.1:8000/locales/${code}.json" | cmp - "${root}/web/locales/${code}.json"
done
echo "The package serves the modules and the eleven language files as the checkout has them."
# The server offers each example scenario of the checkout, from the copies in the package.
get http://127.0.0.1:8000/api/v1/reference-scenarios \
  | "${bin}/python" -c "import json, sys; assert len(json.load(sys.stdin)['scenarios']) == int(sys.argv[1])" \
    "$(find "${root}/examples/synthetic/scenarios" -name '*.scenario.json' | wc -l)"
