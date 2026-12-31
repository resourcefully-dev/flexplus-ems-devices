"""Tests of tools/firmware_manifest.py, each on a small git repository of its own."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import firmware_manifest  # noqa: E402

FIRMWARES = [{
    "source": "fw/profile.h",
    "model": r'^static const char \*const MODEL = "([^"]*)";$',
    "fw": r'^static const char \*const FIRMWARE_VERSION = "([^"]*)";$',
    "files": ["fw/*.h", "fw/packages"],
}]


SCRIPTS = [
    {"name": "flexplus-meter", "source": "meter.js", "fw": firmware_manifest.SCRIPT_VERSION,
     "unless_without": "SCRIPT_VERSION", "files": ["meter.js"]},
    {"name": "flexplus-watchdog", "source": "watchdog.js", "fw": firmware_manifest.SCRIPT_VERSION,
     "unless_without": "SCRIPT_VERSION", "files": ["watchdog.js"]},
]


class Repository:
    def __init__(self, folder):
        self.folder = Path(folder)
        self.clock = 1796634000  # 2026-12-07 in UTC, and a day more with every commit
        self.git("init", "-q", "-b", "main")
        (self.folder / "fw" / "packages").mkdir(parents=True)

    def git(self, *arguments):
        date = f"{self.clock} +0000"
        subprocess.run(["git", "-C", str(self.folder), "-c", "user.name=Test", "-c", "user.email=test@example.com",
                        "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false", *arguments], check=True, capture_output=True,
                       env={**os.environ, "GIT_AUTHOR_DATE": date, "GIT_COMMITTER_DATE": date})

    def write(self, path, text):
        (self.folder / path).write_text(text, encoding="utf-8")

    def source(self, fw, model="acme-ct", extra=""):
        self.write("fw/profile.h", f'static const char *const MODEL = "{model}";\n'
                                   f'static const char *const FIRMWARE_VERSION = "{fw}";\n{extra}')

    def commit(self, tag=None):
        self.clock += 86400
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", "change")
        if tag:
            self.git("tag", tag)


class FirmwareManifestTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.repository = Repository(folder.name)
        self.folder = self.repository.folder

    def build(self, scripts=None):
        return firmware_manifest.build(self.folder, FIRMWARES, scripts or [])

    def check(self, **options):
        return firmware_manifest.check(self.folder, FIRMWARES, main="main", **{"scripts": [], **options})

    def refused(self, words, **options):
        with self.assertRaises(firmware_manifest.Problem) as raised:
            self.check(**options)
        self.assertIn(words, str(raised.exception))

    def test_no_release_gives_no_entry(self):
        self.repository.source("1.0.0")
        self.repository.commit()
        self.assertEqual(self.build(), {"v": 1, "models": {}, "scripts": {}})
        self.check()

    def test_the_manifest_holds_the_highest_release_and_its_date(self):
        self.repository.source("1.9.0")
        self.repository.commit("acme-ct-v1.9.0")
        self.repository.source("1.10.0")
        self.repository.commit("acme-ct-v1.10.0")
        self.repository.commit("docs-v3")  # not a release of any model
        self.assertEqual(self.build(), {"v": 1, "models": {"acme-ct": {"fw": "1.10.0", "released": "2026-12-09"}}, "scripts": {}})
        self.check(tag="acme-ct-v1.10.0")

    def test_a_commit_after_the_release_does_not_change_the_manifest(self):
        self.repository.source("1.0.0")
        self.repository.commit("acme-ct-v1.0.0")
        before = self.build()
        self.repository.source("1.1.0", extra="// more\n")
        self.repository.commit()
        self.assertEqual(self.build(), before)
        self.check()

    def test_a_tag_that_differs_from_the_firmware_is_refused(self):
        self.repository.source("1.0.0")
        self.repository.commit("acme-ct-v1.0.1")
        self.refused("have to be the same")
        with self.assertRaises(firmware_manifest.Problem):
            self.build()

    def test_a_tag_with_a_suffix_is_refused(self):
        self.repository.source("1.0.0")
        self.repository.commit("acme-ct-v1.0.0-rc1")
        self.refused("without a suffix")

    def test_a_version_that_is_not_three_numbers_is_refused(self):
        for fw in ("1.0", "1.0.0-beta", "01.0.0", "2026.12.31.1", "1.0.0+abc", ""):
            self.repository.source(fw)
            self.refused("not MAJOR.MINOR.PATCH")

    def test_changed_firmware_with_the_released_version_is_refused(self):
        self.repository.source("1.0.0")
        self.repository.commit("acme-ct-v1.0.0")
        self.repository.write("README.md", "not firmware\n")
        self.repository.commit()
        self.check()
        self.repository.write("fw/packages/board.yaml", "esp32:\n")
        self.repository.commit()
        self.refused("Raise the version")
        self.repository.source("1.0.1")
        self.check()

    def test_a_version_below_the_release_is_refused(self):
        self.repository.source("1.1.0")
        self.repository.commit("acme-ct-v1.1.0")
        self.repository.source("1.0.9")
        self.refused("lower than the release")

    def test_a_release_is_tagged_on_main(self):
        self.repository.source("1.0.0")
        self.repository.commit()
        self.repository.git("checkout", "-q", "-b", "side")
        self.repository.source("1.1.0")
        self.repository.commit("acme-ct-v1.1.0")
        self.refused("not on main", tag="acme-ct-v1.1.0")
        self.refused("not a release", tag="other-v1.1.0")

    def test_a_script_is_released_by_its_tag_too(self):
        self.repository.source("1.0.0")
        self.repository.write("meter.js", '// the meter\nlet SCRIPT_VERSION = "1.4.0";\nlet KEY = "x";\n')
        self.repository.write("watchdog.js", "// no version line yet\n")
        self.repository.commit()
        self.assertEqual(self.build(SCRIPTS)["scripts"], {})
        self.check(scripts=SCRIPTS)
        self.repository.commit("flexplus-meter-v1.4.0")
        self.assertEqual(self.build(SCRIPTS), {"v": 1, "models": {}, "scripts": {"flexplus-meter": {"version": "1.4.0", "released": "2026-12-09"}}})
        self.check(scripts=SCRIPTS, tag="flexplus-meter-v1.4.0")
        self.repository.write("meter.js", 'let SCRIPT_VERSION = "1.4.0";\nlet KEY = "y";\n')
        self.refused("Raise the version", scripts=SCRIPTS)
        self.repository.write("meter.js", 'let SCRIPT_VERSION = "1.5.0";\nlet KEY = "y";\n')
        self.check(scripts=SCRIPTS)
        self.assertEqual(self.build(SCRIPTS)["scripts"]["flexplus-meter"]["version"], "1.4.0")

    def test_a_script_tag_that_differs_from_the_script_is_refused(self):
        self.repository.source("1.0.0")
        self.repository.write("meter.js", "// no version line yet\n")
        self.repository.write("watchdog.js", "// no version line yet\n")
        self.repository.commit("flexplus-meter-v1.0.0")
        self.repository.write("meter.js", 'let SCRIPT_VERSION = "1.0.0";\n')
        self.refused("has no version", scripts=SCRIPTS)

    def test_a_script_version_in_another_form_is_refused(self):
        self.repository.source("1.0.0")
        self.repository.write("watchdog.js", "// no version line yet\n")
        for line in ('let SCRIPT_VERSION = "1.4";', 'const SCRIPT_VERSION = "1.4.0";', "let SCRIPT_VERSION = '1.4.0';",
                     'let SCRIPT_VERSION = "1.4.0";\nlet SCRIPT_VERSION = "1.4.1";'):
            self.repository.write("meter.js", line + "\n")
            with self.assertRaises(firmware_manifest.Problem, msg=line):
                self.check(scripts=SCRIPTS)

    def test_this_repository(self):
        """The firmwares listed in the tool are there, and each has a model and a version."""
        root = Path(__file__).resolve().parent.parent.parent
        found = firmware_manifest.current(root, firmware_manifest.FIRMWARES)
        self.assertEqual([model for _, model, _ in found], ["esp32-ct"])
        firmware_manifest.current(root, firmware_manifest.SCRIPTS)


if __name__ == "__main__":
    unittest.main()
