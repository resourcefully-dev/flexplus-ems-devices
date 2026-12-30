import base64
import json
import shutil
import stat
import tempfile
import unittest
from pathlib import Path

import common  # noqa: F401
import bundle
from demo import as_sent, demo_bundle, zipped
from jobs import Runner
from workspace import UserError

ID = "esp32-ct-a1b2c3"


@unittest.skipUnless(shutil.which("openssl"), "openssl is not installed")
class Bundle(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.generated = demo_bundle(ID)  # with a key of its own, as when FLEX+ generates it

    def setUp(self):
        self.runner, self.folder = Runner(), Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.folder)

    def save(self, sent):
        return bundle.save(self.runner, self.folder, ID, sent)

    def refused(self, sent, words):
        before = {file.name: file.read_bytes() for file in self.folder.glob("bundle/*")}
        with self.assertRaises(UserError) as caught:
            self.save(sent)
        self.assertIn(words, str(caught.exception))
        self.assertEqual({file.name: file.read_bytes() for file in self.folder.glob("bundle/*")}, before)

    def test_request_then_zip(self):
        csr = bundle.make_request(self.runner, self.folder, ID)
        self.assertIn("BEGIN CERTIFICATE REQUEST", csr)
        key = self.folder / "bundle" / "private-key.pem"
        self.assertEqual(stat.S_IMODE(key.stat().st_mode), 0o600)
        _, subject = self.runner.run(["openssl", "req", "-noout", "-subject"], data=csr.encode())
        self.assertIn(ID, subject)
        self.assertEqual(bundle.make_request(self.runner, self.folder, ID), csr, "the key is kept")
        before = key.read_text()
        identity = self.save(as_sent({"b.zip": zipped(demo_bundle(ID, csr))}))
        self.assertEqual(identity["thing_name"], ID)
        self.assertEqual(key.read_text().strip(), before.strip())
        self.refused(as_sent(demo_bundle(ID, csr, "key")), "another private key")
        self.assertNotEqual(bundle.make_request(self.runner, self.folder, ID, again=True), csr)

    def test_a_new_identity_for_the_same_device(self):
        """The identity was revoked in FLEX+ and issued again: another certificate, the same device id."""
        csr = bundle.make_request(self.runner, self.folder, ID)
        first = demo_bundle(ID, csr)
        self.save(as_sent(first))
        place = self.folder / "bundle"
        key = (place / "private-key.pem").read_text()
        again = demo_bundle(ID, csr)  # signed for the same request
        self.assertNotEqual(again["certificate.pem"], first["certificate.pem"])
        self.assertEqual(self.save(as_sent({"b.zip": zipped(again)}))["thing_name"], ID)
        self.assertEqual((place / "certificate.pem").read_bytes(), again["certificate.pem"])
        self.assertEqual((place / "private-key.pem").read_text(), key, "the key on this computer is still the device's")
        # The key was lost with it: FLEX+ generates one, and it replaces what was here.
        fresh = demo_bundle(ID)
        self.save(as_sent(fresh))
        self.assertEqual((place / "certificate.pem").read_bytes(), fresh["certificate.pem"])
        self.assertEqual((place / "private-key.pem").read_text().strip(), fresh["private-key.pem"].decode().strip())

    def test_the_demo_bundle_is_laid_out_as_flexplus_does(self):
        thing = json.loads(self.generated["thing.json"])
        self.assertEqual(sorted(thing), ["certificate_id", "endpoint", "environment", "thing_name", "topics"])
        self.assertEqual(thing["topics"], {"telemetry": f"{ID}/ems/telemetry", "state": f"{ID}/ems/state",
                                           "command": f"{ID}/ems/cmd", "info": f"{ID}/ems/info"})

    def test_key_from_flexplus_after_a_request(self):
        """The person made a request here, then chose Generate a key in FLEX+ after all."""
        csr = bundle.make_request(self.runner, self.folder, ID)
        files = demo_bundle(ID, csr, "flexplus")
        self.save(as_sent(files))
        place = self.folder / "bundle"
        self.assertEqual((place / "private-key.pem").read_text().strip(), files["private-key.pem"].decode().strip())
        self.assertFalse((place / "device.csr").exists(), "the request was for a key the board no longer has")

    def test_separate_files_with_their_key(self):
        self.save(as_sent(self.generated))
        for file in (self.folder / "bundle").iterdir():
            self.assertEqual(stat.S_IMODE(file.stat().st_mode), 0o600, file.name)
        with self.assertRaises(UserError) as caught:  # FLEX+ cannot give this key again
            bundle.make_request(self.runner, self.folder, ID)
        self.assertEqual(caught.exception.fields, {"key": "exists"})
        bundle.write_identity(self.folder, ID)
        secrets = (self.folder / "secrets.yaml").read_text()
        for entry in ("flexplus_endpoint", "flexplus_root_ca", "flexplus_certificate", "flexplus_private_key"):
            self.assertIn(entry + ":", secrets)

    def test_refuses(self):
        good = self.generated
        self.refused(as_sent(demo_bundle(ID, kind="name")), "is for esp32-ct-another")
        self.refused(as_sent({name: data for name, data in good.items() if name != "private-key.pem"}), "private-key.pem is missing")
        self.refused(as_sent({name: data for name, data in good.items() if name != "thing.json"}), "thing.json")
        self.refused(as_sent({**good, "certificate.pem": b"hello"}), "does not hold a certificate")
        self.refused(as_sent({**good, "private-key.pem": good["certificate.pem"]}), "does not hold a private key")
        self.refused(as_sent({**good, "private-key.pem": good["private-key.pem"].replace(b"PRIVATE", b"ENCRYPTED PRIVATE")}), "has a password")
        self.refused(as_sent({**good, "certificate.pem": good["certificate.pem"][:200] + b"\n-----END CERTIFICATE-----\n"}), "cannot read certificate.pem")
        self.refused(as_sent({**good, "thing.json": b"[]"}), "not a JSON object")
        for endpoint in ("", "-h evil", "a b", "x/y", None):
            thing = json.dumps({"thing_name": ID, "endpoint": endpoint}).encode()
            self.refused(as_sent({**good, "thing.json": thing}), "no endpoint")
        self.refused([{"name": "certificate.pem", "data": "***"}], "did not arrive whole")
        self.refused([], "Choose the ZIP")
        self.refused(as_sent({"holiday.jpg": b"x"}), "None of these")


class Zip(unittest.TestCase):
    def test_only_the_four_names(self):
        found = bundle.unpack(as_sent({"b.zip": zipped({
            "bundle/certificate.pem": b"c", "thing.json": b"{}", "../private-key.pem": b"evil", "/AmazonRootCA1.pem": b"evil",
            "a/b/private-key.pem": b"evil", "..\\private-key.pem": b"evil", "__MACOSX/private-key.pem": b"x", "notes.txt": b"n"})}))
        self.assertEqual(found, {"certificate.pem": "c", "thing.json": "{}"})

    def test_limits(self):
        for data, words in (
            (zipped({"certificate.pem": b"0" * 50_000_000}), "far too large"),
            (zipped({"certificate.pem": b"1", "x/certificate.pem": b"2"}), "two files named"),
            (zipped({"certificate.pem": b"1"})[:30], "cannot be read"),
            (zipped({"certificate.pem": b"\xff\xfe"}), "not a text file"),
            (b"PK\x03\x04" + b"0" * bundle.ZIP_LIMIT, "far too large"),
        ):
            with self.assertRaises(UserError) as caught:
                bundle.unpack([{"name": "b.zip", "data": base64.b64encode(data).decode()}])
            self.assertIn(words, str(caught.exception))


class TryResult(unittest.TestCase):
    def test_results(self):
        sent = "Client x sending CONNECT"
        self.assertEqual(bundle.try_result([sent, "Client x received CONNACK (0)", "Subscribed (mid: 1): 1"])[0], True)
        self.assertEqual(bundle.try_result([sent, "Client x received CONNACK (0)", "Subscribed (mid: 1): 128"])[0], False)
        self.assertEqual(bundle.try_result([sent, "Client x received CONNACK (5)"])[0], False)
        self.assertIn("Issue identity", bundle.try_result([sent, "Client x received CONNACK (5)"])[1])
        self.assertIsNone(bundle.try_result([sent, "Client x received CONNACK (0)"])[0])
        for output, words in ((["Error: Connection refused"], "No connection"),
                              ([sent, "Error: The connection was lost"], "not active"),
                              (["OpenSSL Error[0]: certificate verify failed"], "same bundle")):
            self.assertIsNone(bundle.try_result(output)[0])
            self.assertIn(words, bundle.try_result(output)[1])


if __name__ == "__main__":
    unittest.main()
