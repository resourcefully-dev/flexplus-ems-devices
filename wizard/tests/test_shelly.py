"""A Shelly: what the wizard reads of one, its client against a server that asks for the password,
and the whole way through the wizard with the made-up Shelly of --demo."""

import json
import re
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import common  # noqa: F401
import demo
import shelly
from test_server import Served
from workspace import UserError

ID = demo.SHELLY["id"]
PASSWORD = "the shelly's own"
WIFI = 'pass"word: é'


class Meters(unittest.TestCase):
    def test_kinds(self):
        metering = {"aenergy": {"total": 1.0}}
        for status, expected in (
            ({"em:0": {}, "emdata:0": {}, "switch:100": {}}, (0, 3)),
            ({"em1:0": {}, "em1data:0": {}, "em1:1": {}, "em1data:1": {}, "switch:0": {}}, (1, 2)),
            ({"switch:0": metering, "switch:1": metering}, (2, 2)),
            ({"switch:0": metering, "switch:1": {}}, (2, 1)),
            ({"switch:0": {}}, (None, 0)),
            ({"switch:1": metering}, (None, 0)),
        ):
            self.assertEqual(shelly.meters(status), expected, status)

    def test_version(self):
        self.assertEqual(shelly.version("1.4.4-g6d2a586"), (1, 4, 4))
        self.assertLess(shelly.version("1.0.8"), shelly.OLDEST_FIRMWARE)
        self.assertEqual(shelly.version(None), (0, 0, 0))

    def test_upload_code(self):
        for _, file in (shelly.METER, shelly.WATCHDOG):
            source = (shelly.SOURCE / file).read_text().split("\n")
            code = shelly.upload_code(file).split("\n")
            self.assertEqual(len(code), len(source), "the line numbers stay")
            self.assertFalse([line for line in code if line.lstrip().startswith("//")])
        self.assertIn("em1data", shelly.upload_code(shelly.METER[1]), "the script that tells the kinds of Shelly apart")

    def test_a_cover_and_a_first_generation_are_refused(self):
        class Client:
            host = "192.0.2.9"

            def __init__(self, info):
                self.found = info

            def info(self):
                return self.found

            def call(self, method, params=None, timeout=None):
                return {"switch:0": {"aenergy": {"total": 1}}}

        self.assertTrue(shelly.read(Client({"id": "a", "gen": 2}))["supported"])
        self.assertIn("cover", shelly.read(Client({"id": "a", "gen": 2, "profile": "cover"}))["problem"])
        self.assertIn("first generation", shelly.read(Client({"id": "a"}))["problem"])


class Protected(BaseHTTPRequestHandler):
    """A Shelly with a password, as far as the client goes: Digest with SHA-256, checked as RFC 7616 says."""

    nonce = "5f1e2d3c"

    def log_message(self, *_):
        pass

    def answer(self, status, body, headers=()):
        self.send_response(status)
        for name, value in headers:
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.answer(200, json.dumps({"id": ID, "auth_en": True}).encode())

    def do_POST(self):
        call = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        given = dict(re.findall(r'(\w+)="?([^",]+)"?', self.headers.get("Authorization", "")))
        expected = shelly.digest(shelly.ha1(ID, PASSWORD), self.nonce, given.get("nc", ""), given.get("cnonce", ""), "auth",
                                 shelly.digest("POST", "/rpc"))
        if given.get("response") != expected or given.get("nonce") != self.nonce:
            challenge = f'Digest qop="auth", realm="{ID}", nonce="{self.nonce}", algorithm=SHA-256'
            return self.answer(401, b"", [("WWW-Authenticate", challenge)])
        if call["method"] == "Nothing":
            return self.answer(200, json.dumps({"id": 1, "error": {"code": 404, "message": "No handler"}}).encode())
        self.answer(200, json.dumps({"id": 1, "result": {"method": call["method"], "params": call["params"]}}).encode())


class Calls(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Protected)
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
        self.addCleanup(lambda: (self.server.shutdown(), self.server.server_close()))
        self.port = self.server.server_address[1]

    def client(self, password=None):
        client = shelly.Client("127.0.0.1", password)
        request = client._request
        client._request = lambda *arguments, **options: self.to_port(request, *arguments, **options)
        return client

    def to_port(self, request, *arguments, **options):
        # The client always asks port 80, where a Shelly listens. Here the server is on another.
        import http.client
        original = http.client.HTTPConnection

        def connection(host, _port, timeout=None):
            return original(host, self.port, timeout=timeout)

        http.client.HTTPConnection = connection
        try:
            return request(*arguments, **options)
        finally:
            http.client.HTTPConnection = original

    def test_password(self):
        self.assertEqual(self.client().info()["id"], ID)
        self.assertEqual(self.client(PASSWORD).call("Sys.GetStatus", {"a": 1}), {"method": "Sys.GetStatus", "params": {"a": 1}})
        for password in (None, "another"):
            with self.assertRaises(shelly.NeedsPassword):
                self.client(password).call("Sys.GetStatus")

    def test_a_refused_call_and_no_answer(self):
        with self.assertRaises(shelly.RpcError) as raised:
            self.client(PASSWORD).call("Nothing")
        self.assertEqual(raised.exception.code, 404)
        self.server.shutdown()
        self.server.server_close()
        with self.assertRaises(shelly.Unreachable):
            self.client().info()


class Walk(Served):
    def create(self):
        status, found = self.page.post("shelly")
        self.assertEqual(status, 200, found)
        self.assertEqual((found["id"], found["hotspot"], found["kind"], found["channels"], found["switches"]), (ID, True, 2, 2, [0, 1]))
        status, device = self.page.post("devices", {"shelly": found["id"]})
        self.assertEqual(status, 200, device)
        self.assertEqual(self.page.post("devices", {"shelly": found["id"]})[0], 409)
        return f"devices/{ID}"

    def join(self, device):
        status, answer = self.page.post(f"{device}/network", {"wifi_ssid": "home", "wifi_password": WIFI, "password": PASSWORD})
        self.assertEqual(status, 200, answer)
        self.assertEqual(answer["saved"], ["password", "wifi_password"])
        return self.job(answer["job"])

    def test_a_shelly_may_stay_without_a_password(self):
        device = self.create()
        self.page.post(f"{device}/electrical", {"names": ["Boiler", "Oven"]})
        status, answer = self.page.post(f"{device}/network", {"wifi_ssid": "home", "wifi_password": WIFI, "password": ""})
        self.assertEqual((status, answer.get("saved")), (200, ["wifi_password"]), answer)
        job = self.job(answer["job"])
        self.assertEqual(job["state"], "ok", job["lines"])
        self.assertIn("stays without a password", "\n".join(job["lines"]))
        self.assertIsNone(self.app.runner.fake.ha1)

    def test_whole_way(self):
        device = self.create()
        self.assertEqual(self.page.post(f"{device}/networks")[1], {"networks": ["home", "neighbours"]})
        answer = self.page.get(device)[1]
        self.assertEqual(answer["channels"], [{"key": "c1", "id": 0, "name": ""}, {"key": "c2", "id": 1, "name": ""}])
        self.assertEqual(answer["relay"], {"on": True, "id": 0, "off_reduces": True})
        status, answer = self.page.post(f"{device}/electrical", {"names": ["Boiler", ""]})
        self.assertEqual((status, list(answer["fields"])), (400, ["name_1"]))
        status, answer = self.page.post(f"{device}/electrical", {"names": ["Boiler", "Boiler"]})
        self.assertEqual((status, list(answer["fields"])), (400, ["name_1"]))
        status, answer = self.page.post(f"{device}/electrical", {"names": ["B" * 33, "Oven"]})
        self.assertEqual((status, list(answer["fields"])), (400, ["name_0"]))
        status, answer = self.page.post(f"{device}/electrical", {"names": [" Boiler ", "Oven"]})
        self.assertEqual((status, [channel["name"] for channel in answer["channels"]]), (200, ["Boiler", "Oven"]))
        for path in ("flash", "config", "log", "port"):
            self.assertEqual(self.page.post(f"{device}/{path}")[0], 409, path)
        self.assertEqual(self.page.post(f"{device}/setup")[0], 409, "not on the network yet")

        status, answer = self.page.post(f"{device}/network", {"wifi_ssid": "", "wifi_password": "", "password": "short"})
        self.assertEqual((status, sorted(answer["fields"])), (400, ["password", "wifi_ssid"]))
        # No password at all is allowed on a Shelly that has none; a network is not optional on the hotspot.
        status, answer = self.page.post(f"{device}/network", {"wifi_ssid": "", "wifi_password": "", "password": ""})
        self.assertEqual((status, sorted(answer["fields"])), (400, ["wifi_ssid"]))
        job = self.join(device)
        self.assertEqual(job["state"], "ok", job["lines"])
        log = "\n".join(job["lines"])
        for expected in ("The Shelly is on home, at 192.168.1.50", "hotspot is off", "Updating", "The firmware is 1.7.1 now"):
            self.assertIn(expected, log)
        answer = self.page.get(device)[1]
        self.assertEqual((answer["host"], answer["done"]["network"]), ("192.168.1.50", True))
        fake = self.app.runner.fake
        self.assertEqual((fake.ssid, fake.hosts, fake.ha1), ("home", {"192.168.1.50"}, shelly.ha1(ID, PASSWORD)))

        self.assertEqual(self.page.post(f"{device}/setup")[0], 409, "the broker's address is not known yet")
        status, answer = self.page.post(f"{device}/broker-start", {"address": "192.0.2.7"})
        self.assertEqual((status, answer["test"]["running"]), (200, True))
        job = self.job(self.page.post(f"{device}/setup")[1]["job"])
        self.assertEqual(job["state"], "ok", job["lines"])
        self.assertEqual([script["name"] for script in fake.scripts], ["flexplus-watchdog", "flexplus-meter"])
        self.assertEqual(fake.scripts[1]["code"], shelly.upload_code("meter.js"))
        self.assertEqual((fake.mqtt["server"], fake.mqtt["client_id"], fake.mqtt["topic_prefix"], fake.mqtt["enable_control"]),
                         ("192.0.2.7:1883", ID, ID, False))
        self.assertEqual([switch["name"] for switch in fake.switch], ["Boiler", "Oven"])
        self.assertIn("switch 1 is Oven, channel c2 in FLEX+.", job["lines"])

        test = lambda: self.page.get(f"{device}/messages?since=0")[1]["test"]  # noqa: E731
        self.wait(lambda: test()["heard"])
        for name, done in (("interval", lambda: test()["reports"] >= 2), ("live", lambda: test()["passed"])):
            self.assertEqual(self.page.post(f"{device}/command", {"name": name})[0], 200)
            self.wait(done)
        messages = [json.loads(message["payload"]) | {"topic": message["topic"], "problems": message.get("problems")}
                    for message in self.page.get(f"{device}/messages?since=0")[1]["messages"] if message["from"] != "wizard"]
        info = [message for message in messages if message["topic"].endswith("/info")]
        self.assertEqual((info[0]["name_c1"], info[0]["name_c2"]), ("Boiler", "Oven"))
        reports = [message for message in messages if message["topic"].endswith("/telemetry")]
        self.assertEqual(sorted(key for key in reports[0] if key.startswith("power_w")), ["power_w_c1", "power_w_c2"])
        self.assertEqual([message["problems"] for message in messages if message["problems"]], [])
        self.assertEqual(self.page.post(f"{device}/command", {"name": "rules", "switch": 7})[0], 400)
        self.assertEqual(self.page.post(f"{device}/command", {"name": "rules", "switch": 1})[0], 200)
        self.wait(lambda: test()["answers"].get("rules") == "rules")
        sent = [json.loads(message["payload"]) for message in self.page.get(f"{device}/messages?since=0")[1]["messages"]
                if message["from"] == "wizard"]
        self.assertEqual([command["switch_id"] for command in sent if command["type"] == "rules"], [1])
        self.assertEqual(test()["problems"], 0)

        self.assertEqual(self.page.post(f"{device}/connect")[0], 409)
        self.page.post(f"{device}/key")
        files = self.page.post(f"{device}/demo-bundle", {"kind": "good"})[1]
        self.assertEqual(self.page.post(f"{device}/bundle", files)[0], 200)
        job = self.job(self.page.post(f"{device}/connect")[1]["job"])
        self.assertEqual(job["state"], "ok", job["lines"])
        answer = self.page.get(device)[1]
        self.assertEqual((answer["done"]["connected"], answer["connection"]), (True, "flexplus"))
        self.assertEqual((fake.mqtt["server"], fake.mqtt["ssl_ca"], fake.mqtt["use_client_cert"]),
                         ("demo-ats.iot.eu-central-1.amazonaws.com:8883", "user_ca.pem", True))
        folder = self.app.workspace.folder(ID)
        key = (folder / "bundle" / "private-key.pem").read_text()
        self.assertEqual(fake.files["Shelly.PutTLSClientKey"], key)
        self.wait(lambda: not self.page.get(device)[1]["test"]["running"])

        # Nothing that was answered, in any call, held a saved secret.
        for secret in (PASSWORD, WIFI, json.dumps(WIFI)[1:-1], key.splitlines()[1]):
            self.assertNotIn(secret.encode(), self.page.raw)
        self.assertNotIn(PASSWORD, (folder / "wizard.json").read_text())

    def test_a_shelly_with_a_password_and_a_network(self):
        fake = self.app.runner.fake
        fake.ha1, fake.ssid, fake.version = shelly.ha1(ID, PASSWORD), "home", "1.7.1"
        fake.hosts = {demo.SHELLY_ADDRESS}
        self.assertEqual(self.page.post("shelly")[0], 400, "no hotspot")
        status, answer = self.page.post("shelly", {"host": demo.SHELLY_ADDRESS})
        self.assertEqual((status, list(answer["fields"])), (400, ["password"]))
        status, found = self.page.post("shelly", {"host": demo.SHELLY_ADDRESS, "password": PASSWORD})
        self.assertEqual((status, found["hotspot"], found["ssid"]), (200, False, "home"))
        device = f"devices/{self.page.post('devices', {'shelly': ID})[1]['id']}"
        self.assertEqual(self.page.get(device)[1]["saved"], ["password"])
        status, answer = self.page.post(f"{device}/network", {"wifi_ssid": "", "wifi_password": "", "password": ""})
        self.assertEqual(status, 200, answer)
        job = self.job(answer["job"])
        self.assertEqual(job["state"], "ok", job["lines"])
        self.assertIn("keeps the network it is on", "\n".join(job["lines"]))

    def test_another_address(self):
        device = self.create()
        self.join(device)
        fake = self.app.runner.fake
        fake.hosts = {"192.168.1.77"}
        self.assertFalse(self.page.post(f"{device}/host")[1]["reachable"])
        self.assertEqual(self.page.post(f"{device}/host", {"host": "192.168.1.78"})[0], 400)
        status, answer = self.page.post(f"{device}/host", {"host": "192.168.1.77"})
        self.assertEqual((status, answer["host"], answer["reachable"]), (200, "192.168.1.77", True))
        fake.hosts = {f"{ID}.local"}
        self.assertEqual(self.page.post(f"{device}/host")[1]["host"], f"{ID}.local")

    def test_a_wrong_wifi_password_fails_in_words(self):
        device = self.create()
        fake = self.app.runner.fake
        call = fake.call
        fake.call = lambda host, password, method, params: (
            {"sta_ip": None} if method == "WiFi.GetStatus" else call(host, password, method, params))
        original, shelly.Work.until = shelly.Work.until, lambda self, task, seconds, what, pause=2: original(self, task, 0.2, what, 0.05)
        self.addCleanup(lambda: setattr(shelly.Work, "until", original))
        job = self.join(device)
        self.assertEqual(job["state"], "failed")
        self.assertIn("did not get onto home", job["lines"][-1])
        self.assertNotIn("network", self.page.get(device)[1]["done"])


class Checks(unittest.TestCase):
    def test_network(self):
        fresh = {"hotspot": True, "auth": False}
        self.assertEqual(shelly.network({"wifi_ssid": "home", "wifi_password": "password-1", "password": "12345678"}, {}, fresh),
                         {"wifi_ssid": "home", "wifi_password": "password-1", "password": "12345678"})
        with self.assertRaises(UserError) as raised:
            shelly.network({"wifi_ssid": "home", "wifi_password": "short", "password": "short"}, {}, fresh)
        self.assertEqual(sorted(raised.exception.fields), ["password", "wifi_password"])
        # A Shelly without a password may stay so; one that has a password needs it filled in.
        self.assertIsNone(shelly.network({"wifi_ssid": "home", "wifi_password": "password-1", "password": ""}, {}, fresh)["password"])
        with self.assertRaises(UserError) as raised:
            shelly.network({"wifi_ssid": "home", "wifi_password": "password-1", "password": ""}, {}, {"hotspot": True, "auth": True})
        self.assertEqual(sorted(raised.exception.fields), ["password"])
        kept = shelly.network({"wifi_ssid": "home"}, {"wifi_password": "password-1", "password": "12345678"}, fresh)
        self.assertEqual(kept["wifi_password"], "password-1")


if __name__ == "__main__":
    unittest.main()
