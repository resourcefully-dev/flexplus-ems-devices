#!/usr/bin/env python3
"""Show the board plugged in over USB and suggest a unique device id for it.

    python3 find-device-id.py [port]

Reads the board with esptool, which comes with ESPHome, and prints its chip, its features, its
MAC address and an id made of "esp32-ct-" and the last six characters of that address. The port
is found automatically; give it, for example /dev/cu.usbserial-0001, when more than one board is
plugged in.

The id is a suggestion: thing_name in flexplus-ct.yaml can be any name that is unique in FLEX+.
The board is only read, and restarts afterwards. No file is changed. Colours are left out when
the output is not a terminal or NO_COLOR is set.
"""

import os
import re
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

PREFIX = "esp32-ct-"
CHIP = "ESP32"  # the chip flexplus-ct.yaml is for, as esptool names it

BOLD, DIM, GREEN, YELLOW, CYAN = "1", "2", "1;32", "1;33", "36"
USE_COLOUR = sys.stdout.isatty() and not os.environ.get("NO_COLOR")


def colour(text, code):
    return f"\033[{code}m{text}\033[0m" if USE_COLOUR else text


def row(icon, label, value, code=None):
    """One line of the review; a long value continues under its own column."""
    first, *rest = textwrap.wrap(value, 60) or [""]
    print(f"  {icon} {colour(f'{label:<12}', DIM)} {colour(first, code) if code else first}")
    for line in rest:
        print(f"{'':18}{line}")


def fail(message):
    print(f"error: {message}", file=sys.stderr)
    sys.exit(1)


def find_esptool():
    """esptool on the PATH, or the one installed along with the esphome command."""
    found = shutil.which("esptool")
    if found:
        return found
    esphome = shutil.which("esphome")
    if not esphome:
        fail("neither esptool nor esphome was found. Install ESPHome first")
    esphome = Path(esphome).resolve()
    folders = [esphome.parent, esphome.parent.parent / "libexec" / "bin"]  # pip or pipx, Homebrew
    for folder in folders:
        if (folder / "esptool").is_file():
            return str(folder / "esptool")
    fail("esptool was not found next to ESPHome. Install it with: pip install esptool")


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")  # a terminal without the icons still works
    if len(sys.argv) > 2 or (len(sys.argv) == 2 and sys.argv[1].startswith("-")):
        fail("usage: python3 find-device-id.py [port]")
    command = [find_esptool()]
    if len(sys.argv) == 2:
        command += ["--port", sys.argv[1]]
    command.append("read-mac")

    print("🔍 Reading the board...", flush=True)
    result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    match = re.search(r"MAC:\s+((?:[0-9a-f]{2}:){5}[0-9a-f]{2})\s*$", result.stdout, re.MULTILINE | re.IGNORECASE)
    if result.returncode != 0 or not match:
        print(result.stdout.strip(), file=sys.stderr)
        fail(
            "could not read the board. Check that it is plugged in with a USB cable that carries "
            "data, and that no other program, such as esphome logs, is using its port"
        )

    mac = match.group(1).lower()
    device_id = PREFIX + mac.replace(":", "")[-6:]
    connected = re.search(r"Connected to (\S+) on (.+?):?\s*$", result.stdout, re.MULTILINE)

    def detail(name):
        found = re.search(rf"^{name}:\s+(.+?)\s*$", result.stdout, re.MULTILINE)
        return found.group(1) if found else "unknown"

    print()
    print(colour("Your board", BOLD))
    print()
    row("🔌", "Port", connected.group(2) if connected else "unknown")
    row("🧠", "Chip", detail("Chip type"), CYAN)
    row("📡", "Features", detail("Features"))
    row("💎", "Crystal", detail("Crystal frequency"))
    row("📇", "MAC address", mac)
    row("🆔", "Device id", device_id, GREEN)
    print()
    if connected and connected.group(1) == CHIP:
        print(f"✅ {colour('This chip is the one flexplus-ct.yaml is made for.', GREEN)}")
    elif connected:
        print(
            f"❗ {colour(f'This is an {connected.group(1)}, and flexplus-ct.yaml is for an {CHIP}.', YELLOW)}\n"
            "   Change the board and the clamps' adc_pin in it before you flash."
        )
    print()
    print("To use this device id, set it in flexplus-ct.yaml:")
    print()
    print(f"  {colour('thing_name:', CYAN)} {colour(device_id, GREEN)}")


if __name__ == "__main__":
    main()
