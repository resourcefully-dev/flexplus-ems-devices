"""The wizard's page and its JSON API, on this computer only.

The API runs commands and takes passwords, so no other page in the browser may use it: every call
needs the token made at the start, which only the opened address holds, and a request under
another host name than this computer's own is refused.
"""

import hmac
import json
import re
import secrets
import shutil
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import broker
import bundle
import demo
import esp32_ct
import shelly
from jobs import JobManager
from workspace import UserError, Workspace, check_device_id

HERE = Path(__file__).resolve().parent
ASSETS = HERE.parent / "docs" / "assets"
STATIC = {
    "/": (HERE / "static" / "index.html", "text/html; charset=utf-8"),
    "/app.js": (HERE / "static" / "app.js", "text/javascript; charset=utf-8"),
    "/style.css": (HERE / "static" / "style.css", "text/css; charset=utf-8"),
    "/logo.svg": (ASSETS / "resourcefully-logo-white.svg", "image/svg+xml"),
    "/mark.png": (ASSETS / "resourcefully-mark.png", "image/png"),
}
BODY_LIMIT = 3 * 1024 * 1024
TOOLS = ("esphome", "mosquitto", "mosquitto_sub", "mosquitto_pub", "openssl")
ESPHOME_OLDEST = (2026, 3)
# The steps whose result no longer holds once the configuration or a secret changed.
STALE = ("config", "flash", "local", "connected")


class App:
    def __init__(self, runner, workspace):
        self.runner, self.workspace = runner, Workspace(workspace)
        self.jobs = JobManager(runner)
        self.broker = broker.LocalBroker(runner, self.jobs)
        self.lock = threading.RLock()  # around every change of a wizard.json
        self.boards = {}  # MAC address: the board as it was read
        self.shellies = {}  # device id: the Shelly as it was read, and the password it was read with
        self.board_job = None  # the one job that uses the board or ESPHome
        self.try_job, self.tries = None, {}
        self.version = None

    def close(self):
        self.jobs.stop_all()

    # --- Start and the board

    def status(self):
        # only: the one type of device that needs the program.
        tools = [{"name": name, "found": bool(self.runner.which(name)), "only": esp32_ct.TYPE if name == "esphome" else None}
                 for name in TOOLS]
        if self.version is None and tools[0]["found"]:
            _, self.version = self.runner.run(["esphome", "version"], timeout=60)
        match = re.search(r"(\d{4})\.(\d+)\S*", self.version or "")
        return {
            "demo": self.runner.demo,
            "tools": tools,
            "esphome": match.group() if match else None,
            "esphome_old": bool(match and (int(match.group(1)), int(match.group(2))) < ESPHOME_OLDEST),
            "workspace": str(self.workspace.root),
            "devices": [
                {"id": state["id"], "type": state.get("type"), "done": state["done"]} for state in self.workspace.devices()
            ],
            "clamp_pins": esp32_ct.CLAMP_PINS,
            "relay_pins": esp32_ct.RELAY_PINS,
        }

    def ports(self):
        return {"ports": getattr(self.runner, "serial_ports", esp32_ct.serial_ports)()}

    def check_port(self, port, state=None):
        """A USB port that is there now, or the board's own name on the network."""
        if state and port and port == esp32_ct.wifi_port(state):
            return port
        if port not in self.ports()["ports"]:
            raise UserError("That port is not there any more. Is the board plugged in?", {"port": "Choose a port."})
        return port

    def read_board(self, data):
        self.free_board()
        port = self.check_port(data["port"]) if data.get("port") else None
        board = getattr(self.runner, "read_board", esp32_ct.read_board)(port)
        self.boards[board["mac"]] = board
        return board

    def read_shelly(self, data):
        """The Shelly on its hotspot, or the one at the address given."""
        host = shelly.check_host(data["host"]) if data.get("host") else shelly.HOTSPOT
        password = esp32_ct.text(data, "password") or None
        found = shelly.read(self.runner.shelly(host, password))
        self.shellies[found["id"]] = (found, password)
        return found

    def create_shelly(self, data):
        found, password = self.shellies.get(data.get("shelly")) or (None, None)
        if not found or not found["supported"]:
            raise UserError("Read the Shelly first.")
        device_id = check_device_id(found["id"])
        with self.lock:
            folder = self.workspace.create(device_id)
            try:
                if password:
                    shelly.write_secrets(folder, {"password": password})
                self.workspace.save(shelly.new_state(found))
            except BaseException:
                shutil.rmtree(folder)
                raise
        return self.device(device_id)

    def create(self, data):
        if data.get("shelly"):
            return self.create_shelly(data)
        board = self.boards.get(data.get("mac"))
        if not board:
            raise UserError("Read the board first.")
        device_id = check_device_id(data.get("id"))
        with self.lock:
            folder = self.workspace.create(device_id)
            try:
                esp32_ct.copy_files(folder)
                self.workspace.save(esp32_ct.new_state(device_id, board))
            except BaseException:
                shutil.rmtree(folder)  # made just now, so nothing of the installer's is in it
                raise
        return self.device(device_id)

    # --- One device

    def kind(self, device_id):
        """The module of the device's type: where its secrets are, and how it is set up."""
        return shelly if self.workspace.load(device_id).get("type") == shelly.TYPE else esp32_ct

    def esp32_only(self, device_id):
        if self.kind(device_id) is shelly:
            raise UserError("A Shelly has no such step.", status=409)

    def device(self, device_id):
        """What the page knows of a device. Passwords and keys are only named as saved."""
        state, folder = self.workspace.load(device_id), self.workspace.folder(device_id)
        saved = self.kind(device_id).read_secrets(folder)
        request = folder / bundle.FOLDER / bundle.CSR
        job = self.board_job
        return {
            **state,
            **({"channels": esp32_ct.channel_list(state), "wifi_port": esp32_ct.wifi_port(state)} if state["type"] == esp32_ct.TYPE else {}),
            "folder": str(folder),
            "saved": sorted(key for key in saved if key not in ("wifi_ssid", "wifi2_ssid", "local_broker")),
            "wifi_ssid": saved.get("wifi_ssid", ""),
            "wifi2_ssid": saved.get("wifi2_ssid", ""),
            "address": saved.get("local_broker") or broker.computer_address(),
            "csr": request.read_text() if request.is_file() else None,
            "job": job.id if job and job.device_id == device_id else None,
            "try": self.tries.get(device_id),
            "test": self.broker.result() if self.broker.device_id == device_id else None,
        }

    def update(self, device_id, change):
        """Change the state of a device. change(state) may also return done steps to drop."""
        with self.lock:
            state = self.workspace.load(device_id)
            if state.get("type") == esp32_ct.TYPE and state.get("ota_on_board") is None:
                state["ota_on_board"] = bool(esp32_ct.wifi_port(state))  # before a change drops the steps that say so
            for step in change(state) or ():
                state["done"].pop(step, None)
            self.workspace.save(state)

    def mark(self, device_id, step, value=True):
        self.update(device_id, lambda state: state["done"].update({step: value}))

    def flashed(self, device_id, step):
        """The board runs what the folder holds: the step is done, and it takes Wi-Fi updates or not."""
        def change(state):
            state["done"][step] = True
            state["ota_on_board"] = bool(state["ota"])
        self.update(device_id, change)

    def electrical(self, device_id, data):
        if self.kind(device_id) is shelly:
            def choose(state):
                before = list(state["channels"])
                state.update(shelly.electrical(data, state))
                state["done"]["electrical"] = True
                return () if state["channels"] == before else ("flash", "local", "connected")
            self.update(device_id, choose)
            return self.device(device_id)
        def change(state):
            state.update(esp32_ct.electrical(data, state))
            state["done"]["electrical"] = True
            if state["done"].get("network"):  # before step 4 there is nothing to write it with
                return STALE if esp32_ct.write_yaml(self.workspace.folder(device_id), state) else ()

        self.update(device_id, change)
        return self.device(device_id)

    def network(self, device_id, data):
        folder = self.workspace.folder(device_id)
        if self.kind(device_id) is shelly:
            return self.join(device_id, data)
        with self.lock:
            saved = esp32_ct.read_secrets(folder)
            flags, entries = esp32_ct.network(data, saved)
            if not saved.get("local_broker"):
                entries["local_broker"] = broker.computer_address() or "192.0.2.1"

            def change(state):
                state.update(flags)
                state["done"]["network"] = True
                changed = esp32_ct.write_secrets(folder, entries)
                return STALE if esp32_ct.write_yaml(folder, state) or changed else ()

            self.update(device_id, change)
        return self.device(device_id)

    def set_port(self, device_id, data):
        self.esp32_only(device_id)
        port = self.check_port(data.get("port"), self.workspace.load(device_id))
        self.update(device_id, lambda state: state.update(port=port))
        return self.device(device_id)

    # --- The jobs that use the board

    def free_board(self):
        """The board's port and ESPHome's build folder serve one job at a time. A log gives way."""
        job = self.board_job
        if job and job.state == "running":
            if not job.gives_way:
                raise UserError(f"Wait until this is done, or stop it: {job.name}.", status=409)
            job.finish()
            job.thread.join(timeout=8)

    def board_steps(self, device_id, name, steps, connection=None, gives_way=False, **options):
        with self.lock:
            self.free_board()
            folder = self.workspace.folder(device_id)
            if connection:
                def change(state):
                    state["connection"] = connection
                    updated = esp32_ct.update_files(folder)
                    if esp32_ct.write_yaml(folder, state) and connection == "local":
                        return ("config", "flash", "connected")  # it was set for FLEX+
                    return ("flash", "local", "connected") if updated else ()
                self.update(device_id, change)
            job = self.jobs.start(name, steps, cwd=str(folder), secrets=esp32_ct.secret_values(folder), **options)
            job.device_id, job.gives_way = device_id, gives_way
            self.board_job = job
        return {"job": job.id}

    # --- The jobs on a Shelly

    def shelly_job(self, device_id, name, steps_of, bundled=False, on_ok=None, **options):
        """A job of steps on the Shelly. Where the Shelly answers is kept, however the job ends."""
        with self.lock:
            self.free_board()
            folder, state = self.workspace.folder(device_id), self.workspace.load(device_id)
            work = shelly.Work(self.runner, state, shelly.read_secrets(folder), bundle.identity(folder) if bundled else None)

            def on_end(_job, result):
                def change(now):
                    now["host"] = work.host
                    if result == "ok" and on_ok:
                        return on_ok(now)
                self.update(device_id, change)

            job = self.jobs.start(name, steps_of(work), secrets=shelly.secret_values(folder), on_end=on_end, **options)
            job.device_id, job.gives_way = device_id, False
            self.board_job = job
        return job

    def join(self, device_id, data):
        """Step 4 for a Shelly: keep the Wi-Fi and the password, then take it onto the network."""
        folder = self.workspace.folder(device_id)
        with self.lock:
            state = self.workspace.load(device_id)
            # Whether it has a password and a network is what it says now, not what it said at first.
            found = {**state["shelly"], "hotspot": state["host"] == shelly.HOTSPOT}
            try:
                found["auth"] = bool(self.runner.shelly(state["host"]).info().get("auth_en"))
            except shelly.Unreachable:
                pass
            shelly.write_secrets(folder, shelly.network(data, shelly.read_secrets(folder), found))

            def joined(now):
                now["done"]["network"] = True
                return ("flash", "local", "connected")

            self.shelly_job(device_id, "Take the Shelly onto the network", lambda work: work.join_steps(), on_ok=joined)
        return self.device(device_id)

    def networks(self, device_id, _data):
        state, saved = self.workspace.load(device_id), shelly.read_secrets(self.workspace.folder(device_id))
        return {"networks": shelly.networks(self.runner.shelly(state["host"], saved.get("password") or None))}

    def set_host(self, device_id, data):
        """Where the Shelly answers now: the address typed in, else the one kept, else its own name."""
        state = self.workspace.load(device_id)
        typed = shelly.check_host(data["host"]) if data.get("host") else None
        for host in [typed] if typed else [state["host"], f"{device_id}.local"]:
            try:
                same = self.runner.shelly(host).info().get("id") == device_id
            except shelly.Unreachable:
                continue
            if not same:
                raise UserError(f"The Shelly at {host} is another one.", {"host": "This is another Shelly."})
            self.update(device_id, lambda now: now.update(host=host))
            return {**self.device(device_id), "reachable": True}
        if typed:
            raise UserError(f"No Shelly answers at {typed}.", {"host": "Nothing answers here."})
        return {**self.device(device_id), "reachable": False}

    def setup(self, device_id, _data):
        """The scripts and the local broker's address onto the Shelly, as flashing does for a board."""
        self.ready(device_id, "network")
        if not shelly.read_secrets(self.workspace.folder(device_id)).get("local_broker"):
            raise UserError("Start the local broker first: the Shelly is told its address.", status=409)

        def done(now):
            now["connection"] = "local"
            now["done"]["flash"] = True
            return ("connected",)

        return {"job": self.shelly_job(device_id, "Set up the Shelly", lambda work: work.setup_steps(), on_ok=done).id}

    def connect_shelly(self, device_id):
        self.ready(device_id, "network", "bundle")
        if self.try_job:
            self.try_job.finish()
            self.try_job.thread.join(timeout=8)

        def done(now):
            now["connection"] = "flexplus"
            now["done"]["connected"] = True
            return ("flash", "local")  # it no longer holds what the local test needs

        job = self.shelly_job(device_id, "Connect the Shelly to FLEX+", lambda work: work.connect_steps(), bundled=True, on_ok=done)
        threading.Thread(target=lambda: (job.thread.join(), job.state == "ok" and self.broker_stop(device_id, None)), daemon=True).start()
        return {"job": job.id}

    def ready(self, device_id, *steps):
        state = self.workspace.load(device_id)
        names = {"network": "Save step 4 first.", "bundle": "Add the bundle first.", "connected": "Connect the board to FLEX+ first."}
        for step in steps:
            if not state["done"].get(step):
                raise UserError(names[step], status=409)
        return state

    def config(self, device_id, _data):
        self.esp32_only(device_id)
        self.ready(device_id, "network")
        return self.board_steps(
            device_id, "Check the configuration", [esp32_ct.config_step()], "local",
            on_end=lambda job, state: self.mark(device_id, "config", state == "ok"),
        )

    def flash(self, device_id, _data):
        self.esp32_only(device_id)
        state = self.ready(device_id, "network")
        port = self.check_port(state["port"], state)

        def on_end(_job, state):
            if state == "ok":
                self.flashed(device_id, "flash")

        return self.board_steps(device_id, "Flash the board", esp32_ct.flash_steps(port), "local", on_end=on_end)

    def log(self, device_id, _data):
        self.esp32_only(device_id)
        state = self.ready(device_id, "network")
        port = self.check_port(state["port"], state)
        wifi = port == esp32_ct.wifi_port(state)
        if wifi and not state["api"]:
            raise UserError("The board's log comes over the USB cable. Over Wi-Fi it needs the Home Assistant option of step 4.", status=409)
        return self.board_steps(device_id, "The board's log", [esp32_ct.log_step(self.runner, port, wifi)], gives_way=True)

    # --- The local test

    def broker_start(self, device_id, data):
        self.ready(device_id, "network")
        address = broker.check_address(data.get("address"))
        folder = self.workspace.folder(device_id)
        with self.lock:
            # The address is built into the firmware, or set on the Shelly, so another one means doing that again.
            if self.kind(device_id).write_secrets(folder, {"local_broker": address}):
                self.update(device_id, lambda state: ("flash",))
        self.broker.start(device_id, on_result=lambda name: self.local_passed(name), own=self.kind(device_id).OWN_TOPICS,
                          wants_info=bool(self.device(device_id)["channels"]))
        return self.device(device_id)

    def local_passed(self, device_id):
        with self.lock:
            if self.workspace.load(device_id)["done"].get("local") is not True:
                self.mark(device_id, "local")

    def broker_stop(self, device_id, _data):
        if self.broker.device_id == device_id:
            self.broker.stop()
        return self.device(device_id)

    def command(self, device_id, data):
        state = self.workspace.load(device_id)
        name = data.get("name")
        if self.broker.device_id != device_id:
            raise UserError("Start the local broker first.", status=409)
        if name in ("rules", "reduce", "release") and not state["relay"]["on"]:
            raise UserError("This device has no relay for FLEX+. Add it in step 3.", status=409)
        switch = state["relay"].get("id", 0)
        if self.kind(device_id) is shelly and name == "rules":
            switch = shelly.test_switch(data, state)
            self.update(device_id, lambda now: now["relay"].update({"id": switch}))
        self.broker.ask(name, switch)
        return self.broker.result()

    def messages(self, device_id, since):
        if self.broker.device_id != device_id:
            return {"messages": [], "next": 0, "test": None}
        return {**self.broker.output(since), "test": self.broker.result()}

    def skip(self, device_id, _data):
        def change(state):
            state["done"].setdefault("local", "skipped")
        self.update(device_id, change)
        return self.device(device_id)

    # --- FLEX+

    def key(self, device_id, data):
        state = self.workspace.load(device_id)
        again = data.get("again") is True
        bundle.make_request(self.runner, self.workspace.folder(device_id), device_id, again)
        if again:
            self.forget_bundle(device_id)
        elif not state["done"].get("key"):
            self.mark(device_id, "key")
        return self.device(device_id)

    def forget_bundle(self, device_id):
        self.tries.pop(device_id, None)

        def change(state):
            state.pop("identity", None)
            return ("bundle", "tried", "connected")
        self.update(device_id, change)

    def add_bundle(self, device_id, data):
        identity = bundle.save(self.runner, self.workspace.folder(device_id), device_id, data.get("files"))
        self.forget_bundle(device_id)

        def change(state):
            state["identity"] = identity
            state["done"]["bundle"] = True
        self.update(device_id, change)
        return self.device(device_id)

    def try_bundle(self, device_id, _data):
        """The same certificate and client id as the board, so it only runs for a moment."""
        self.ready(device_id, "bundle")
        if self.try_job and self.try_job.state == "running":
            raise UserError("A try is running already.", status=409)
        self.tries[device_id] = None

        def on_end(job, _state):
            ok, message = bundle.try_result(job.output()["lines"])
            self.tries[device_id] = {"ok": bool(ok), "message": message}
            self.mark(device_id, "tried", bool(ok))

        self.try_job = self.jobs.start(
            "Try the bundle", [bundle.try_step(self.workspace.folder(device_id), device_id)], on_end=on_end,
        )
        return {"job": self.try_job.id}

    def connect(self, device_id, _data):
        """Build the identity in, flash, and follow the log until the board has told FLEX+ it started.
        Over Wi-Fi there is no log from the board's start to follow, so it ends with the flashing."""
        if self.kind(device_id) is shelly:
            return self.connect_shelly(device_id)
        state = self.ready(device_id, "network", "bundle")
        port = self.check_port(state["port"], state)
        wifi = port == esp32_ct.wifi_port(state)
        if self.try_job:
            self.try_job.finish()
            self.try_job.thread.join(timeout=8)
        with self.lock:
            self.free_board()
            bundle.write_identity(self.workspace.folder(device_id), device_id)
        log = esp32_ct.log_step(self.runner, port)

        def on_line(job, line):
            if job.step == log[0] and esp32_ct.start_state(line, device_id):
                job.finish("ok")

        def on_end(_job, state):
            if state == "ok":
                self.flashed(device_id, "connected")
                self.broker_stop(device_id, None)

        steps = [esp32_ct.config_step(), *esp32_ct.flash_steps(port), *(() if wifi else (log,))]
        return self.board_steps(
            device_id, "Connect the board to FLEX+", steps,
            "flexplus", on_line=on_line, on_end=on_end,
        )

    def update_build(self, device_id, _data):
        """Build the firmware the board would run now, and keep it with its MD5 as the update to send
        with the profile's update command. Nothing is flashed: the board fetches it itself. The
        steps stay done, since the board still runs what it was flashed with."""
        self.esp32_only(device_id)
        self.ready(device_id, "network", "bundle", "connected")
        folder = self.workspace.folder(device_id)

        def change(state):
            esp32_ct.update_files(folder)
            esp32_ct.write_yaml(folder, state)
            state.pop("update", None)  # the one built before is not what the folder holds now

        def keep(_task):
            firmware = getattr(self.runner, "built_firmware", esp32_ct.built_firmware)(folder, device_id)
            kept = esp32_ct.keep_update(folder, firmware)
            self.update(device_id, lambda state: state.update(update=kept))
            yield f"Kept as {kept['file']}"
            yield f"MD5 {kept['md5']}, {kept['size']} bytes"

        with self.lock:
            self.free_board()
            self.update(device_id, change)
            steps = [esp32_ct.config_step(), esp32_ct.flash_steps("")[0], ("Keep the firmware", keep)]
            return self.board_steps(device_id, "Build the update", steps)

    def demo_bundle(self, device_id, data):
        """With --demo only: what FLEX+ would hand out, right or wrong."""
        if not self.runner.demo:
            raise UserError("Not here.", status=404)
        csr = self.device(device_id)["csr"]
        files = demo.demo_bundle(device_id, csr, data.get("kind"))
        return {"files": demo.as_sent({"bundle.zip": demo.zipped(files)})}


POSTS = {
    "electrical": App.electrical, "network": App.network, "port": App.set_port, "config": App.config,
    "flash": App.flash, "log": App.log, "broker-start": App.broker_start, "broker-stop": App.broker_stop,
    "command": App.command, "skip": App.skip, "key": App.key, "bundle": App.add_bundle, "try": App.try_bundle,
    "connect": App.connect, "demo-bundle": App.demo_bundle, "networks": App.networks, "host": App.set_host,
    "setup": App.setup, "update-build": App.update_build,
}


def answer(app, method, path, query, data):
    """The API: the answer to one call, or a UserError."""
    parts = path.split("/")[2:]
    since = int(query.group(1)) if query else 0
    if method == "GET":
        if parts == ["status"]:
            return app.status()
        if parts == ["ports"]:
            return app.ports()
        if len(parts) == 2 and parts[0] == "devices":
            return app.device(parts[1])
        if len(parts) == 3 and parts[0] == "devices" and parts[2] == "messages":
            return app.messages(parts[1], since)
        if len(parts) == 2 and parts[0] == "jobs" and app.jobs.get(parts[1]):
            return app.jobs.get(parts[1]).output(since)
    else:
        if parts == ["board"]:
            return app.read_board(data)
        if parts == ["shelly"]:
            return app.read_shelly(data)
        if parts == ["devices"]:
            return app.create(data)
        if parts == ["api-key"]:
            return {"key": esp32_ct.new_api_key()}
        if len(parts) == 3 and parts[0] == "devices" and parts[2] in POSTS:
            app.workspace.load(parts[1])
            return POSTS[parts[2]](app, parts[1], data)
        if len(parts) == 3 and parts[0] == "jobs" and parts[2] == "stop" and app.jobs.get(parts[1]):
            app.jobs.get(parts[1]).finish()
            return {}
    raise UserError("There is nothing here.", status=404)


class Handler(BaseHTTPRequestHandler):
    server_version, sys_version = "flexplus-wizard", ""
    timeout = 60

    def log_message(self, *_):
        pass  # the terminal shows the address and nothing else

    def reply(self, status, body, kind):
        self.send_response(status)
        for name, value in (
            ("Content-Type", kind),
            ("Content-Length", str(len(body))),
            ("Cache-Control", "no-store"),
            ("X-Content-Type-Options", "nosniff"),
            ("Referrer-Policy", "no-referrer"),
            ("Content-Security-Policy", "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; "
                                        "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"),
        ):
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def reply_json(self, status, value):
        self.reply(status, json.dumps(value).encode(), "application/json")

    def handle_call(self, method):
        path, _, query = self.path.partition("?")
        if self.headers.get("Host") not in self.server.hosts:
            return self.reply_json(403, {"error": "Open the wizard at the address it printed."})
        if method == "GET" and path in STATIC:
            file, kind = STATIC[path]
            return self.reply(200, file.read_bytes(), kind)
        if not path.startswith("/api/"):
            return self.reply_json(404, {"error": "There is nothing here."})
        token = self.headers.get("X-Wizard-Token", "")
        if not hmac.compare_digest(token.encode("utf-8", "replace"), self.server.token.encode()):
            return self.reply_json(403, {"error": "This page has no access to the wizard. Open the address it printed "
                                                  "in the terminal; a wizard that was started again has a new one."})
        data = {}
        if method == "POST":
            try:
                length = int(self.headers.get("Content-Length", ""))
            except ValueError:
                length = -1
            if not 0 <= length <= BODY_LIMIT:
                self.close_connection = True
                return self.reply_json(413, {"error": "That is too large."})
            try:
                data = json.loads(self.rfile.read(length) or b"{}")
            except ValueError:
                data = None
            if not isinstance(data, dict):
                return self.reply_json(400, {"error": "That is no JSON object."})
        try:
            since = re.fullmatch(r"since=(\d{1,9})", query)
            self.reply_json(200, answer(self.server.app, method, path, since, data))
        except UserError as error:
            self.reply_json(error.status, {"error": str(error), "fields": error.fields})
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as error:
            self.reply_json(500, {"error": f"The wizard made a mistake: {type(error).__name__}: {error}"})

    def do_GET(self):
        self.handle_call("GET")

    def do_POST(self):
        self.handle_call("POST")


def make_server(app, port=0):
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.daemon_threads = True
    server.app, server.token = app, secrets.token_urlsafe(32)
    number = server.server_address[1]
    server.hosts = (f"127.0.0.1:{number}", f"localhost:{number}")
    # After the #, where the browser keeps it to itself.
    server.url = f"http://127.0.0.1:{number}/#token={server.token}"
    return server
