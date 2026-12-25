"""Synthetic package fixtures. Never start an engine or read local firmware."""

import json
import struct
import zlib
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import MagicMock, Mock, patch

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QAction
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QListWidget, QWidget

import studio_packages as helper
from studio.devices import PHONES
from studio.package_dialog import InstallJob, openInstaller


def phone(code):
    return next(candidatePhone for candidatePhone in PHONES if candidatePhone.code == code)


def sample(path, uid=0xE0001234):
    name = r"!:\Sys\Bin\Game.exe".encode("utf-16le")
    controller = struct.pack("<II", 1, len(name)) + name
    body = struct.pack("<IQ", 1, len(controller)) + zlib.compress(controller)
    fields = struct.pack("<IIHHII", 33, 2, 0, 0, 3, len(body)) + body
    path.write_bytes(struct.pack("<6I", 0x10201A7A, 0, uid, 0, 12, len(fields)) + fields)
    return path


class TestIdentification(TestCase):
    def setUp(self):
        self.path = sample(Path(self.enterContext(TemporaryDirectory())) / "game.sisx")
        self.client = Mock()
        self.done = Mock()
        self.done.wait.return_value = False
        self.api = self.enterContext(patch.object(helper, "agent"))
        self.install = self.enterContext(patch.object(helper, "install"))

    def testUidAndTargetReadFromCompressedController(self):
        self.assertEqual(helper.packageInfo(self.path), (0xE0001234, {"game.exe"}))
        self.path.write_bytes(self.path.read_bytes()[:-2])
        self.assertEqual(helper.packageInfo(self.path), (0xE0001234, set()))
        self.path.write_bytes(b"bad")
        self.assertEqual(helper.packageInfo(self.path), (None, set()))

    def testLaunchRegisteredTargetEvenIfPackageAndAppUidsDiffer(self):
        items = [
            {"uid": "0xE0001235", "path": r"E:\sys\bin\Game.exe"},
            {"uid": "abcd", "path": r"C:\sys\bin\Unrelated.exe"},
        ]
        self.api.side_effect = [
            {"items": []},
            RuntimeError("ls: error -12 GetDir failed"),
            {"items": [{"name": "0000.reg", "type": "file"}]},
            {"items": items},
            {"uid": "e0001235"},
        ]
        self.assertEqual(helper.perform(self.client, self.path, True, self.done), "Launched")
        self.install.assert_called_once_with(self.client, self.path, self.done)
        self.api.assert_called_with(self.client, "launch", ["e0001235"], timeout=12)

    def testCancellationReinstallOrUnrelatedAppDoesNotTriggerLaunch(self):
        apps = {0xE0001234: r"e:\sys\bin\game.exe"}
        self.assertIsNone(helper.chooseApp(helper.packageInfo(self.path), None, apps, False))
        self.assertIsNone(
            helper.chooseApp(
                helper.packageInfo(self.path), {}, {5: r"e:\sys\bin\unexpected.exe"}, False
            )
        )
        with (
            patch.object(helper, "registry", return_value=("old",)),
            patch.object(helper, "applications", return_value=apps),
        ):
            self.assertEqual(
                helper.perform(self.client, self.path, True, self.done),
                "Installation not confirmed",
            )
            self.api.assert_not_called()

    def testUnavailableRegistryDoesNotBlockInstall(self):
        self.api.side_effect = RuntimeError("Services busy")
        self.assertEqual(
            helper.perform(self.client, self.path, True, self.done), "Installation not confirmed"
        )
        self.install.assert_called_once_with(self.client, self.path, self.done)

    def testTransportStagesAndCleansUpEvenOnError(self):
        ssh = MagicMock()
        sftp = ssh.open_sftp.return_value.__enter__.return_value
        channel = ssh.get_transport.return_value.open_session.return_value
        channel.makefile.return_value = [
            b'STUDIO ["message", "Check the phone"]\n',
            b'{"error":"Access denied"}\n',
        ]
        token = "ifz_" + "1" * 20 + ".sisx"
        session = SimpleNamespace(stopping=False, instance="srm320", stage=Mock(return_value=token))
        with (
            patch("studio.package_dialog.connect") as connect,
            patch("studio.package_dialog.publishHelper"),
        ):
            connect.return_value.__enter__.return_value = ssh
            job = InstallJob(None, session, self.path, True)
            job.run()
            self.assertEqual(job.result, "Failed: Access denied")
            channel.exec_command.assert_called_once_with(
                "cd engine && python3 -B -u studio_packages.py srm320 " + token + " 1"
            )
            sftp.remove.assert_called_once_with("engine/build/instances/srm320/" + token)


class FakeWindow(QWidget):
    windows = set()
    openCompanions = set()
    profileError = None

    def __init__(self, _error=None, *, auxiliary=False):
        super().__init__()
        self.windows.add(self)
        self.auxiliary = auxiliary
        self.list = QListWidget(self)
        self.list.addItems([candidatePhone.title for candidatePhone in PHONES])
        self.list.setCurrentRow(PHONES.index(phone("RM-320")))
        self.package = QAction(self)
        self.record = Mock()
        self.packageState = Mock()
        self.face = SimpleNamespace(frame=Mock())
        self.face.frame.isNull.return_value = False
        self.worker = None
        self.liveReady = self.sendingPackage = False

    @property
    def phone(self):
        return PHONES[self.list.currentRow()]

    def activate(self):
        self.worker = SimpleNamespace(action="run", stopping=False, model=self.phone)
        self.liveReady = True


class FakeJob(QObject):
    progress = Signal(str)
    finished = Signal()
    calls = []

    def __init__(self, parent, session, path, launch):
        super().__init__(parent)
        self.calls.append((session.model.code, path.name, launch))
        if launch:
            self.result = "Launched"
        else:
            self.result = "Installed"

    def start(self):
        QTimer.singleShot(0, self.finished.emit)


class TestPackageDialog(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.data = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch("studio.devices.DATA", self.data))
        self.enterContext(patch("studio.package_dialog.InstallJob", FakeJob))
        for code in ("RM-320", "RM-55", "NHL-10", "RM-84"):
            model = phone(code)
            model.state.parent.mkdir(exist_ok=True, parents=True)
            model.state.write_text(json.dumps({"model": model.engine, "firmware": model.version}))
        self.studio = FakeWindow()
        self.file = sample(self.data / "Game.SISX")
        self.packageDialog = openInstaller(self.studio)
        self.packageDialog.setPackage(self.file)

    def tearDown(self):
        self.packageDialog.close()
        for window in list(FakeWindow.windows):
            window.close()
            window.deleteLater()
        FakeWindow.windows.clear()
        FakeWindow.openCompanions.clear()
        FakeJob.calls.clear()
        QTest.qWait(1)

    def testEligibleProfilesAndExactLabels(self):
        packageDialog = self.packageDialog
        self.assertFalse(packageDialog.isModal())
        self.assertTrue(packageDialog.devices.isHidden())
        self.assertEqual(packageDialog.more.text(), "Also install this package on more devices")
        self.assertEqual(packageDialog.runAfter.text(), "Run the package")
        packageDialog.more.setChecked(True)
        self.assertFalse(packageDialog.devices.isHidden())
        self.assertEqual(
            {candidatePhone.code for candidatePhone in packageDialog.options},
            {"RM-55", "NHL-10", "RM-84"},
        )
        self.assertTrue(packageDialog.options[phone("RM-84")].isDisabled())
        packageDialog.options[phone("RM-55")].setCheckState(0, Qt.Checked)
        self.assertEqual(
            packageDialog.runAfter.text(), "Run the package after install on all the devices"
        )
        packageDialog.runAfter.setChecked(True)
        self.assertFalse(packageDialog.copy.isEnabled())
        packageDialog.more.setChecked(False)
        self.assertEqual(packageDialog.selected(), [self.studio.phone])
        packageDialog.setPackage(self.data / "App.jar")
        self.assertFalse(packageDialog.runAfter.isEnabled())
        self.assertFalse(packageDialog.runAfter.isChecked())
        self.assertEqual(packageDialog.install.text(), r"Copy to E:\Install")

    def testDeviceActionOpensInstallerBoundToCurrentPhone(self):
        from app import Studio

        with patch("app.poweroff"), patch("app.Runner") as runner:
            window = Studio()
            try:
                window.list.setCurrentRow(PHONES.index(phone("RM-320")))
                window.package.trigger()
                dialog = window.packageDialog
                self.assertIsNotNone(dialog)
                self.assertEqual(dialog.phone.code, "RM-320")
                self.assertFalse(dialog.isModal())
                window.list.setCurrentRow(PHONES.index(phone("RM-55")))
                self.assertIsNone(window.packageDialog)
                runner.assert_not_called()
            finally:
                window.close()

    def testQueueReusesRunningPhoneAndStartsOneAuxiliaryWindow(self):
        self.studio.activate()
        session = self.studio.worker
        packageDialog = self.packageDialog
        packageDialog.more.setChecked(True)
        packageDialog.options[phone("RM-55")].setCheckState(0, Qt.Checked)
        packageDialog.runAfter.setChecked(True)
        packageDialog.install.click()
        self.assertIs(openInstaller(self.studio), packageDialog)
        self.assertTrue(packageDialog.busy)
        self.assertEqual(len(FakeJob.calls), 1)
        QTest.qWait(50)
        self.assertFalse(packageDialog.busy)
        self.assertIs(self.studio.worker, session)
        self.assertEqual(
            FakeJob.calls, [("RM-320", "Game.SISX", True), ("RM-55", "Game.SISX", True)]
        )
        self.assertEqual(
            [row.text(1) for row in packageDialog.rows.values()], ["Launched", "Launched"]
        )
        self.assertTrue(next(iter(self.studio.openCompanions)).auxiliary)

    def testCancelRemainingNeverStartsExtraDevice(self):
        packageDialog = self.packageDialog
        packageDialog.more.setChecked(True)
        packageDialog.options[phone("RM-55")].setCheckState(0, Qt.Checked)
        packageDialog.install.click()
        self.assertFalse(self.studio.close())
        packageDialog.reject()
        QTest.qWait(50)
        self.assertEqual(FakeJob.calls, [("RM-320", "Game.SISX", False)])
        self.assertEqual(packageDialog.rows[phone("RM-55")].text(1), "Skipped")
        self.assertFalse(packageDialog.busy)
