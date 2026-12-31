"""The ESP32 with CT clamps: reading the board, checking what the installer fills in, and writing
its flexplus-ct.yaml and secrets.yaml.

Every value typed in reaches YAML through quoted(), so it cannot break or inject YAML.
"""

import base64
import hashlib
import importlib.util
import json
import os
import re
import shutil
import time
from pathlib import Path

from jobs import Failure
from workspace import UserError, write_private

REPOSITORY = Path(__file__).resolve().parent.parent
SOURCE = REPOSITORY / "devices" / "esphome" / "ct-clamp"
TYPE = "esp32-ct"
OWN_TOPICS = ()  # this firmware publishes nothing but the profile's messages
YAML_FILE = "flexplus-ct.yaml"
SECRETS_FILE = "secrets.yaml"
HEADERS = ("flexplus_profile.h", "flexplus_update.h")  # the firmware's own code, next to the YAML
UPDATE_FOLDER = "update"  # in the device's folder: the firmware built to send as an update

CLAMP_PINS = (39, 34, 35, 32, 33, 36)  # ADC1; the first three are the defaults, in this order
# Pins that can drive an output and do not decide how the chip starts, hold its flash or its USB.
RELAY_PINS = (26, 27, 25, 16, 17, 18, 19, 21, 22, 23, 32, 33)
DEFAULT_VOLTAGE = 230
CIRCUIT_MAX = 40
# What the clamps are on: the phases of one connection, or a circuit each, which FLEX+ calls channels.
PHASES, CHANNELS = "phases", "channels"
PHASE_CLAMPS = 3
CHANNEL_NAME_MAX = 32  # FLEX+'s limit for the name of a channel
FLEXPLUS_KEYS = ("flexplus_endpoint", "flexplus_root_ca", "flexplus_certificate", "flexplus_private_key")


def load_script(name):
    """One of the board's own scripts as a module: the wizard uses it, and keeps no copy of it."""
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), SOURCE / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def read_board(port=None):
    script = load_script("find-device-id")
    try:
        return script.read_board(port)
    except script.BoardError as error:
        message = str(error)
        raise UserError(message[0].upper() + message[1:] + ".")


def serial_ports():
    """The serial ports a board can be on, those that are never one left out."""
    folder = Path("/dev")
    ports = [*folder.glob("cu.*"), *folder.glob("ttyUSB*"), *folder.glob("ttyACM*")]
    return sorted(str(port) for port in ports if not re.search(r"Bluetooth|debug-console|wlan", port.name))


def copy_files(folder):
    """What the board's configuration includes. Never over a file that is there: the calibration of
    the clamps is in one of them."""
    shutil.copytree(SOURCE / "packages", folder / "packages")
    for name in HEADERS:
        shutil.copy(SOURCE / name, folder / name)


def update_profile(folder):
    """Bring the firmware's own code, flexplus_profile.h and flexplus_update.h, up to date with the
    repository's. No one edits it, and a folder made before a fix would keep the fault. Returns
    whether it changed."""
    changed = False
    for name in HEADERS:
        new, path = (SOURCE / name).read_bytes(), folder / name
        if not path.is_file() or path.read_bytes() != new:
            path.write_bytes(new)
            changed = True
    return changed


# What a package of a folder made before channels lacks, and how it gets it. The files are changed
# where they stand and never replaced: ct-clamp.yaml holds the calibration of the clamps, and the
# others may hold changes of the installer's too.
CLAMP_DEFAULTS = '  key: ""\n  name: ""\n'
CLAMP_BOOT = (
    "\n# The clamp's channel, when the board reports channels. Does nothing without a key.\n"
    "esphome:\n  on_boot:\n    then:\n"
    "      - lambda: 'flexplus::meter.set_channel(${clamp}, \"${key}\", \"${name}\");'\n"
)
OLD_BEGIN = 'flexplus::meter.begin("${thing_name}", id(sntp_time));'
NEW_BEGIN = 'flexplus::meter.begin("${thing_name}", id(sntp_time), "${report_form}", "${flexplus_settings}");'
SETTINGS = "# What the board stored of the other broker's commands, it forgets when it comes to this one.\nsubstitutions:\n  flexplus_settings: %s\n\n"


def migrate_clamp(text):
    if "set_channel" in text:
        return text
    if re.search(r"(?m)^esphome:", text):
        raise UserError("packages/ct-clamp.yaml in this device's folder was changed in a way the wizard cannot bring up to date. "
                        "Copy the one from devices/esphome/ct-clamp/packages over it, and put your calibration back in.")
    text = text.replace("${phase}", "${clamp}").replace(
        'vars phase ("1", "2" or "3") and adc_pin', 'vars clamp ("1", "2", and so on) and adc_pin')
    if re.search(r"(?m)^defaults:\n", text):
        text = re.sub(r"(?m)^defaults:\n((?:[ \t]+.*\n)*)", lambda match: match.group(0) + CLAMP_DEFAULTS, text, count=1)
    else:
        text = "defaults:\n" + CLAMP_DEFAULTS + "\n" + text
    return text.rstrip("\n") + "\n" + CLAMP_BOOT


def migrate_profile(text):
    if "${report_form}" in text:
        return text
    if OLD_BEGIN not in text:
        raise UserError("packages/flexplus-profile.yaml in this device's folder was changed in a way the wizard cannot bring up to date. "
                        "Copy the one from devices/esphome/ct-clamp/packages over it.")
    return text.replace(OLD_BEGIN, NEW_BEGIN)


def migrate_connection(name):
    def migrate(text):
        if "flexplus_settings" in text:
            return text
        block = SETTINGS % name
        return re.sub(r"(?m)^mqtt:", lambda match: block + match.group(0), text, count=1) if re.search(r"(?m)^mqtt:", text) else text + "\n" + block
    return migrate


# remote-update.yaml came with updates over the internet: a folder from before gets it as it is.
MIGRATIONS = (("ct-clamp.yaml", migrate_clamp), ("flexplus-profile.yaml", migrate_profile),
              ("connect-local.yaml", migrate_connection("local")), ("connect-flexplus.yaml", migrate_connection("flexplus")),
              ("remote-update.yaml", lambda text: text))


def update_files(folder):
    """Bring a device's folder up to date with the repository's: flexplus_profile.h as it is there,
    and the packages of a folder made before channels changed to what that file and the wizard's
    flexplus-ct.yaml now expect. Returns whether anything changed."""
    changes = []
    for name, migrate in MIGRATIONS:
        path = folder / "packages" / name
        if not path.is_file():
            shutil.copy(SOURCE / "packages" / name, path)
            changes.append(None)
            continue
        old = path.read_text(encoding="utf-8")
        new = migrate(old)
        if new != old:
            changes.append((path, new))
    for change in changes:  # only once every file could be brought up to date
        if change:
            change[0].write_text(change[1], encoding="utf-8")
    return update_profile(folder) or bool(changes)


# --- What the installer fills in -------------------------------------------------------------


def new_state(device_id, board):
    return {
        "version": 1,
        "type": TYPE,
        "id": device_id,
        "port": board.get("port"),
        "board": board,
        "voltage": DEFAULT_VOLTAGE,
        "form": PHASES,
        "clamps": [{"pin": CLAMP_PINS[0], "name": "", "key": ""}],
        "retired": [],
        "relay": {"on": False, "pin": RELAY_PINS[0], "inverted": False},
        "wifi2": False,
        "api": False,
        "ota": False,
        "hotspot_same": True,
        "ota_same": True,
        "ota_on_board": False,
        "connection": "local",
        "done": {"board": True},
    }


def text(data, key):
    """A typed value as a clean string. Control characters and broken Unicode are never meant."""
    value = data.get(key)
    if value is None:
        return ""
    if not isinstance(value, str):
        raise UserError("This value is not text.", {key: "This has to be text."})
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise UserError("This value cannot be used.", {key: "This holds a character that cannot be stored."})
    if re.search(r"[\x00-\x1f\x7f-\x9f]", value):
        raise UserError("This value cannot be used.", {key: "This holds a line break or another hidden character."})
    return value


def whole(value):
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def entity_key(name):
    """What ESPHome makes of a name; two entities with the same one cannot be told apart."""
    return re.sub(r"[^a-z0-9_-]", "_", name.lower())


def upgrade(state):
    """A board saved before channels reports phases, as it did."""
    if state.get("type") == TYPE:
        state.setdefault("form", PHASES)
        state.setdefault("retired", [])
        for clamp in state.get("clamps", []):
            clamp.setdefault("key", "")
    return state


def channel_list(state):
    """The channels the board declares in its info message, in the order of its clamps."""
    if state.get("form") != CHANNELS:
        return []
    return [{"key": clamp["key"], "name": clamp["name"]} for clamp in state["clamps"]]


def new_key(used):
    """A channel key this board never had: c1, c2 and so on."""
    number = 1
    while f"c{number}" in used:
        number += 1
    return f"c{number}"


def c_escaped(name):
    """A name as it stands between the quotes of a C++ string in the firmware. The bracket is
    written as its code: ESPHome reads id(...) in a lambda as one of its own ids."""
    return name.replace("\\", "\\\\").replace('"', '\\"').replace("(", "\\050")


def electrical(data, state=None):
    """Check step 3 against the board as it is saved. Returns form, voltage, clamps, retired and
    relay for the state.

    A channel's key is the wizard's to give, and stays with its circuit: a clamp that comes with its
    key is the same circuit, renamed or not. A clamp that comes without one, or with "moved", is on
    another circuit and gets a key the board never had; the key it had is retired, as is the key of
    a clamp that is gone."""
    state = state or {}
    fields = {}
    form = data.get("form", PHASES)
    if form not in (PHASES, CHANNELS):
        raise UserError("Choose what the clamps are on.", {"form": "Choose one of the two."})
    most = PHASE_CLAMPS if form == PHASES else len(CLAMP_PINS)
    name_max = CIRCUIT_MAX if form == PHASES else CHANNEL_NAME_MAX
    voltage = whole(data.get("voltage"))
    if voltage is None or not 50 <= voltage <= 500:
        fields["voltage"] = "Fill in a whole number of volts from 50 to 500."

    clamps, names, pins = [], {}, {}
    given = data.get("clamps")
    if not isinstance(given, list) or not 1 <= len(given) <= most or not all(isinstance(c, dict) for c in given):
        if form == PHASES:
            raise UserError("One connection has one to three phases, so one to three clamps.", {"clamps": "Choose 1, 2 or 3."})
        raise UserError(f"A board has one to {most} clamps.", {"clamps": f"Choose 1 to {most}."})
    held = [clamp.get("key") for clamp in state.get("clamps", []) if clamp.get("key")]
    used = {*held, *state.get("retired", [])}
    kept = set()
    for number, clamp in enumerate(given, 1):
        pin = whole(clamp.get("pin"))
        if pin not in CLAMP_PINS:
            fields[f"pin{number}"] = "Choose one of the pins in the list."
        elif pin in pins:
            fields[f"pin{number}"] = f"Clamp {pins[pin]} is already on GPIO{pin}."
        else:
            pins[pin] = number
        try:
            name = text(clamp, "name").strip()
        except UserError as error:
            name, fields[f"name{number}"] = "", error.fields["name"]
        if form == CHANNELS and not name and f"name{number}" not in fields:
            fields[f"name{number}"] = "Name the circuit this clamp is on: FLEX+ shows the name."
        elif len(name) > name_max:
            fields[f"name{number}"] = f"Use at most {name_max} characters."
        elif "$" in name:
            fields[f"name{number}"] = "A name cannot hold a $: ESPHome reads it as a variable."
        else:
            key = entity_key(name or f"L{number}")
            if key in names:
                fields[f"name{number}"] = f"Too much like the name of clamp {names[key]}: ESPHome cannot tell them apart."
            names.setdefault(key, number)
        key = clamp.get("key") if clamp.get("key") in held and clamp.get("key") not in kept and clamp.get("moved") is not True else ""
        kept.add(key)
        clamps.append({"pin": pin, "name": name, "key": key})
    if form == CHANNELS:
        for clamp in clamps:
            if not clamp["key"]:
                clamp["key"] = new_key(used)
                used.add(clamp["key"])
    kept.discard("")
    retired = sorted({*state.get("retired", []), *(key for key in held if key not in kept)})

    relay = data.get("relay") if isinstance(data.get("relay"), dict) else {}
    on, pin = relay.get("on") is True, whole(relay.get("pin"))
    if on and pin not in RELAY_PINS:
        fields["relay_pin"] = "Choose one of the pins in the list."
    elif on and pin in pins:
        fields["relay_pin"] = f"Clamp {pins[pin]} is already on GPIO{pin}."
    if fields:
        raise UserError("Some values need a correction.", fields)
    pin = pin if pin in RELAY_PINS else RELAY_PINS[0]
    return {
        "form": form,
        "voltage": voltage,
        "clamps": clamps,
        "retired": retired,
        "relay": {"on": on, "pin": pin, "inverted": relay.get("inverted") is True},
    }


def wifi_password_fault(password):
    """Why the password is no WPA password, or None. ESPHome and the ESP32 count bytes."""
    length = len(password.encode("utf-8"))
    if length < 8:
        return "A Wi-Fi password has at least 8 characters."
    if length > 63 and not re.fullmatch(r"[0-9A-Fa-f]{64}", password):
        return "A Wi-Fi password has at most 63 characters."
    return None


def api_key_fault(key):
    try:
        raw = base64.b64decode(key, validate=True)
    except ValueError:
        raw = b""
    if len(raw) != 32 or not any(raw):
        return "This is not a key of 32 bytes in base64. Choose Generate key."
    return None


def new_api_key():
    return base64.b64encode(os.urandom(32)).decode()


def network(data, saved):
    """Check step 4 against the secrets already saved. Returns the choices for the state and the
    secrets to write, None for one that has to go. An empty password keeps the saved one."""
    fields, secrets = {}, {}

    def password(key, entry, fault):
        try:
            value = text(data, key) or saved.get(entry, "")
        except UserError as error:
            fields.update(error.fields)
            return
        problem = "Fill in this password." if not value else fault(value)
        if problem:
            fields[key] = problem
        secrets[entry] = value

    def ssid(key, entry):
        try:
            secrets[entry] = text(data, key)
        except UserError as error:
            fields.update(error.fields)
            return
        if not 1 <= len(secrets[entry].encode("utf-8")) <= 32:
            fields[key] = "Fill in the name of the network, at most 32 characters."

    flags = {key: data.get(key) is True for key in ("wifi2", "api", "ota", "hotspot_same", "ota_same")}
    ssid("wifi_ssid", "wifi_ssid")
    password("wifi_password", "wifi_password", wifi_password_fault)
    if flags["wifi2"]:
        ssid("wifi2_ssid", "wifi2_ssid")
        password("wifi2_password", "wifi2_password", wifi_password_fault)
    else:
        secrets.update(wifi2_ssid=None, wifi2_password=None)
    if flags["hotspot_same"]:
        secrets["ap_password"] = secrets.get("wifi_password")
    else:
        password("ap_password", "ap_password", wifi_password_fault)
    if flags["api"]:
        password("api_key", "api_encryption_key", api_key_fault)
    else:
        secrets["api_encryption_key"] = None
    if not flags["ota"]:
        secrets["ota_password"] = None
    elif flags["ota_same"]:
        secrets["ota_password"] = secrets.get("wifi_password")
    else:
        password("ota_password", "ota_password", lambda value: None)
    if fields:
        raise UserError("Some values need a correction.", fields)
    return flags, secrets


# --- flexplus-ct.yaml ------------------------------------------------------------------------


def quoted(value):
    """A string as YAML. JSON's double-quoted strings are YAML's, apart from a few characters that
    YAML wants escaped and JSON leaves as they are."""
    return re.sub(
        "[\x7f-\x9f  ﻿]",
        lambda match: f"\\u{ord(match.group()):04x}",
        json.dumps(value, ensure_ascii=False),
    )


def render_yaml(state):
    """The device's flexplus-ct.yaml. The same parts as the one in the repository, with only those
    the device uses."""
    relay, number = state["relay"], len(state["clamps"])
    lines = [
        "# Written by the setup wizard (wizard/ in flexplus-ems-devices), which writes it again when",
        "# you change something there. Each part is explained in its own file under packages/.",
        "",
        "substitutions:",
        f"  thing_name: {quoted(state['id'])}",
        f"  mains_voltage: {quoted(str(state['voltage']))}",
        f"  report_form: {CHANNELS if state.get('form') == CHANNELS else PHASES}",
        "",
        "packages:",
        "  board: !include packages/board.yaml",
        "  profile: !include packages/flexplus-profile.yaml",
        "  remote_update: !include packages/remote-update.yaml",
        f"  connection: !include packages/connect-{'flexplus' if state['connection'] == 'flexplus' else 'local'}.yaml",
    ]
    for option, package in (("wifi2", "wifi_second: !include packages/wifi-second.yaml"),
                            ("api", "api: !include packages/api.yaml"),
                            ("ota", "ota: !include packages/ota.yaml")):
        if state[option]:
            lines.append(f"  {package}")
    for index, clamp in zip(range(1, number + 1), state["clamps"]):
        lines += [
            f"  clamp_{index}: !include",
            "    file: packages/ct-clamp.yaml",
            "    vars:",
            f"      clamp: {quoted(str(index))}",
            f"      adc_pin: {quoted('GPIO%d' % clamp['pin'])}",
        ]
        if clamp["name"]:
            lines.append(f"      circuit: {quoted(clamp['name'])}")
        if state.get("form") == CHANNELS:
            lines += [f"      key: {quoted(clamp['key'])}", f"      name: {quoted(c_escaped(clamp['name']))}"]
    if relay["on"]:
        lines += [
            "  relay: !include",
            "    file: packages/switch.yaml",
            "    vars:",
            f"      relay_pin: {quoted('GPIO%d' % relay['pin'])}",
            f"      relay_inverted: {quoted('true' if relay['inverted'] else 'false')}",
        ]
    return "\n".join(lines) + "\n"


def write_yaml(folder, state):
    """Write the configuration. Returns whether it changed."""
    path, new = folder / YAML_FILE, render_yaml(state)
    if path.is_file() and path.read_text(encoding="utf-8") == new:
        return False
    write_private(path, new)
    return True


# --- secrets.yaml ----------------------------------------------------------------------------

# ESPHome replaces $name and ${...} in every string, secrets included. This gives a plain $.
DOLLAR = "${'$'}"


def read_secrets(folder):
    """The one-line entries of secrets.yaml. The PEM blocks are only listed, with an empty value."""
    path, found = folder / SECRETS_FILE, {}
    if not path.is_file():
        return found
    for line in path.read_text(encoding="utf-8").splitlines():
        match = re.match(r"([A-Za-z_][A-Za-z0-9_]*):\s*(.*?)\s*$", line)
        if not match:
            continue
        key, value = match.groups()
        if value.startswith('"'):
            try:
                value = json.loads(value)
            except ValueError:
                value = value.strip('"')
        elif value.startswith("|"):
            value = ""
        found[key] = value.replace(DOLLAR, "$")
    return found


def write_secrets(folder, entries):
    """Set these entries, remove those that are None, and leave every other line as it is. Returns
    whether the file changed."""
    path = folder / SECRETS_FILE
    old = path.read_text(encoding="utf-8") if path.is_file() else (
        "# Written by the setup wizard. It holds passwords and, later, the device's private key: keep it\n"
        "# private, and out of every repository.\n\n"
    )
    lines, left = [], dict(entries)
    for line in old.splitlines():
        key = line.split(":", 1)[0]
        if key in entries:
            if left.get(key) is not None:
                lines.append(f"{key}: {quoted(left[key].replace('$', DOLLAR))}")
            left.pop(key, None)
        else:
            lines.append(line)
    new = [f"{key}: {quoted(value.replace('$', DOLLAR))}" for key, value in left.items() if value is not None]
    # Before the FLEX+ identity, whose blocks run to the end of the file.
    identity = next((i for i, line in enumerate(lines) if line.startswith(("# The FLEX+ identity", "flexplus_"))), len(lines))
    lines[identity:identity] = new
    text_now = "\n".join(lines) + "\n"
    if path.is_file() and text_now == old:
        os.chmod(path, 0o600)
        return False
    write_private(path, text_now)
    return True


def secret_values(folder):
    """What must never show in a log: every saved value but the names of the networks and the
    addresses."""
    public = ("wifi_ssid", "wifi2_ssid", "local_broker", "flexplus_endpoint")
    return [value for key, value in read_secrets(folder).items() if value and key not in public]


# --- The commands ----------------------------------------------------------------------------


def config_step():
    return ("Check the configuration", ["esphome", "config", YAML_FILE])


def wifi_port(state):
    """The board's name on the network, when the firmware on it takes new firmware over Wi-Fi. A
    folder from before the wizard kept that has it from the last flash that held."""
    done = state["done"]
    on_board = state.get("ota_on_board")
    if on_board is None:
        on_board = bool(state["ota"] and (done.get("flash") or done.get("connected")))
    return f"{state['id']}.local" if on_board else None


def flash_steps(port):
    """Build and flash, over USB or to the board's name on the network."""
    return [
        ("Build the firmware", ["esphome", "compile", YAML_FILE]),
        ("Flash the board", ["esphome", "upload", "--device", port, YAML_FILE]),
    ]


def log_step(runner, port, wifi=False):
    """The board's log: over USB from a fresh start, where this ESPHome can ask for one, or over
    Wi-Fi from where it is."""
    _, options = runner.run(["esphome", "logs", "--help"])
    reset = ["--reset"] if "--reset" in options and not wifi else []
    return ("Read the board's log", ["esphome", "logs", "--device", port, *reset, YAML_FILE])


def built_firmware(folder, device_id):
    """The firmware ESPHome built last in the folder, in the form a board takes over the network."""
    build = folder / ".esphome" / "build" / device_id
    # Where this ESPHome leaves it, and where an older one did.
    found = [file for file in (build / "build" / "firmware.ota.bin", build / ".pioenvs" / device_id / "firmware.ota.bin") if file.is_file()]
    if not found:
        raise Failure(f"The build left no firmware.ota.bin under {build}.")
    return max(found, key=lambda file: file.stat().st_mtime).read_bytes()


def keep_update(folder, firmware, now=None):
    """Keep a built firmware in the device's folder as the update to send, with what the update
    command needs of it. It holds the device's private key, so it is readable for the installer only."""
    target = folder / UPDATE_FOLDER
    target.mkdir(mode=0o700, exist_ok=True)
    file = target / "firmware.ota.bin"
    handle = os.open(file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(handle, "wb") as out:
        out.write(firmware)
    os.chmod(file, 0o600)
    return {"file": str(file), "md5": hashlib.md5(firmware).hexdigest(), "size": len(firmware),
            "built": time.strftime("%Y-%m-%d %H:%M", time.localtime(now))}


START_STATE = re.compile(r"-> (\S+)/ems/state (\{.*\"reason\":\"(?:no_rules|boot|no_config|config)\".*\})")


def start_state(line, device_id):
    """Whether this log line is the board telling the broker how it started."""
    match = START_STATE.search(line)
    return bool(match and match.group(1) == device_id)
