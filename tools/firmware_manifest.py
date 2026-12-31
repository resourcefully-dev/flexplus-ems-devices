#!/usr/bin/env python3
"""The firmware version manifest: which firmware, and which Shelly script, is the latest release.

FLEX+ reads it to tell an owner that a device runs an older firmware than the latest release,
and to see that a Shelly script it changed has been released here. It is published with the
documentation site, as firmware.json, and is described in the README, under "Firmware releases".

    tools/firmware_manifest.py build [file]   write the manifest, to the file or to the output
    tools/firmware_manifest.py check          fail when a version or a release tag is wrong
    tools/firmware_manifest.py check --tag esp32-ct-v2.1.0   the same, and that this tag is a release

A version is written once, in the source: where a firmware takes the `fw` of its info message
from, and in a line of a Shelly script. A release is a git tag `<name>-v<version>` on a commit
of main, where the name is the firmware's model or the script's name. The manifest is made from
those tags and holds nothing else, so it changes when a release is tagged and never with a
commit. Each tag's own source is read, and a tag that differs from the version at its commit is
an error.

It needs git and the repository's tags: `git fetch --tags`, or `fetch-depth: 0` in a workflow.
"""
import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

MANIFEST_VERSION = 1

# Every firmware that takes the profile's `update` command. `source` is the file that holds the
# model and the version the firmware sends in its info message. `files` are the git pathspecs
# of what is compiled into it: a change to any of them is another firmware, and needs another
# version. A device that takes no updates (every Shelly today) is not here.
FIRMWARES = [
    {
        "source": "devices/esphome/ct-clamp/flexplus_profile.h",
        "model": r'^static const char \*const MODEL = "([^"]*)";$',
        "fw": r'^static const char \*const FIRMWARE_VERSION = "([^"]*)";$',
        "files": [
            "devices/esphome/ct-clamp/*.h",
            "devices/esphome/ct-clamp/flexplus-ct.yaml",
            "devices/esphome/ct-clamp/packages",
        ],
    },
]

# The Shelly scripts, by the name each has on the device. Their source is the FLEX+ repository
# (tools/check-shelly-scripts.sh), so the version line is written there and arrives with a copy.
# A script that has no such line yet is left out: it has no version, so no release.
SCRIPT_VERSION = r'^let SCRIPT_VERSION = "([^"]*)";$'
SCRIPTS = [
    {"name": "flexplus-meter", "source": "devices/shelly/pro-3em/meter.js", "fw": SCRIPT_VERSION,
     "unless_without": "SCRIPT_VERSION", "files": ["devices/shelly/pro-3em/meter.js"]},
    {"name": "flexplus-watchdog", "source": "devices/shelly/pro-3em/watchdog.js", "fw": SCRIPT_VERSION,
     "unless_without": "SCRIPT_VERSION", "files": ["devices/shelly/pro-3em/watchdog.js"]},
]

# MAJOR.MINOR.PATCH in digits, without leading zeros and without a suffix.
VERSION = re.compile(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)")
MODEL = re.compile(r"[a-z0-9][a-z0-9-]{0,31}")


class Problem(Exception):
    pass


def git(repository, *arguments):
    """Runs git and returns the finished process; the caller reads its return code."""
    return subprocess.run(["git", "-C", str(repository), *arguments], capture_output=True, text=True,
                          env={**os.environ, "TZ": "UTC"})


def version_key(fw):
    return tuple(int(part) for part in fw.split("."))


def read_source(firmware, text, where):
    """The (model, fw) a source holds; for a script, its name and its version. `where` names the
    source in a problem. None for a script that has no version line at all."""
    if "unless_without" in firmware and firmware["unless_without"] not in text:
        return None
    found = []
    for name in ("model", "fw"):
        if name == "model" and "name" in firmware:
            found.append(firmware["name"])
            continue
        matches = re.findall(firmware[name], text, re.M)
        if len(matches) != 1:
            what = "model" if name == "model" else "version"
            raise Problem(f"{where}: expected one line that sets the {what}, in the form {firmware[name]}, found {len(matches)}")
        found.append(matches[0])
    model, fw = found
    if not MODEL.fullmatch(model):
        raise Problem(f"{where}: the model {model!r} is not 1 to 32 of a-z, 0-9 and -")
    if not VERSION.fullmatch(fw):
        raise Problem(f"{where}: the version {fw!r} is not MAJOR.MINOR.PATCH in digits")
    return model, fw


def current(repository, firmwares):
    """Each firmware or script with a version, as it is in the work tree: (firmware, model, fw)."""
    found = []
    for firmware in firmwares:
        path = Path(repository) / firmware["source"]
        if not path.is_file():
            raise Problem(f"{firmware['source']}: no such file")
        read = read_source(firmware, path.read_text(encoding="utf-8"), firmware["source"])
        if read is None:
            continue
        model, fw = read
        if any(model == other for _, other, _ in found):
            raise Problem(f"{firmware['source']}: the model {model!r} is another firmware's too")
        found.append((firmware, model, fw))
    return found


def releases(repository, firmware, model):
    """The release tags of a model as (fw, tag, date), lowest version first.

    Every tag that starts with `<model>-v` has to be a release: its name ends in a version, and
    the source at its commit holds that model and that version.
    """
    listed = git(repository, "for-each-ref", "--format=%(refname:short)%09%(creatordate:format-local:%Y-%m-%d)",
                 f"refs/tags/{model}-v*")
    if listed.returncode != 0:
        raise Problem(f"git for-each-ref: {listed.stderr.strip()}")
    found = []
    for line in listed.stdout.splitlines():
        tag, date = line.split("\t")
        fw = tag[len(model) + 2:]
        if not VERSION.fullmatch(fw):
            raise Problem(f"tag {tag}: a release tag is {model}-v<MAJOR.MINOR.PATCH>, in digits and without a suffix")
        shown = git(repository, "show", f"refs/tags/{tag}:{firmware['source']}")
        if shown.returncode != 0:
            raise Problem(f"tag {tag}: its commit has no {firmware['source']}")
        tagged = read_source(firmware, shown.stdout, f"tag {tag}: {firmware['source']}")
        if tagged != (model, fw):
            said = "has no version" if tagged is None else f"is {tagged[0]!r}, version {tagged[1]!r}"
            raise Problem(f"tag {tag}: {firmware['source']} at that commit {said}. "
                          "The tag and the version in the source have to be the same")
        found.append((fw, tag, date))
    return sorted(found, key=lambda release: version_key(release[0]))


def build(repository, firmwares=FIRMWARES, scripts=SCRIPTS):
    """The manifest: per model and per script with a release, its highest released version and
    that tag's date."""
    manifest = {"v": MANIFEST_VERSION}
    for key, version, listed in (("models", "fw", firmwares), ("scripts", "version", scripts)):
        entries = {}
        for firmware, model, _ in current(repository, listed):
            released = releases(repository, firmware, model)
            if released:
                fw, _, date = released[-1]
                entries[model] = {version: fw, "released": date}
        manifest[key] = dict(sorted(entries.items()))
    return manifest


def check(repository, firmwares=FIRMWARES, tag=None, main="origin/main", scripts=SCRIPTS):
    """Raises a Problem when the work tree's versions and the release tags do not agree.

    With `tag`, also when that tag is not a release on `main`.
    """
    known = {}
    everything = current(repository, list(firmwares) + list(scripts))
    for firmware, model, fw in everything:
        released = releases(repository, firmware, model)
        known.update({name: model for _, name, _ in released})
        if not released:
            continue
        latest, latest_tag, _ = released[-1]
        if version_key(fw) < version_key(latest):
            raise Problem(f"{firmware['source']}: version {fw} is lower than the release {latest_tag}")
        if fw == latest:
            changed = git(repository, "diff", "--quiet", f"refs/tags/{latest_tag}", "--", *firmware["files"])
            if changed.returncode == 1:
                raise Problem(f"{model} changed since the release {latest_tag} and still says version {fw}. "
                              f"Raise the version in {firmware['source']}: two different firmwares or scripts never share one")
            if changed.returncode != 0:
                raise Problem(f"git diff: {changed.stderr.strip()}")
    if tag is not None:
        if tag not in known:
            raise Problem(f"tag {tag}: not a release. A release tag is <model>-v<MAJOR.MINOR.PATCH> for one of: "
                          + ", ".join(model for _, model, _ in everything))
        if git(repository, "merge-base", "--is-ancestor", f"refs/tags/{tag}", main).returncode != 0:
            raise Problem(f"tag {tag}: its commit is not on {main}. A release is tagged on main")


def main(arguments=None):
    parser = argparse.ArgumentParser(description="The firmware version manifest that FLEX+ reads.")
    parser.add_argument("--repository", default=Path(__file__).resolve().parent.parent, help=argparse.SUPPRESS)
    commands = parser.add_subparsers(dest="command", required=True)
    build_command = commands.add_parser("build", help="write the manifest")
    build_command.add_argument("file", nargs="?", help="where to write it; the output without one")
    check_command = commands.add_parser("check", help="fail when a version or a release tag is wrong")
    check_command.add_argument("--tag", help="also check that this tag is a release on main")
    check_command.add_argument("--main", default="origin/main", help="the branch releases are tagged on")
    options = parser.parse_args(arguments)
    try:
        if options.command == "check":
            check(options.repository, tag=options.tag, main=options.main)
            print("firmware versions and release tags agree")
            return 0
        text = json.dumps(build(options.repository), separators=(",", ":")) + "\n"
        if options.file:
            Path(options.file).write_text(text, encoding="utf-8")
        else:
            sys.stdout.write(text)
        return 0
    except Problem as problem:
        print(f"firmware manifest: {problem}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
