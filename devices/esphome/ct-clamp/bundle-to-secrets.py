#!/usr/bin/env python3
"""Write a FLEX+ bundle into ESPHome's secrets.yaml.

    python3 bundle-to-secrets.py <bundle folder> [secrets.yaml]

The bundle folder holds the four files FLEX+ issued for the device: certificate.pem,
private-key.pem, AmazonRootCA1.pem and thing.json. This sets four entries in secrets.yaml
(next to this script unless another path is given), replacing them if they are there and
leaving every other entry as it is:

    flexplus_endpoint     endpoint from thing.json
    flexplus_root_ca      AmazonRootCA1.pem
    flexplus_certificate  certificate.pem
    flexplus_private_key  private-key.pem

It also checks that thing_name matches the thing_name substitution in flexplus-ct.yaml.
Nothing is sent anywhere; the files are only read and written on this computer.
"""

import json
import os
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
KEYS = (
    "flexplus_endpoint",
    "flexplus_root_ca",
    "flexplus_certificate",
    "flexplus_private_key",
)


HEADING = "# The FLEX+ identity of"


def fail(message):
    print(f"error: {message}", file=sys.stderr)
    sys.exit(1)


def read_pem(path, marker):
    if not path.is_file():
        fail(f"{path} is missing")
    text = path.read_text().strip()
    if f"-----BEGIN {marker}" not in text and not (
        marker == "PRIVATE KEY" and re.search(r"-----BEGIN [A-Z ]*PRIVATE KEY-----", text)
    ):
        fail(f"{path} does not look like a PEM {marker.lower()}")
    return text


def block(key, text):
    lines = [f"{key}: |"]
    lines += [f"  {line}" for line in text.splitlines()]
    return lines


def without_flexplus_entries(lines):
    """Drop every top-level flexplus_* entry, with the indented lines that belong to it, and the
    comment this script put above them."""
    kept, skipping = [], False
    for line in lines:
        top_level = line and not line[0].isspace()
        if top_level:
            skipping = line.split(":", 1)[0].strip() in KEYS or line.startswith(HEADING)
        if not skipping:
            kept.append(line)
    while kept and not kept[-1].strip():
        kept.pop()
    return kept


def write_identity(secrets, thing_name, endpoint, root_ca, certificate, private_key):
    """Set the four flexplus_* entries in the secrets file, from the endpoint and three PEM texts.
    Every other entry stays as it is. The file is readable for its owner only from the start."""
    existing = secrets.read_text(encoding="utf-8").splitlines() if secrets.is_file() else []
    lines = without_flexplus_entries(existing)
    lines += ["", f"{HEADING} {thing_name}, written by bundle-to-secrets.py. Keep this file private."]
    lines += [f'flexplus_endpoint: "{endpoint}"']
    lines += block("flexplus_root_ca", root_ca.strip())
    lines += block("flexplus_certificate", certificate.strip())
    lines += block("flexplus_private_key", private_key.strip())
    with open(os.open(secrets, os.O_WRONLY | os.O_CREAT, 0o600), "w", encoding="utf-8") as file:
        os.chmod(secrets, 0o600)
        file.truncate()
        file.write("\n".join(lines) + "\n")


def substitution_thing_name():
    config = HERE / "flexplus-ct.yaml"
    if not config.is_file():
        return None
    match = re.search(r"^\s+thing_name:\s*['\"]?([^'\"\s#]+)", config.read_text(), re.MULTILINE)
    return match.group(1) if match else None


def main():
    if len(sys.argv) not in (2, 3):
        fail("usage: python3 bundle-to-secrets.py <bundle folder> [secrets.yaml]")
    bundle = Path(sys.argv[1]).expanduser()
    secrets = Path(sys.argv[2]).expanduser() if len(sys.argv) == 3 else HERE / "secrets.yaml"

    thing_file = bundle / "thing.json"
    if not thing_file.is_file():
        fail(f"{thing_file} is missing")
    thing = json.loads(thing_file.read_text())
    thing_name, endpoint = thing.get("thing_name"), thing.get("endpoint")
    if not thing_name or not endpoint:
        fail(f"{thing_file} has no thing_name or no endpoint")

    root_ca = read_pem(bundle / "AmazonRootCA1.pem", "CERTIFICATE")
    certificate = read_pem(bundle / "certificate.pem", "CERTIFICATE")
    private_key = read_pem(bundle / "private-key.pem", "PRIVATE KEY")

    write_identity(secrets, thing_name, endpoint, root_ca, certificate, private_key)
    print(f"Wrote the identity of {thing_name} into {secrets}")

    configured = substitution_thing_name()
    if configured and configured != thing_name:
        print(
            f"warning: flexplus-ct.yaml has thing_name {configured}, but the bundle is for "
            f"{thing_name}. Set thing_name to {thing_name} before you flash, or the broker "
            "refuses the board.",
            file=sys.stderr,
        )
        sys.exit(2)


if __name__ == "__main__":
    main()
