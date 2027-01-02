#!/bin/sh
# Offline health check for the installed Archify addon.
set -eu
LC_ALL=C
export LC_ALL

expected='5a50e2d3e0dff35dda30d6926e6fbb7439e30546ab9a8088fee0c3edc514febd'
addon_dir=$(CDPATH='' cd -P "${0%/*}/.." && pwd -P)
runtime="$addon_dir/runtime.tar.gz"

if [ ! -f "$runtime" ] || [ -L "$runtime" ]; then
    echo "ERROR [addon:archify] RUNTIME_MISSING - runtime.tar.gz is missing or a symlink." >&2
    exit 1
fi

if command -v sha256sum >/dev/null 2>&1; then
    line=$(sha256sum < "$runtime")
else
    line=$(shasum -a 256 < "$runtime")
fi
actual=${line%% *}
if [ "$actual" != "$expected" ]; then
    echo "ERROR [addon:archify] RUNTIME_CHECKSUM - runtime.tar.gz digest does not match pinned Archify 3.4.0." >&2
    exit 1
fi

if ! command -v node >/dev/null 2>&1; then
    echo "WARN [addon:archify] NODE_MISSING - Node.js 18+ is required to run Archify." >&2
    exit 2
fi

major=$(node -p 'process.versions.node.split(".")[0]' 2>/dev/null || printf '0')
if [ "$major" -lt 18 ]; then
    echo "WARN [addon:archify] NODE_VERSION - Node.js 18+ is required (found v$major)." >&2
    exit 2
fi

echo "PASS [addon:archify] ARCHIFY_READY - Archify 3.4.0 runtime verified and Node.js v$major available."
