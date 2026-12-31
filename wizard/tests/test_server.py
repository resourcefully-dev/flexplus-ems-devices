"""The server and the whole way through the wizard, against the made-up board of --demo."""

import hashlib
import http.client
import json
import os
import shutil
import tempfile
import threading
import time
import unittest

from common import API_KEY, OLD_PACKAGES
import demo
from jobs import HIDDEN
from server import App, make_server

PASSWORD = 'a"b\\c#d: é'


class Page:
    """What the page does: calls with the token."""

    def __init__(self, server):
        self.server, self.token = server, server.token
        self.raw = b""

    def request(self, method, path, data=None, host=None, token=None, headers=None):
        port = self.server.server_address[1]
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
        connection.putrequest(method, path, skip_host=True)
        connection.putheader("Host", host or f"127.0.0.1:{port}")
        token = self.token if token is None else token
        if token:
            connection.putheader("X-Wizard-Token", token)
        body = b"" if data is None else json.dumps(data).encode()
        for name, value in (headers or {"Content-Length": str(len(body))}).items():
            connection.putheader(name, value)
        connection.endheaders(body)
        response = connection.getresponse()
        answer = response.read()
        self.raw += answer
        connection.close()
        return response.status, answer, response.headers

    def get(self, path):
        status, body, _ = self.request("GET", "/api/" + path)
        return status, json.loads(body)

    def post(self, path, data=None):
        status, body, _ = self.request("POST", "/api/" + path, data or {})
        return status, json.loads(body)


class Served(unittest.TestCase):
    def setUp(self):
        demo.MINUTE, self.minute = 0.3, demo.MINUTE
        self.root = tempfile.mkdtemp()
        self.app = App(demo.DemoRunner(), self.root)
        self.server = make_server(self.app)
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
        self.page = Page(self.server)
        self.addCleanup(self.close)

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.app.close()
        shutil.rmtree(self.root)
        demo.MINUTE = self.minute

    def wait(self, what, seconds=20):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            result = what()
            if result:
                return result
            time.sleep(0.05)
        self.fail("it did not happen in time")

    def job(self, number):
        return self.wait(lambda: (lambda output: output["state"] != "running" and output)(self.page.get(f"jobs/{number}")[1]))


class Access(Served):
    def test_token(self):
        for token in ("", "wrong", self.page.token + "x"):
            self.assertEqual(self.page.request("GET", "/api/status", token=token or "x")[0], 403)
        self.page.token = ""
        self.assertEqual(self.page.get("status")[0], 403)
        self.assertEqual(self.page.post("board")[0], 403)

    def test_host(self):
        port = self.server.server_address[1]
        for host in ("evil.example", f"evil.example:{port}", "127.0.0.1", f"127.0.0.1:{port + 1}"):
            self.assertEqual(self.page.request("GET", "/api/status", host=host)[0], 403, host)
            self.assertEqual(self.page.request("GET", "/", host=host)[0], 403, host)
        self.assertEqual(self.page.request("GET", "/api/status", host=f"localhost:{port}")[0], 200)

    def test_this_computer_only(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")

    def test_pages(self):
        for path in ("/", "/app.js", "/style.css", "/logo.svg", "/mark.png"):
            status, body, headers = self.page.request("GET", path, token="")
            self.assertEqual(status, 200, path)
            self.assertIn("default-src 'none'", headers["Content-Security-Policy"])
            self.assertNotIn(self.server.token.encode(), body)
        for path in ("/wizard.py", "/../wizard.py", "/static/app.js"):
            self.assertEqual(self.page.request("GET", path)[0], 404, path)

    def test_bad_calls(self):
        self.assertEqual(self.page.request("POST", "/api/board", headers={"Content-Length": "99999999"})[0], 413)
        self.assertEqual(self.page.request("POST", "/api/board", headers={"Content-Length": "-5"})[0], 413)
        self.assertEqual(self.page.request("POST", "/api/board", data=[1])[0], 400)
        self.assertEqual(self.page.get("nothing")[0], 404)
        self.assertEqual(self.page.get("devices/..%2f..")[0], 400)
        self.assertEqual(self.page.get("devices/unknown")[0], 404)
        self.assertEqual(self.page.post("devices/unknown/flash")[0], 404)


class Walk(Served):
    def create(self):
        board = self.page.post("board")[1]
        status, answer = self.page.post("devices", {"mac": board["mac"], "id": "Not Good"})
        self.assertEqual((status, list(answer["fields"])), (400, ["id"]))
        status, device = self.page.post("devices", {"mac": board["mac"], "id": board["device_id"]})
        self.assertEqual(status, 200, device)
        self.assertEqual(self.page.post("devices", {"mac": board["mac"], "id": board["device_id"]})[0], 409)
        return f"devices/{device['id']}"

    def configure(self, device, relay=True):
        status, answer = self.page.post(f"{device}/electrical", {
            "voltage": 230, "clamps": [{"pin": 39, "name": "Kitchen"}, {"pin": 34, "name": ""}],
            "relay": {"on": relay, "pin": 26, "inverted": False}})
        self.assertEqual(status, 200, answer)
        status, answer = self.page.post(f"{device}/network", {
            "wifi_ssid": "home", "wifi_password": PASSWORD, "hotspot_same": True, "api": True, "api_key": API_KEY})
        self.assertEqual(status, 200, answer)
        self.assertEqual(answer["saved"], ["ap_password", "api_encryption_key", "wifi_password"])

    def ask(self, device, name):
        status, answer = self.page.post(f"{device}/command", {"name": name})
        self.assertEqual(status, 200, answer)

    def test_whole_way(self):
        device = self.create()
        self.assertEqual(self.page.post(f"{device}/flash")[0], 409)
        self.configure(device)
        self.assertEqual(self.page.post(f"{device}/command", {"name": "interval"})[0], 409)

        job = self.job(self.page.post(f"{device}/config")[1]["job"])
        self.assertEqual(job["state"], "ok")
        self.assertIn(HIDDEN, "\n".join(job["lines"]))
        self.assertNotIn("made-up-password", "\n".join(job["lines"]))

        self.assertEqual(self.page.post(f"{device}/broker-start", {"address": "localhost"})[0], 400)
        status, answer = self.page.post(f"{device}/broker-start", {"address": "192.0.2.7"})
        self.assertEqual((status, answer["test"]["running"]), (200, True))
        number = self.page.post(f"{device}/flash")[1]["job"]
        self.assertEqual(self.page.post(f"{device}/config")[0], 409, "one job on the board at a time")
        self.assertEqual(self.job(number)["state"], "ok")
        test = lambda: self.page.get(f"{device}/messages?since=0")[1]["test"]  # noqa: E731
        self.wait(lambda: test()["heard"])
        self.ask(device, "interval")
        self.wait(lambda: test()["reports"] >= 2)
        self.ask(device, "live")
        self.wait(lambda: test()["passed"])
        self.assertIs(self.page.get(device)[1]["done"]["local"], True)
        for name, reason in (("rules", "rules"), ("reduce", "reduce"), ("release", "release")):
            self.ask(device, name)
            self.wait(lambda: test()["answers"].get(name) == reason)
        self.assertEqual(test()["problems"], 0)

        self.assertEqual(self.page.post(f"{device}/connect")[0], 409)
        self.assertIn("CERTIFICATE REQUEST", self.page.post(f"{device}/key")[1]["csr"])
        for kind, status in (("name", 400), ("key", 400), ("good", 200)):
            files = self.page.post(f"{device}/demo-bundle", {"kind": kind})[1]
            self.assertEqual(self.page.post(f"{device}/bundle", files)[0], status, kind)
        self.job(self.page.post(f"{device}/try")[1]["job"])
        self.assertTrue(self.page.get(device)[1]["try"]["ok"])
        self.assertEqual(self.job(self.page.post(f"{device}/connect")[1]["job"])["state"], "ok")
        answer = self.page.get(device)[1]
        self.assertTrue(answer["done"]["connected"])
        self.assertEqual(answer["connection"], "flexplus")
        self.assertFalse(answer["test"]["running"])
        folder = self.app.workspace.folder(answer["id"])
        self.assertIn("connect-flexplus.yaml", (folder / "flexplus-ct.yaml").read_text())

        # Nothing that was answered, in any call, held a saved secret.
        key = (folder / "bundle" / "private-key.pem").read_text().splitlines()[1]
        for secret in (PASSWORD, json.dumps(PASSWORD)[1:-1], API_KEY, key):
            self.assertNotIn(secret.encode(), self.page.raw)
        remembered = (folder / "wizard.json").read_text()
        self.assertNotIn(json.dumps(PASSWORD, ensure_ascii=False)[1:-1], remembered)
        self.assertNotIn(API_KEY, remembered)

    def test_whole_way_with_channels(self):
        device = self.create()
        clamps = [{"pin": pin, "name": name} for pin, name in ((39, "Heat pump"), (34, "Car charger"), (35, "Workshop"), (32, 'Boiler "2" (id)'))]
        status, answer = self.page.post(f"{device}/electrical", {"form": "channels", "voltage": 230, "clamps": clamps, "relay": {"on": False}})
        self.assertEqual(status, 200, answer)
        self.assertEqual([channel["key"] for channel in answer["channels"]], ["c1", "c2", "c3", "c4"], "more than three clamps, each a channel")
        self.page.post(f"{device}/network", {"wifi_ssid": "home", "wifi_password": PASSWORD, "hotspot_same": True})
        self.job(self.page.post(f"{device}/config")[1]["job"])
        self.page.post(f"{device}/broker-start", {"address": "192.0.2.7"})
        self.assertEqual(self.job(self.page.post(f"{device}/flash")[1]["job"])["state"], "ok")
        test = lambda: self.page.get(f"{device}/messages?since=0")[1]["test"]  # noqa: E731
        self.wait(lambda: test()["heard"])
        self.assertEqual(test()["info"], {"wanted": True, "heard": True, "after_interval": False})
        self.ask(device, "interval")
        self.wait(lambda: test()["info"]["after_interval"])
        self.wait(lambda: test()["reports"] >= 2)
        self.ask(device, "live")
        self.wait(lambda: test()["passed"])
        messages = self.page.get(f"{device}/messages?since=0")[1]["messages"]
        self.assertEqual(test()["problems"], 0, [message for message in messages if message["problems"]])
        infos = [json.loads(message["payload"]) for message in messages if message["topic"].endswith("/ems/info")]
        self.assertEqual(infos[-1]["name_c4"], 'Boiler "2" (id)', "the name reaches the board as it was typed")
        self.assertIn("power_w_c4", test()["live"])
        self.assertNotIn("power_w", test()["live"])

        # A rename keeps the key; another circuit gets a new one, and the old one is never used again.
        clamps = [{**clamp, "key": f"c{n}"} for n, clamp in enumerate(clamps, 1)]
        clamps[0]["name"] = "Heat pump, new"
        clamps[1].update(name="Sauna", moved=True)
        answer = self.page.post(f"{device}/electrical", {"form": "channels", "voltage": 230, "clamps": clamps[:3], "relay": {"on": False}})[1]
        self.assertEqual([(channel["key"], channel["name"]) for channel in answer["channels"]],
                         [("c1", "Heat pump, new"), ("c5", "Sauna"), ("c3", "Workshop")])
        self.assertEqual(answer["retired"], ["c2", "c4"])
        self.assertNotIn("local", answer["done"], "the board has to be flashed and tested again")

    def test_a_new_identity_for_the_same_device(self):
        device = self.create()
        self.configure(device, relay=False)
        self.page.post(f"{device}/key")
        good = lambda: self.page.post(f"{device}/bundle", self.page.post(f"{device}/demo-bundle", {"kind": "good"})[1])  # noqa: E731
        self.assertEqual(good()[0], 200)
        self.assertEqual(self.job(self.page.post(f"{device}/connect")[1]["job"])["state"], "ok")
        folder = self.app.workspace.folder(self.page.get(device)[1]["id"])
        first = (folder / "bundle" / "certificate.pem").read_bytes()
        self.assertIn("flexplus_settings: flexplus", (folder / "packages" / "connect-flexplus.yaml").read_text(),
                      "the board forgets the test's interval and rules when it comes to FLEX+")
        # Revoked in FLEX+ and issued again: the new bundle is for the same device id, and is taken.
        status, answer = good()
        self.assertEqual((status, answer["identity"]["thing_name"]), (200, answer["id"]))
        self.assertNotEqual((folder / "bundle" / "certificate.pem").read_bytes(), first)
        self.assertNotIn("connected", answer["done"], "the board still holds the old certificate")
        self.assertEqual(self.job(self.page.post(f"{device}/connect")[1]["job"])["state"], "ok")
        self.assertTrue(self.page.get(device)[1]["done"]["connected"])

    def test_a_folder_from_before_channels_is_brought_up_to_date(self):
        device = self.create()
        self.configure(device)
        folder = self.app.workspace.folder(self.page.get(device)[1]["id"])
        for file in OLD_PACKAGES.glob("*.yaml"):
            shutil.copy(file, folder / "packages" / file.name)
        clamp = folder / "packages" / "ct-clamp.yaml"
        clamp.write_text(clamp.read_text().replace("0.290 -> 8.35", "0.301 -> 9.99"))
        saved = json.loads((folder / "wizard.json").read_text())
        del saved["form"], saved["retired"]
        (folder / "wizard.json").write_text(json.dumps(saved))
        answer = self.page.get(device)[1]
        self.assertEqual((answer["form"], answer["channels"]), ("phases", []), "it goes on reporting phases until someone chooses otherwise")
        self.assertEqual(self.job(self.page.post(f"{device}/config")[1]["job"])["state"], "ok")
        self.assertIn("0.301 -> 9.99", clamp.read_text())
        self.assertIn("set_channel", clamp.read_text())
        self.assertIn("report_form: phases", (folder / "flexplus-ct.yaml").read_text())

    def test_a_change_asks_for_the_checks_again(self):
        device = self.create()
        self.configure(device)
        self.job(self.page.post(f"{device}/config")[1]["job"])
        self.assertTrue(self.page.get(device)[1]["done"]["config"])
        self.configure(device)
        self.assertTrue(self.page.get(device)[1]["done"]["config"], "the same values change nothing")
        self.configure(device, relay=False)
        self.assertNotIn("config", self.page.get(device)[1]["done"])
        self.page.post(f"{device}/broker-start", {"address": "192.0.2.7"})
        status, answer = self.page.post(f"{device}/command", {"name": "rules"})
        self.assertEqual(status, 409)
        self.assertIn("no relay", answer["error"])

    def over_wifi(self, device, **options):
        """The network step with updates over Wi-Fi on, and the board's log over USB only."""
        status, answer = self.page.post(f"{device}/network", {
            "wifi_ssid": "home", "wifi_password": PASSWORD, "hotspot_same": True, "ota": True, "ota_same": True, **options})
        self.assertEqual(status, 200, answer)
        return answer

    def test_a_board_that_takes_updates_is_flashed_over_wifi(self):
        device = self.create()
        self.configure(device, relay=False)
        answer = self.over_wifi(device)
        name = answer["id"] + ".local"
        self.assertIsNone(answer["wifi_port"], "the firmware on the board decides, and it has none yet")
        self.assertEqual(self.page.post(f"{device}/port", {"port": name})[0], 400)
        self.assertEqual(self.job(self.page.post(f"{device}/flash")[1]["job"])["state"], "ok")
        self.assertEqual(self.page.get(device)[1]["wifi_port"], name)

        status, answer = self.page.post(f"{device}/port", {"port": name})
        self.assertEqual((status, answer["port"]), (200, name))
        self.assertEqual(self.job(self.page.post(f"{device}/flash")[1]["job"])["state"], "ok")
        status, answer = self.page.post(f"{device}/log")
        self.assertEqual(status, 409, "without the Home Assistant option the log needs the cable")
        self.assertIn("USB", answer["error"])

        self.page.post(f"{device}/key")
        self.assertEqual(self.page.post(f"{device}/bundle", self.page.post(f"{device}/demo-bundle", {"kind": "good"})[1])[0], 200)
        job = self.job(self.page.post(f"{device}/connect")[1]["job"])
        self.assertEqual((job["state"], job["step"]), ("ok", "Flash the board"), "there is no log to follow, so it ends with the flashing")
        self.assertTrue(self.page.get(device)[1]["done"]["connected"])

        # Without the option the board still takes this one flash over Wi-Fi, and none after it.
        answer = self.over_wifi(device, ota=False)
        self.assertEqual((answer["wifi_port"], "flash" in answer["done"]), (name, False))
        self.assertEqual(self.job(self.page.post(f"{device}/flash")[1]["job"])["state"], "ok")
        self.assertIsNone(self.page.get(device)[1]["wifi_port"])
        self.assertEqual(self.page.post(f"{device}/flash")[0], 400)

    def test_the_log_comes_over_wifi_with_the_home_assistant_option(self):
        device = self.create()
        self.configure(device, relay=False)
        answer = self.over_wifi(device, api=True, api_key=API_KEY)
        self.job(self.page.post(f"{device}/flash")[1]["job"])
        self.assertEqual(self.page.post(f"{device}/port", {"port": answer["id"] + ".local"})[0], 200)
        status, answer = self.page.post(f"{device}/log")
        self.assertEqual(status, 200, answer)
        self.page.post(f"jobs/{answer['job']}/stop")
        self.job(answer["job"])

    def test_a_folder_from_before_wifi_flashing_keeps_what_its_board_takes(self):
        device = self.create()
        self.configure(device, relay=False)
        answer = self.over_wifi(device)
        self.job(self.page.post(f"{device}/flash")[1]["job"])
        file = self.app.workspace.folder(answer["id"]) / "wizard.json"
        saved = json.loads(file.read_text())
        del saved["ota_on_board"]
        file.write_text(json.dumps(saved))
        self.assertEqual(self.page.get(device)[1]["wifi_port"], answer["id"] + ".local")
        answer = self.over_wifi(device, ota=False)
        self.assertNotIn("flash", answer["done"])
        self.assertEqual(answer["wifi_port"], answer["id"] + ".local", "the board runs what was flashed, not what the folder now holds")

    def test_an_update_is_built_for_a_connected_board(self):
        device = self.create()
        self.configure(device, relay=False)
        self.page.post(f"{device}/key")
        self.assertEqual(self.page.post(f"{device}/update-build")[0], 409, "no bundle yet")
        self.assertEqual(self.page.post(f"{device}/bundle", self.page.post(f"{device}/demo-bundle", {"kind": "good"})[1])[0], 200)
        status, answer = self.page.post(f"{device}/update-build")
        self.assertEqual(status, 409, "the board is not at FLEX+ yet")
        self.assertIn("Connect", answer["error"])
        self.assertEqual(self.job(self.page.post(f"{device}/connect")[1]["job"])["state"], "ok")
        before = self.page.get(device)[1]
        folder = self.app.workspace.folder(before["id"])
        (folder / "flexplus_profile.h").write_bytes(b"// an older one")

        job = self.job(self.page.post(f"{device}/update-build")[1]["job"])
        self.assertEqual((job["state"], job["step"]), ("ok", "Keep the firmware"))
        self.assertNotIn("upload", "\n".join(job["lines"]), "nothing is flashed")
        answer = self.page.get(device)[1]
        firmware = (folder / "update" / "firmware.ota.bin").read_bytes()
        self.assertEqual(answer["update"]["file"], str(folder / "update" / "firmware.ota.bin"))
        self.assertEqual((answer["update"]["md5"], answer["update"]["size"]), (hashlib.md5(firmware).hexdigest(), len(firmware)))
        self.assertEqual(os.stat(folder / "update" / "firmware.ota.bin").st_mode & 0o777, 0o600, "it holds the private key")
        self.assertNotEqual((folder / "flexplus_profile.h").read_bytes(), b"// an older one", "it is built from the current firmware")
        self.assertIn("packages/connect-flexplus.yaml", (folder / "flexplus-ct.yaml").read_text())
        self.assertEqual(answer["done"], before["done"], "the board still runs what it was flashed with")
        self.assertIn(answer["update"]["md5"], "\n".join(job["lines"]))

    def test_an_older_profile_is_brought_up_to_date(self):
        device = self.create()
        self.configure(device)
        file = self.app.workspace.folder(self.page.get(device)[1]["id"]) / "flexplus_profile.h"
        new = file.read_bytes()
        file.write_bytes(b"// an older one")
        self.job(self.page.post(f"{device}/config")[1]["job"])
        self.assertEqual(file.read_bytes(), new)

    def test_missing_tool(self):
        self.app.runner.missing.add("mosquitto")
        tools = {tool["name"]: tool["found"] for tool in self.page.get("status")[1]["tools"]}
        self.assertEqual((tools["mosquitto"], tools["esphome"]), (False, True))


if __name__ == "__main__":
    unittest.main()
