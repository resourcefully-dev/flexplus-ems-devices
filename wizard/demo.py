"""--demo: the whole wizard with a made-up board, broker and FLEX+. Only openssl is real.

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

from jobs import Runner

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


class Process:
    """Stands in for subprocess.Popen: script(process) yields the lines of its output."""

    def __init__(self, script, code=0):
        self.stopping, self.ended, self.returncode = threading.Event(), threading.Event(), None
        self.stdout = self._lines(script, code)

    def _lines(self, script, code):
        for line in script(self):
            yield line + "\n"
        self.returncode = -15 if self.stopping.is_set() else code
        self.ended.set()

    def pause(self, seconds):
        """Wait. Returns whether the process has to stop."""
        return self.stopping.wait(seconds)

    def stop(self):
        self.stopping.set()

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        if not self.ended.wait(timeout):
            raise subprocess.TimeoutExpired("demo", timeout)
        return self.returncode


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
        self.relay = False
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
        text = (Path(folder) / "flexplus-ct.yaml").read_text(encoding="utf-8")
        self.device_id = re.search(r'thing_name: "(.+?)"', text).group(1)
        self.clamps, self.relay = text.count("packages/ct-clamp.yaml"), "packages/switch.yaml" in text
        self.on, self.until, self.interval, self.generation = True, 0, 0, self.generation + 1
        self.state("boot" if self.rules and self.relay else "no_rules")
        self.state("no_config")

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
        message = {"v": 1, "ts": ts, "energy_import_wh": round(self.wh, 3), "energy_export_wh": 0,
                   "power_w": None if first else sum(phases)}
        for n, watts in enumerate(phases, 1):
            message.update({f"energy_import_wh_l{n}": round(self.wh / len(phases), 3), f"energy_export_wh_l{n}": 0,
                            f"power_w_l{n}": None if first else watts})
        self.publish("telemetry", message)
        self.later(MINUTE, self.report)

    def live(self, left):
        phases = self.power()
        message = {"v": 1, "ts": int(time.time()), "power_w": sum(phases)}
        for n, watts in enumerate(phases, 1):
            message.update({f"power_w_l{n}": watts, f"current_a_l{n}": round(watts / 230, 2)})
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


class DemoRunner(Runner):
    demo = True

    def __init__(self, missing=()):
        self.missing, self.board, self.broker_on = set(missing), Board(), False

    def which(self, name):
        if name in self.missing:
            return None
        return super().which(name) if name == "openssl" else f"/demo/{name}"

    def read_board(self, _port=None):
        time.sleep(1)
        return dict(BOARD)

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
            return Process(self._broker)
        if tool == "mosquitto_sub":
            if "--cert" in command:
                return Process(lambda process: self._try(process, command[command.index("-i") + 1]))
            return Process(self._listen)
        if action == "config":
            return Process(typed(CONFIG.format(name=Path(cwd).name), 0.1))
        if action == "compile":
            return Process(typed(BUILD, 0.5))
        if action == "upload":
            return Process(lambda process: self._upload(process, cwd))
        if action == "logs":
            return Process(lambda process: self._log(process, Path(cwd).name))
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
        thing = {"thing_name": "esp32-ct-another" if kind == "name" else device_id, "environment": "demo",
                 "endpoint": "demo-ats.iot.eu-central-1.amazonaws.com", "certificate_id": "demo"}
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
