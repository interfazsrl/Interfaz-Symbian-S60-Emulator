"""Run the actual appliance check against a small synthetic filesystem."""

import hashlib
import io
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import chdir, redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

from studio import guest_check


class GuestCheckTests(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(chdir(folder))
        self.enterContext(patch.dict(os.environ, S60SDK=str(Path(folder) / "sdk")))
        self.enterContext(patch.dict(sys.modules, {"PyQt6": Mock()}))
        self.enterContext(patch("shutil.which", return_value="/tools/fake"))
        self.commands = []
        self.boards = "syborg ngage ngageqd nokia6600 nokia3650 nokia7650 nokia6630 nokian70"
        self.failedCommand = None
        self.enterContext(patch("subprocess.run", side_effect=self.runCommand))
        self.client = Mock()
        self.client.exec_command.side_effect = self.execute
        self.output = Mock()
        self.output.channel.exit_status_ready.return_value = True

    def writeFile(self, name):
        path = Path(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"fixture")

    def compiler(self):
        for name in ("_template_ekern.exe", "efile.exe", "euser_v5.dll", "efsrv.dll"):
            self.writeFile("build/epocroot/epoc32/release/armv5/udeb/" + name)

    def runCommand(self, command, **options):
        self.commands.append(command)
        self.assertIn("timeout", options)
        self.assertTrue(options["check"])
        if self.failedCommand in command:
            raise subprocess.CalledProcessError(125, command)
        response = b""
        if command[-1] == "--version":
            response = b"QEMU emulator version 11.1.3 (local build)"
            if command[0] == "ld.lld":
                response = b"Debian LLD 19.1.7 (compatible with GNU linkers)"
            elif command[0] == "podman":
                response = b"podman version 5.4.2"
        if command[-1] == "help":
            response = "\n".join(name + " board" for name in self.boards.split()).encode()
        return subprocess.CompletedProcess(command, 0, stdout=response)

    def execute(self, command, timeout):
        self.assertLessEqual(timeout, 90)
        if "<<'IFZ_FACTS'" in command:
            return self.executeFacts(command)
        header, script = command.split("<<'IFZ_CHECK'\n")
        flags = header.partition(" - ")[2].split()[:2]
        self.assertIn("timeout -k", header)
        self.assertTrue(script.endswith("\nIFZ_CHECK\n"))
        buffer = io.StringIO()
        status = 0
        with patch.object(sys, "argv", ["-", *flags]), redirect_stdout(buffer):
            try:
                exec(script.removesuffix("\nIFZ_CHECK\n"), {})
            except SystemExit as result:
                status = result.code
        self.output.read.return_value = buffer.getvalue().encode()
        self.output.channel.recv_exit_status.return_value = status
        return Mock(), self.output, Mock()

    def executeFacts(self, command):
        header, script = command.split("<<'IFZ_FACTS'\n")
        self.assertIn("cd engine && timeout -k", header)
        self.assertTrue(script.endswith("\nIFZ_FACTS\n"))
        originalOpen = Path.open

        def openFixture(path, *args, **options):
            if path == Path("/etc/debian_version"):
                return io.StringIO("13.2\n")
            return originalOpen(path, *args, **options)

        buffer = io.StringIO()
        with (
            patch.object(Path, "open", openFixture),
            patch.object(os, "uname", create=True) as uname,
            patch.object(os, "cpu_count", return_value=4),
            patch.object(sys, "version_info", (3, 13, 5)),
            redirect_stdout(buffer),
        ):
            uname.return_value.release = "6.12.38+deb13-cloud-amd64"
            exec(script.removesuffix("\nIFZ_FACTS\n"), {})
        self.output.read.return_value = buffer.getvalue().encode()
        self.output.channel.recv_exit_status.return_value = 0
        return Mock(), self.output, Mock()

    def testFactsReadOnlyVersionsAndThreeExecutableDigests(self):
        binaries = {
            "guestLegacySha256": "build/qemu-ngage/build/qemu-system-arm",
            "guestModernSha256": "build/qemu-modern/install/bin/qemu-system-arm",
            "guestElf2e32Sha256": "build/tools/elf2e32/elf2e32_next",
        }
        expected = {
            "guestOS": "13.2",
            "guestCpus": "4",
            "guestPython": "3.13.5",
            "guestKernel": "6.12.38+deb13-cloud-amd64",
            "guestLegacy": "11.1.3",
            "guestModern": "11.1.3",
            "guestLLVM": "19.1.7",
            "guestPodman": "5.4.2",
            "guestSdk": "PDK",
        }
        for field, filename in binaries.items():
            self.writeFile(filename)
            content = field.encode()
            Path(filename).write_bytes(content)
            expected[field] = hashlib.sha256(content).hexdigest()
        self.writeFile("build/epocroot/epoc32/include/e32base.h")
        self.writeFile("build/epocroot/epoc32/include/variant/Symbian_OS.hrh")
        self.writeFile("cache/pdk4.0a/binaries_armv5_lib.7z.zip")
        self.assertEqual(guest_check.readGuestFacts(self.client), expected)
        self.assertEqual(self.client.exec_command.call_count, 1)
        self.assertEqual(len(self.commands), 4)
        self.assertTrue(all(command[1:] == ["--version"] for command in self.commands))
        self.output.channel.close.assert_called_once()

    def testMissingFactsDoNotHideOlderSdkOrAvailableTools(self):
        self.writeFile("sdk/include/e32base.h")
        self.writeFile("sdk/include/variant/symbian_os_v9.2.hrh")
        self.writeFile("sdk/release/armv5/lib/EUser.dso")
        self.failedCommand = "ld.lld"
        facts = guest_check.readGuestFacts(self.client)
        self.assertEqual(facts["guestSdk"], "FP1")
        self.assertEqual(facts["guestPodman"], "5.4.2")
        self.assertEqual(facts["guestLLVM"], "Unknown")
        self.assertEqual(facts["guestLegacySha256"], "Unknown")
        self.assertEqual(facts["guestModernSha256"], "Unknown")
        self.assertEqual(facts["guestElf2e32Sha256"], "Unknown")

    def testFactsRejectInvalidOrRepeatedFieldsAndUnboundedReplies(self):
        self.client.exec_command.side_effect = None
        self.client.exec_command.return_value = Mock(), self.output, Mock()
        self.output.channel.recv_exit_status.return_value = 0
        self.output.read.return_value = (
            b"extra=13.2\nguestOS=13.2\nguestOS=12.4\nguestLegacySha256=abcd\n"
            b"guestModern=1.2.3\nguestKernel=6.1.4-custom-host\nguestSdk=private\n"
            b"guestLLVM=\xff\n"
        )
        facts = guest_check.readGuestFacts(self.client)
        self.assertNotIn("extra", facts)
        self.assertEqual(facts.pop("guestModern"), "1.2.3")
        self.assertEqual(set(facts.values()), {"Unknown"})
        self.output.read.return_value = b"guestModern=1.2.3\n" + b"x" * 1024
        oversized = guest_check.readGuestFacts(self.client)
        self.assertEqual(set(oversized.values()), {"Unknown"})
        self.client.exec_command.side_effect = TimeoutError
        self.assertEqual(guest_check.readGuestFacts(self.client), oversized)

    def testSlowProbeKeepsOnlyCompleteFacts(self):
        self.client.exec_command.side_effect = None
        self.client.exec_command.return_value = Mock(), self.output, Mock()
        self.output.channel.recv_exit_status.return_value = 124
        self.output.read.return_value = b"guestOS=13.2\nguestKernel=6.12.3"
        facts = guest_check.readGuestFacts(self.client)
        self.assertEqual(facts["guestOS"], "13.2")
        self.assertEqual(facts["guestKernel"], "Unknown")
        self.assertEqual(facts["guestModernSha256"], "Unknown")
        self.output.channel.close.assert_called_once()

    def testEka1HasItsOwnBoardAndNeedsNoSymbianCompiler(self):
        self.writeFile("build/qemu-ngage/build/build.ninja")
        result = guest_check.verifyGuest(self.client, legacy=True, building=True)
        self.assertEqual(result, "EKA1 QEMU 11.1.3")
        self.assertEqual(self.client.exec_command.call_count, 1)
        self.assertTrue(all("qemu-ngage" in command[0] for command in self.commands))
        self.boards = "syborg"
        with self.assertRaisesRegex(RuntimeError, "N-Gage"):
            guest_check.verifyGuest(self.client, legacy=True, building=False)

    def testModernRuntimeChecksSyborgWithoutRequiringBuildTools(self):
        result = guest_check.verifyGuest(self.client, legacy=False, building=False)
        self.assertEqual(result, "EKA2 QEMU 11.1.3")
        self.assertTrue(all("qemu-modern" in command[0] for command in self.commands))
        self.boards = "syborg-other"
        with self.assertRaisesRegex(RuntimeError, "Syborg"):
            guest_check.verifyGuest(self.client, legacy=False, building=False)
        self.failedCommand = "--version"
        with self.assertRaisesRegex(RuntimeError, "ARM QEMU"):
            guest_check.verifyGuest(self.client, legacy=False, building=False)

    def testModernBuildChecksPdkAndOfflineToolchain(self):
        with self.assertRaisesRegex(RuntimeError, "development headers"):
            guest_check.verifyGuest(self.client, legacy=False, building=True)
        self.writeFile("build/epocroot/epoc32/include/e32base.h")
        self.writeFile("build/epocroot/epoc32/include/variant/Symbian_OS.hrh")
        self.writeFile("cache/pdk4.0a/binaries_armv5_lib.7z.zip")
        with self.assertRaisesRegex(RuntimeError, "kernel"):
            guest_check.verifyGuest(self.client, legacy=False, building=True)
        self.compiler()
        guest_check.verifyGuest(self.client, legacy=False, building=True)
        container = self.commands[-1]
        for flag in ("--network=none", "--pull=never", "--read-only", "--rm"):
            self.assertEqual(container.count(flag), 1)
        mounts = [container[index + 1] for index, value in enumerate(container) if value == "-v"]
        self.assertEqual(len(mounts), 2)
        self.assertTrue(all(value.endswith(":ro") for value in mounts))
        self.assertNotIn("scripts/in-container.sh", container)
        release = Path("build/epocroot/epoc32/release/armv5/udeb")
        (release / "_template_ekern.exe").rename(release / "_syborg_ekern.exe")
        guest_check.verifyGuest(self.client, legacy=False, building=True)
        (release / "_syborg_ekern.exe").write_bytes(b"")
        with self.assertRaisesRegex(RuntimeError, "kernel"):
            guest_check.verifyGuest(self.client, legacy=False, building=True)

    def testCompatibleOlderSdkStillRequiresAWorkingBuildContainer(self):
        self.compiler()
        self.writeFile("sdk/include/e32base.h")
        self.writeFile("sdk/include/variant/symbian_os_v9.2.hrh")
        self.writeFile("sdk/release/armv5/lib/EUser.dso")
        self.failedCommand = "exists"
        with self.assertRaisesRegex(RuntimeError, "local qembian-legacy"):
            guest_check.verifyGuest(self.client, legacy=False, building=True)
        self.assertNotIn("run", self.commands[-1])
        self.failedCommand = "run"
        with self.assertRaisesRegex(RuntimeError, "offline i386"):
            guest_check.verifyGuest(self.client, legacy=False, building=True)

    def testUntrustedOutputAndHangingChecksAreNotPassedToTheUser(self):
        self.client.exec_command.side_effect = None
        self.client.exec_command.return_value = Mock(), self.output, Mock()
        self.output.read.return_value = b"private content"
        for code in (0, 1, 124):
            self.output.channel.recv_exit_status.return_value = code
            with self.assertRaises(RuntimeError) as failure:
                guest_check.verifyGuest(self.client, legacy=False, building=True)
            self.assertNotIn("private", str(failure.exception))
        self.output.channel.exit_status_ready.return_value = False
        with patch("studio.guest_check.time.monotonic", side_effect=[0, 6]):
            with self.assertRaisesRegex(RuntimeError, "interrupted"):
                guest_check.verifyGuest(self.client, legacy=True, building=False)
        self.output.channel.close.assert_called()
