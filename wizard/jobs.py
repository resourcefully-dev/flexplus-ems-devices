"""Runs the commands the wizard needs, and keeps the output of the long ones for the page to poll.

Short commands go through Runner.run(). Long ones (esphome, mosquitto) are jobs: JobManager
starts them in a thread of their own, and stops every one when the wizard exits. No output is
written to disk, and secrets are taken out of it before it is kept. A step of a job is a command,
or a function of the wizard itself that runs as a Task.
"""

import itertools
import os
import re
import shutil
import signal
import socket
import subprocess
import threading

# Homebrew puts mosquitto in an sbin folder that is often not on the PATH.
EXTRA_PATHS = ("/opt/homebrew/sbin", "/usr/local/sbin", "/usr/sbin")
MAX_LINES = 5000
HIDDEN = "(hidden)"

# esphome conceals secrets with the ANSI codes 8 and 28, and writes the escape character as the
# four characters \033 when its output is not a terminal.
ESC = r"(?:\x1b|\\033)"
CONCEAL_ON = re.compile(ESC + r"\[(?:\d+;)*8m")
CONCEAL_OFF = re.compile(ESC + r"\[(?:\d+;)*(?:28|0)m")
ANSI = re.compile(ESC + r"\[[0-9;?]*[A-Za-z]")


class Concealer:
    """Takes out what esphome conceals, also when it runs over several lines, the known secrets,
    and every other ANSI code."""

    def __init__(self, secrets=()):
        self.hiding = False
        # The longest first: one secret can be part of another. Very short ones would hide half
        # of the log, and no Wi-Fi password is that short.
        self.secrets = sorted({s for s in secrets if len(s) >= 6}, key=len, reverse=True)

    def clean(self, line):
        out, rest = [], line
        while rest:
            if self.hiding:
                end = CONCEAL_OFF.search(rest)
                if not end:
                    rest = ""
                    break
                rest, self.hiding = rest[end.end():], False
            else:
                start = CONCEAL_ON.search(rest)
                if not start:
                    out.append(rest)
                    break
                out += [rest[: start.start()], HIDDEN]
                rest, self.hiding = rest[start.end():], True
        text = ANSI.sub("", "".join(out))
        for secret in self.secrets:
            text = text.replace(secret, HIDDEN)
        return text


class Runner:
    """The commands on this computer. demo.DemoRunner answers in its place with --demo."""

    demo = False

    def which(self, name):
        found = shutil.which(name)
        for folder in EXTRA_PATHS:
            if not found:
                found = shutil.which(name, path=folder)
        return found

    def run(self, command, data=None, timeout=30, umask=-1):
        """Run a short command. Returns its exit code and its output, errors included."""
        command = [self.which(command[0]) or command[0]] + [str(part) for part in command[1:]]
        options = {"umask": umask} if umask >= 0 else {}
        try:
            result = subprocess.run(
                command,
                input=data or b"",
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                timeout=timeout,
                **options,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            return 127, str(error)
        return result.returncode, result.stdout.decode("utf-8", "replace")

    def popen(self, command, cwd=None):
        """Start a long command, with its output as lines of text."""
        command = [self.which(command[0]) or command[0]] + [str(part) for part in command[1:]]
        return subprocess.Popen(
            command,
            cwd=cwd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            encoding="utf-8",
            errors="replace",
            env=dict(os.environ, PYTHONUNBUFFERED="1"),
            start_new_session=True,  # so stopping it stops the compilers it started as well
        )

    def shelly(self, host, password=None):
        """The Shelly at this address, to ask and to set."""
        import shelly
        return shelly.Client(host, password)

    def port_answers(self, port):
        """Whether something on this computer accepts connections on the TCP port."""
        try:
            socket.create_connection(("127.0.0.1", port), timeout=1).close()
            return True
        except OSError:
            return False


class Failure(Exception):
    """A task that cannot go on, in words for its log."""


class Task:
    """Stands in for subprocess.Popen: script(task) yields the lines of its output, and raises a
    Failure to end as failed."""

    def __init__(self, script, code=0):
        self.stopping, self.ended, self.returncode = threading.Event(), threading.Event(), None
        self.stdout = self._lines(script, code)

    def _lines(self, script, code):
        try:
            for line in script(self):
                yield line + "\n"
        except Failure as failure:
            code = 1
            yield f"{failure}\n"
        self.returncode = -15 if self.stopping.is_set() else code
        self.ended.set()

    def pause(self, seconds):
        """Wait. Returns whether the task has to stop."""
        return self.stopping.wait(seconds)

    def stop(self):
        self.stopping.set()

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        if not self.ended.wait(timeout):
            raise subprocess.TimeoutExpired("task", timeout)
        return self.returncode


def stop_process(process):
    """Ask the process and everything it started to stop, and insist after three seconds."""
    for name, wait in (("SIGTERM", 3), ("SIGKILL", 3)):
        if process.poll() is not None:
            return
        if hasattr(process, "stop"):  # a task
            process.stop()
        else:
            try:
                os.killpg(process.pid, getattr(signal, name))
            except (ProcessLookupError, PermissionError):
                pass
        try:
            process.wait(timeout=wait)
        except subprocess.TimeoutExpired:
            continue


class Job:
    """One or more commands after each other. The first that fails ends the job."""

    def __init__(self, number, name, steps, runner, cwd=None, secrets=(), on_line=None, on_end=None):
        self.id, self.name = str(number), name
        self.steps, self.runner, self.cwd, self.secrets = steps, runner, cwd, secrets
        self.on_line, self.on_end = on_line, on_end
        self.state, self.step, self.code = "running", "", None  # state: running, ok, failed, stopped
        self.lines, self.dropped = [], 0
        self.lock, self.process, self.wanted = threading.Lock(), None, None
        self.thread = threading.Thread(target=self._work, name=f"job {number} {name}", daemon=True)

    def _add(self, line):
        with self.lock:
            self.lines.append(line)
            if len(self.lines) > MAX_LINES:
                drop = len(self.lines) - MAX_LINES
                del self.lines[:drop]
                self.dropped += drop

    def _work(self):
        state = "ok"
        try:
            for title, command in self.steps:
                with self.lock:
                    if self.wanted:
                        break
                    self.step = title
                    self.process = Task(command) if callable(command) else self.runner.popen(command, cwd=self.cwd)
                if not callable(command):
                    self._add("$ " + " ".join(str(part) for part in command))
                concealer = Concealer(self.secrets)
                for raw in self.process.stdout:
                    line = concealer.clean(raw.rstrip("\r\n"))
                    self._add(line)
                    if self.on_line:
                        self.on_line(self, line)
                self.code = self.process.wait()
                self.process.stdout.close()
                if self.code != 0:
                    state = "failed"
                    break
        except OSError as error:
            self._add(f"error: {error}")
            state = "failed"
        except Exception as error:  # a mistake here must not leave a job running for ever
            self._add(f"error in the wizard: {error!r}")
            if self.process:
                stop_process(self.process)
            state = "failed"
        state = self.wanted or state
        try:
            if self.on_end:
                self.on_end(self, state)
        finally:
            self.state = state

    def finish(self, state="stopped"):
        """End the job now, with this state. Safe to call from on_line and more than once."""
        with self.lock:
            if self.state != "running" or self.wanted:
                return
            self.wanted = state
            process = self.process
        if process:
            threading.Thread(target=stop_process, args=(process,), daemon=True).start()

    def output(self, since=0):
        """The lines from number `since` on, as the page polls them."""
        with self.lock:
            start = max(since - self.dropped, 0)
            lines = self.lines[start:]
            return {
                "id": self.id,
                "name": self.name,
                "state": self.state,
                "step": self.step,
                "code": self.code,
                "lines": lines,
                "next": self.dropped + len(self.lines),
            }


class JobManager:
    def __init__(self, runner):
        self.runner, self.jobs, self.numbers = runner, {}, itertools.count(1)
        self.lock, self.closed = threading.Lock(), False

    def start(self, name, steps, **options):
        with self.lock:
            if self.closed:
                raise RuntimeError("the wizard is stopping")
            job = Job(next(self.numbers), name, steps, self.runner, **options)
            self.jobs[job.id] = job
        job.thread.start()
        return job

    def get(self, job_id):
        return self.jobs.get(job_id)

    def stop_all(self):
        """Stop every job and wait until its process is gone."""
        with self.lock:
            self.closed = True
            jobs = list(self.jobs.values())
        for job in jobs:
            job.finish()
        for job in jobs:
            job.thread.join(timeout=8)
