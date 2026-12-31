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
# A board with channels, as the spec's worked example has it.
INFO = {"v": 1, "ts": 1796637730, "model": "esp32-ct", "fw": "2.0.0", "name_c1": "Heat pump", "name_c2": "Car charger"}
CHANNELS = {"v": 1, "ts": 1796637900, "energy_import_wh_c1": 12.3, "energy_export_wh_c1": 0, "power_w_c1": 1840,
            "energy_import_wh_c2": 4.5, "energy_export_wh_c2": 0, "power_w_c2": None}
CHANNEL_LIVE = {"v": 1, "ts": 1796637901, "power_w_c1": 1840, "current_a_c1": 8}


def problems(kind, payload, qos=None, retain=None, topic=None, declared=None):
    want = broker.TOPICS.get(kind, (1, False))
    return broker.check_message(ID, topic or f"{ID}/ems/{kind}", want[0] if qos is None else qos,
                                want[1] if retain is None else retain, payload if isinstance(payload, str) else json.dumps(payload),
                                declared=declared)


class Messages(unittest.TestCase):
    def test_right(self):
        for kind, payload in (("telemetry", TELEMETRY), ("telemetry", FIRST), ("state", STATE), ("live", LIVE),
                              ("state", STATE.replace("1796633862", "null"))):
            self.assertEqual(problems(kind, payload), [], payload)

    def test_what_an_update_says_is_right(self):
        for reason in ("update", "bad_update", "busy", "updated", "update_failed"):
            self.assertEqual(problems("state", STATE.replace("no_rules", reason)), [], reason)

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

    def test_info(self):
        for right in (INFO, {**INFO, "ts": None}, {"v": 1, "ts": 1}, {**INFO, "name_c1": "é" * 32},
                      {"v": 1, "ts": 1, **{f"name_c{n}": "x" for n in range(16)}}):
            self.assertEqual(problems("info", right), [], right)
        self.assertEqual(len(problems("info", INFO, retain=True)), 1, "FLEX+ allows a retained message on the state topic only")
        for wrong in ({**INFO, "serial": "1"}, {**INFO, "name_l1": "Phase"}, {**INFO, "name_C1": "Upper"}, {**INFO, "name_toolongkey": "x"},
                      {**INFO, "name_1c": "x"}, {**INFO, "name_c1": "a\tb"}, {**INFO, "name_c1": ""}, {**INFO, "name_c1": "x" * 33},
                      {**INFO, "fw": "x" * 33}, {**INFO, "model": "a\x7fb"}, {**INFO, "model": 5}, {**INFO, "ts": "now"},
                      {"v": 1, "ts": 1, **{f"name_c{n}": "x" for n in range(17)}}):
            self.assertEqual(len(problems("info", wrong)), 1, wrong)

    def test_channels(self):
        declared = ["c1", "c2"]
        self.assertEqual(problems("telemetry", CHANNELS, declared=declared), [])
        self.assertEqual(problems("live", CHANNEL_LIVE), [])
        only_c1 = {key: value for key, value in CHANNELS.items() if not key.endswith("_c2")}
        self.assertEqual(problems("telemetry", only_c1, declared=declared), [], "a channel that could not be read is left out")
        for wrong, words in (
            ({**CHANNELS, "power_w": 1840}, "beside channel keys"),             # a total
            ({**CHANNELS, "energy_import_wh": 1, "energy_export_wh": 0, "power_w": 1}, "beside channel keys"),
            ({**CHANNELS, "power_w_l1": 1840}, "beside channel keys"),          # a phase
            ({**CHANNELS, "voltage_v_c1": 230}, "beside channel keys"),         # not a report's key
            ({**CHANNELS, "power_w_C3": 1}, "beside channel keys"),             # no channel key at all
            ({key: value for key, value in CHANNELS.items() if key != "energy_export_wh_c2"}, "has to be a number"),
            ({**CHANNELS, "energy_import_wh_c1": None}, "has to be a number"),  # a counter is never null
        ):
            found = problems("telemetry", wrong, declared=declared)
            self.assertEqual(len(found), 1, wrong)
            self.assertIn(words, found[0])
        self.assertIn("does not declare", problems("telemetry", CHANNELS, declared=["c1"])[0])
        self.assertIn("no info message", problems("telemetry", CHANNELS)[0])
        self.assertEqual(len(problems("live", {**CHANNEL_LIVE, "power_w": 1840})), 1)
        self.assertEqual(len(problems("live", {**CHANNEL_LIVE, "current_a_l1": 8})), 1)
        self.assertEqual(len(problems("live", {"v": 1, "ts": 1, "power_w_c1": None})), 1)

    def test_unknown_keys_in_a_report(self):
        report = json.loads(TELEMETRY)
        for wrong in ({**report, "voltage_v": 230}, {**report, "soc_pct": 50}, {**report, "power_w_C1": 1},
                      {key: value for key, value in report.items() if key != "energy_export_wh_l1"}):
            self.assertEqual(len(problems("telemetry", wrong)), 1, wrong)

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

    def test_a_board_with_channels_has_to_say_so(self):
        self.local.wants_info = True
        self.say("telemetry", CHANNELS)
        self.assertIn("no info message", self.local.messages[-1]["problems"][0])
        self.say("info", {**INFO, "name_l1": "Phase"})
        self.assertFalse(self.local.result()["info"]["heard"], "an info FLEX+ rejects declares nothing")
        self.say("info", {key: value for key, value in INFO.items() if key != "name_c2"})
        self.say("telemetry", CHANNELS)
        self.assertIn("does not declare", self.local.messages[-1]["problems"][0])
        self.say("info", INFO)  # the newest one counts
        before = self.local.result()["problems"]
        self.local.ask("interval")
        self.answer("config")
        self.say("telemetry", {**CHANNELS, "power_w_c1": None})
        self.say("telemetry", CHANNELS)
        self.local.ask("live")
        self.say("live", CHANNEL_LIVE)
        result = self.local.result()
        self.assertEqual((result["problems"], result["reports"], result["power"]), (before, 2, True))
        self.assertEqual(result["info"], {"wanted": True, "heard": True, "after_interval": False})
        self.assertEqual(self.passed, [], "the info before the interval is the one FLEX+ may have dropped")
        self.say("info", INFO)
        self.assertEqual(self.passed, [ID])
        self.assertTrue(self.local.result()["info"]["after_interval"])
        self.local.ask("interval")  # and again after every answer
        self.answer("config")
        self.assertFalse(self.local.result()["passed"])

    def test_a_missing_info_is_late(self):
        self.local.wants_info = True
        with mock.patch("broker.time.monotonic") as clock:
            clock.return_value = 1000
            self.local.ask("interval")
            self.answer("config")
            clock.return_value += broker.ANSWER_SECONDS + 1
            self.assertIn("info", self.local.result()["late"])
            self.say("info", INFO)
            self.assertNotIn("info", self.local.result()["late"])
        self.local.wants_info = False  # a meter without channels need not send one
        self.local.ask("interval")
        self.answer("config")
        self.assertNotIn("info", self.local.result()["late"])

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
