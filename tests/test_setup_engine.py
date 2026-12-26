"""Offline tests. Never boot, stop or modify an installed appliance."""

import hashlib
import io
import logging
import os
import shutil
import ssl
import subprocess
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import Mock, patch

import paramiko

import machine
import setup_engine as setup
from guest import legacy_container, mesa_runtime
from studio import qemu_runtime


class SetupTests(unittest.TestCase):
    def setUp(self):
        self.temp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.engineDirectory = self.temp / "vm"
        self.stage = self.temp / "engine-setup"
        self.enterContext(patch.object(machine, "ENGINE_DIRECTORY", self.engineDirectory))
        self.enterContext(patch.object(machine, "STAGING", self.stage))
        self.enterContext(patch.object(setup, "INPUTS", self.temp / "inputs"))
        self.enterContext(patch.object(machine.time, "sleep"))
        self.machineType = self.enterContext(
            patch.object(machine.host_check, "selectMachine", return_value="pc-i440fx-11.2")
        )
        self.whpx = self.enterContext(
            patch.object(machine.host_check, "hasWhpx", return_value=True)
        )
        self.popen = self.enterContext(patch.object(machine.subprocess, "Popen"))
        self.popen.return_value.poll.return_value = None
        self.popen.return_value.pid = 1

    def testSetupOnlyNetworkAndUnchangedRuntime(self):
        self.stage.mkdir()
        machine.launch(self.stage, 5120, provision=True)
        setupArgs = self.popen.call_args.args[0]
        self.assertEqual(setupArgs[setupArgs.index("-machine") + 1], "pc-i440fx-11.2")
        self.assertIn("restrict=off", setupArgs[-1])
        self.assertIn("hostfwd=tcp:127.0.0.1:", setupArgs[-1])
        self.engineDirectory.mkdir()
        machine.launch(self.engineDirectory, 5120)
        runtimeArgs = self.popen.call_args.args[0]
        self.assertIn("restrict=on", runtimeArgs[-1])
        self.assertIn("whpx,kernel-irqchip=on", runtimeArgs)
        self.assertEqual(runtimeArgs.count("-accel"), 1)
        self.assertEqual(runtimeArgs[runtimeArgs.index("-machine") + 1], "pc-i440fx-11.2")
        for path in (self.stage, self.engineDirectory):
            with self.assertRaises(RuntimeError):
                machine.launch(path, 5120, provision=True)
        self.assertEqual(self.popen.call_count, 2)

    def testSoftwareOnlyHostsSkipUnsupportedWhpxArguments(self):
        self.engineDirectory.mkdir()
        self.whpx.return_value = False
        machine.launch(self.engineDirectory, 5120)
        arguments = self.popen.call_args.args[0]
        self.assertFalse(any("whpx" in str(argument) for argument in arguments))
        self.assertIn("tcg,thread=multi", arguments)
        self.assertEqual(
            (self.engineDirectory / "vm.log").read_bytes(),
            b"Interfaz accelerator: tcg,thread=multi\n",
        )

    def testProbeFailureLeavesTheLogIntact(self):
        self.engineDirectory.mkdir()
        machine.launch(self.engineDirectory, 5120)
        self.machineType.assert_called_once_with(machine.QEMU_DIRECTORY)
        log = self.engineDirectory / "vm.log"
        log.write_text("previous session")
        self.machineType.side_effect = RuntimeError("Cannot identify QEMU.")
        with self.assertRaisesRegex(RuntimeError, "Cannot identify"):
            machine.launch(self.engineDirectory, 5120)
        self.popen.assert_called_once()
        self.assertEqual(log.read_text(), "previous session")

    def testExistingInstallPreserved(self):
        self.engineDirectory.mkdir()
        for file in ("work.qcow2", "debian.qcow2", "seed.iso", "studio", "known_hosts"):
            (self.engineDirectory / file).touch()
        self.assertTrue(machine.ready())
        with (
            patch.object(setup, "check"),
            patch.object(setup, "verifyHost") as verifyHost,
            patch.object(setup, "appliance") as offline,
            patch.object(setup.installation, "verifyBothEngines") as verifyBoth,
            patch.object(sys, "argv", ["setup_engine.py"]),
            patch.object(setup, "provision") as bootstrap,
        ):
            setup.main()
            bootstrap.assert_not_called()
            verifyHost.assert_called_once_with(
                machine.ROOT, machine.QEMU_DIRECTORY, requireEngine=True
            )
            offline.assert_called_once_with(self.engineDirectory, online=False)
            verifyBoth.assert_called_once_with(offline.return_value.__enter__.return_value)
        self.popen.assert_not_called()

    def testMissingInstallExplainsNextStep(self):
        self.assertFalse(machine.ready())
        with self.assertRaisesRegex(RuntimeError, "Setup Engine"):
            machine.startEngine()
        self.popen.assert_not_called()

    def testWrongQemuIsReplacedAndMatchingToolsReused(self):
        with (
            patch.object(qemu_runtime, "verify", side_effect=[RuntimeError(), None, None]),
            patch.object(qemu_runtime, "install") as install,
        ):
            setup.ensureQemu(install=True)
            setup.ensureQemu(install=True)
        install.assert_called_once_with(machine.QEMU_DIRECTORY, setup.INPUTS, setup.download)

    def testExpiredCertificateRetriesWithVerifiedSystemHttps(self):
        curl = self.temp / "System32/curl.exe"
        curl.parent.mkdir()
        curl.touch()
        installer = self.temp / "install.exe"
        data = b"official installer"

        def retry(args, **kwargs):
            self.assertEqual(args[0], curl)
            self.assertEqual(args[-1], qemu_runtime.QEMU_URL)
            self.assertEqual(args[args.index("--proto-redir") + 1], "=https")
            self.assertNotIn("--insecure", args)
            self.assertIn("--disable", args)
            Path(args[args.index("--output") + 1]).write_bytes(data)
            return subprocess.CompletedProcess(args, 0)

        expired = urllib.error.URLError(ssl.SSLCertVerificationError("certificate has expired"))
        with (
            patch.dict(os.environ, SystemRoot=str(self.temp)),
            patch("urllib.request.urlopen", side_effect=expired),
            patch.object(subprocess, "run", side_effect=retry) as client,
        ):
            qemu_runtime.obtain(
                qemu_runtime.QEMU_URL,
                hashlib.sha256(data).hexdigest(),
                installer,
                setup.INPUTS,
                setup.download,
            )
            client.assert_called_once()
            self.assertEqual(installer.read_bytes(), data)

    def testInstallNeverUsesASecondVersionWhenTheDownloadFails(self):
        with (
            patch.object(
                setup, "download", side_effect=setup.DownloadError("connection failed")
            ) as download,
            patch.object(machine, "QEMU_DIRECTORY", self.temp / "qemu/11.2.0"),
        ):
            with self.assertRaisesRegex(RuntimeError, "engine-inputs"):
                setup.ensureQemu(install=True)
        download.assert_called_once()
        self.assertEqual(download.call_args.args[0], qemu_runtime.QEMU_URL)
        self.popen.assert_not_called()

    def testCheckOnlyNeverInstalls(self):
        with (
            patch.object(machine, "QEMU_DIRECTORY", self.temp / "missing"),
            patch.object(qemu_runtime, "install") as launch,
            patch.object(shutil, "disk_usage", return_value=Mock(free=50 * 1024**3)),
            patch.object(sys, "argv", ["setup_engine.py", "--check"]),
        ):
            with self.assertRaisesRegex(RuntimeError, "Missing"):
                setup.main()
            launch.assert_not_called()

    def testMismatchedDownloadNeverActivated(self):
        original = b"base"
        with (
            patch.object(setup, "DEBIAN_HASH", hashlib.sha512(original).hexdigest()),
            patch(
                "urllib.request.urlopen", side_effect=[io.BytesIO(b"corrupt"), io.BytesIO(original)]
            ) as request,
        ):
            with self.assertRaisesRegex(RuntimeError, "checksum"):
                setup.downloadBase(self.temp)
            self.assertFalse((self.temp / "debian.qcow2").exists())
            setup.downloadBase(self.temp)
            setup.downloadBase(self.temp)
            self.assertEqual(request.call_count, 2)
            self.assertEqual((self.temp / "debian.qcow2").read_bytes(), original)

    def testFailedBuildDoesNotReplaceAnEngine(self):
        self.stage.mkdir()
        (self.stage / "work.qcow2").touch()
        with (
            patch.object(setup, "downloadBase"),
            patch.object(setup, "appliance") as applianceMock,
            patch.object(machine, "execute", return_value=1),
        ):
            with self.assertRaisesRegex(RuntimeError, "setup failed"):
                setup.provision()
            applianceMock.assert_called_once_with(self.stage, online=True)
        self.assertTrue(self.stage.exists())
        self.assertFalse(self.engineDirectory.exists())

    def testQuietBootRetryReportsFatalErrors(self):
        logger = logging.getLogger("paramiko.transport")
        level = logger.level
        process = Mock()
        process.poll.return_value = None
        with patch.object(machine, "connect", side_effect=[paramiko.SSHException("banner"), "ok"]):
            self.assertEqual(setup.waitForBoot(self.stage, process), "ok")
        with patch.object(
            machine, "connect", side_effect=paramiko.AuthenticationException("wrong key")
        ):
            with self.assertRaisesRegex(paramiko.AuthenticationException, "wrong key"):
                setup.waitForBoot(self.stage, process)
        self.assertEqual(logger.level, level)

    def testFreshSetupInstallsGraphicsAndAgentToolsWithoutPhoneFirmware(self):
        with (
            patch.object(setup.installation, "verifyBothEngines") as verifyBoth,
            patch.object(setup, "downloadBase"),
            patch.object(setup, "appliance") as applianceMock,
            patch.object(shutil, "disk_usage", return_value=Mock(free=50 * 1024**3)),
            patch.object(setup, "sendGraphics") as graphics,
            patch.object(machine, "execute", return_value=0) as execute,
            patch.object(machine, "prepare"),
        ):
            setup.provision()
        client = applianceMock.return_value.__enter__.return_value
        verifyBoth.assert_called_once_with(client)
        sftp = client.open_sftp.return_value.__enter__.return_value
        graphics.assert_called_once_with(sftp)
        files = {call.args[1]: call.args[0].getvalue() for call in sftp.putfo.call_args_list}
        self.assertIn(b'python3 "$HOME/mesa_runtime.py"', files["bootstrap.sh"])
        self.assertLessEqual({"mesa_check.c", "mesa_runtime.py"}, files.keys())
        self.assertIn(b'python3 "$HOME/build_icons.py" --prepare', files["bootstrap.sh"])
        self.assertIn(b'bash "$HOME/build.sh" agent', files["bootstrap.sh"])
        self.assertLessEqual({"build_icons.py", "build.sh", "open_package.cpp"}, files.keys())
        self.assertNotIn("install_sdk.py", files)
        self.assertFalse(any(b"\r\n" in data for data in files.values()))
        execute.assert_called_once_with(client, "bash bootstrap.sh")
        self.assertTrue(self.engineDirectory.is_dir())

    def testGraphicsUpgradeUsesBundledPackagesOnceWithoutNetwork(self):
        test = self.temp / "mesa" / "renderer.deb"
        test.parent.mkdir()
        test.write_bytes(b"graphics")
        packages = {"m/test/renderer.deb": hashlib.sha256(test.read_bytes()).hexdigest()}
        sftp = Mock()
        sftp.stat.side_effect = [FileNotFoundError(), None, FileNotFoundError()]
        with (
            patch.object(setup, "GUEST", self.temp),
            patch.object(setup, "download") as get,
            patch.object(mesa_runtime, "PACKAGES", packages),
        ):
            setup.sendGraphics(sftp)
            setup.sendGraphics(sftp)
            test.write_bytes(b"invalid")
            with self.assertRaisesRegex(RuntimeError, "checksum mismatch"):
                setup.sendGraphics(sftp)
        get.assert_not_called()
        sftp.put.assert_called_once()
        source, remote = sftp.put.call_args.args
        self.assertEqual(source, str(test))
        sftp.posix_rename.assert_called_once_with(remote, test.name)

    def testSourceGraphicsDownloadIsCheckedBeforeCaching(self):
        packages = {"m/test/renderer.deb": hashlib.sha256(b"correct").hexdigest()}
        cache = self.temp / "cache"
        with (
            patch.object(setup, "GUEST", self.temp),
            patch.object(mesa_runtime, "PACKAGES", packages),
            patch.object(setup, "download") as download,
        ):

            def downloadInvalidSource(url, destinationPath):
                return destinationPath.write_bytes(b"invalid")

            download.side_effect = downloadInvalidSource
            with self.assertRaisesRegex(RuntimeError, "checksum mismatch"):
                list(setup.graphicsPackages(cache))
            self.assertFalse((cache / "renderer.deb").exists())

            def downloadValidSource(url, destinationPath):
                return destinationPath.write_bytes(b"correct")

            download.side_effect = downloadValidSource
            for _ in range(2):
                self.assertEqual(list(setup.graphicsPackages(cache)), [cache / "renderer.deb"])
            self.assertEqual(download.call_count, 2)

    def testGraphicsEnvironmentIsLocalToThe808Command(self):
        original = dict(os.environ)
        command = ["python3", "sydb.py"]
        with patch.object(mesa_runtime, "install") as prepare:
            result = mesa_runtime.startCommand(command)
        prepare.assert_called_once_with()
        self.assertEqual(result[0], "env")
        self.assertEqual(result[-2:], command)
        self.assertTrue(result[1].startswith("LD_LIBRARY_PATH="))
        self.assertTrue(result[2].startswith("LIBGL_DRIVERS_PATH="))
        self.assertEqual(dict(os.environ), original)

    def testLegacyMirrorPreservesBothStableAndLtsVersions(self):
        indexes = "\n\n".join(
            f"Package: libc6-dev\nVersion: {version}\nFilename: pool/{file}.deb\nSHA256: {file}"
            for version, file in [("2.11.3-4", "stable"), ("2.11.3-4+deb6u11", "lts")]
        )
        packages = legacy_container.packages(indexes)
        self.assertEqual(packages["libc6-dev", "2.11.3-4"], ("pool/stable.deb", "stable"))
        self.assertEqual(packages["libc6-dev", "2.11.3-4+deb6u11"], ("pool/lts.deb", "lts"))

    def testLegacyContainerUsesVerifiedLocalMirror(self):
        original = (
            "FROM docker.io/debian/eol:squeeze\n"
            "RUN apt-get update -qq && apt-get install -y -qq --no-install-recommends "
            "gcc make && apt-get clean\n"
        )
        packages, text = legacy_container.recipe(original)
        self.assertEqual(packages, ["gcc", "make"])
        self.assertIn("file:/mirror", text)
        self.assertIn(legacy_container.BASE, text)

        def writeInvalidMirror(command, **_):
            return Path(command[-2]).write_bytes(b"bad")

        with (
            patch.object(legacy_container, "MIRROR", self.temp),
            patch.object(
                subprocess,
                "run",
                side_effect=writeInvalidMirror,
            ),
        ):
            with self.assertRaisesRegex(ValueError, "checksum mismatch"):
                legacy_container.fetch(("pool/test.deb", "0" * 64))
        self.assertFalse((self.temp / "pool/test.deb").exists())


if __name__ == "__main__":
    unittest.main()
