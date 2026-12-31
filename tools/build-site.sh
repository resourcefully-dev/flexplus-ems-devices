#!/bin/sh
# Builds the documentation site into .site/ from the Markdown files as they are in this
# repository. MkDocs wants its pages in one folder that does not hold mkdocs.yml, so this copies
# them into .site-src/ first, keeping every path, which keeps every relative link valid.
#
#   pip install -r tools/site-requirements.txt
#   tools/build-site.sh            build once, failing on any broken link
#   tools/build-site.sh serve      build and serve on http://127.0.0.1:8000
#
# The build also writes the firmware version manifest, .site/firmware.json, from the release
# tags: see "Firmware releases" in the README. `serve` leaves it out.
set -eu

cd "$(dirname "$0")/.."
rm -rf .site-src .site
mkdir .site-src
# Tracked files and new ones not ignored, so credentials and local notes never reach the site.
git ls-files -co --exclude-standard -- README.md LICENSE docs spec devices tools wizard/README.md |
	while IFS= read -r file; do
		[ -f "$file" ] || continue
		mkdir -p ".site-src/$(dirname "$file")"
		cp "$file" ".site-src/$file"
	done

if [ "${1:-}" = "serve" ]; then
	exec mkdocs serve
fi
mkdocs build --strict
tools/firmware_manifest.py build .site/firmware.json
