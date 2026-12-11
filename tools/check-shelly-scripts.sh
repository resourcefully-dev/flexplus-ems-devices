#!/bin/sh
# Checks that the Shelly scripts published here are byte-for-byte the ones in the FLEX+
# repository, which is their source: FLEX+ tests them, so they are changed there and copied here.
#
#   tools/check-shelly-scripts.sh <path to a FLEX+ checkout> [git ref, default origin/test]
#   tools/check-shelly-scripts.sh --update <path to a FLEX+ checkout> [git ref]
#
# It reads the files from the ref with `git show` and never touches the checkout's work tree.
set -eu

update=0
if [ "${1:-}" = "--update" ]; then
	update=1
	shift
fi
if [ $# -lt 1 ]; then
	echo "usage: $0 [--update] <path to a FLEX+ checkout> [git ref]" >&2
	exit 2
fi
flexplus=$1
ref=${2:-origin/test}
source_dir=apps/ems-api/device/shelly
here=$(cd "$(dirname "$0")/.." && pwd)/devices/shelly/pro-3em
tmp=$(mktemp)
trap 'rm -f "$tmp"' EXIT

status=0
for script in meter.js watchdog.js; do
	git -C "$flexplus" show "$ref:$source_dir/$script" > "$tmp"
	if cmp -s "$tmp" "$here/$script"; then
		echo "$script matches $ref"
	elif [ "$update" -eq 1 ]; then
		cp "$tmp" "$here/$script"
		echo "$script updated from $ref"
	else
		echo "$script differs from $ref:" >&2
		diff "$tmp" "$here/$script" >&2 || true
		status=1
	fi
done
echo "source: $(git -C "$flexplus" log -1 --format='%h %cs' "$ref" -- "$source_dir")"
exit $status
