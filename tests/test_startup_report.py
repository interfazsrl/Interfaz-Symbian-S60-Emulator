"""Use synthetic engine files to verify phone discovery and startup log selection."""

import json
import runpy
import shutil
from contextlib import redirect_stdout
from datetime import datetime
from io import BytesIO, StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import startup_report
from studio import devices, update_apply
from tools import package_windows


class ReportPackagingTests(TestCase):
    def testPortableReportUsesAnUpdatablePathAndTheEmulatorDataFolder(self):
        sourceRoot = Path(__file__).resolve().parents[1]
        installation = Path(self.enterContext(TemporaryDirectory()))
        for item in ("startup_report.py", "tools/Startup report.cmd"):
            source = Path(item)
            self.assertTrue(package_windows.include(source))
            destination = package_windows.packageDestination(source)
            self.assertEqual(destination, Path("docs/support") / source.name)
            self.assertTrue(update_apply.allowed(destination.parts))
            target = installation / destination
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(sourceRoot / source, target)

        with patch.multiple(devices, ROOT=installation, DATA=installation / ".local"):
            report = runpy.run_path(str(installation / "docs/support/startup_report.py"))
        self.assertEqual(report["root"], installation)
        self.assertEqual(report["local"], installation / ".local")
        self.assertEqual(package_windows.packageDestination(Path("app.py")), Path("app.py"))


class EngineFiles:
    def __init__(self):
        self.files = {}

    def contents(self, path):
        if path not in self.files:
            raise FileNotFoundError(path)
        return self.files[path]

    def stat(self, path):
        return SimpleNamespace(st_size=len(self.contents(path)), st_mtime=0)

    def open(self, path, mode):
        if mode != "rb":
            raise AssertionError("Startup checks must only read engine files.")
        return BytesIO(self.contents(path))


class StartupReportTests(TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        local = self.folder / ".local"
        self.enterContext(patch.object(devices, "DATA", local))
        self.enterContext(patch.object(startup_report, "root", self.folder))
        self.enterContext(patch.object(startup_report, "local", local))
        (local / "profiles").mkdir(parents=True)
        self.connection = EngineFiles()
        self.nokia93 = next(phone for phone in devices.BUILTINS if phone.code == "RM-55")
        self.nokia95 = devices.DEFAULT_PHONE
        self.ngage = next(phone for phone in devices.BUILTINS if phone.code == "RH-29")
        self.profile(self.nokia93, "11.0.034", "abcdef012345")
        self.profile(self.nokia95, "20.0.016", "012345abcdef")
        self.profile(self.ngage, "4.10", "")
        self.current = "engine/build/instances/srm55vabcdef012345"
        self.previous = "engine/build/instances/srm320v012345abcdef"
        self.legacy = "engine/build/ngage/sess-phone-srh29"

    def profile(self, phone, version, variant):
        state = dict(model=phone.engine, firmware=version, variant=variant)
        phone.state.write_text(json.dumps(state), encoding="utf-8")

    def modernPhone(self):
        files = self.connection.files
        files[self.current + "/serial.log"] = b"Current N93 boot\n"
        files[self.current + "/daemon.pid"] = b"123\n"
        files["/proc/123/cmdline"] = (
            b"python3\x00/home/builder/engine/tools/sydb/sydb.py\x00--session\x00"
            b"/home/builder/engine/build/instances/srm55vabcdef012345\x00_daemon\x00"
        )

    def legacyPhone(self):
        files = self.connection.files
        files[self.legacy + "/serial"] = b"N-Gage QD boot\n"
        files[self.legacy + "/qemu.pid"] = b"234\n"
        files["/proc/234/cmdline"] = (
            b"qemu-system-arm\x00-serial\x00"
            b"file:/home/builder/engine/build/ngage/sess-phone-srh29/serial\x00"
        )

    def testReusedProcessIdCannotSelectAnOldPhoneInsteadOfTheRunningVariant(self):
        self.modernPhone()
        files = self.connection.files
        files[self.previous + "/serial.log"] = b"Previous N95 boot\n"
        files[self.previous + "/daemon.pid"] = b"123\n"
        files["engine/build/instances/srm55/serial.log"] = b"Previous N93 variant\n"
        sessions = startup_report.phoneSessions(self.connection)
        self.assertEqual(len(sessions), 2)
        byInstance = {session.instance: session for session in sessions}
        oldPhone = byInstance["srm320v012345abcdef"]
        self.assertFalse(oldPhone.running)
        self.assertEqual(oldPhone.version, "20.0.016")
        with patch("builtins.input") as prompt, redirect_stdout(StringIO()):
            selected = startup_report.chooseSession(sessions)
        prompt.assert_not_called()
        self.assertTrue(selected.running)
        self.assertEqual(selected.phone, self.nokia93)
        self.assertEqual(selected.instance, "srm55vabcdef012345")
        self.assertEqual(selected.version, "11.0.034")
        self.assertEqual(selected.variant, "abcdef012345")
        self.assertEqual(selected.serialPath, self.current + "/serial.log")

    def testLegacyPhoneUsesTheRunningQemuSerialFile(self):
        self.legacyPhone()
        sessions = startup_report.phoneSessions(self.connection)
        self.assertEqual(len(sessions), 1)
        self.assertEqual(sessions[0].phone, self.ngage)
        self.assertTrue(sessions[0].running)
        self.assertEqual(sessions[0].serialPath, self.legacy + "/serial")
        self.assertIsNone(startup_report.actualMemory(self.connection, sessions[0]))

    def testActivePhoneDeterminesReportNameHeaderAndSettings(self):
        self.modernPhone()
        files = self.connection.files
        files[self.current + "/serial.log"] = (
            b"28.400 SYBPROP: SysAp::SysAp sets 101f8766/41 = 203\n"
        )
        files[self.previous + "/serial.log"] = b"17.011 Thread OldPhone::Main Panic USER 2\n"
        files[self.current + "/qemu.err"] = b">> qemu-system-arm -m 128M -display none\n"
        (devices.DATA / "memory.json").write_text(
            json.dumps({"srm55": 128, "srm320": 1024}), encoding="utf-8"
        )
        sessions = startup_report.phoneSessions(self.connection)
        with patch.object(startup_report, "datetime") as clock, redirect_stdout(StringIO()):
            clock.now.return_value = datetime(2026, 12, 26, 6, 38, 47, 28078)
            selected = startup_report.chooseSession(sessions)
            output = startup_report.writeReport(self.connection, selected)
        self.assertEqual(output, self.folder / "Startup-RM-55-20261226-063847-028078.txt")
        report = output.read_text(encoding="utf-8")
        self.assertIn("Nokia N93 / RM-55", report)
        self.assertIn("Source: Active phone", report)
        self.assertIn("Firmware 11.0.034", report)
        self.assertIn("Firmware variant abcdef012345", report)
        self.assertIn("Phone RAM at startup: 128 MiB", report)
        self.assertIn("srm55 override: 128 MiB", report)
        self.assertIn("Standby", report)
        for staleValue in ("N95", "RM-320", "srm320", "OldPhone", "012345abcdef"):
            self.assertNotIn(staleValue, report)

    def testFatalStateIncludesTheFailedThreadAndTheSubsequentPanicOnlyOnce(self):
        self.modernPhone()
        serialPath = self.current + "/serial.log"
        self.connection.files[serialPath] = (
            b"15.780 SYBPROP: Starter.exe::StarterServer sets 101f8766/41 = 202\n"
            b"16.000 Imei = 123456789012345\n"
            b"16.200 StartupApp - aKeyEvent.iScanCode = 65\n"
            b"17.000 Thread NormalExit::Main Killed 0\n"
            b"18.400 Thread ScreenSaver.exe::Main Killed -1\n"
            b"18.402 Thread ScreenSaver.exe::Main Killed -1\n"
            b"18.414 SYBPROP: Starter.exe::StarterServer sets 101f8766/41 = 252\n"
        )

        def appendPanic(seconds):
            self.connection.files[serialPath] = self.connection.files[serialPath] + (
                b"18.474 Thread Starter.exe::StarterServer Panic ScreenSaver.exe 2\n"
                b"18.475 SYBHACK: system-critical thread Starter.exe::StarterServer "
                b"exited (type 2 reason 2); not faulting\n"
                b"28.000 Thread Later::Worker Panic USER 7\n"
            )

        selected = startup_report.phoneSessions(self.connection)[0]
        with patch.object(startup_report.time, "sleep", appendPanic), redirect_stdout(StringIO()):
            output = startup_report.writeReport(self.connection, selected)
        report = output.read_text(encoding="utf-8")
        failure = "Thread ScreenSaver.exe::Main Killed -1"
        panic = "Thread Starter.exe::StarterServer Panic ScreenSaver.exe 2"
        self.assertEqual(report.count(failure), 1)
        self.assertEqual(report.count(panic), 1)
        self.assertLess(report.index(failure), report.index("Fatal startup state"))
        self.assertLess(report.index("Fatal startup state"), report.index(panic))
        self.assertIn("Exit Starter.exe::StarterServer type 2 reason 2", report)
        for omitted in ("NormalExit", "123456789012345", "iScanCode", "Later::Worker"):
            self.assertNotIn(omitted, report)

    def testReportedRamComesFromTheSelectedPhoneLaunch(self):
        self.modernPhone()
        selected = startup_report.phoneSessions(self.connection)[0]
        files = self.connection.files
        files[self.previous + "/qemu.err"] = b">> qemu-system-arm -m 1024M -display none\n"
        self.assertIsNone(startup_report.actualMemory(self.connection, selected))
        files[self.current + "/qemu.err"] = b">> qemu-system-arm -M syborg -m 128M -display none\n"
        self.assertEqual(startup_report.actualMemory(self.connection, selected), 128)

    def testOnlyRunningPhonesAreNumberedWhenMoreThanOneIsActive(self):
        self.modernPhone()
        self.legacyPhone()
        self.connection.files[self.previous + "/serial.log"] = b"Previous boot\n"
        sessions = startup_report.phoneSessions(self.connection)
        self.assertEqual(len(sessions), 3)
        running = [session for session in sessions if session.running]
        self.assertEqual(len(running), 2)
        output = StringIO()
        with patch("builtins.input", return_value="2"), redirect_stdout(output):
            selected = startup_report.chooseSession(sessions)
        self.assertIs(selected, running[1])
        self.assertIn("N93", output.getvalue())
        self.assertIn("N-Gage QD", output.getvalue())
        self.assertNotIn("N95", output.getvalue())

    def testStoppedPhonesRequireAChoiceAndAllowCancellation(self):
        self.connection.files[self.previous + "/serial.log"] = b"Previous boot\n"
        sessions = startup_report.phoneSessions(self.connection)
        self.assertEqual(len(sessions), 1)
        self.assertFalse(sessions[0].running)
        output = StringIO()
        with patch("builtins.input", return_value=""), redirect_stdout(output):
            self.assertIsNone(startup_report.chooseSession(sessions))
        self.assertIn("N95", output.getvalue())
        with patch("builtins.input", return_value="1"), redirect_stdout(StringIO()):
            self.assertIs(startup_report.chooseSession(sessions), sessions[0])

    def testNoPhoneLogDoesNotPrompt(self):
        sessions = startup_report.phoneSessions(self.connection)
        self.assertEqual(sessions, [])
        with patch("builtins.input") as prompt, redirect_stdout(StringIO()):
            self.assertIsNone(startup_report.chooseSession(sessions))
        prompt.assert_not_called()
