import json
import unittest
from unittest import mock

import common  # noqa: F401
import broker
from jobs import JobManager, Runner
from workspace import UserError

ID = "esp32-ct-a1b2c3"
# As flexplus_profile.h sends them, from its host test and the spec.
TELEMETRY = ('{"v":1,"ts":1796634000,"energy_import_wh":12.346,"energy_export_wh":0,"power_w":1840,'
             '"energy_import_wh_l1":12.346,"energy_export_wh_l1":0,"power_w_l1":1840}')
FIRST = '{"v":1,"ts":1796633940,"energy_import_wh":0,"energy_export_wh":0,"power_w":null}'
STATE = '{"v":1,"reduced":false,"reason":"no_rules","ts":1796633862}'
LIVE = '{"v":1,"ts":1796634990,"power_w":2990,"power_w_l1":2990,"current_a_l1":13}'


def problems(kind, payload, qos=None, retain=None, topic=None):
    want = broker.TOPICS.get(kind, (1, False))
    return broker.check_message(ID, topic or f"{ID}/ems/{kind}", want[0] if qos is None else qos,
                                want[1] if retain is None else retain, payload)


class Messages(unittest.TestCase):
    def test_right(self):
        for kind, payload in (("telemetry", TELEMETRY), ("telemetry", FIRST), ("state", STATE), ("live", LIVE),
                              ("state", STATE.replace("1796633862", "null"))):
            self.assertEqual(problems(kind, payload), [], payload)

    def test_wrong(self):
        for kind, payload, changes in (
            ("telemetry", TELEMETRY, {"qos": 0}), ("telemetry", TELEMETRY, {"retain": True}), ("state", STATE, {"retain": False}),
            ("live", LIVE, {"qos": 1}), ("telemetry", "hello", {}), ("telemetry", "[]", {}),
            ("telemetry", TELEMETRY.replace('"v":1,', ""), {}), ("telemetry", TELEMETRY.replace('"v":1', '"v":"1"'), {}),
            ("telemetry", TELEMETRY.replace("1796634000", "1796634000.5"), {}), ("telemetry", TELEMETRY.replace("1796634000", "null"), {}),
            ("telemetry", TELEMETRY.replace("12.346", '"12"'), {}), ("state", STATE.replace("no_rules", "tired"), {}),
            ("state", STATE.replace("false", "0"), {}), ("live", LIVE.replace('"power_w":2990', '"power_w":null'), {}),
            ("other", STATE, {}), ("state", STATE, {"topic": "another/ems/state"}),
        ):
            self.assertEqual(len(problems(kind, payload, **changes)), 1, (kind, payload, changes))

    def test_own_topics(self):
        # A Shelly's firmware says under its id whether it is connected. Only such a device may.
        topic = f"{ID}/online"
        self.assertEqual(broker.check_message(ID, topic, 1, True, "true", own=("online",)), [])
        self.assertEqual(len(broker.check_message(ID, topic, 1, True, "true")), 1)
        self.assertEqual(len(broker.check_message(ID, "other/online", 1, True, "true", own=("online",))), 1)

    def test_address(self):
        self.assertEqual(broker.check_address("192.168.1.20"), "192.168.1.20")
        for bad in ("", "localhost", "127.0.0.1", "a b", "1.2.3.4:1883", None, '"x"'):
            with self.assertRaises(UserError):
                broker.check_address(bad)


class FakeRunner(Runner):
    """Keeps what is published, and takes no port."""

    def __init__(self):
        self.sent = []

    def run(self, command, **_):
        self.sent.append(json.loads(command[-1]))
        return 0, ""


class Session(unittest.TestCase):
    def setUp(self):
        self.runner = FakeRunner()
        self.passed = []
        self.local = broker.LocalBroker(self.runner, JobManager(self.runner))
        self.local.running = lambda: True
        self.local.device_id, self.local.on_result = ID, self.passed.append

    def say(self, kind, message):
        qos, retain = broker.TOPICS[kind]
        self.local.receive(f"{ID}/ems/{kind}", qos, retain, message if isinstance(message, str) else json.dumps(message))

    def answer(self, reason, **more):
        self.say("state", {"v": 1, "ts": 1, "reduced": False, "reason": reason, "id": self.runner.sent[-1]["id"], **more})

    def test_passes(self):
        self.say("telemetry", TELEMETRY)  # before the interval is answered it does not count
        self.local.ask("interval")
        self.assertEqual(self.runner.sent[0]["report_interval_seconds"], 60)
        self.answer("config")
        self.say("telemetry", FIRST)
        self.assertEqual((self.local.result()["reports"], self.local.result()["power"]), (1, False))
        self.say("telemetry", TELEMETRY)
        self.assertEqual(self.passed, [])
        self.local.ask("live")
        self.say("live", LIVE)
        self.assertEqual(self.passed, [ID])
        self.assertEqual(self.local.result()["problems"], 0)

    def test_late(self):
        with mock.patch("broker.time.monotonic") as clock:
            clock.return_value = 1000
            self.local.ask("interval")
            self.local.ask("live")
            self.assertEqual(self.local.result()["late"], [])
            clock.return_value += broker.ANSWER_SECONDS + 1
            self.assertEqual(self.local.result()["late"], ["interval", "live"])
            self.say("live", LIVE)
            self.local.ask("interval")
            self.answer("config")
            self.assertEqual(self.local.result()["late"], [])
            clock.return_value += broker.REPORT_SECONDS - 1
            self.say("telemetry", FIRST)
            clock.return_value += broker.REPORT_SECONDS - 1
            self.assertEqual(self.local.result()["late"], [])
            clock.return_value += 2
            self.assertEqual(self.local.result()["late"], ["reports"])
            self.assertTrue(self.local.result()["clock"])
            self.say("telemetry", TELEMETRY)
            self.assertEqual(self.local.result()["late"], [])

    def test_another_answer_does_not_count(self):
        self.local.ask("interval")
        self.say("state", {"v": 1, "ts": 1, "reduced": False, "reason": "config", "id": "from-somewhere-else"})
        self.assertFalse(self.local.result()["interval"])
        self.answer("bad_config")
        self.assertEqual(self.local.result()["answers"], {"interval": "bad_config"})

    def test_reduce_comes_after_a_heartbeat(self):
        self.local.ask("rules")
        self.assertFalse(self.local.rules_held)
        self.answer("rules")
        self.assertTrue(self.local.rules_held)
        self.local.ask("reduce")
        self.assertEqual([command["type"] for command in self.runner.sent], ["rules", "heartbeat", "reduce"])
        self.assertEqual(self.runner.sent[2]["until"] - self.runner.sent[1]["ts"], 60)
        self.answer("reduce", reduced=True)
        self.assertTrue(self.local.result()["reduced"])
        with self.assertRaises(UserError):
            self.local.ask("charge")

    def test_own_commands_are_marked(self):
        self.local.receive(f"{ID}/ems/cmd", 1, False, "{}")
        output = self.local.output()
        self.assertEqual((output["messages"][0]["from"], output["messages"][0]["problems"]), ("wizard", []))
        self.assertFalse(self.local.result()["heard"])


if __name__ == "__main__":
    unittest.main()
