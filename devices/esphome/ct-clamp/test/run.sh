#!/bin/sh
# Builds and runs profile_test.cpp on this computer. It needs a C++ compiler and ArduinoJson 7,
# which ESPHome downloads on the first build of flexplus-ct.yaml. Without an argument it looks
# for it under the .esphome/ folder next to flexplus-ct.yaml; or give its src/ folder:
#
#   test/run.sh [path/to/ArduinoJson/src]
set -eu
here="$(cd "$(dirname "$0")" && pwd)"
aj="${1:-}"
if [ -z "$aj" ]; then
	found="$(find "$here/../.esphome" -name ArduinoJson.h -path '*/src/*' 2>/dev/null | head -n 1)"
	[ -n "$found" ] || { echo "ArduinoJson not found: build flexplus-ct.yaml once, or give its src/ folder" >&2; exit 1; }
	aj="$(dirname "$found")"
fi
out="$(mktemp -d)"
trap 'rm -rf "$out"' EXIT
c++ -std=gnu++20 -Wall -Wextra -I "$here/stubs" -I "$aj" -I "$here/.." "$here/profile_test.cpp" -o "$out/profile_test"
"$out/profile_test"
