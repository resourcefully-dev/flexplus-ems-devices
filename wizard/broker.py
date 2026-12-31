"""The local test: a Mosquitto on this computer, what the board publishes on it, and FLEX+'s part
of the conversation.

The messages are checked against spec/common-rules.md as FLEX+ checks them: what FLEX+ would
reject is a problem here. The full list is spec/conformance-checklist.md.
"""

import json
import re
import shutil
import socket
import tempfile
import threading
import time
import unicodedata
from pathlib import Path

from workspace import UserError

PORT = 1883
MAX_MESSAGES = 2000
HEARTBEAT_SECONDS = 60
INTERVAL = 60  # the shortest the profile allows
WATCH_SECONDS = 20
REDUCE_SECONDS = 60
ANSWER_SECONDS = 15  # a board that has not answered a command by then will not
REPORT_SECONDS = INTERVAL + 30  # the longest wait for the next report, with some room
RULES = {
    "max_reduce_minutes": 30,
    "min_gap_minutes": 5,
    "daily_cap_minutes": 240,
    "heartbeat_timeout_minutes": 3,
    "switch_id": 0,
}

# topic: (QoS, retained), from "Topics" in the spec
TOPICS = {"telemetry": (1, False), "state": (1, True), "live": (0, False), "info": (1, False)}
# A channel's key in a telemetry, live or info key: letters and digits, and never a phase's.
CHANNEL_KEY = re.compile(r"(?:power_w|energy_import_wh|energy_export_wh|voltage_v|current_a|power_factor|name)_(?!l[123]$)([a-z][a-z0-9]{0,7})")


QUANTITIES = ("power_w", "energy_import_wh", "energy_export_wh")
# What a report without channels may hold besides "v" and "ts": the totals, and the same per phase.
TELEMETRY_KEYS = {*QUANTITIES, *(f"{quantity}_l{phase}" for quantity in QUANTITIES for phase in (1, 2, 3))}
REPORT_CHANNEL = re.compile(r"(?:power_w|energy_import_wh|energy_export_wh)_(?!l[123]$)([a-z][a-z0-9]{0,7})")
INFO_NAME = re.compile(r"name_(?!l[123]$)([a-z][a-z0-9]{0,7})")
MAX_CHANNELS = 16
TEXT_MAX = 32


def named(keys):
    return ", ".join(f'"{key}"' for key in keys)


def short_text(value):
    """Text of 1 to 32 characters without control characters, as FLEX+ takes a model or a name."""
    return (isinstance(value, str) and 1 <= len(value) <= TEXT_MAX
            and not any(unicodedata.category(character) == "Cc" for character in value))


def channels(message):
    """The channel keys a message carries, in the order they come."""
    found = []
    for key in message:
        match = CHANNEL_KEY.fullmatch(key)
        if match and match.group(1) not in found:
            found.append(match.group(1))
    return found
METER_REASONS = {
    "boot", "no_rules", "no_config", "config", "bad_config", "rules", "rules_above_ceiling", "reduce",
    "release", "bad_until", "no_heartbeat", "min_gap", "max_duration", "daily_cap", "time_not_synced",
    "until_passed", "heartbeat_timeout", "switch_off", "bad_command", "device_error",
    "update", "bad_update", "busy", "updated", "update_failed",
}


def integer(value):
    return isinstance(value, int) and not isinstance(value, bool)


def number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def check_message(device_id, topic, qos, retain, payload, own=(), declared=None):
    """What is wrong with a message the board published, as short sentences. None is right. own:
    the topics under the device's id that its firmware uses by itself, which FLEX+ lets pass.
    declared: the channel keys of the board's last info message, or None when it has sent none."""
    problems = []
    if topic in [f"{device_id}/{name}" for name in own]:
        return problems
    kind = topic[len(device_id) + 5:] if topic.startswith(f"{device_id}/ems/") else None
    if kind not in TOPICS:
        return [f"A topic the profile does not have. At FLEX+, a topic outside {device_id}/ disconnects the board."]
    want_qos, want_retain = TOPICS[kind]
    if qos != want_qos:
        problems.append(f"QoS is {qos}, and has to be {want_qos}.")
    if bool(retain) != want_retain:
        problems.append("It has to be retained." if want_retain else "It may not be retained: FLEX+ disconnects the board.")
    try:
        message = json.loads(payload)
    except ValueError:
        message = None
    if not isinstance(message, dict):
        return problems + ["It is not a JSON object."]
    if not integer(message.get("v")) or message["v"] != 1:
        problems.append('"v" has to be the whole number 1.')
    unsynced = kind in ("state", "info") and "ts" in message and message["ts"] is None
    if not integer(message.get("ts")) and not unsynced:
        problems.append('"ts" has to be a whole number.')
    if kind == "info":
        unknown = [key for key in message if key not in ("v", "ts", "model", "fw") and not INFO_NAME.fullmatch(key)]
        if unknown:
            problems.append(f"{named(unknown)}: an info message holds only v, ts, model, fw and a name_ key per channel, whose key is 1 to 8 "
                            "lower-case letters and digits, starts with a letter and is never l1, l2 or l3. FLEX+ rejects the whole message.")
        for key, value in message.items():
            if (key in ("model", "fw") or INFO_NAME.fullmatch(key)) and not short_text(value):
                problems.append(f'"{key}" has to be text of 1 to {TEXT_MAX} characters, without control characters.')
        if len([key for key in message if INFO_NAME.fullmatch(key)]) > MAX_CHANNELS:
            problems.append(f"It names more than {MAX_CHANNELS} channels.")
        return problems
    # A device with channels reports each under its own keys, and no total: FLEX+ adds nothing up.
    carried = [match.group(1) for match in map(REPORT_CHANNEL.fullmatch, message) if match] if kind == "telemetry" else channels(message)
    suffixes = [f"_{key}" for key in dict.fromkeys(carried)] or [""]
    if kind == "telemetry" and suffixes != [""]:
        others = [key for key in message if key not in ("v", "ts") and not REPORT_CHANNEL.fullmatch(key)]
        if others:
            problems.append(f"{named(others)} beside channel keys: a report with channels holds only channel keys, so no total and no phase.")
        undeclared = [key for key in dict.fromkeys(carried) if key not in (declared or ())]
        if declared is None:
            problems.append("The board has sent no info message, so FLEX+ knows none of these channels and rejects the report.")
        elif undeclared:
            problems.append(f"It reports {named(undeclared)}, which the board's last info message does not declare. FLEX+ rejects the whole report.")
    elif kind == "telemetry":
        unknown = [key for key in message if key not in ("v", "ts") and key not in TELEMETRY_KEYS]
        if unknown:
            problems.append(f"{named(unknown)}: not a key the profile has for a meter. FLEX+ rejects the whole report.")
        for phase in (1, 2, 3):
            if f"power_w_l{phase}" in message and any(message.get(f"{counter}_l{phase}") is None for counter in QUANTITIES[1:]):
                problems.append(f"The power of L{phase} comes without its two counters.")
    elif kind == "live" and suffixes != [""]:
        others = [key for key in message if key == "power_w" or re.search(r"_l[123]$", key)]
        if others:
            problems.append(f"{named(others)} beside channel keys: a live message with channels holds no total and no phase.")
    for suffix in suffixes:
        if kind == "telemetry":
            for key in (f"energy_import_wh{suffix}", f"energy_export_wh{suffix}"):
                if not number(message.get(key)):
                    problems.append(f'"{key}" has to be a number.')
            power = f"power_w{suffix}"
            if power not in message or not (message[power] is None or number(message[power])):
                problems.append(f'"{power}" has to be a number or null.')
    if kind == "live" and not any(number(message.get(f"power_w{suffix}")) for suffix in suffixes):
        problems.append('"power_w" has to be a number.' if suffixes == [""] else "The power of one channel at least has to be a number.")
    if kind == "state":
        if not isinstance(message.get("reduced"), bool):
            problems.append('"reduced" has to be true or false.')
        if message.get("reason") not in METER_REASONS:
            problems.append("The reason is not one of a meter's.")
    return problems


def computer_address():
    """This computer's address on its network. No packet is sent: connecting a UDP socket only
    chooses the way out."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            probe.connect(("192.0.2.1", 9))
            return probe.getsockname()[0]
        except OSError:
            return ""


def check_address(address):
    if isinstance(address, str) and re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?", address):
        if address not in ("localhost", "127.0.0.1"):
            return address
    raise UserError(
        "The board cannot use this address.",
        {"address": "Fill in this computer's address on the Wi-Fi network, for example 192.168.1.20."},
    )


def port_owner(runner, port):
    """The program that listens on the port, in words, as far as lsof says."""
    code, output = runner.run(["lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN", "-Fpc"])
    pid = re.search(r"^p(\d+)$", output, re.MULTILINE)
    name = re.search(r"^c(.+)$", output, re.MULTILINE)
    return f"{name.group(1)} (process {pid.group(1)})" if code == 0 and pid and name else "another program"


class LocalBroker:
    """The broker, the listener on it and the test, for one device at a time."""

    def __init__(self, runner, jobs):
        self.runner, self.jobs = runner, jobs
        self.lock = threading.RLock()
        self.device_id, self.broker, self.listener, self.folder = None, None, None, None
        self.on_result, self.own, self.wants_info = None, (), False
        self.reset()

    def reset(self):
        self.messages, self.dropped = [], 0
        self.asked, self.count = {}, 0
        self.reports, self.power, self.live, self.reduced, self.rules_held = 0, False, None, False, False
        self.clock, self.progress = None, 0  # whether the board knows the time; when a report was last due
        # The channels of the last info message FLEX+ would take, None without one; and whether one
        # followed the answer to the interval, the only one FLEX+ is sure to get.
        self.declared, self.info_after = None, False

    def running(self):
        return bool(self.broker and self.broker.state == "running" and not self.broker.wanted)

    def start(self, device_id, on_result=None, own=(), wants_info=False):
        """wants_info: the device has channels, so FLEX+ needs its info message."""
        with self.lock:
            if self.running():
                if self.device_id == device_id:
                    return
                self.stop()
            if self.runner.port_answers(PORT):
                owner = port_owner(self.runner, PORT)
                hint = " If Homebrew started it: brew services stop mosquitto" if "mosquitto" in owner else ""
                raise UserError(f"Port {PORT} is taken by {owner}. Stop it, then start the broker again.{hint}", status=409)
            self.reset()
            self.device_id, self.on_result, self.own, self.wants_info = device_id, on_result, own, wants_info
            self.folder = Path(tempfile.mkdtemp(prefix="flexplus-broker-"))
            config = self.folder / "local-broker.conf"
            # Without these two lines Mosquitto 2 takes connections from this computer only.
            config.write_text(f"listener {PORT}\nallow_anonymous true\npersistence false\n")
            folder = self.folder
            self.broker = self.jobs.start(
                "Local broker",
                [("Local broker", ["mosquitto", "-c", str(config)])],
                on_end=lambda job, state: shutil.rmtree(folder, ignore_errors=True),
            )
            deadline = time.monotonic() + 5
            while not self.runner.port_answers(PORT):
                if self.broker.state != "running" or time.monotonic() > deadline:
                    output = " ".join(self.broker.output()["lines"][-2:])
                    self.stop()
                    raise UserError(f"Mosquitto did not start. It said: {output}", status=500)
                time.sleep(0.1)
            # MQTT 5 is what lets a listener see whether a message was sent as retained. Every topic,
            # so that a message outside the board's own topics shows up as well.
            self.listener = self.jobs.start(
                "Messages",
                [("Messages", ["mosquitto_sub", "-h", "127.0.0.1", "-p", str(PORT), "-V", "5",
                               "--retain-as-published", "-q", "2", "-t", "#", "-F", "%j"])],
                on_line=self._line,
            )
            threading.Thread(target=self._heartbeats, args=(self.broker,), daemon=True).start()

    def stop(self):
        with self.lock:
            for job in (self.listener, self.broker):
                if job:
                    job.finish()
            if self.broker:
                self.broker.thread.join(timeout=8)  # so the port is free again
            self.listener = None
            self.rules_held = False

    # --- what the board says

    def _line(self, _job, line):
        try:
            item = json.loads(line)
            topic, payload = item["topic"], item.get("payload", "")
        except (ValueError, KeyError, TypeError):
            return  # the command line itself, or something mosquitto_sub says
        self.receive(topic, item.get("qos", 0), bool(item.get("retain")), payload)

    def receive(self, topic, qos, retain, payload):
        with self.lock:
            command = topic == f"{self.device_id}/ems/cmd"
            problems = [] if command else check_message(self.device_id, topic, qos, retain, payload, self.own, self.declared)
            self.messages.append({
                "time": time.strftime("%H:%M:%S"),
                "topic": topic,
                "payload": payload,
                "from": "wizard" if command else "board",
                "problems": problems,
            })
            if len(self.messages) > MAX_MESSAGES:
                del self.messages[0]
                self.dropped += 1
            if command:
                return
            try:
                message = json.loads(payload)
            except ValueError:
                return
            if isinstance(message, dict):
                self._read(topic.rsplit("/", 1)[-1], message, problems)
            result = self.result()
        if result["passed"] and self.on_result:
            self.on_result(self.device_id)

    def _read(self, kind, message, problems=()):
        if kind == "info" and not problems:  # the newest one FLEX+ takes is the one that counts
            self.declared = channels(message)
            self.info_after = self.info_after or self._answered("interval", "config")
        elif kind == "state":
            self.reduced = message.get("reduced") is True
            self.clock = message.get("ts") is not None
            for name, asked in self.asked.items():
                if asked["id"] == message.get("id"):
                    asked["answer"] = message.get("reason")
                    self.progress = time.monotonic() if name == "interval" else self.progress
                    if name == "rules" and message.get("reason") == "rules":
                        self.rules_held = True
        elif kind == "telemetry" and self._answered("interval", "config"):
            self.reports += 1
            self.progress = time.monotonic()
            powers = [message.get(f"power_w_{key}") for key in channels(message)] or [message.get("power_w")]
            self.power = self.power or (self.reports > 1 and any(number(power) for power in powers))
        elif kind == "live" and "live" in self.asked:
            self.live = message

    def _answered(self, name, reason):
        return self.asked.get(name, {}).get("answer") == reason

    def late(self):
        """What should have come by now and has not: names of commands, and "reports"."""
        now = time.monotonic()
        late = [name for name, asked in self.asked.items()
                if not asked["answer"] and not (name == "live" and self.live) and now - asked["at"] > ANSWER_SECONDS]
        if self._answered("interval", "config") and not (self.reports >= 2 and self.power) and now - self.progress > REPORT_SECONDS:
            late.append("reports")
        asked = self.asked.get("interval")
        if self.wants_info and self._answered("interval", "config") and not self.info_after and now - asked["at"] > ANSWER_SECONDS:
            late.append("info")
        return late

    def result(self):
        """What the page shows of the test, and whether it passed."""
        with self.lock:
            interval = self._answered("interval", "config")
            return {
                "running": self.running(),
                "answers": {name: asked["answer"] for name, asked in self.asked.items()},
                "interval": interval,
                "reports": self.reports,
                "power": self.power,
                "live": self.live,
                "reduced": self.reduced,
                "late": self.late(),
                "clock": self.clock,
                "info": {"wanted": self.wants_info, "heard": self.declared is not None, "after_interval": self.info_after},
                "problems": sum(bool(message["problems"]) for message in self.messages),
                "heard": any(message["from"] == "board" for message in self.messages),
                "passed": bool(interval and self.reports >= 2 and self.power and self.live and (self.info_after or not self.wants_info)),
            }

    def output(self, since=0):
        with self.lock:
            start = max(since - self.dropped, 0)
            return {"messages": self.messages[start:], "next": self.dropped + len(self.messages)}

    # --- FLEX+'s part

    def send(self, command):
        code, output = self.runner.run([
            "mosquitto_pub", "-h", "127.0.0.1", "-p", str(PORT), "-q", "1",
            "-t", f"{self.device_id}/ems/cmd", "-m", json.dumps(command, separators=(",", ":")),
        ], timeout=10)
        if code != 0:
            raise UserError(f"The command was not sent: {output.strip()}", status=500)

    def heartbeat(self):
        self.send({"type": "heartbeat", "ts": int(time.time())})

    def ask(self, name, switch_id=0):
        """Send one of FLEX+'s commands, as docs/check-your-device.md does by hand. The rules are
        for the device's switch with this id."""
        commands = {
            "interval": lambda: {"type": "config", "report_interval_seconds": INTERVAL},
            "live": lambda: {"type": "watch", "seconds": WATCH_SECONDS},
            "rules": lambda: {"type": "rules", **RULES, "switch_id": switch_id},
            "reduce": lambda: {"type": "reduce", "until": int(time.time()) + REDUCE_SECONDS},
            "release": lambda: {"type": "release"},
        }
        if name not in commands:
            raise UserError("There is no such command.")
        with self.lock:
            if not self.running():
                raise UserError("Start the local broker first.", status=409)
            self.count += 1
            command_id = f"wizard-{name}-{self.count}"
            self.asked[name] = {"id": command_id, "answer": None, "at": time.monotonic()}
            if name == "interval":
                self.reports, self.power, self.info_after = 0, False, False
            elif name == "live":
                self.live = None
        if name == "reduce":
            self.heartbeat()  # FLEX+ sends one right before every reduce
        self.send({**commands[name](), "id": command_id})

    def _heartbeats(self, broker):
        """One every 60 seconds once the board holds rules, as FLEX+ does while a relay is reduced."""
        last = time.monotonic()
        while broker.state == "running" and not broker.wanted:
            time.sleep(0.5)
            if self.rules_held and time.monotonic() - last >= HEARTBEAT_SECONDS:
                last = time.monotonic()
                try:
                    self.heartbeat()
                except UserError:
                    pass
