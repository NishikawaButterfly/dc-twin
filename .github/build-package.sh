#!/usr/bin/env bash
# Build the source archive and the wheel into dist/, and next to them the list of the packages
# that the wheel needs, in the versions of uv.lock and with their hashes.
#
# build-package.sh <version>
set -euo pipefail
version="$1"
constraints="$(mktemp)"

# The build backend and what it needs come from uv.lock too, and no other file is accepted.
uv export --quiet --locked --only-group build --output-file "${constraints}"
uv build --build-constraints "${constraints}" --require-hashes
uv export --quiet --locked --no-default-groups --no-emit-project --no-header \
  --output-file "dist/dc-twin-${version}-requirements.txt"
