"""--demo: the whole wizard with a made-up board, Shelly, broker and FLEX+. Only openssl is real.

DemoRunner answers in place of the commands. Its board speaks just enough of the profile to walk
through the test, with a minute shortened to a few seconds. demo_bundle() plays FLEX+'s part in
issuing an identity, and the wizard's own tests use it as well.
"""

import base64
import io
import json
import queue
import re
import subprocess
import tempfile
import threading
import time
import zipfile
from pathlib import Path

import shelly
from jobs import Runner, Task

MINUTE = 3  # what a minute lasts in the demo, in seconds
BOARD = {
    "port": "/dev/demo-board",
    "family": "ESP32",
    "chip": "ESP32-D0WD (revision v1.0)",
    "features": "Wi-Fi, BT, Dual Core + LP Core, 240MHz",
    "crystal": "40MHz",
    "mac": "24:6f:28:a1:b2:c3",
    "device_id": "esp32-ct-a1b2c3",
    "supported": True,
}
CONFIG = """\
esphome:
  name: {name}
wifi:
  networks:
    - ssid: !secret 'wifi_ssid'
      password: \\033[8mmade-up-password\\033[28m
INFO Configuration is valid!"""
BUILD = """\
INFO Generating C++ source...
INFO Compiling app...
[1/9] Building CXX object src/main.cpp.o
[4/9] Building C object esp-idf/mqtt/mqtt_client.c.o
[8/9] Linking CXX executable firmware.elf
[9/9] Generating binary image from built executable
RAM:   [===       ]  27.3% (used 49372 bytes from 180736 bytes)
Flash: [=====     ]  53.7% (used 984751 bytes from 1835008 bytes)
INFO Successfully compiled program."""
UPLOAD = """\
esptool v5.6.0
Connected to ESP32 on /dev/demo-board:
Writing at 0x00010000 [=====>                        ]  20.0%
Writing at 0x0008c000 [=================>            ]  60.0%
Writing at 0x000f0000 [==============================] 100.0%
Hash of data verified.
Hard resetting via RTS pin...
INFO Successfully uploaded program."""


def typed(text, delay):
    """A script that prints the text, a line at a time."""
    def script(process):
        for line in text.splitlines():
            if process.pause(delay):
                return
            yield line
    return script


class Board:
    """The made-up board on the made-up broker."""

    def __init__(self):
        self.listeners, self.lock, self.generation = [], threading.Lock(), 0
        self.on, self.interval, self.rules, self.until, self.last_end, self.wh = False, 0, None, 0, 0, 12.346
        self.relay, self.channels, self.model = False, None, None
        self.device_id = BOARD["device_id"]
        self.clamps = 1

    def publish(self, kind, message, qos=1, retain=False):
        self.send(f"{self.device_id}/ems/{kind}", json.dumps(message, separators=(",", ":")), qos, retain)

    def send(self, topic, payload, qos, retain):
        line = json.dumps({"topic": topic, "qos": qos, "retain": retain, "payload": payload})
        for listener in list(self.listeners):
            listener.put(line)

    def state(self, reason, command_id=None, **more):
        message = {"v": 1, "reduced": self.until > 0, "reason": reason, "ts": int(time.time())}
        if command_id:
            message["id"] = command_id
        self.publish("state", {**message, **more}, retain=True)

    def start(self, folder):
        """Flashed: read what the firmware would hold, and say hello."""
        file = Path(folder) / "flexplus-ct.yaml"
        if not file.is_file():
            return  # the demo ended meanwhile, and took its folder along
        text = file.read_text(encoding="utf-8")
        channels = None
        if "report_form: channels" in text:
            # The names as the firmware gets them: out of YAML, then out of the C++ string they are written as.
            unescape = lambda name: re.sub(r'\\(050|.)', lambda match: "(" if match.group(1) == "050" else match.group(1), name)
            channels = list(zip((json.loads(key) for key in re.findall(r"^      key: (.+)$", text, re.MULTILINE)),
                                (unescape(json.loads(name)) for name in re.findall(r"^      name: (.+)$", text, re.MULTILINE))))
        self.begin(re.search(r'thing_name: "(.+?)"', text).group(1), text.count("packages/ct-clamp.yaml"),
                   "packages/switch.yaml" in text, channels, ("esp32-ct", "2.1.0"))

    def begin(self, device_id, clamps, relay, channels=None, model=None):
        """Connected to the broker under this id, with so many phases and with or without a switch.
        With channels, a key and a name each, it is a device with channels. With a model, its name
        and its firmware, it says what it is in an info message, which also names the channels."""
        self.device_id, self.clamps, self.relay, self.channels, self.model = device_id, clamps, relay, channels, model
        self.on, self.until, self.interval, self.generation = True, 0, 0, self.generation + 1
        self.state("boot" if self.rules and self.relay else "no_rules")
        self.state("no_config")
        self.info()

    def info(self):
        if self.model:
            self.publish("info", {"v": 1, "ts": int(time.time()), "model": self.model[0], "fw": self.model[1],
                                  **{f"name_{key}": name for key, name in self.channels or ()}})

    def suffix(self, n):
        return f"_{self.channels[n - 1][0]}" if self.channels else f"_l{n}"

    def later(self, seconds, action):
        generation = self.generation
        def run():
            if generation == self.generation:
                action()
        timer = threading.Timer(seconds, run)
        timer.daemon = True
        timer.start()

    def power(self):
        return [0 if self.until and n == 0 else round(1840.0 / (n + 1), 1) for n in range(self.clamps)]

    def report(self, first=False):
        ts = int(time.time()) // 60 * 60 + (0 if first else 60)
        phases = self.power()
        self.wh += sum(phases) / 60
        message = {"v": 1, "ts": ts}
        if not self.channels:
            message.update({"energy_import_wh": round(self.wh, 3), "energy_export_wh": 0, "power_w": None if first else sum(phases)})
        for n, watts in enumerate(phases, 1):
            message.update({f"energy_import_wh{self.suffix(n)}": round(self.wh / len(phases), 3), f"energy_export_wh{self.suffix(n)}": 0,
                            f"power_w{self.suffix(n)}": None if first else watts})
        self.publish("telemetry", message)
        self.later(MINUTE, self.report)

    def live(self, left):
        phases = self.power()
        message = {"v": 1, "ts": int(time.time()), **({} if self.channels else {"power_w": sum(phases)})}
        for n, watts in enumerate(phases, 1):
            message.update({f"power_w{self.suffix(n)}": watts, f"current_a{self.suffix(n)}": round(watts / 230, 2)})
        self.publish("live", message, qos=0)
        if left > 2:
            self.later(1, lambda: self.live(left - 2))

    def end(self, reason, command_id=None):
        self.until, self.last_end = 0, time.time()
        self.state(reason, command_id)

    def command(self, topic, payload):
        self.send(topic, payload, 1, False)
        if not self.on or topic != f"{self.device_id}/ems/cmd":
            return
        command = json.loads(payload)
        kind, command_id = command.get("type"), command.get("id")
        if kind == "config":
            self.interval, self.generation = command["report_interval_seconds"], self.generation + 1
            self.state("config", command_id)
            self.info()
            self.later(MINUTE, lambda: self.report(first=True))
        elif kind == "watch":
            self.later(0.5, lambda: self.live(command["seconds"]))
        elif kind == "rules":
            if self.relay:
                self.rules = {key: value for key, value in command.items() if key not in ("type", "id")}
                self.state("rules", command_id, rules=self.rules)
            else:
                self.state("rules_above_ceiling", command_id, field="switch_id")
        elif kind in ("reduce", "release") and not (self.rules and self.relay):
            self.state("no_rules", command_id)
        elif kind == "reduce":
            if not self.until and time.time() - self.last_end < 5 * MINUTE:
                self.state("min_gap", command_id)
                return
            self.until = command["until"]
            self.state("reduce", command_id)
            this = self.until
            self.later(2 * MINUTE, lambda: self.end("until_passed") if self.until == this else None)
        elif kind == "release":
            self.end("release", command_id)


SHELLY = {
    "id": "shellyplus2pm-a1b2c3d4e5f6", "mac": "A1B2C3D4E5F6", "model": "SNSW-102P16EU", "gen": 2, "app": "Plus2PM",
    "ver": "1.0.8", "profile": "switch",
}
SHELLY_ADDRESS = "192.168.1.50"
NETWORKS = [{"ssid": "home", "rssi": -48}, {"ssid": "neighbours", "rssi": -80}, {"ssid": "home", "rssi": -71}]


class FakeShelly:
    """The made-up Shelly, a Plus 2PM fresh from its box: on its hotspot, without a password and with
    a firmware that is too old. It keeps what it is told, and its meter script is the made-up board."""

    def __init__(self, board):
        self.board, self.lock = board, threading.RLock()
        self.hosts, self.ha1, self.version = {shelly.HOTSPOT}, None, SHELLY["ver"]
        self.ssid, self.scripts, self.files, self.config = None, [], {}, {}
        self.mqtt, self.back, self.running = {}, 0, False
        self.switch = [{"output": True, "name": None}, {"output": False, "name": None}]

    def reach(self, host):
        if host not in self.hosts or time.monotonic() < self.back:
            raise shelly.Unreachable(f"Nothing answers at {host}: the demo's Shelly is not there.")

    def info(self, host):
        with self.lock:
            self.reach(host)
            return {**SHELLY, "ver": self.version, "auth_en": bool(self.ha1)}

    def status(self):
        switches = {f"switch:{n}": {"id": n, "output": switch["output"], "apower": 0.0, "aenergy": {"total": 12.3},
                                    "ret_aenergy": {"total": 0.0}} for n, switch in enumerate(self.switch)}
        wifi = {"sta_ip": SHELLY_ADDRESS if self.ssid else None, "ssid": self.ssid, "status": "got ip" if self.ssid else "disconnected"}
        return {"sys": {}, "wifi": wifi, "mqtt": {"connected": self.connected()}, **switches}

    def connected(self):
        return self.running and str(self.mqtt.get("server", "")).endswith(":8883") and len(self.files) == 3

    def restart(self):
        """Down for a moment; then the scripts start, and on the local broker the meter says hello."""
        self.back, self.running = time.monotonic() + MINUTE / 3, len(self.scripts) == 2
        local = str(self.mqtt.get("server", "")).endswith(":1883")
        self.board.on = False
        if self.running and local:
            channels = [(f"c{n + 1}", switch["name"] or f"switch {n}") for n, switch in enumerate(self.switch)]
            self.board.later(MINUTE / 2, lambda: self.board.begin(SHELLY["id"], len(self.switch), True, channels, ("Plus2PM", "1.7.1")))

    def call(self, host, password, method, params):
        with self.lock:
            self.reach(host)
            if self.ha1 and (not password or shelly.ha1(SHELLY["id"], password) != self.ha1):
                raise shelly.NeedsPassword("The Shelly has a password, and this is not it." if password
                                           else "The Shelly has a password. Fill it in.")
            config = params.get("config") or {}
            if method == "Shelly.GetStatus":
                return self.status()
            if method == "Shelly.GetConfig":
                return {f"switch:{n}": {"id": n, "name": switch["name"]} for n, switch in enumerate(self.switch)}
            if method == "WiFi.Scan":
                return {"results": NETWORKS}
            if method == "WiFi.GetStatus":
                return self.status()["wifi"]
            if method == "WiFi.SetConfig":
                if "sta" in config:
                    self.ssid = config["sta"]["ssid"]
                    self.hosts.add(SHELLY_ADDRESS)
                if config.get("ap", {}).get("enable") is False:
                    self.hosts.discard(shelly.HOTSPOT)
            elif method == "Shelly.SetAuth":
                self.ha1 = params["ha1"]
            elif method == "Shelly.Update":
                self.back, self.version = time.monotonic() + MINUTE, "1.7.1"
            elif method == "Switch.SetConfig":
                self.switch[params["id"]].update(config)
            elif method == "Script.List":
                return {"scripts": [{"id": n, "name": script["name"]} for n, script in enumerate(self.scripts, 1)]}
            elif method == "Script.Create":
                self.scripts.append({"name": params["name"], "code": ""})
                return {"id": len(self.scripts)}
            elif method == "Script.PutCode":
                script = self.scripts[params["id"] - 1]
                script["code"] = (script["code"] if params["append"] else "") + params["code"]
            elif method == "Script.GetStatus":
                return {"id": params["id"], "running": self.running, "mem_free": 16000}
            elif method == "MQTT.SetConfig":
                self.mqtt = config
            elif method == "MQTT.GetStatus":
                return {"connected": self.connected()}
            elif method in ("Shelly.PutUserCA", "Shelly.PutTLSClientCert", "Shelly.PutTLSClientKey"):
                self.files[method] = (self.files.get(method, "") if params["append"] else "") + params["data"]
            elif method == "Shelly.Reboot":
                self.restart()
            elif method == "KVS.Delete":
                raise shelly.RpcError(method, -105, "not found")
            elif method not in ("Cloud.SetConfig", "BLE.SetConfig", "Script.Stop", "Script.SetConfig"):
                raise shelly.RpcError(method, 404, "No handler")
            return {}


class FakeClient:
    """Stands in for shelly.Client."""

    def __init__(self, fake, host, password):
        self.fake, self.host, self.password = fake, host, password

    def info(self):
        return self.fake.info(self.host)

    def call(self, method, params=None, timeout=None):
        return self.fake.call(self.host, self.password, method, params or {})


class DemoRunner(Runner):
    demo = True

    def __init__(self, missing=()):
        self.missing, self.board, self.broker_on = set(missing), Board(), False
        self.fake = FakeShelly(self.board)

    def shelly(self, host, password=None):
        return FakeClient(self.fake, host, password)

    def which(self, name):
        if name in self.missing:
            return None
        return super().which(name) if name == "openssl" else f"/demo/{name}"

    def read_board(self, _port=None):
        time.sleep(1)
        return dict(BOARD)

    def built_firmware(self, folder, device_id):
        return f"The demo's firmware for {device_id}".encode()

    def serial_ports(self):
        return [BOARD["port"]]

    def port_answers(self, _port):
        return self.broker_on

    def run(self, command, data=None, timeout=30, umask=-1):
        tool = command[0]
        if tool == "openssl":
            return super().run(command, data=data, timeout=timeout, umask=umask)
        if tool == "mosquitto_pub":
            self.board.command(command[command.index("-t") + 1], command[command.index("-m") + 1])
        return 0, {"esphome": "Version: 2026.11.3 --reset"}.get(tool, "")

    def popen(self, command, cwd=None):
        tool, action = command[0], command[1]
        if tool == "mosquitto":
            return Task(self._broker)
        if tool == "mosquitto_sub":
            if "--cert" in command:
                return Task(lambda process: self._try(process, command[command.index("-i") + 1]))
            return Task(self._listen)
        if action == "config":
            return Task(typed(CONFIG.format(name=Path(cwd).name), 0.1))
        if action == "compile":
            return Task(typed(BUILD, 0.5))
        if action == "upload":
            return Task(lambda process: self._upload(process, cwd))
        if action == "logs":
            return Task(lambda process: self._log(process, Path(cwd).name))
        raise OSError(f"the demo has no answer to {command}")

    def _broker(self, process):
        self.broker_on = True
        yield "mosquitto version 2.1.4 running"
        while not process.pause(0.2):
            pass
        self.broker_on = False

    def _listen(self, process):
        mine = queue.Queue()
        self.board.listeners.append(mine)
        if self.board.on:
            self.board.state("no_config")  # the board connects again and repeats its last state
        while not process.stopping.is_set():
            try:
                yield mine.get(timeout=0.2)
            except queue.Empty:
                continue
        self.board.listeners.remove(mine)

    def _upload(self, process, cwd):
        yield from typed(UPLOAD, 0.4)(process)
        if not process.stopping.is_set():
            self.board.later(2, lambda: self.board.start(cwd))

    def _log(self, process, name):
        yield from typed("INFO Starting log output from /dev/demo-board\n[I][wifi:1015]: WiFi connected\n"
                         "[I][mqtt:290]: MQTT connected\n"
                         f'[I][flexplus:640]: -> {name}/ems/state {{"v":1,"reduced":false,"reason":"no_rules","ts":null}}',
                         1)(process)
        while not process.pause(0.5):
            pass

    def _try(self, process, name):
        yield from typed(f"Client {name} sending CONNECT\nClient {name} received CONNACK (0)\n"
                         f"Client {name} sending SUBSCRIBE (Mid: 1, Topic: {name}/ems/cmd, QoS: 1, Options: 0x00)\n"
                         f"Client {name} received SUBACK\nSubscribed (mid: 1): 1", 0.5)(process)


def demo_bundle(device_id, csr=None, kind="good"):
    """A bundle as FLEX+ would issue it: {file name: bytes}. With a CSR the certificate is for its key,
    otherwise a key comes along. kind "name" is for another device, "key" for another key, and
    "flexplus" a key FLEX+ generated even though a CSR was made here."""
    runner = Runner()

    def openssl(*command):
        code, output = runner.run(["openssl", *command])
        if code != 0:
            raise OSError(output)

    with tempfile.TemporaryDirectory() as folder:
        place = Path(folder)
        ca, ca_key, key, request, certificate = (place / name for name in ("ca", "ca-key", "key", "csr", "crt"))
        openssl("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", ca_key, "-out", ca, "-days", "2",
                "-subj", "/CN=Demo Root CA")
        generated = csr is None or kind in ("key", "flexplus")
        if generated:
            openssl("req", "-new", "-newkey", "rsa:2048", "-nodes", "-keyout", key, "-out", request,
                    "-subj", f"/CN={device_id}")
        else:
            request.write_text(csr)
        openssl("x509", "-req", "-in", request, "-CA", ca, "-CAkey", ca_key, "-set_serial", "1", "-days", "2",
                "-out", certificate)
        name = "esp32-ct-another" if kind == "name" else device_id
        thing = {"thing_name": name, "environment": "demo",
                 "endpoint": "demo-ats.iot.eu-central-1.amazonaws.com", "certificate_id": "demo",
                 "topics": {"telemetry": f"{name}/ems/telemetry", "state": f"{name}/ems/state",
                            "command": f"{name}/ems/cmd", "info": f"{name}/ems/info"}}
        files = {"certificate.pem": certificate.read_bytes(), "AmazonRootCA1.pem": ca.read_bytes(),
                 "thing.json": json.dumps(thing).encode()}
        if generated and (csr is None or kind == "flexplus"):
            files["private-key.pem"] = key.read_bytes()
        return files


def zipped(files):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return out.getvalue()


def as_sent(files):
    """Files as the page sends them."""
    return [{"name": name, "data": base64.b64encode(data).decode()} for name, data in files.items()]
