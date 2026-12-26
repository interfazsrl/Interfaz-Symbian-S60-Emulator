"""Package controls with a simulated worker and no connection to a phone."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

from app import Studio
from studio.devices import PHONES, Phone


class FakeRunner(QObject):
    engineChecked = Signal(dict, dict)
    activity = Signal(str, str)
    n95Landscape = Signal(bool)
    btState = Signal(int)
    btFile = Signal(str, bytes)
    btMessage = Signal(str)
    btScan = 0
    cameraAvailable = False
    cameraReady = Signal(bool)
    viewfinder = Signal()
    frame = Signal(QImage)
    message = Signal(str)
    failed = Signal(str)
    success = Signal(str)
    finished = Signal()
    installReady = Signal(bool)
    installError = Signal(str)

    def __init__(self, phone, action, pairs):
        super().__init__()
        self.action = action
        self.pairs = pairs
        self.stopping = False
        self.install = Mock(return_value=True)
        self.setPose = Mock()
        self.send = Mock()

    def start(self):
        pass

    def stop(self):
        self.stopping = True


class TestInstallUI(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.enterContext(patch("app.Runner", FakeRunner))
        self.enterContext(patch("app.poweroff"))
        self.enterContext(patch.object(Phone, "state", Path(__file__)))
        self.enterContext(
            patch("studio.devices.DATA", Path(self.enterContext(TemporaryDirectory())))
        )
        self.picker = self.enterContext(
            patch.object(QFileDialog, "getOpenFileName", return_value=("Game.SISX", ""))
        )
        self.ask = self.enterContext(
            patch.object(QMessageBox, "question", return_value=QMessageBox.Yes)
        )
        self.warning = self.enterContext(patch.object(QMessageBox, "warning"))
        self.studioWindow = Studio()
        self.studioWindow.list.setCurrentRow(
            next(phoneIndex for phoneIndex, phone in enumerate(PHONES) if phone.code == "RM-320")
        )
        self.addCleanup(self.studioWindow.close)
        self.addCleanup(setattr, self.studioWindow, "worker", None)
        self.frame = QImage(240, 320, QImage.Format_RGB32)
        self.frame.fill(0)

    def ready(self):
        self.studioWindow.launch("run")
        session = self.studioWindow.worker
        session.frame.emit(self.frame)
        session.installReady.emit(True)
        return session

    def testFileExplorerReplacesCardActionAcrossProfiles(self):
        window = self.studioWindow
        cards = {"NHL-10", "NHL-8", "NEM-4", "RH-29"}
        for index, phone in enumerate(PHONES):
            with self.subTest(phone=phone.code):
                window.list.setCurrentRow(index)
                self.assertEqual(
                    window.explorer.isEnabled(),
                    bool(phone.engine and (not phone.legacy or phone.code in cards)),
                )
        for code, enabled in [("NHL-10", False), ("RM-807", True)]:
            window.list.setCurrentRow(
                next(phoneIndex for phoneIndex, phone in enumerate(PHONES) if phone.code == code)
            )
            session = self.ready()
            self.assertEqual(window.explorer.isEnabled(), enabled)
            session.finished.emit()

    def testN95PoseAndNativePanelAreIndependent(self):
        window = self.studioWindow
        window.list.setCurrentRow(
            next(phoneIndex for phoneIndex, phone in enumerate(PHONES) if phone.code == "RM-320")
        )
        session = self.ready()
        session.setPose.assert_called_with(0)
        window.rotateLeft.trigger()
        session.setPose.assert_called_with(270)
        self.assertEqual(window.face.quarters(lcd=True), 3)
        session.n95Landscape.emit(True)
        self.assertEqual(window.face.quarters(lcd=True), 1)
        self.assertEqual(window.face.quarters(), 3)
        window.resetRotation.trigger()
        session.setPose.assert_called_with(0)
        window.view.setCurrentText("Media")
        session.setPose.assert_called_with(270)
        self.assertEqual(window.face.quarters(lcd=True), 1)
        with patch.object(window, "key") as route:
            QTest.keyClick(window.face, Qt.Key_Up)
            route.assert_called_with("right", False)
            window.rotateRight.trigger()
            session.setPose.assert_called_with(0)
            session.n95Landscape.emit(False)
            self.assertEqual(window.face.quarters(), 0)
            self.assertEqual(window.face.quarters(lcd=True), 0)
            QTest.keyClick(window.face, Qt.Key_Up)
            route.assert_called_with("up", False)
        session.finished.emit()
        self.assertIsNone(window.face.n95Landscape)

    def testN95ArrowsTrackNativeLandscapeInBothDirections(self):
        window = self.studioWindow
        window.list.setCurrentRow(
            next(phoneIndex for phoneIndex, phone in enumerate(PHONES) if phone.code == "RM-159")
        )
        session = self.ready()
        window.view.setCurrentText("Closed")
        session.n95Landscape.emit(False)
        window.rotateRight.trigger()
        QTest.keyPress(window.face, Qt.Key_Up)
        session.send.assert_called_with("key", "left", True)
        session.n95Landscape.emit(True)
        session.send.assert_called_with("key", "left", False)
        QTest.keyRelease(window.face, Qt.Key_Up)
        self.assertFalse(window.face.down)
        for side, top in (("right", "left"), ("left", "right")):
            with self.subTest(side=side):
                for key, code in (
                    (Qt.Key_Up, "right"),
                    (Qt.Key_Right, "down"),
                    (Qt.Key_Down, "left"),
                    (Qt.Key_Left, "up"),
                ):
                    QTest.keyClick(window.face, key)
                    session.send.assert_called_with("key", code, False)
                window.face.key.emit(top, True)
                session.send.assert_called_with("key", "right", True)
                window.face.key.emit(top, False)
                session.send.assert_called_with("key", "right", False)
                window.rotateLeft.trigger()
                window.rotateLeft.trigger()

    def testInternetIsOptInAndOnlyChangesOnAStoppedPhone(self):
        window = self.studioWindow
        self.assertFalse(window.internet.isChecked())
        self.assertTrue(window.internet.isEnabled())
        window.internet.trigger()
        self.assertTrue(window.layoutSettings.value("virtualSIM", type=bool))
        window.list.setCurrentRow(
            next(phoneIndex for phoneIndex, phone in enumerate(PHONES) if phone.code == "RM-356")
        )
        self.assertTrue(window.internet.isChecked())
        session = self.ready()
        self.assertTrue(session.online)
        self.assertFalse(window.internet.isEnabled())
        session.finished.emit()
        window.internet.trigger()
        self.assertFalse(window.layoutSettings.value("virtualSIM", type=bool))

    def testOperatorIsSharedAndIndependentOfInternetPermission(self):
        from studio.operator_dialog import DEFAULT_OPERATOR, OperatorDialog, operatorName

        window = self.studioWindow
        self.assertEqual(operatorName(window.layoutSettings), "Interfaz NET")
        dialog = OperatorDialog(window, window.layoutSettings)
        dialog.name.setText("L'été 4G")
        dialog.accept()
        for phoneIndex, phone in enumerate(PHONES):
            window.list.setCurrentRow(phoneIndex)
            self.assertTrue(window.operatorAction.isEnabled(), phone.code)
            self.assertFalse(window.internet.isChecked())
        window.internet.trigger()
        session = self.ready()
        self.assertEqual(session.operator, "L'été 4G")
        self.assertFalse(window.operatorAction.isEnabled())
        session.finished.emit()
        dialog = OperatorDialog(window, window.layoutSettings)
        self.assertEqual(dialog.name.text(), "L'été 4G")
        dialog.resetName()
        dialog.reject()
        self.assertEqual(operatorName(window.layoutSettings), "L'été 4G")
        dialog.name.clear()
        dialog.accept()
        self.assertEqual(operatorName(window.layoutSettings), DEFAULT_OPERATOR)

    def test808LockSwitchAndTouchAfterTwoBluetoothReceipts(self):
        window = self.studioWindow
        window.list.setCurrentRow(
            next(phoneIndex for phoneIndex, phone in enumerate(PHONES) if phone.code == "RM-807")
        )
        self.assertFalse(window.screenLock.isVisible())
        window.bluetooth.trigger()
        session = self.ready()
        self.assertTrue(window.screenLock.isVisible())
        self.assertEqual(window.screenLock.shortcut().toString(), "Ctrl+L")
        window.bluetoothDialog()
        for _ in range(2):
            session.btMessage.emit("Bluetooth file accepted by the phone.")
            session.send.reset_mock()
            window.face.touch.emit(25000, 21000, True)
            window.face.touch.emit(25000, 21000, False)
            self.assertEqual(
                [sendCall.args for sendCall in session.send.call_args_list],
                [("ptr", 25000, 21000, True), ("ptr", 25000, 21000, False)],
            )
        session.send.reset_mock()
        QTest.keyClick(window.face, Qt.Key_F13)
        window.screenLock.trigger()
        QTest.qWait(250)
        self.assertEqual(
            [sendCall.args for sendCall in session.send.call_args_list],
            [("key", "f13", True), ("key", "f13", False)] * 2,
        )
        session.finished.emit()
        self.assertFalse(window.screenLock.isVisible())
        window.bluetooth.trigger()

    def testBluetoothAvailableForEveryBundledPhone(self):
        window = self.studioWindow
        for phoneIndex, candidatePhone in enumerate(PHONES):
            window.list.setCurrentRow(phoneIndex)
            self.assertTrue(window.bluetooth.isEnabled(), candidatePhone.code)
            self.assertFalse(window.bluetooth.isChecked(), candidatePhone.code)
            window.bluetooth.trigger()
            self.assertTrue(window.bluetooth.isChecked(), candidatePhone.code)
            window.bluetooth.trigger()

    def testRunningPhoneLogsEventsWithoutASidebarClockOrScanBanner(self):
        window = self.studioWindow
        window.bluetooth.trigger()
        session = self.ready()
        self.assertTrue(window.fpsTimer.isActive())
        self.assertFalse(window.activity.isVisible())
        window.fpsTimer.timeout.emit()
        self.assertFalse(hasattr(window, "note"))
        session.btState.emit(3)
        session.activity.emit("Bluetooth", "Host scan completed (1 device)")
        session.btMessage.emit("Transfer cancelled.")
        self.assertEqual(window.info.text(), "")
        window.logAction.trigger()
        self.assertTrue(window.activity.isVisible())
        self.assertFalse(window.activity.isModal())
        history = window.activity.log.toPlainText()
        self.assertIn("First frame", history)
        self.assertIn("Host scan completed (1 device)", history)
        self.assertIn("Transfer cancelled.", history)
        window.activity.close()
        session.finished.emit()
        self.assertFalse(window.fpsTimer.isActive())
        self.assertIn("Stopped", window.activity.log.toPlainText())

    def testBluetoothFollowsProfileAndSecondPhoneUsesSeparateDrives(self):
        window = self.studioWindow
        self.assertFalse(window.bluetooth.isChecked())
        window.bluetooth.trigger()
        try:
            session = self.ready()
            self.assertTrue(session.bluetooth)
            self.assertFalse(window.bluetooth.isEnabled())
            session.btScan = 3
            session.btState.emit(3)
            dialog = window.bluetoothDialog()
            self.assertEqual(dialog.peer.text(), "Open another virtual phone")
            self.assertEqual(dialog.receive.text(), "Receive on host")
            self.assertTrue(dialog.note.isHidden())
            self.assertTrue(dialog.upload.isEnabled())
            self.assertTrue(dialog.peer.isEnabled())
            dialog.peer.click()
            other = window.companion
            self.assertIsNotNone(other)
            self.addCleanup(other.close)
            self.assertFalse(other.bluetooth.isChecked())
            other.list.setCurrentRow(window.list.currentRow())
            self.assertFalse(other.start.isEnabled())
            self.assertFalse(other.explorer.isEnabled())
            other.close()
            self.assertIsNone(window.companion)
            self.assertTrue(window.ram.isEnabled())
            session.btFile.emit("test.txt", b"hello")
            self.assertEqual(dialog.pending, [("test.txt", b"hello")])
            dialog.discard()
            session.finished.emit()
            self.assertFalse(dialog.upload.isEnabled())
        finally:
            window.layoutSettings.remove("bluetooth/" + window.phone.profileId)
            window.layoutSettings.sync()

    def testRequiresBothFrameAndConnectionAndResetsEachRun(self):
        self.studioWindow.launch("run")
        session = self.studioWindow.worker
        session.installReady.emit(True)
        self.assertFalse(self.studioWindow.package.isEnabled())
        session.frame.emit(self.frame)
        self.assertTrue(self.studioWindow.package.isEnabled())
        self.studioWindow.activate()
        self.assertFalse(self.studioWindow.package.isEnabled())
        session.finished.emit()
        self.assertIsNone(self.studioWindow.worker)
        self.studioWindow.launch("run")
        self.studioWindow.worker.frame.emit(self.frame)
        self.assertFalse(self.studioWindow.package.isEnabled())
        self.assertIn("Waiting", self.studioWindow.package.toolTip())

    def testConfirmsOnePackageAndKeepsPhoneRunning(self):
        session = self.ready()
        self.studioWindow.sendPackage()
        self.assertIn("*.sis *.sisx", self.picker.call_args.args[3])
        prompt = self.ask.call_args.args[2]
        for text in ("Game.SISX", "Nokia N95 8GB", "RM-320", "Symbian installer"):
            self.assertIn(text, prompt)
        self.assertEqual(self.ask.call_args.args[-1], QMessageBox.Cancel)
        self.assertIs(self.studioWindow.worker, session)
        self.assertFalse(session.stopping)
        self.assertFalse(self.studioWindow.package.isEnabled())
        self.studioWindow.state()
        self.studioWindow.sendPackage()
        session.install.assert_called_once_with(Path("Game.SISX"))
        session.installReady.emit(True)
        self.assertTrue(self.studioWindow.package.isEnabled())

    def testCancelOrWrongExtensionSendsNothing(self):
        session = self.ready()
        self.ask.return_value = QMessageBox.Cancel
        self.studioWindow.sendPackage()
        self.picker.return_value = ("Other.jar", "")
        self.studioWindow.sendPackage()
        self.warning.assert_called_once()
        self.ask.assert_called_once()
        session.install.assert_not_called()
        self.assertTrue(self.studioWindow.package.isEnabled())

    def testDisconnectedDuringConfirmation(self):
        session = self.ready()

        def disconnect(*args):
            session.installReady.emit(False)
            return QMessageBox.Yes

        self.ask.side_effect = disconnect
        self.studioWindow.sendPackage()
        session.install.assert_not_called()
        self.warning.assert_called_once()
        self.assertFalse(self.studioWindow.package.isEnabled())

    def testPhoneStoppedDuringPickerDoesNotTriggerAnOfflineCopy(self):
        session = self.ready()

        def finish(*args):
            session.finished.emit()
            return "Game.sis", ""

        self.picker.side_effect = finish
        self.studioWindow.sendPackage()
        self.ask.assert_not_called()
        self.warning.assert_called_once()
        session.install.assert_not_called()
        self.assertIsNone(self.studioWindow.worker)

    def testFileBecameUnavailableBeforeTransfer(self):
        session = self.ready()
        self.picker.return_value = ("App.sis", "")
        session.install.side_effect = FileNotFoundError("App.sis is missing.")
        self.studioWindow.sendPackage()
        self.assertIn("App.sis is missing.", self.warning.call_args.args)
        self.assertFalse(session.stopping)
        self.assertTrue(self.studioWindow.package.isEnabled())

    def testErrorIsReportedWithoutEndingTheRun(self):
        session = self.ready()
        self.studioWindow.sendPackage()
        session.installReady.emit(False)
        session.installError.emit("Could not send file.")
        self.assertIn("Could not send file.", self.warning.call_args.args)
        self.assertIs(self.studioWindow.worker, session)
        self.assertIsNone(self.studioWindow.problem)
        self.assertFalse(self.studioWindow.package.isEnabled())
        session.installReady.emit(True)
        self.assertTrue(self.studioWindow.package.isEnabled())

    def testOfflinePickerKeepsMultipleFilesAndJava(self):
        names = ["Game.sis", "Game.sisx", "App.jar", "App.jad"]
        with patch.object(QFileDialog, "getOpenFileNames", return_value=(names, "")):
            self.studioWindow.sendPackage()
        self.assertEqual(self.studioWindow.worker.action, "package")
        self.assertEqual(
            self.studioWindow.worker.pairs, [(Path(fileName), fileName) for fileName in names]
        )
        self.assertFalse(self.studioWindow.package.isEnabled())
        self.ask.assert_not_called()

    def testMmcPhoneAllowsOfflinePackageTransfer(self):
        self.studioWindow.list.setCurrentRow(
            next(phoneIndex for phoneIndex, phone in enumerate(PHONES) if phone.code == "NHL-10")
        )
        self.assertTrue(self.studioWindow.package.isEnabled())
        self.ready()
        self.assertFalse(self.studioWindow.package.isEnabled())

    def testLivePackageSupportDoesNotEnableLivePhotoCopy(self):
        session = self.ready()
        with patch("studio.camera.CameraDialog") as dialog:
            dialog.return_value.transferPath = None
            self.studioWindow.cameraDialog()
        dialog.assert_called_once_with(self.studioWindow, canTransfer=False, liveRunner=session)
        self.assertIs(self.studioWindow.worker, session)
        dialog.return_value.exec.assert_not_called()
        dialog.return_value.show.assert_called_once()

    def testCameraFollowsViewfinderWithoutOpeningADialogOrRestartingAfterStop(self):
        window = self.studioWindow
        session = self.ready()
        with patch("studio.camera.CameraDialog") as factory:
            session.viewfinder.emit()
            factory.assert_not_called()
            session.viewfinder.emit()
            session.viewfinder.emit()
            dialog = factory.return_value
            dialog.startAutomatic.assert_called_once()
            dialog.show.assert_not_called()
            window.stopCamera()
            dialog.reject.assert_called_once()
            session.viewfinder.emit()
            dialog.startAutomatic.assert_called_once()
            window.viewfinderClosed()
            dialog.endAutomatic.assert_called_once()
            session.viewfinder.emit()
            session.viewfinder.emit()
            self.assertEqual(dialog.startAutomatic.call_count, 2)
            window.autoCamera.setChecked(False)
            try:
                session.viewfinder.emit()
                session.viewfinder.emit()
                self.assertEqual(dialog.startAutomatic.call_count, 2)
            finally:
                window.autoCamera.setChecked(True)
                window.cameraWindow = None

    def testN95ShutterClosesBothContactsAndPreservesAManualHalfPress(self):
        from unittest.mock import call

        window = self.studioWindow
        for model in ("RM-159", "RM-320"):
            window.list.setCurrentRow(
                next(phoneIndex for phoneIndex, phone in enumerate(PHONES) if phone.code == model)
            )
            session = self.ready()
            session.send = Mock()
            expected = [
                call("key", "f15", True),
                call("key", "f16", True),
                call("key", "f16", False),
                call("key", "f15", False),
            ]
            for inputs in (["f16"], ["f15", "f16"], ["f16", "f15"]):
                session.send.reset_mock()
                for key in inputs:
                    window.key(key, True)
                for key in reversed(inputs):
                    window.key(key, False)
                self.assertEqual(session.send.call_args_list, expected)
            session.finished.emit()

    def testN95PhoneShutterIsEnabledByTheNativeViewfinder(self):
        from PySide6.QtTest import QTest

        from studio.camera import CameraDialog

        session = self.ready()
        session.cameraAvailable = True
        session.cameraFrame = Mock(return_value=True)
        session.send = Mock()
        with patch("studio.camera.QMediaDevices", None):
            dialog = CameraDialog(self.studioWindow, canTransfer=False, liveRunner=session)
        self.addCleanup(dialog.close)
        self.assertFalse(dialog.shutter.isEnabled())
        dialog.sharing = True
        dialog._received()
        self.assertTrue(dialog.shutter.isEnabled())
        dialog.shutter.click()
        self.assertIn("f16", self.studioWindow.face.down)
        QTest.qWait(260)
        self.assertNotIn("f16", self.studioWindow.face.down)
        self.assertEqual(session.send.call_count, 4)
        dialog.share.click()
        self.assertFalse(dialog.shutter.isEnabled())

    def testRunningN93PreviewKeepsPhoneInteractive(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest

        from studio.camera import CameraDialog

        window = self.studioWindow
        window.setAttribute(Qt.WA_DontShowOnScreen)
        window.show()
        window.list.setCurrentRow(
            next(phoneIndex for phoneIndex, phone in enumerate(PHONES) if phone.code == "RM-55")
        )
        session = self.ready()

        def make(*args, **kwargs):
            cameraDialog = CameraDialog(*args, **kwargs)
            cameraDialog.setAttribute(Qt.WA_DontShowOnScreen)
            return cameraDialog

        with (
            patch("studio.camera.CameraDialog", side_effect=make),
            patch("studio.camera.QMediaDevices", None),
        ):
            window.camera.trigger()
            preview = window.cameraWindow
            self.assertTrue(preview.isVisible())
            self.assertFalse(preview.isModal())
            self.assertIsNone(self.app.activeModalWidget())
            self.assertFalse(preview.canTransfer)
            self.assertIs(preview.liveRunner, session)
            window.camera.trigger()
            self.assertIs(window.cameraWindow, preview)
            QTest.mouseClick(window.start, Qt.LeftButton)
            self.assertTrue(session.stopping)
            session.finished.emit()
            self.assertIsNone(window.cameraWindow)
            self.assertFalse(preview.isVisible())

    def testStoppedCameraTransferIsBoundToSelectedPhone(self):
        from PySide6.QtCore import Qt

        from studio.camera import CameraDialog

        window = self.studioWindow
        first = CameraDialog(window, True)
        second = CameraDialog(window, True)
        for dialog in (first, second):
            dialog.setAttribute(Qt.WA_DontShowOnScreen)
        with patch("studio.camera.CameraDialog", side_effect=[first, second]):
            window.cameraDialog()
            self.assertFalse(first.isModal())
            window.list.setCurrentRow(
                next(
                    phoneIndex
                    for phoneIndex, candidatePhone in enumerate(PHONES)
                    if candidatePhone.code == "RM-55"
                )
            )
            self.assertIsNone(window.cameraWindow)
            self.assertIsNone(window.worker)
            window.cameraDialog()
            second.transferPath = Path("photo.jpg")
            second.accept()
            self.assertIsNone(window.cameraWindow)
            self.assertEqual(window.worker.action, "photo")
            self.assertEqual(window.worker.pairs, [(Path("photo.jpg"), "photo.jpg")])
