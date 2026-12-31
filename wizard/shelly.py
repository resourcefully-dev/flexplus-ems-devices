"""A Shelly: finding it on its own hotspot or on the network, reading what it meters, and setting
it up over its own HTTP API, from the Wi-Fi to the scripts and the certificate.

Nothing is flashed: the Shelly keeps its firmware, and runs the two scripts of devices/shelly/.
The settings are those of the Shelly's manual there, which says why each one is as it is.
"""

import hashlib
import http.client
import json
import re
import secrets
import socket
import time
from pathlib import Path

from esp32_ct import text, wifi_password_fault
from jobs import Failure
from workspace import UserError, write_private

REPOSITORY = Path(__file__).resolve().parent.parent
SOURCE = REPOSITORY / "devices" / "shelly" / "pro-3em"
TYPE = "shelly"
SECRETS_FILE = "secrets.json"
HOTSPOT = "192.168.33.1"  # every Shelly, on its own hotspot
USER = "admin"
# The script on the device, and its file. The watchdog looks for the meter script by this name.
METER, WATCHDOG = ("flexplus-meter", "meter.js"), ("flexplus-watchdog", "watchdog.js")
OLDEST_FIRMWARE = (1, 4, 2)
CHUNK = 1024  # characters of a script or a certificate per call
PASSWORD_MIN = 8
KVS_KEYS = ("flexplus_config", "flexplus_rules")
# What a Shelly's firmware publishes by itself under its id: whether it is connected, as its last will.
OWN_TOPICS = ("online",)
# The component a channel is read from, per kind; the three-phase meter of kind 0 has no channels.
COMPONENT = {1: "em1", 2: "switch"}
# As the profile has them: channels per device, characters per name.
MOST_CHANNELS = 16
NAME_MAX = 32
KINDS = {0: "A three-phase meter", 1: "Meter channels", 2: "Switches with a meter"}


class Unreachable(Failure):
    """Nothing answers at the address."""


class NeedsPassword(Failure):
    """The Shelly asks for a password, and the one given is none or wrong."""


class RpcError(Failure):
    """The Shelly refused a call."""

    def __init__(self, method, code, message):
        super().__init__(f"The Shelly refused {method}: {message} ({code}).")
        self.code = code


def digest(*parts):
    return hashlib.sha256(":".join(parts).encode()).hexdigest()


def ha1(device_id, password):
    """What the Shelly keeps of its password: the realm is its own id."""
    return digest(USER, device_id, password)


def authorization(challenge, password, cnonce=None):
    """The answer to a Digest challenge with SHA-256 and qop auth, for a POST to /rpc."""
    fields = dict(re.findall(r'(\w+)="?([^",]+)"?', challenge))
    realm, nonce = fields.get("realm", ""), fields.get("nonce", "")
    cnonce, count = cnonce or secrets.token_hex(8), "00000001"
    response = digest(ha1(realm, password), nonce, count, cnonce, "auth", digest("POST", "/rpc"))
    return (f'Digest username="{USER}", realm="{realm}", nonce="{nonce}", uri="/rpc", cnonce="{cnonce}", '
            f'nc={count}, qop=auth, response="{response}", algorithm=SHA-256')


class Client:
    """The Shelly at one address. demo.FakeClient answers in its place with --demo."""

    def __init__(self, host, password=None, timeout=8):
        self.host, self.password, self.timeout = host, password, timeout
        self.address = None

    def _request(self, method, path, body=None, headers=None, timeout=None):
        try:
            # A Shelly has an IPv4 address only. Asked for any kind, the lookup of a .local name
            # waits five seconds for an IPv6 one, at every call.
            self.address = self.address or socket.getaddrinfo(self.host, 80, socket.AF_INET)[0][4][0]
        except OSError as error:
            raise Unreachable(f"Nothing answers at {self.host}: {error}.")
        connection = http.client.HTTPConnection(self.address, 80, timeout=timeout or self.timeout)
        try:
            connection.request(method, path, body=body, headers=headers or {})
            response = connection.getresponse()
            return response.status, response.headers, response.read()
        except (OSError, http.client.HTTPException) as error:
            raise Unreachable(f"Nothing answers at {self.host}: {error}.")
        finally:
            connection.close()

    def info(self):
        """What a Shelly says of itself to anyone: its id, model and firmware. No password."""
        status, _, body = self._request("GET", "/shelly")
        try:
            found = json.loads(body)
        except ValueError:
            found = None
        if status != 200 or not isinstance(found, dict) or "id" not in found:
            raise Unreachable(f"What answers at {self.host} is no Shelly.")
        return found

    def call(self, method, params=None, timeout=None):
        body = json.dumps({"id": 1, "method": method, "params": params or {}}).encode()
        headers = {"Content-Type": "application/json"}
        status, answered, data = self._request("POST", "/rpc", body, headers, timeout)
        if status == 401 and self.password:
            headers["Authorization"] = authorization(answered.get("WWW-Authenticate", ""), self.password)
            status, answered, data = self._request("POST", "/rpc", body, headers, timeout)
        if status == 401:
            raise NeedsPassword("The Shelly has a password, and this is not it." if self.password
                                else "The Shelly has a password. Fill it in.")
        try:
            answer = json.loads(data)
        except ValueError:
            answer = None
        if not isinstance(answer, dict):
            raise Unreachable(f"What answers at {self.host} is no Shelly.")
        if "error" in answer:
            error = answer["error"] if isinstance(answer["error"], dict) else {}
            raise RpcError(method, error.get("code"), error.get("message"))
        return answer.get("result")


# --- What a Shelly is ------------------------------------------------------------------------


def version(firmware):
    """A firmware version as numbers to compare, for example (1, 4, 4)."""
    match = re.match(r"(\d+)\.(\d+)\.(\d+)", str(firmware))
    return tuple(int(part) for part in match.groups()) if match else (0, 0, 0)


def meters(status):
    """What the meter script will read on a device with this status, as its detect() decides it:
    the kind and the number of channels, or (None, 0) for a device that meters nothing it reads."""
    if "em:0" in status:
        return 0, 3
    count = 0
    while count < MOST_CHANNELS and f"em1data:{count}" in status:
        count += 1
    if count:
        return 1, count
    while count < MOST_CHANNELS and isinstance(status.get(f"switch:{count}"), dict) and status[f"switch:{count}"].get("aenergy"):
        count += 1
    return (2, count) if count else (None, 0)


def channel_list(kind, names):
    """The channels the meter script reports for a device of this kind: component 0 under the key
    c1, and so on, as the script counts them. The three-phase meter has none: it reports phases."""
    return [{"key": f"c{n + 1}", "id": n, "name": name} for n, name in enumerate(names)] if kind in COMPONENT else []


def upgrade(state):
    """A Shelly saved when the wizard still counted its channels gets them by key, without names."""
    if state.get("type") == TYPE and isinstance(state.get("channels"), int):
        state["channels"] = channel_list(state["shelly"]["kind"], [""] * state["channels"])
        state["relay"]["on"] = bool(state["shelly"]["switches"])
    return state


def check_host(host):
    if isinstance(host, str) and re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?", host):
        return host
    raise UserError("This is no address.", {"host": "Fill in an address such as 192.168.1.30."})


def read(client):
    """Everything the wizard shows of a Shelly and builds on. Raises a UserError for what the person
    can put right."""
    try:
        info = client.info()
        status = client.call("Shelly.GetStatus")
        kind, channels = meters(status)
        config = client.call("Shelly.GetConfig") if kind in COMPONENT else {}
    except NeedsPassword as error:
        raise UserError(str(error), {"password": str(error)})
    except Unreachable as error:
        hotspot = client.host == HOTSPOT
        raise UserError(
            "No Shelly answers on its hotspot. Join this computer to the Wi-Fi network named Shelly… first."
            if hotspot else str(error), {} if hotspot else {"host": "Nothing answers here."})
    except RpcError as error:
        raise UserError(str(error))
    # What each channel's component is called on the Shelly, which is what the script tells FLEX+.
    names = [str((config.get(f"{COMPONENT[kind]}:{n}") or {}).get("name") or "") for n in range(channels)] if kind in COMPONENT else []
    wifi = status.get("wifi") or {}
    switches = sorted(int(key[7:]) for key in status if re.fullmatch(r"switch:\d+", key))
    old = int(info.get("gen") or 1) < 2
    problem = None
    if old:
        problem = "This is a Shelly of the first generation, which cannot run the FLEX+ scripts."
    elif info.get("profile") == "cover":
        problem = ("This Shelly is set up as a cover, for a roller shutter, and then has no switches. Open its own page "
                   f"at http://{client.host}, set the device profile to Switch, and read it again.")
    elif kind is None:
        problem = "This Shelly has no power meter the FLEX+ scripts can read."
    return {
        "id": str(info["id"]),
        "model": str(info.get("app") or info.get("model") or "Shelly"),
        "mac": str(info.get("mac") or ""),
        "firmware": str(info.get("ver") or ""),
        "auth": bool(info.get("auth_en")),
        "host": client.host,
        "hotspot": client.host == HOTSPOT,
        "ssid": wifi.get("ssid") if wifi.get("sta_ip") else None,
        "kind": kind,
        "kind_name": KINDS.get(kind),
        "channels": channels,
        "names": names,
        "switches": switches,
        "supported": problem is None,
        "problem": problem,
    }


def new_state(found):
    switches = found["switches"]
    return {
        "version": 1,
        "type": TYPE,
        "id": found["id"],
        "shelly": found,
        "host": found["host"],
        "channels": channel_list(found["kind"], found["names"]),
        # on: the Shelly has a switch, and FLEX+ chooses which one it steers. id: the one the
        # wizard's own test switches. off_reduces: a switch that meters carries its load, so
        # there off is reduced.
        "relay": {"on": bool(switches), "id": switches[0] if switches else 0, "off_reduces": found["kind"] == 2},
        "connection": "local",
        "done": {"board": True},
    }


def electrical(data, state):
    """What each channel measures, in the words FLEX+ will show. The Shelly keeps the names."""
    channels = state["channels"]
    names = data.get("names")
    if not isinstance(names, list) or len(names) != len(channels) or not all(isinstance(name, str) for name in names):
        raise UserError("Give every channel a name.")
    names = [name.strip() for name in names]
    fields = {}
    for number, name in enumerate(names):
        if not name:
            fields[f"name_{number}"] = "Say what this channel measures."
        elif len(name) > NAME_MAX or any(ord(character) < 32 or ord(character) == 127 for character in name):
            fields[f"name_{number}"] = f"A name has {NAME_MAX} characters at most, on one line."
        elif names.index(name) != number:
            fields[f"name_{number}"] = "Two channels have this name."
    if fields:
        raise UserError("Check the names.", fields)
    return {"channels": [{**channel, "name": name} for channel, name in zip(channels, names)]}


def test_switch(data, state):
    """The switch the wizard's own relay test uses: the one asked for, or the one used last."""
    wanted = data.get("switch", state["relay"]["id"])
    if wanted not in state["shelly"]["switches"]:
        raise UserError("This Shelly has no such switch.", {"switch": "Choose one of the Shelly's switches."})
    return wanted


def network(data, saved, found):
    """The Wi-Fi the Shelly has to join and its password, checked. Returns the entries for the
    secrets file. A Shelly that is on a network already may keep it."""
    ssid, wifi_password, password = text(data, "wifi_ssid"), text(data, "wifi_password"), text(data, "password")
    fields = {}
    if not ssid and found["hotspot"]:
        fields["wifi_ssid"] = "Fill in the network the Shelly has to join."
    if len(ssid.encode()) > 32:
        fields["wifi_ssid"] = "A network name has 32 characters at most."
    wifi_password = wifi_password or saved.get("wifi_password", "")
    if ssid and wifi_password and wifi_password_fault(wifi_password):
        fields["wifi_password"] = wifi_password_fault(wifi_password)
    password = password or saved.get("password", "")
    # A Shelly without a password may stay so: that is the owner's choice, and the log says what it means.
    if not password and found["auth"]:
        fields["password"] = "Fill in the password this Shelly has."
    elif password and len(password) < PASSWORD_MIN and not found["auth"]:
        fields["password"] = f"Use {PASSWORD_MIN} characters or more."
    if fields:
        raise UserError("Something is missing or wrong.", fields)
    return {"wifi_ssid": ssid, "wifi_password": wifi_password if ssid else None, "password": password or None}


# --- secrets.json ----------------------------------------------------------------------------


def read_secrets(folder):
    path = folder / SECRETS_FILE
    if not path.is_file():
        return {}
    found = json.loads(path.read_text(encoding="utf-8"))
    return {key: value for key, value in found.items() if isinstance(value, str)}


def write_secrets(folder, entries):
    """Set these entries and remove those that are None. Returns whether the file changed."""
    old = read_secrets(folder)
    new = {key: value for key, value in {**old, **entries}.items() if value is not None}
    if new == old and (folder / SECRETS_FILE).is_file():
        return False
    write_private(folder / SECRETS_FILE, json.dumps(new, indent=2, ensure_ascii=False) + "\n")
    return True


def secret_values(folder):
    """What must never show in a log."""
    return [value for key, value in read_secrets(folder).items() if value and key not in ("wifi_ssid", "local_broker")]


# --- The scripts -----------------------------------------------------------------------------


def upload_code(file):
    """A script as it goes onto the Shelly: every line that holds only a comment is emptied, which
    saves its small script memory and keeps the line numbers of its errors."""
    lines = (SOURCE / file).read_text(encoding="ascii").split("\n")
    return "\n".join("" if line.lstrip().startswith("//") else line for line in lines)


def chunks(content):
    return [content[start:start + CHUNK] for start in range(0, len(content), CHUNK)]


# --- The work on the Shelly ------------------------------------------------------------------


class Work:
    """The steps the wizard takes on one Shelly, each a task of a job: step(task) yields the lines
    of its log. host is where the Shelly answers, which the steps find out and the wizard keeps."""

    def __init__(self, runner, state, saved, bundle=None):
        self.runner, self.id, self.host = runner, state["id"], state["host"]
        self.relay, self.saved, self.bundle = state["relay"], saved, bundle
        self.channels, self.component = state["channels"], COMPONENT.get(state["shelly"]["kind"])
        self.address = None  # the Shelly's own on the network it joined

    def client(self, host=None):
        return self.runner.shelly(host or self.host, self.saved.get("password") or None)

    def call(self, method, params=None, timeout=None):
        return self.client().call(method, params, timeout)

    def is_it(self, host):
        try:
            return self.client(host).info().get("id") == self.id
        except Unreachable:
            return False

    def until(self, task, seconds, what, pause=2):
        """Ask every pause until what() gives something, the time is up (None) or the task stops. A
        Shelly that does not answer for a moment is asked again."""
        end = time.monotonic() + seconds
        while True:
            try:
                result = what()
            except Unreachable:
                result = None
            if result or time.monotonic() > end:
                return result
            if task.pause(pause):
                raise Failure("Stopped.")

    # Every job starts here: the address a network gives a Shelly can change overnight.
    def locate(self, task):
        for host in (self.host, f"{self.id}.local"):
            if self.is_it(host):
                self.host = host
                yield f"The Shelly answers at {host}."
                return
        raise Failure(f"The Shelly {self.id} does not answer at {self.host}. Is it powered, and is this computer on the "
                      "same network? If it has another address now, fill that in above.")

    def join(self, task):
        ssid = self.saved.get("wifi_ssid")
        if not ssid:
            yield "The Shelly keeps the network it is on."
            return
        yield f"Giving the Shelly the network {ssid}."
        password = self.saved.get("wifi_password") or None
        self.call("WiFi.SetConfig", {"config": {"sta": {"ssid": ssid, "pass": password, "is_open": not password, "enable": True}}})
        status = self.until(task, 60, lambda: (lambda status: status.get("sta_ip") and status)(self.call("WiFi.GetStatus")))
        if not status:
            raise Failure(f"The Shelly did not get onto {ssid}. Check the name and the password. A Shelly uses 2.4 GHz "
                          "networks only.")
        self.address = status["sta_ip"]
        yield f"The Shelly is on {ssid}, at {self.address}."

    def basics(self, task):
        if self.client().info().get("auth_en"):
            pass  # it keeps the password it has
        elif self.saved.get("password"):
            self.call("Shelly.SetAuth", {"user": USER, "realm": self.id, "ha1": ha1(self.id, self.saved["password"])})
            yield "The Shelly's page now asks for the password, with the user admin."
        else:
            yield ("The Shelly stays without a password: anyone on its network can change it and, once it is connected "
                   "to FLEX+, read its key. Give it one in step 4 at any time.")
        for component, name in (("Cloud", "Shelly Cloud"), ("BLE", "Bluetooth")):
            try:
                self.call(f"{component}.SetConfig", {"config": {"enable": False}})
                yield f"{name} is off."
            except RpcError:
                yield f"This Shelly has no {name}."
        if self.address and self.host == HOTSPOT:
            try:
                self.call("WiFi.SetConfig", {"config": {"ap": {"enable": False}}})
            except Unreachable:
                pass  # the hotspot went before the answer came
            yield "The Shelly's hotspot is off."

    def arrive(self, task):
        """From the hotspot to the Shelly's address on the network, once this computer is back there."""
        if not self.address or self.host == self.address:
            return
        ssid = self.saved.get("wifi_ssid")
        yield (f"Looking for the Shelly at {self.address}. This computer goes back to its own network by itself; if it "
               f"does not, choose {ssid} in its Wi-Fi menu.")
        if not self.until(task, 180, lambda: self.is_it(self.address)):
            raise Failure(f"The Shelly does not answer at {self.address}. Is this computer on {ssid}, the network the "
                          "Shelly joined? Then choose Save and continue again.")
        self.host = self.address
        yield "Found it."

    def firmware(self, task):
        now = self.client().info().get("ver")
        yield f"The firmware is {now}."
        if version(now) >= OLDEST_FIRMWARE:
            return
        oldest = ".".join(str(part) for part in OLDEST_FIRMWARE)
        yield f"The scripts need {oldest} or later. Updating, which takes a few minutes. Leave the Shelly powered."
        try:
            self.call("Shelly.Update", {"stage": "stable"})
        except RpcError as error:
            raise Failure(f"The Shelly could not update itself. Its network needs the internet. {error}")
        new = self.until(task, 600, lambda: (lambda ver: version(ver) >= OLDEST_FIRMWARE and ver)(self.client().info().get("ver")), 5)
        if not new:
            raise Failure("The update did not finish. Update the firmware in the Shelly's own page, then try again.")
        yield f"The firmware is {new} now."

    def set_names(self, task):
        """The meter script reads each channel's name from its component and tells FLEX+."""
        if not self.channels:
            yield "A three-phase meter is one meter: FLEX+ shows its phases as L1 to L3."
            return
        method = "EM1.SetConfig" if self.component == "em1" else "Switch.SetConfig"
        for channel in self.channels:
            self.call(method, {"id": channel["id"], "config": {"name": channel["name"]}})
            yield f"{self.component} {channel['id']} is {channel['name']}, channel {channel['key']} in FLEX+."

    def scripts(self, task):
        listed = self.call("Script.List")["scripts"]
        ids = {}
        # The watchdog first, so it does not start a meter script that is half there.
        for name, file in (WATCHDOG, METER):
            found = [script["id"] for script in listed if script["name"] == name]
            if len(found) > 1:
                raise Failure(f"The Shelly has {len(found)} scripts named {name}. Delete all but one in its own page.")
            ids[name] = found[0] if found else self.call("Script.Create", {"name": name})["id"]
            if found:
                self.call("Script.Stop", {"id": ids[name]})
        for name, file in (METER, WATCHDOG):
            code = upload_code(file)
            for number, chunk in enumerate(chunks(code)):
                self.call("Script.PutCode", {"id": ids[name], "code": chunk, "append": number > 0})
            self.call("Script.SetConfig", {"id": ids[name], "config": {"enable": True}})
            yield f"{name}: {len(code)} bytes, started with the Shelly from now on."

    def mqtt(self, server, tls):
        self.call("MQTT.SetConfig", {"config": {
            "enable": True, "server": server, "client_id": self.id, "topic_prefix": self.id, "user": None,
            "ssl_ca": "user_ca.pem" if tls else None, "use_client_cert": tls,
            "enable_rpc": True, "rpc_ntf": False, "status_ntf": False, "enable_control": False,
        }})

    def to_computer(self, task):
        server = f"{self.saved['local_broker']}:1883"
        self.mqtt(server, False)
        yield f"The Shelly reports to {server}, the broker on this computer."

    def certificate(self, task):
        for method, name in (("Shelly.PutUserCA", "root"), ("Shelly.PutTLSClientCert", "certificate"), ("Shelly.PutTLSClientKey", "key")):
            for number, chunk in enumerate(chunks(self.bundle[name])):
                self.call(method, {"data": chunk, "append": number > 0})
        yield "The Shelly holds the certificate, its key and FLEX+'s root certificate."

    def to_flexplus(self, task):
        # What the local test left: FLEX+ sends the interval and the rules itself.
        for key in KVS_KEYS:
            try:
                self.call("KVS.Delete", {"key": key})
            except RpcError:
                pass  # it holds none
        server = f"{self.bundle['endpoint']}:8883"
        self.mqtt(server, True)
        yield f"The Shelly reports to {server}."

    def restart(self, task):
        self.call("Shelly.Reboot")
        yield "Restarting the Shelly."
        if task.pause(5):
            raise Failure("Stopped.")
        if not self.until(task, 120, lambda: self.is_it(self.host)):
            raise Failure("The Shelly did not come back after the restart. Is it still powered?")
        number = next(script["id"] for script in self.call("Script.List")["scripts"] if script["name"] == METER[0])
        status = self.until(task, 20, lambda: (lambda status: status.get("running") and status)(self.call("Script.GetStatus", {"id": number})))
        if not status:
            status = self.call("Script.GetStatus", {"id": number})
            why = status.get("error_msg") or ", ".join(status.get("errors") or []) or "it says no more"
            raise Failure(f"The meter script does not run: {why}. Its own log is in the Shelly's page, under Scripts.")
        yield f"The meter script runs, with {status.get('mem_free', '?')} bytes of script memory free."

    def reaches_flexplus(self, task):
        yield "Waiting for the Shelly to connect to FLEX+."
        if not self.until(task, 120, lambda: self.call("MQTT.GetStatus").get("connected")):
            raise Failure("The Shelly did not connect to FLEX+. Does its network let it out on port 8883? Does the try "
                          "from this computer work? Is the sensor in FLEX+ registered under exactly this device id?")
        yield "The Shelly is connected to FLEX+."

    def join_steps(self):
        return [("Join the network", self._both(self.locate, self.join)), ("Set the basics", self.basics),
                ("Find it on the network", self.arrive), ("Check the firmware", self.firmware)]

    def setup_steps(self):
        return [("Find the Shelly", self.locate), ("Name the channels", self.set_names), ("Install the scripts", self.scripts),
                ("Point it at this computer", self.to_computer), ("Restart the Shelly", self.restart)]

    def connect_steps(self):
        return [("Find the Shelly", self.locate), ("Install the certificate", self.certificate),
                ("Point it at FLEX+", self.to_flexplus), ("Restart the Shelly", self.restart),
                ("Wait for FLEX+", self.reaches_flexplus)]

    @staticmethod
    def _both(first, second):
        def step(task):
            yield from first(task)
            yield from second(task)
        return step


def networks(client):
    """The Wi-Fi networks the Shelly sees, the strongest first, each name once."""
    try:
        found = client.call("WiFi.Scan", timeout=20).get("results") or []
    except Failure as error:
        raise UserError(str(error))
    names = []
    for network in sorted(found, key=lambda network: -(network.get("rssi") or -100)):
        if network.get("ssid") and network["ssid"] not in names:
            names.append(network["ssid"])
    return names

