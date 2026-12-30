"""The folder with one subfolder per device, and what the wizard remembers about each.

A device's folder holds flexplus-ct.yaml, secrets.yaml, packages/, flexplus_profile.h, bundle/
and wizard.json. The last one is how the wizard resumes: the choices made and the steps done,
and no secret. The folders hold private keys, so they are outside the repository and readable
for their owner only.
"""

import json
import os
import re
import tempfile
from pathlib import Path

STATE_FILE = "wizard.json"
STATE_VERSION = 1
# ESPHome takes up to 31 of a-z, 0-9 and "-". A hyphen at either end makes a bad network name, and
# a first one looks like an option to the commands the id is passed to.
DEVICE_ID = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,29}[a-z0-9])?")


class UserError(Exception):
    """Something the person at the page can put right. fields maps an input to its message."""

    def __init__(self, message, fields=None, status=400):
        super().__init__(message)
        self.fields, self.status = fields or {}, status


def check_device_id(device_id):
    if not isinstance(device_id, str) or not DEVICE_ID.fullmatch(device_id):
        message = (
            "Use 1 to 31 lowercase letters, digits and hyphens, with a letter or a digit "
            "at the start and at the end."
        )
        raise UserError("This device id cannot be used.", {"id": message})
    return device_id


def write_private(path, text):
    """Replace a file in one step, readable for its owner only from the start."""
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as file:
            file.write(text)
        os.replace(temporary, path)
    except BaseException:
        os.unlink(temporary)
        raise


class Workspace:
    def __init__(self, root):
        self.root = Path(root).expanduser().resolve()

    def folder(self, device_id):
        return self.root / check_device_id(device_id)

    def devices(self):
        """Every device the wizard made here, the last one worked on first."""
        found = []
        for file in self.root.glob(f"*/{STATE_FILE}"):
            try:
                found.append((file.stat().st_mtime, self.load(file.parent.name)))
            except (OSError, UserError):
                continue
        return [state for _, state in sorted(found, key=lambda item: item[0], reverse=True)]

    def load(self, device_id):
        file = self.folder(device_id) / STATE_FILE
        try:
            state = json.loads(file.read_text(encoding="utf-8"))
        except FileNotFoundError:
            raise UserError(f"There is no device {device_id} in {self.root}.", status=404)
        except ValueError:
            raise UserError(f"{file} cannot be read.", status=500)
        if not isinstance(state, dict) or state.get("version") != STATE_VERSION or state.get("id") != device_id:
            raise UserError(f"{file} is not from this version of the wizard.", status=500)
        import esp32_ct  # here: both import this module
        import shelly
        return esp32_ct.upgrade(shelly.upgrade(state))

    def save(self, state):
        write_private(self.folder(state["id"]) / STATE_FILE, json.dumps(state, indent=2, ensure_ascii=False) + "\n")

    def create(self, device_id):
        """Make the device's folder. Refuses one that is already there, whatever is in it."""
        folder = self.folder(device_id)
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            folder.mkdir(mode=0o700)
        except FileExistsError:
            raise UserError(
                "There is already a folder for this device.",
                {"id": f"{folder} exists. Go back to Start to carry on with it, or choose another id."},
                status=409,
            )
        return folder
