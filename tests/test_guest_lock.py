"""Exercise the setup transaction with a synthetic Debian package database."""

import io
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

GUEST = Path(__file__).resolve().parents[1] / "guest"
SOURCE = (GUEST / "bootstrap.sh").read_text(encoding="utf-8")
SCRIPT = SOURCE.split("<<'DEBIAN_PACKAGES'\n", 1)[1].split("\nDEBIAN_PACKAGES", 1)[0]


class GuestLockTests(unittest.TestCase):
    def setUp(self):
        namespace = {"__name__": "synthetic"}
        exec(SCRIPT, namespace)
        self.loadLock = namespace["loadLock"]
        self.install = namespace["installPackages"]
        self.matchesLock = namespace["matchesLock"]
        self.packages = self.loadLock(GUEST / "debian-lock.txt")
        self.base = "install ok installed\tfile:amd64=1:5.46-5\n"
        self.complete = self.base + "install ok installed\tclang:amd64=1:19.0-63\n"
        self.selection = {"file": ("amd64", "1:5.46-5"), "clang": ("amd64", "1:19.0-63")}
        self.sources = []
        self.requests = []
        self.plan = "Inst clang (1:19.0-63 Debian:13.8/stable [amd64])\n"
        self.previews = [self.plan]
        self.enterContext(redirect_stdout(io.StringIO()))
        self.database = self.enterContext(patch("subprocess.check_output"))
        self.database.side_effect = [self.base, self.complete]
        self.enterContext(patch("subprocess.run", side_effect=self.runApt))

    def runApt(self, command, **options):
        self.requests.append(command)
        self.assertIn("apt-get", command)
        self.assertIn("Dir::Etc::sourceparts=-", command)
        source = next(value for value in command if value.startswith("Dir::Etc::sourcelist="))
        sources = Path(source.partition("=")[2]).read_text(encoding="ascii")
        if "update" in command:
            self.sources.append(sources)
        else:
            self.assertIn("--no-remove", command)
            self.assertEqual(command[command.index("install") + 1 :], ["clang=1:19.0-63"])
        result = ""
        if "--simulate" in command:
            result = self.previews.pop(0)
        if "--no-download" in command:
            self.assertTrue(options["check"])
        return subprocess.CompletedProcess(command, 0, stdout=result)

    def testReferenceIncludesExactBuildToolsAndNoSystemUpgrade(self):
        self.assertEqual(len(self.packages), 411)
        self.assertEqual(self.packages["podman"], ("amd64", "5.4.2+ds1-2+b2"))
        self.assertEqual(self.packages["clang-19"], ("amd64", "1:19.1.7-3+b1"))
        self.assertEqual(self.packages["meson"], ("all", "1.7.0-1"))
        self.assertTrue(
            {"curl", "ca-certificates", "xz-utils", "file", "dosfstools"}.issubset(self.packages)
        )
        self.assertNotIn("linux-image-cloud-amd64", self.packages)
        self.assertNotIn("base-files", self.packages)
        with tempfile.TemporaryDirectory() as folder:
            modified = Path(folder) / "lock.txt"
            modified.write_text("clang:amd64=1:18.0-63\n")
            with self.assertRaisesRegex(SystemExit, "Incorrect Debian package lock"):
                self.loadLock(modified)
        self.assertFalse(self.requests)

    def testStockAndCompletedInstallationsArePreserved(self):
        self.install(self.selection)
        self.assertEqual(len(self.sources), 1)
        self.assertIn("https://deb.debian.org/debian/", self.sources[0])
        self.assertNotIn("check-valid-until=no", self.sources[0])
        self.assertIn("--download-only", self.requests[-2])
        self.assertIn("--no-download", self.requests[-1])
        self.requests.clear()
        self.database.side_effect = [self.complete]
        self.install(self.selection)
        self.assertFalse(self.requests)

    def testOnlyACompletePlanCanReachInstallation(self):
        self.previews = ["Inst unpinned (1.0 Debian:13 [all])\n" + self.plan, self.plan]
        self.install(self.selection)
        self.assertEqual(len(self.sources), 2)
        self.assertIn(
            "https://snapshot.debian.org/archive/debian/20261222T180000Z/", self.sources[1]
        )
        self.assertIn("debian-security/20261222T180000Z/", self.sources[1])
        for source in self.sources:
            self.assertEqual(source.count("signed-by="), 3)
            self.assertNotIn("trusted=yes", source)
            self.assertNotIn("http://", source)
        self.assertEqual(sum("--no-download" in command for command in self.requests), 1)

    def testRefuseWrongVersionBeforeAndAfterInstall(self):
        self.previews = [self.plan.replace("19.0", "18.0"), self.plan + "Remv file [1:5.46-5]\n"]
        with self.assertRaisesRegex(SystemExit, "pinned Debian packages"):
            self.install(self.selection)
        self.assertFalse(any("--download-only" in command for command in self.requests))
        self.previews = [self.plan]
        self.database.side_effect = [self.base, self.base]
        with self.assertRaisesRegex(SystemExit, "Wrong Debian package version for clang"):
            self.install(self.selection)

    def testDebianEpochAndNativeArchitectureAreChecked(self):
        pending = {"clang": ("amd64", "1:19.0-63")}
        upgrade = "Inst clang:amd64 [1:18.0-61] (1:19.0-63 Debian:13.8/stable [amd64])"
        self.assertTrue(self.matchesLock(upgrade, pending))
        self.assertFalse(self.matchesLock(upgrade.replace(":amd64", ":i386"), pending))
        self.assertFalse(self.matchesLock(upgrade + "\n" + upgrade, pending))
        self.assertFalse(self.matchesLock("", pending))
