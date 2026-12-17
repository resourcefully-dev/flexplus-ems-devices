import sys
import time
import unittest

import common  # noqa: F401
from jobs import HIDDEN, Concealer, JobManager, Runner


class Conceal(unittest.TestCase):
    def test_both_spellings(self):
        for escape in ("\x1b", "\\033"):
            line = f"password: {escape}[8mvery secret{escape}[28m # x {escape}[32mgreen{escape}[0m"
            self.assertEqual(Concealer().clean(line), f"password: {HIDDEN} # x green")

    def test_over_several_lines(self):
        concealer = Concealer()
        lines = [concealer.clean(line) for line in ("key: \\033[8mline one", "line two", "line three\\033[28m after")]
        self.assertEqual(lines, [f"key: {HIDDEN}", "", " after"])

    def test_known_secrets(self):
        concealer = Concealer(["password", "password-longer", "abc"])
        self.assertEqual(concealer.clean("x password-longer abc password"), f"x {HIDDEN} abc {HIDDEN}")


class Jobs(unittest.TestCase):
    def setUp(self):
        self.jobs = JobManager(Runner())
        self.addCleanup(self.jobs.stop_all)

    def python(self, code):
        return [sys.executable, "-c", code]

    def wait(self, job):
        job.thread.join(timeout=15)
        return job.output()

    def test_steps_and_polling(self):
        job = self.jobs.start("two", [("one", self.python("print('a'); print('b')")), ("two", self.python("print('c')"))])
        output = self.wait(job)
        self.assertEqual((output["state"], output["step"]), ("ok", "two"))
        self.assertEqual([line for line in output["lines"] if not line.startswith("$")], ["a", "b", "c"])
        self.assertEqual(job.output(output["next"])["lines"], [])
        self.assertEqual(job.output(output["next"] - 1)["lines"], ["c"])

    def test_failure_ends_the_job(self):
        ended = []
        job = self.jobs.start("bad", [("one", self.python("raise SystemExit(3)")), ("two", self.python("print('no')"))],
                              on_end=lambda _, state: ended.append(state))
        output = self.wait(job)
        self.assertEqual((output["state"], output["code"], output["step"]), ("failed", 3, "one"))
        self.assertEqual(ended, ["failed"])

    def test_missing_command(self):
        self.assertEqual(self.wait(self.jobs.start("none", [("x", ["no-such-command"])]))["state"], "failed")

    def test_finish_from_a_line(self):
        job = self.jobs.start("log", [("log", self.python("import time; print('ready', flush=True); time.sleep(60)"))],
                              on_line=lambda job, line: line == "ready" and job.finish("ok"))
        self.assertEqual(self.wait(job)["state"], "ok")

    def test_stop_all_stops_grandchildren(self):
        code = ("import subprocess, sys, time; p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); "
                "print(p.pid, flush=True); time.sleep(60)")
        job = self.jobs.start("tree", [("tree", self.python(code))])
        while len(job.output()["lines"]) < 2:
            time.sleep(0.05)
        child = int(job.output()["lines"][1])
        self.jobs.stop_all()
        self.assertEqual(job.state, "stopped")
        time.sleep(0.2)
        code, output = Runner().run(["ps", "-o", "stat=", "-p", child])
        self.assertTrue(code != 0 or output.strip().startswith("Z"), output)
        with self.assertRaises(RuntimeError):
            self.jobs.start("late", [("x", self.python(""))])


if __name__ == "__main__":
    unittest.main()
