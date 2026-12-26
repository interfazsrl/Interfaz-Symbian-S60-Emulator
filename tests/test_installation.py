"""Verify isolated release trees and the startup sequence, never a user's VM."""

import stat
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import MagicMock, patch

import studio
from studio import import_report, installation
from studio.devices import PHONES
from studio.runner import Runner


class InstallationTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        for name in (
            "runtime/python.exe",
            "guest/bootstrap.sh",
            "bridge.py",
            "studio/runner.py",
            "vendor/qembian/tools/device.py",
            ".local/preferences.json",
        ):
            target = self.root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b"fixture")

    def testPortableChecksOnlyItsOwnInputsAndDetectsReplacedOrMissingFiles(self):
        files = installation.inventory(self.root)
        self.assertNotIn(".local/preferences.json", files)
        self.assertNotIn("studio/release-files.json", files)
        installation.writeManifest(self.root, {studio.__version__: files})
        first = installation.verifyPackage(self.root)
        (self.root / ".local/preferences.json").write_text("new settings")
        self.assertEqual(installation.verifyPackage(self.root), first)
        target = self.root / "guest/bootstrap.sh"
        target.write_bytes(b"changed tool")
        with self.assertRaisesRegex(RuntimeError, r"guest/bootstrap.sh"):
            installation.verifyPackage(self.root)
        target.unlink()
        with self.assertRaisesRegex(RuntimeError, r"guest/bootstrap.sh"):
            installation.verifyPackage(self.root)
        self.assertEqual((self.root / ".local/preferences.json").read_text(), "new settings")

    def testWrongReleaseOrInvalidManifestFailsBeforeUse(self):
        for contents in ({}, {"old": installation.inventory(self.root)}, {studio.__version__: {}}):
            installation.writeManifest(self.root, contents)
            with self.assertRaisesRegex(RuntimeError, "manifest"):
                installation.verifyPackage(self.root)
        for name in ("../app.py", "/root/path", ".local/vm", "studio/../.local/vm", r"C:\host"):
            self.assertFalse(installation.managedInput(name))

    def testFailedPreflightPreventsUploadAndDoesNotSavePhoneState(self):
        model = next(phone for phone in PHONES if phone.code == "RM-320")
        with (
            patch("studio.runner.DATA", self.root),
            patch("studio.runner.storageMb", return_value=(0, 0)),
            patch("studio.runner.connect") as connect,
            patch("studio.environment.hostFacts", return_value={}),
            patch("studio.environment.readGuestFacts", return_value={}),
            patch.object(installation, "verifyLocal", return_value=["Host"]),
            patch.object(installation, "verifyEngine", side_effect=RuntimeError("Tool missing")),
            patch("studio.runner.saveJson") as save,
            patch.object(Runner, "upload") as upload,
        ):
            worker = Runner(model, "build")
            with self.assertRaisesRegex(RuntimeError, "Tool missing"):
                worker.checkedJob()
            connect.assert_called_once()
            upload.assert_not_called()
            save.assert_not_called()
            report = (self.root / "last-error.txt").read_text(encoding="utf-8")
            self.assertIn("Engine check: Tool missing", report)

    def testComposerReportReadsOnlyTheFixedPathAndRedactsPrivateData(self):
        connection = MagicMock()
        content = (
            b"patch 00112233: dead -> beef\n"
            b"password=example\n"
            b"C:\\Users\\Someone\\input\n"
            b"ROM bases differ\n"
        )
        info = SimpleNamespace(st_size=len(content), st_mode=stat.S_IFREG, st_mtime=123)
        connection.lstat.return_value = info
        connection.open.return_value = BytesIO(content)
        timestamp, result = import_report.readComposer(connection)
        self.assertEqual(timestamp, 123)
        self.assertEqual(result, ["ROM bases differ"])
        connection.open.assert_called_once_with("engine/build/logs/device-compose.txt", "rb")
        connection.lstat.return_value = SimpleNamespace(st_mode=stat.S_IFLNK)
        with self.assertRaises(ValueError):
            import_report.readComposer(connection)
        self.assertEqual(connection.open.call_count, 1)
