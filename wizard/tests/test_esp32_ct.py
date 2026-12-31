import itertools
import json
import os
import re
import shutil
import stat
import subprocess
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from common import API_KEY, NETWORK, OLD_PACKAGES, channels, esp32_ct, state
from workspace import UserError, Workspace, check_device_id

NASTY = ['plain-password', 'say "hi" now', "back\\slash\\n", "# not a comment", "a: b: c", "- list: 'x'",
         "contraseña €", "emoji 😀 key", "$thing_name ${1+1}", "{{ x }} {% y %}", " spaces around ", "line sep",
         "!secret wifi", "null-null", "0123456789", "a'b\"c\\d#e:f"]


class DeviceId(unittest.TestCase):
    def test_accepts(self):
        for good in ("a", "esp32-ct-a1b2c3", "0", "x" * 31):
            self.assertEqual(check_device_id(good), good)

    def test_refuses(self):
        for bad in ("", "x" * 32, "Upper", "a_b", "a b", "-a", "a-", "../a", "a/b", "a.b", "a\n", None, 5, "é"):
            with self.assertRaises(UserError, msg=repr(bad)) as caught:
                check_device_id(bad)
            self.assertIn("id", caught.exception.fields)


class Electrical(unittest.TestCase):
    def data(self, *pins, **changes):
        return {"voltage": 230, "clamps": [{"pin": pin, "name": ""} for pin in pins],
                "relay": {"on": False}, **changes}

    def fields(self, data):
        with self.assertRaises(UserError) as caught:
            esp32_ct.electrical(data)
        return set(caught.exception.fields)

    def test_accepts(self):
        values = esp32_ct.electrical(self.data(39, 34, 35, relay={"on": True, "pin": 26, "inverted": True}))
        self.assertEqual([clamp["pin"] for clamp in values["clamps"]], [39, 34, 35])
        self.assertEqual(values["relay"], {"on": True, "pin": 26, "inverted": True})

    def test_pins(self):
        self.assertEqual(self.fields(self.data(39, 39)), {"pin2"})
        self.assertEqual(self.fields(self.data(4)), {"pin1"})
        self.assertEqual(self.fields(self.data("39")), {"pin1"})
        self.assertEqual(self.fields(self.data()), {"clamps"})
        self.assertEqual(self.fields(self.data(39, 34, 35, 32)), {"clamps"})

    def test_relay_pin(self):
        for pin in (0, 1, 2, 3, 5, 6, 11, 12, 15, 34, 39, None):  # strapping, USB, flash, input only
            self.assertEqual(self.fields(self.data(39, relay={"on": True, "pin": pin})), {"relay_pin"}, pin)
        self.assertEqual(self.fields(self.data(32, relay={"on": True, "pin": 32})), {"relay_pin"})

    def test_voltage(self):
        for voltage in (0, 49, 501, 230.5, "230", None, True):
            self.assertEqual(self.fields(self.data(39, voltage=voltage)), {"voltage"}, voltage)

    def test_names(self):
        def named(*names):
            data = self.data(39, 34, 35)
            for clamp, name in zip(data["clamps"], names):
                clamp["name"] = name
            return data
        self.assertEqual(esp32_ct.electrical(named(" Kitchen ", "Küche", ""))["clamps"][0]["name"], "Kitchen")
        self.assertEqual(self.fields(named("Kitchen", "kitchen")), {"name2"})
        self.assertEqual(self.fields(named("L2")), {"name2"})
        self.assertEqual(self.fields(named("a$b")), {"name1"})
        self.assertEqual(self.fields(named("a\nb")), {"name1"})
        self.assertEqual(self.fields(named("x" * 41)), {"name1"})


class Channels(unittest.TestCase):
    """Clamps on a circuit each: a name FLEX+ takes, and a key that stays with the circuit."""

    def save(self, held, data):
        held.update(esp32_ct.electrical(data, held))
        return [(clamp["key"], clamp["name"]) for clamp in held["clamps"]]

    def fields(self, data, held=None):
        with self.assertRaises(UserError) as caught:
            esp32_ct.electrical(data, held)
        return set(caught.exception.fields)

    def test_names_and_number(self):
        self.assertEqual(self.fields(channels("Heat pump", "")), {"name2"})
        self.assertEqual(self.fields(channels("x" * 33)), {"name1"})
        self.assertEqual(self.fields(channels("a\tb")), {"name1"})
        self.assertEqual(self.fields({**channels("a"), "form": "both"}), {"form"})
        values = esp32_ct.electrical(channels("é" * 32, "b", "c", "d", "e", "f"))
        self.assertEqual((values["form"], len(values["clamps"])), ("channels", 6))
        self.assertEqual(self.fields(channels(*"abcdefg", pins=(*esp32_ct.CLAMP_PINS, 39))), {"clamps"})
        self.assertEqual(self.fields({**channels("a", "b", "c", "d"), "form": "phases"}), {"clamps"})

    def test_a_key_stays_with_its_circuit(self):
        held = state()
        self.assertEqual(self.save(held, channels("Heat pump", "Car charger")), [("c1", "Heat pump"), ("c2", "Car charger")])
        again = lambda *clamps: {**channels(), "clamps": [{"pin": pin, **clamp} for pin, clamp in zip(esp32_ct.CLAMP_PINS, clamps)]}  # noqa: E731
        # A rename: the same key.
        self.assertEqual(self.save(held, again({"name": "Heat pump 2", "key": "c1"}, {"name": "Car charger", "key": "c2"})),
                         [("c1", "Heat pump 2"), ("c2", "Car charger")])
        self.assertEqual(held["retired"], [])
        # Another circuit: a key the board never had, and the old one is not used again.
        self.assertEqual(self.save(held, again({"name": "Heat pump 2", "key": "c1"}, {"name": "Boiler", "key": "c2", "moved": True})),
                         [("c1", "Heat pump 2"), ("c3", "Boiler")])
        self.assertEqual(held["retired"], ["c2"])
        # A clamp taken away retires its key; one that comes later gets the next.
        self.save(held, again({"name": "Heat pump 2", "key": "c1"}))
        self.assertEqual(self.save(held, again({"name": "Heat pump 2", "key": "c1"}, {"name": "Car charger"})),
                         [("c1", "Heat pump 2"), ("c4", "Car charger")])
        self.assertEqual(held["retired"], ["c2", "c3"])
        # A key that is not the board's, or sent twice, is not taken.
        self.assertEqual(self.save(held, again({"name": "a", "key": "c9"}, {"name": "b", "key": "c4"}, {"name": "c", "key": "c4"})),
                         [("c5", "a"), ("c4", "b"), ("c6", "c")])
        self.assertEqual(held["retired"], ["c1", "c2", "c3"])
        # Back to phases: the channels are over, and their keys with them.
        self.save(held, {"voltage": 230, "clamps": [{"pin": 39, "name": ""}], "relay": {"on": False}})
        self.assertEqual((held["form"], held["clamps"][0]["key"], held["retired"]), ("phases", "", ["c1", "c2", "c3", "c4", "c5", "c6"]))
        self.assertEqual(self.save(held, channels("a")), [("c7", "a")])

    def test_a_board_from_before_channels_reports_phases(self):
        old = state()
        del old["form"], old["retired"], old["clamps"][0]["key"]
        new = esp32_ct.upgrade(old)
        self.assertEqual((new["form"], new["retired"], new["clamps"][0]["key"]), ("phases", [], ""))
        self.assertEqual(esp32_ct.channel_list(new), [])
        self.assertIn("report_form: phases", esp32_ct.render_yaml(new))


class Network(unittest.TestCase):
    def fields(self, data, saved=None):
        with self.assertRaises(UserError) as caught:
            esp32_ct.network(data, saved or {})
        return set(caught.exception.fields)

    def test_same_password(self):
        flags, secrets = esp32_ct.network({**NETWORK, "ota": True, "ota_same": True}, {})
        self.assertTrue(flags["ota"])
        self.assertEqual(secrets["ap_password"], "password-1")
        self.assertEqual(secrets["ota_password"], "password-1")
        self.assertIsNone(secrets["wifi2_password"])

    def test_empty_keeps_the_saved_one(self):
        _, secrets = esp32_ct.network({**NETWORK, "wifi_password": ""}, {"wifi_password": "saved-one"})
        self.assertEqual(secrets["wifi_password"], "saved-one")

    def test_refuses(self):
        self.assertEqual(self.fields({}), {"wifi_ssid", "wifi_password", "ap_password"})
        self.assertEqual(self.fields({**NETWORK, "wifi_password": "short"}), {"wifi_password"})
        self.assertEqual(self.fields({**NETWORK, "wifi_password": "x" * 64}), {"wifi_password"})
        self.assertEqual(self.fields({**NETWORK, "wifi_password": "a\nb: injected"}), {"wifi_password"})
        self.assertEqual(self.fields({**NETWORK, "wifi_password": "\ud800 password"}), {"wifi_password"})
        self.assertEqual(self.fields({**NETWORK, "wifi_ssid": "é" * 17}), {"wifi_ssid"})
        self.assertEqual(self.fields({**NETWORK, "wifi2": True}), {"wifi2_ssid", "wifi2_password"})
        self.assertEqual(self.fields({**NETWORK, "api": True, "api_key": "abc"}), {"api_key"})
        self.assertEqual(self.fields({**NETWORK, "api": True, "api_key": "A" * 43 + "="}), {"api_key"})
        esp32_ct.network({**NETWORK, "wifi_password": "a" * 64, "api": True, "api_key": esp32_ct.new_api_key()}, {})


class Secrets(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.folder)
        self.file = self.folder / "secrets.yaml"

    def test_round_trip_and_mode(self):
        entries = {f"entry{number}": value for number, value in enumerate(NASTY)}
        old = os.umask(0)
        try:
            self.assertTrue(esp32_ct.write_secrets(self.folder, entries))
        finally:
            os.umask(old)
        self.assertEqual(esp32_ct.read_secrets(self.folder), entries)
        self.assertEqual(stat.S_IMODE(self.file.stat().st_mode), 0o600)
        self.assertFalse(esp32_ct.write_secrets(self.folder, entries))

    def test_keeps_other_lines(self):
        self.file.write_text('# mine\nown: "x"\nold: "y"\nflexplus_endpoint: "e"\nflexplus_root_ca: |\n  PEM\n')
        esp32_ct.write_secrets(self.folder, {"old": None, "new": "z"})
        self.assertEqual(self.file.read_text(),
                         '# mine\nown: "x"\nnew: "z"\nflexplus_endpoint: "e"\nflexplus_root_ca: |\n  PEM\n')

    def test_works_with_the_bundle_script(self):
        esp32_ct.write_secrets(self.folder, {"wifi_password": NASTY[-1]})
        script = esp32_ct.load_script("bundle-to-secrets")
        script.write_identity(self.file, "esp32-ct-a1b2c3", "x.example", "CA\n", "CRT\n", "KEY\n")
        esp32_ct.write_secrets(self.folder, {"wifi_ssid": "n", "wifi_password": "other-one"})
        text = self.file.read_text()
        for part in ("CA", "CRT", "KEY", 'flexplus_endpoint: "x.example"', 'wifi_password: "other-one"'):
            self.assertIn(part, text)
        self.assertEqual(stat.S_IMODE(self.file.stat().st_mode), 0o600)


class Render(unittest.TestCase):
    def combinations(self):
        for clamps, named, relay, wifi2, api, ota in itertools.product((1, 2, 3), *[(False, True)] * 5):
            names = ['Kitchen: "1" # \\x', "Wärmepumpe", "{{ 1 }}"] if named else ["", "", ""]
            if clamps == 3 and named and not wifi2:  # with channels too: six clamps, awkward names
                yield self.with_channels(relay={"on": relay, "pin": 26, "inverted": False}, wifi2=wifi2, api=api, ota=ota,
                                         connection="flexplus" if ota else "local")
            yield state(
                clamps=[{"pin": pin, "name": name} for pin, name in zip((39, 34, 35)[:clamps], names)],
                relay={"on": relay, "pin": 26, "inverted": relay and clamps == 2},
                wifi2=wifi2, api=api, ota=ota, connection="flexplus" if named else "local",
            )

    def test_parts(self):
        for item in self.combinations():
            text = esp32_ct.render_yaml(item)
            self.assertEqual(text.count("packages/ct-clamp.yaml"), len(item["clamps"]))
            self.assertEqual("packages/switch.yaml" in text, item["relay"]["on"])
            self.assertEqual("packages/wifi-second.yaml" in text, item["wifi2"])
            self.assertEqual("packages/api.yaml" in text, item["api"])
            self.assertEqual("packages/ota.yaml" in text, item["ota"])
            self.assertIn(f"packages/connect-{item['connection']}.yaml", text)
            for name in re.findall(r"circuit: (.*)", text):
                self.assertIn(json.loads(name), [clamp["name"] for clamp in item["clamps"]])
            for file in re.findall(r"packages/[a-z-]+\.yaml", text):
                self.assertTrue((esp32_ct.SOURCE / file).is_file(), file)
            self.assertIn(f"report_form: {item['form']}", text)
            self.assertEqual(text.count("      key: "), len(item["clamps"]) if item["form"] == "channels" else 0)

    def test_channel_names_reach_the_firmware_whole(self):
        item = self.with_channels()
        text = esp32_ct.render_yaml(item)
        self.assertEqual(json.loads(re.findall(r"      key: (.*)", text)[1]), "c2")
        # As the firmware's C++ reads them back, out of the string the package puts them in.
        for written, clamp in zip(re.findall(r"      name: (.*)", text), item["clamps"]):
            escaped = json.loads(written)
            self.assertNotIn("(", escaped)
            self.assertEqual(re.sub(r'\\(050|.)', lambda match: "(" if match.group(1) == "050" else match.group(1), escaped), clamp["name"])

    def with_channels(self, **changes):
        names = ['Kitchen: "1" # \\x', "Wärmepumpe id(sntp_time)", "{{ 1 }}", "a'b)c(", "é" * 32, "plain"]
        values = esp32_ct.electrical(channels(*names))
        return state(**{**values, **changes})

    @unittest.skipUnless(shutil.which("esphome"), "esphome is not installed")
    def test_esphome_accepts_every_combination(self):
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root)
        # A certificate that is no certificate: esphome config does not look inside it.
        pem = "-----BEGIN CERTIFICATE-----\nAA==\n-----END CERTIFICATE-----\n"

        def check(numbered):
            number, item = numbered
            folder = root / str(number)
            folder.mkdir()
            esp32_ct.copy_files(folder)
            data = {**NETWORK, "wifi_password": NASTY[number % len(NASTY)].strip() + " 12345678", "wifi2": item["wifi2"],
                    "wifi2_ssid": "second", "wifi2_password": "password-2", "api": item["api"], "api_key": API_KEY,
                    "ota": item["ota"], "ota_same": True}
            data["wifi_password"] = data["wifi_password"].replace(" ", "")
            _, entries = esp32_ct.network(data, {})
            esp32_ct.write_secrets(folder, {**entries, "local_broker": "192.0.2.1"})
            if item["connection"] == "flexplus":
                esp32_ct.load_script("bundle-to-secrets").write_identity(
                    folder / "secrets.yaml", item["id"], "x.example", pem, pem, pem)
            esp32_ct.write_yaml(folder, item)
            result = subprocess.run(["esphome", "config", str(folder / esp32_ct.YAML_FILE)],
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding="utf-8")
            return number, result.returncode, result.stdout

        with ThreadPoolExecutor(os.cpu_count()) as pool:
            for number, code, output in pool.map(check, enumerate(self.combinations())):
                with self.subTest(number):
                    self.assertEqual(code, 0, output[-1500:])
                    self.assertIn("Configuration is valid", output)


class OldFolder(unittest.TestCase):
    """A device folder made before channels: its packages are brought up to date where they stand."""

    def setUp(self):
        self.folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.folder)
        esp32_ct.copy_files(self.folder)
        for file in OLD_PACKAGES.glob("*.yaml"):
            shutil.copy(file, self.folder / "packages" / file.name)
        self.clamp = self.folder / "packages" / "ct-clamp.yaml"
        # The installer's own calibration, and a change of their own in another package.
        self.clamp.write_text(self.clamp.read_text().replace("0.290 -> 8.35", "0.301 -> 9.99\n          - 0.500 -> 16.50"))
        board = self.folder / "packages" / "board.yaml"
        board.write_text(board.read_text() + "# mine\n")

    def test_brought_up_to_date_with_its_calibration(self):
        self.assertIn("${phase}", self.clamp.read_text())
        self.assertTrue(esp32_ct.update_files(self.folder))
        text = self.clamp.read_text()
        self.assertIn("          - 0.301 -> 9.99\n          - 0.500 -> 16.50\n", text)
        self.assertNotIn("${phase}", text)
        for part in ("flexplus::meter.sample(${clamp}, x, ${mains_voltage});", 'set_channel(${clamp}, "${key}", "${name}")', '  key: ""\n  name: ""\n'):
            self.assertIn(part, text)
        packages = self.folder / "packages"
        self.assertIn('"${report_form}", "${flexplus_settings}"', (packages / "flexplus-profile.yaml").read_text())
        self.assertIn("flexplus_settings: local", (packages / "connect-local.yaml").read_text())
        self.assertIn("flexplus_settings: flexplus", (packages / "connect-flexplus.yaml").read_text())
        self.assertTrue((packages / "board.yaml").read_text().endswith("# mine\n"))
        self.assertFalse(esp32_ct.update_files(self.folder), "once is enough")
        # A calibration changed afterwards stays as well.
        self.clamp.write_text(self.clamp.read_text().replace("0.301 -> 9.99", "0.302 -> 9.98"))
        self.assertFalse(esp32_ct.update_files(self.folder))
        self.assertIn("0.302 -> 9.98", self.clamp.read_text())

    def test_what_updates_over_the_internet_need_is_added(self):
        (self.folder / "packages" / "remote-update.yaml").unlink()
        (self.folder / "flexplus_update.h").unlink()
        self.assertTrue(esp32_ct.update_files(self.folder))
        for name in ("packages/remote-update.yaml", "flexplus_update.h"):
            self.assertEqual((self.folder / name).read_bytes(), (esp32_ct.SOURCE / name).read_bytes())
        self.assertIn("packages/remote-update.yaml", esp32_ct.render_yaml(state()))

    def test_a_package_it_cannot_change_stops_it(self):
        profile = self.folder / "packages" / "flexplus-profile.yaml"
        profile.write_text(profile.read_text().replace("flexplus::meter.begin(", "flexplus::meter.begin_mine("))
        before = self.clamp.read_text()
        with self.assertRaises(UserError):
            esp32_ct.update_files(self.folder)
        self.assertEqual(self.clamp.read_text(), before, "nothing is changed when not everything can be")

    def test_a_missing_package_is_copied(self):
        (self.folder / "packages" / "connect-flexplus.yaml").unlink()
        self.assertTrue(esp32_ct.update_files(self.folder))
        self.assertEqual((self.folder / "packages" / "connect-flexplus.yaml").read_text(),
                         (esp32_ct.SOURCE / "packages" / "connect-flexplus.yaml").read_text())

    @unittest.skipUnless(shutil.which("esphome"), "esphome is not installed")
    def test_esphome_accepts_the_folder_in_both_forms(self):
        esp32_ct.update_files(self.folder)
        _, entries = esp32_ct.network(NETWORK, {})
        esp32_ct.write_secrets(self.folder, {**entries, "local_broker": "192.0.2.1"})
        for item in (state(clamps=[{"pin": 39, "name": "", "key": ""}, {"pin": 34, "name": "Kitchen", "key": ""}]),
                     state(**esp32_ct.electrical(channels("Heat pump", 'Car "charger" id(x)', "c", "d")))):
            esp32_ct.write_yaml(self.folder, item)
            result = subprocess.run(["esphome", "config", str(self.folder / esp32_ct.YAML_FILE)],
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding="utf-8")
            self.assertEqual(result.returncode, 0, result.stdout[-1500:])
            self.assertIn("9.99", result.stdout)  # the calibration is in what ESPHome builds
            self.assertIn(f'"{item["form"]}", "local");', result.stdout)


class Folder(unittest.TestCase):
    def test_create_and_resume(self):
        with tempfile.TemporaryDirectory() as root:
            workspace = Workspace(Path(root) / "devices")
            folder = workspace.create("esp32-ct-a1b2c3")
            esp32_ct.copy_files(folder)
            workspace.save(state())
            self.assertEqual(stat.S_IMODE(folder.stat().st_mode), 0o700)
            self.assertEqual([device["id"] for device in workspace.devices()], ["esp32-ct-a1b2c3"])
            with self.assertRaises(UserError) as caught:
                workspace.create("esp32-ct-a1b2c3")
            self.assertEqual(caught.exception.status, 409)
            (folder / "wizard.json").write_text("{")
            self.assertEqual(workspace.devices(), [])
            with self.assertRaises(UserError):
                workspace.load("../devices")


class StartState(unittest.TestCase):
    def test_log_line(self):
        line = '[12:00:00][I][flexplus:656]: -> esp32-ct-a1b2c3/ems/state {"v":1,"reduced":false,"reason":"no_rules","ts":null}'
        self.assertTrue(esp32_ct.start_state(line, "esp32-ct-a1b2c3"))
        self.assertFalse(esp32_ct.start_state(line, "another"))
        self.assertFalse(esp32_ct.start_state(line.replace("->", "-x"), "esp32-ct-a1b2c3"))


if __name__ == "__main__":
    unittest.main()
