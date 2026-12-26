"""Synthetic files only. Do not start a VM or invoke installed QEMU tools."""

import struct
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import machine
from studio import host_check as host

WHPX = b"Windows Hypervisor Platform accelerator is operational\r\n"
APIC = b"WHPX: setting APIC emulation mode in the hypervisor\r\n"
FALLBACK = b"qemu-system-x86_64.exe: falling back to tcg\n"


def image(path, backing=b"", size=4):
    offset = 0
    if backing:
        offset = 128
    header = struct.pack(">4sIQIIQ", b"QFI\xfb", 3, offset, len(backing), 12, size * 1024**3)
    path.write_bytes((header.ljust(128, b"\0") + backing).ljust(4096, b"\0"))


class HostTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.tools = self.root / "qemu"
        self.tools.mkdir()
        for name in (host.SYSTEM, host.IMAGE):
            (self.tools / name).write_bytes(b"fixture")
        self.outputs = {
            (host.SYSTEM, "--version"): "QEMU emulator version 11.2.0 (build)\n",
            (host.IMAGE, "--version"): "qemu-img version 11.2.0\n",
            (host.SYSTEM, "-accel", "help"): "Accelerators supported in QEMU binary:\ntcg\n",
            (host.SYSTEM, "-machine", "help"): (
                "Supported machines are:\n"
                "pc                Standard PC (alias of pc-i440fx-11.2)\n"
                "pc-i440fx-11.2    Standard PC (default)\n"
                "pc-i440fx-10.1    Standard PC\n"
            ),
        }
        self.run = self.enterContext(patch.object(host.subprocess, "run", side_effect=self.probe))
        self.load = self.enterContext(patch.object(host, "import_module"))
        self.engine = self.root / ".local/vm"
        windows = SimpleNamespace(platform_version=(10, 0, 26100))
        self.enterContext(
            patch.object(host.sys, "getwindowsversion", create=True, return_value=windows)
        )
        self.enterContext(patch.object(host.platform, "machine", return_value="AMD64"))
        self.addCleanup(host.binaryVersion.cache_clear)
        self.addCleanup(host.supportedMachine.cache_clear)
        self.addCleanup(host.verifyQemu.cache_clear)
        self.addCleanup(host.supportedAccelerators.cache_clear)

    def probe(self, command, **options):
        program, *arguments = command
        self.assertEqual(program.parent, self.tools)
        self.assertEqual(options["cwd"], self.tools)
        self.assertEqual(options["creationflags"], getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.assertTrue(options["check"])
        self.assertLessEqual(options["timeout"], 10)
        output = self.outputs[(program.name, *arguments)]
        return subprocess.CompletedProcess(command, 0, stdout=output)

    def install(self):
        self.engine.mkdir(parents=True)
        for name in ("seed.iso", "studio", "known_hosts"):
            (self.engine / name).write_bytes(b"fixture")
        image(self.engine / "debian.qcow2")
        image(self.engine / "work.qcow2", b"debian.qcow2", 38)

    def checkTools(self):
        return host.verifyHost(self.root, self.tools, requireEngine=False)

    def testHostFactsIgnoreStaleLogsAndReuseVerifiedVersions(self):
        self.install()
        (self.engine / "vm.log").write_bytes(APIC + WHPX)
        self.checkTools()
        with patch.object(Path, "open") as access:
            facts = host.readHostFacts(self.root, self.tools)
            access.assert_not_called()
        self.assertEqual(
            facts,
            {
                "hostQemu": "11.2.0",
                "hostImage": "11.2.0",
                "hostPython": host.sys.version.split()[0],
                "machine": "pc-i440fx-11.2",
                "acceleration": "Pending",
                "apic": "Pending",
                "platform": "Windows 10.0.26100",
                "architecture": "AMD64",
            },
        )
        active = host.readHostFacts(self.root, self.tools, connected=True)
        self.assertEqual(active["acceleration"], "WHPX")
        self.assertEqual(active["apic"], "Hypervisor")
        self.assertEqual(active["machine"], host.selectMachine(self.tools))
        self.assertEqual(self.run.call_count, 4)

    def testSoftwareOnlyBuildUsesConfirmedAccelerationAfterConnection(self):
        self.install()
        self.assertFalse(host.hasWhpx(self.tools))
        (self.engine / "vm.log").write_bytes(b"Interfaz: TCG only\n")
        self.assertEqual(host.readHostFacts(self.root, self.tools)["acceleration"], "Pending")
        facts = host.readHostFacts(self.root, self.tools, connected=True)
        self.assertEqual(facts["acceleration"], "TCG")

    def simulateStarts(self, outcomes):
        self.outputs[(host.SYSTEM, "-accel", "help")] = "whpx\ntcg\n"
        self.enterContext(patch.object(machine, "QEMU_DIRECTORY", self.tools))
        self.enterContext(patch.object(machine.time, "sleep"))
        attempts = []
        results = iter(outcomes)

        def start(command, **options):
            self.assertEqual(command[0], self.tools / host.SYSTEM)
            self.assertEqual(command.count("-accel"), 1)
            mode = command[command.index("-accel") + 1]
            attempts.append(mode)
            marker = f"Interfaz accelerator: {mode}\n".encode("ascii")
            self.assertEqual((self.engine / "vm.log").read_bytes(), marker)
            status, diagnostic = next(results)
            options["stderr"].write(diagnostic)
            process = Mock(pid=100 + len(attempts))
            process.poll.return_value = status
            return process

        self.enterContext(patch.object(machine.subprocess, "Popen", side_effect=start))
        return attempts

    def testOnlyTheSuccessfulAcceleratorIsReportedAfterConnection(self):
        self.install()
        modes = ["whpx,kernel-irqchip=on", "whpx,kernel-irqchip=off", "tcg,thread=multi"]
        failures = [
            (1, b"WHPX: Failed to create partition\n"),
            (1, b"qemu-system-x86_64.exe: failed to initialize whpx: No such device\n"),
        ]
        for index, expected in enumerate(
            (("WHPX", "Hypervisor"), ("WHPX", "Userspace"), ("TCG", "Unknown"))
        ):
            with self.subTest(mode=modes[index]):
                attempts = self.simulateStarts(failures[:index] + [(None, b"")])
                process = machine.launch(self.engine, 5120)
                self.assertEqual(attempts, modes[: index + 1])
                self.assertEqual((self.engine / "pid").read_text(), str(process.pid))
                pending = host.readHostFacts(self.root, self.tools)
                self.assertEqual((pending["acceleration"], pending["apic"]), ("Pending", "Pending"))
                active = host.readHostFacts(self.root, self.tools, connected=True)
                self.assertEqual((active["acceleration"], active["apic"]), expected)

    def testUnrelatedExitsNeverTryAnotherAccelerator(self):
        self.install()
        for outcome in (
            (1, b""),
            (1, b"WHPX: Failed to initialize\nCould not open work.qcow2\n"),
            (1, b"Could not set up host forwarding rule\n"),
            (0, b"WHPX: No accelerator found\n"),
        ):
            with self.subTest(outcome=outcome):
                attempts = self.simulateStarts([outcome])
                with self.assertRaises(RuntimeError):
                    machine.launch(self.engine, 5120)
                self.assertEqual(attempts, ["whpx,kernel-irqchip=on"])

    def testNoSystemQemuOrUnversionedMachineFallback(self):
        with patch.object(machine, "ROOT", self.root):
            self.assertEqual(machine.qemuFolder(), self.root / ".local/qemu/11.2.0")
        self.assertEqual(host.selectMachine(self.tools), host.REFERENCE_MACHINE)
        self.outputs[(host.SYSTEM, "-machine", "help")] = (
            "pc  Standard PC (alias of pc-i440fx-9.2)\n"
            "pc-i440fx-9.2  Standard PC\n"
            "pc-i440fx-11.20  A different model\n"
        )
        (self.tools / host.SYSTEM).write_bytes(b"older build")
        with self.assertRaisesRegex(RuntimeError, "pc-i440fx-11.2"):
            host.selectMachine(self.tools)
        self.assertEqual(host.readHostFacts(self.root, self.tools)["machine"], "Unknown")

    def testUnverifiedMachineIsNotReportedAsAnAvailableModel(self):
        self.outputs[(host.SYSTEM, "-machine", "help")] = "q35  No PC alias\n"
        self.assertEqual(host.readHostFacts(self.root, self.tools)["machine"], "Unknown")
        with self.assertRaisesRegex(RuntimeError, "pc-i440fx-11.2"):
            host.selectMachine(self.tools)
        self.run.side_effect = subprocess.TimeoutExpired("private", 5)
        self.assertEqual(host.readHostFacts(self.root, self.tools)["machine"], "Unknown")

    def testAccelerationRequiresExplicitEvidenceFromThisBoot(self):
        self.install()
        userspace = b"WHPX: setting APIC emulation mode in user space\n"
        for contents, accelerator, mode in (
            (b"", "Unknown", "Unknown"),
            (APIC, "Unknown", "Unknown"),
            (APIC.strip() + b" failed\n" + WHPX, "WHPX", "Unknown"),
            (WHPX, "WHPX", "Unknown"),
            (userspace + WHPX, "WHPX", "Userspace"),
            (APIC + WHPX + FALLBACK, "TCG", "Unknown"),
            (FALLBACK + APIC + WHPX, "WHPX", "Hypervisor"),
            (b"WHPX failed. TCG available\n", "Unknown", "Unknown"),
            (b"not falling back to tcg\n", "Unknown", "Unknown"),
            (b"falling back to whpx\n", "Unknown", "Unknown"),
            (b" " * 65536 + FALLBACK, "Unknown", "Unknown"),
        ):
            with self.subTest(accelerator=accelerator, mode=mode):
                (self.engine / "vm.log").write_bytes(contents)
                facts = host.readHostFacts(self.root, self.tools, connected=True)
                self.assertEqual((facts["acceleration"], facts["apic"]), (accelerator, mode))

    def testPartialFactsRemainUsefulWhenLocalChecksFail(self):
        (self.tools / host.IMAGE).unlink()
        with (
            patch.object(host.sys, "getwindowsversion", side_effect=OSError("private")),
            patch.object(host.platform, "machine", return_value=""),
        ):
            facts = host.readHostFacts(self.root, self.tools, connected=True)
        self.assertEqual(facts["hostQemu"], "11.2.0")
        for key in ("hostImage", "platform", "architecture", "acceleration", "apic"):
            self.assertEqual(facts[key], "Unknown")
        self.assertNotIn("private", str(facts))
        (self.tools / host.SYSTEM).write_bytes(b"new binary")
        self.outputs[(host.SYSTEM, "--version")] = "QEMU emulator version 11.1.2"
        self.assertEqual(host.readHostFacts(self.root, self.tools)["hostQemu"], "11.1.2")

    def testSoftwareOnlyAndOldDiskAreSupportedWithoutChangingFiles(self):
        self.assertIn("TCG", self.checkTools())
        self.assertFalse(self.engine.exists())
        with self.assertRaisesRegex(RuntimeError, "Setup Engine"):
            host.verifyHost(self.root, self.tools)
        self.install()
        files = {path: path.read_bytes() for path in self.engine.iterdir()}
        signature = host.verifyHost(self.root, self.tools)
        self.assertIn("QEMU 11.2.0", signature)
        self.assertIn("qemu-img 11.2.0", signature)
        self.assertNotIn(str(self.root), signature)
        self.assertEqual(self.run.call_count, 4)
        self.assertEqual(files, {path: path.read_bytes() for path in self.engine.iterdir()})

    def testChangedToolIsRecheckedAndMismatchedVersionsFail(self):
        self.checkTools()
        self.outputs[(host.IMAGE, "--version")] = "qemu-img version 11.2.1"
        (self.tools / host.IMAGE).write_bytes(b"replacement")
        with self.assertRaisesRegex(RuntimeError, "version 11.2.0"):
            self.checkTools()
        self.outputs[(host.SYSTEM, "--version")] = "QEMU emulator version 11.2.1"
        (self.tools / host.SYSTEM).write_bytes(b"replacement")
        with self.assertRaisesRegex(RuntimeError, "version 11.2.0"):
            self.checkTools()
        self.outputs[(host.IMAGE, "--version")] = "qemu-img version 11.2.0"
        (self.tools / host.IMAGE).write_bytes(b"original")
        with self.assertRaisesRegex(RuntimeError, "version 11.2.0"):
            self.checkTools()
        (self.tools / host.IMAGE).unlink()
        with self.assertRaisesRegex(RuntimeError, "Missing qemu-img"):
            self.checkTools()

    def testUnavailableSoftwareAccelerationAndBrokenTools(self):
        self.outputs[(host.SYSTEM, "-accel", "help")] = "whpx"
        with self.assertRaisesRegex(RuntimeError, "TCG"):
            self.checkTools()
        (self.tools / host.SYSTEM).write_bytes(b"broken binary")
        self.outputs[(host.SYSTEM, "--version")] = "unknown private output"
        with self.assertRaisesRegex(RuntimeError, "Cannot identify"):
            self.checkTools()
        for error in (subprocess.TimeoutExpired("private", 5), OSError("private")):
            self.run.side_effect = error
            with self.assertRaisesRegex(RuntimeError, "Cannot run") as failure:
                self.checkTools()
            self.assertNotIn("private", str(failure.exception))

    def testDamagedDisksOrWrongBackingImageFailWithoutFollowingPaths(self):
        self.install()
        work = self.engine / "work.qcow2"
        for backing in (b"", b"../other.bin", b"wrong.qcow2", b"debian.qcow2"):
            with self.subTest(backing=backing):
                image(work, backing, 38)
                if backing == b"debian.qcow2":
                    work.write_bytes(work.read_bytes()[:32])
                with self.assertRaisesRegex(RuntimeError, "work.qcow2"):
                    host.verifyHost(self.root, self.tools)
        image(work, b"debian.qcow2", 38)
        image(self.engine / "debian.qcow2", b"other.qcow2")
        with self.assertRaisesRegex(RuntimeError, "debian.qcow2"):
            host.verifyHost(self.root, self.tools)
        (self.engine / "known_hosts").write_bytes(b"")
        with self.assertRaisesRegex(RuntimeError, "known_hosts"):
            host.verifyHost(self.root, self.tools)

    def testPortableRuntimeChecksPinnedPackagesAndActualImports(self):
        runtime = self.root / "runtime"
        runtime.mkdir()
        files = ("python.exe", "pythonw.exe", "python313.dll", "python313.zip", "python313._pth")
        for name in files:
            (runtime / name).touch()
        packages = runtime / "Lib/site-packages"
        requirements = self.root / "requirements-windows.txt"
        requirements.write_text("paramiko==5.1.0\npycdlib==1.14.0\npyside6==6.10.2\n")
        with self.assertRaisesRegex(RuntimeError, "paramiko 5.1.0"):
            self.checkTools()
        for name in ("paramiko-5.1.0", "pycdlib-1.14.0", "pyside6-6.10.2"):
            location = packages / (name + ".dist-info")
            location.mkdir(parents=True)
            (location / "METADATA").touch()
        self.load.return_value = SimpleNamespace(__file__=packages / "package.py")
        self.checkTools()
        self.load.return_value = SimpleNamespace(__file__=self.root / "outside.py")
        with self.assertRaisesRegex(RuntimeError, "outside the release"):
            self.checkTools()
        self.load.side_effect = ImportError("private path")
        with self.assertRaisesRegex(RuntimeError, "Cannot load ssl"):
            self.checkTools()
