"""Exercise opt-in live camera sharing with synthetic images and devices."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from studio import camera
from studio.design import STYLE


class Runner(QObject):
    cameraReady = Signal(bool)
    cameraReceipt = Signal()

    def __init__(self):
        super().__init__()
        self.cameraAvailable = True
        self.cameraFrame = Mock(return_value=True)

    def available(self, ready):
        self.cameraAvailable = ready
        self.cameraReady.emit(ready)


class LiveCameraTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        device = Mock()
        device.id.return_value = b"synthetic"
        device.description.return_value = "Test camera"
        devices = Mock()
        devices.videoInputs.return_value = [device]
        self.clock = Mock()
        self.clock.monotonic.return_value = 10.0
        self.camera = Mock()
        self.camera.return_value.isActive.return_value = True
        self.frame = Mock()
        self.frame.isValid.return_value = True
        sink = Mock()
        sink.return_value.videoFrame.return_value = self.frame
        self.enterContext(
            patch.multiple(
                camera,
                DATA=folder,
                time=self.clock,
                QMediaDevices=devices,
                QCamera=self.camera,
                QMediaCaptureSession=Mock(),
                QVideoSink=sink,
            )
        )
        self.runner = Runner()
        self.send = self.runner.cameraFrame

    def dialog(self):
        cameraDialog = camera.CameraDialog(None, canTransfer=False, liveRunner=self.runner)
        cameraDialog.setAttribute(Qt.WA_DontShowOnScreen)
        cameraDialog.setStyleSheet(STYLE)
        cameraDialog.resize(580, 455)
        cameraDialog.show()
        self.addCleanup(cameraDialog.close)
        self.assertTrue(cameraDialog.share.isVisible())
        self.assertEqual(cameraDialog.share.isEnabled(), self.runner.cameraAvailable)
        self.camera.assert_not_called()
        self.send.assert_not_called()
        return cameraDialog

    def render(self, cameraDialog, now=10.0, color="#123456"):
        self.clock.monotonic.return_value = now
        image = QImage(1280, 720, QImage.Format_RGB32)
        image.fill(color)
        self.frame.toImage.return_value = image
        cameraDialog._frame()
        return image

    def preview(self):
        cameraDialog = self.dialog()
        cameraDialog.source.setCurrentIndex(0)
        self.camera.assert_not_called()
        cameraDialog.start.click()
        self.assertEqual(cameraDialog.share.isEnabled(), self.runner.cameraAvailable)
        self.render(cameraDialog)
        self.assertTrue(cameraDialog.capture.isEnabled())
        self.send.assert_not_called()
        return cameraDialog

    def testAutomaticCaptureWithoutAWindowAndCleanupOnCloseOrRevoke(self):
        cameraDialog = camera.CameraDialog(None, canTransfer=False, liveRunner=self.runner)
        self.addCleanup(cameraDialog.close)
        events = []
        cameraDialog.previewing.connect(events.append)
        cameraDialog.startAutomatic()
        self.assertFalse(cameraDialog.isVisible())
        self.assertTrue(cameraDialog.sharing)
        self.render(cameraDialog)
        self.send.assert_called_once()
        cameraDialog.endAutomatic()
        self.send.assert_called_with(None)
        self.assertFalse(cameraDialog.sharing)
        self.assertIsNone(cameraDialog.camera)
        cameraDialog.startAutomatic()
        self.runner.cameraReady.emit(False)
        self.assertIsNone(cameraDialog.camera)
        self.assertEqual(events, [True, False, True, False])

    def testAutomaticCaptureUsesDefaultAndNeverSwitchesAMissingSavedCamera(self):
        usb = Mock()
        usb.id.return_value = b"usb"
        usb.description.return_value = "USB camera"
        builtIn = camera.QMediaDevices.videoInputs.return_value[0]
        camera.QMediaDevices.videoInputs.return_value = [builtIn, usb]
        camera.QMediaDevices.defaultVideoInput.return_value = usb
        cameraDialog = self.dialog()
        self.assertEqual(cameraDialog.source.currentIndex(), 1)
        cameraDialog.settings = Mock()
        cameraDialog._rememberSource(0)
        cameraDialog.settings.setValue.assert_called_once_with("cameraSource", b"synthetic".hex())
        cameraDialog.settings.value.return_value = b"synthetic".hex()
        cameraDialog._sources()
        self.assertEqual(cameraDialog.source.currentIndex(), 0)
        camera.QMediaDevices.videoInputs.return_value = [usb]
        cameraDialog._sources()
        self.assertEqual(cameraDialog.source.currentIndex(), -1)
        errors = []
        cameraDialog.cameraError.connect(errors.append)
        cameraDialog.startAutomatic()
        self.camera.assert_not_called()
        self.assertIn("No camera selected", errors[0])

    def testOneClickStartsVideoAndReceiptExpires(self):
        cameraDialog = self.dialog()
        cameraDialog.share.click()
        self.assertTrue(cameraDialog.sharing)
        self.assertTrue(cameraDialog.timer.isActive())
        self.assertIn("Waiting", cameraDialog.liveNote.text())
        self.render(cameraDialog)
        self.send.assert_called_once()
        self.runner.cameraReceipt.emit()
        self.assertIn("receiving video", cameraDialog.liveNote.text())
        self.render(cameraDialog, 12.5)
        self.assertIn("Waiting", cameraDialog.liveNote.text())
        cameraDialog.close()
        self.send.assert_called_with(None)
        self.camera.return_value.stop.assert_called_once()

    def testExplicitOptInNativeSizeAndLatestFrameAtMostTenFps(self):
        cameraDialog = self.preview()
        self.assertTrue(cameraDialog.share.isEnabled())
        cameraDialog.share.click()
        self.assertEqual(cameraDialog.share.text(), "Stop sharing")
        self.assertIn("Sharing", cameraDialog.liveNote.text())
        self.send.assert_called_once_with(cameraDialog.preview.image)
        self.render(cameraDialog, 10.04)
        self.render(cameraDialog, 10.08)
        self.assertEqual(self.send.call_count, 1)
        latest = self.render(cameraDialog, 10.12, "#def012")
        self.assertEqual(self.send.call_count, 2)
        sent = self.send.call_args.args[0]
        self.assertEqual(sent.size(), latest.size())
        self.assertEqual(sent.pixelColor(0, 0).name(), "#def012")
        cameraDialog.share.click()
        self.send.assert_called_with(None)
        self.assertTrue(cameraDialog.timer.isActive())
        self.render(cameraDialog, 11)
        self.assertEqual(self.send.call_count, 3)
        cameraDialog.start.click()
        self.assertEqual(self.send.call_count, 3)

    def testNegotiationAndReconnectNeverStartSharing(self):
        self.runner.available(False)
        cameraDialog = self.preview()
        self.assertFalse(cameraDialog.share.isEnabled())
        self.assertIn("unavailable", cameraDialog.liveNote.text())
        self.runner.available(True)
        self.assertTrue(cameraDialog.share.isEnabled())
        self.send.assert_not_called()
        cameraDialog.share.click()
        self.runner.available(False)
        self.send.assert_called_with(None)
        self.assertFalse(cameraDialog.share.isEnabled())
        self.runner.available(True)
        self.render(cameraDialog, 11)
        self.assertEqual(self.send.call_count, 2)
        self.assertTrue(cameraDialog.share.isEnabled())
        self.assertFalse(cameraDialog.sharing)

    def testFailedDeliveryStopsFeedAndLocalCaptureStillWorks(self):
        cameraDialog = self.preview()
        self.send.return_value = False
        cameraDialog.share.click()
        self.assertFalse(cameraDialog.sharing)
        self.assertFalse(cameraDialog.share.isEnabled())
        self.assertIn("unavailable", cameraDialog.liveNote.text())
        self.send.assert_called_with(None)
        cameraDialog.capture.click()
        self.assertTrue(cameraDialog.photo.is_file())
        self.assertFalse(cameraDialog.send.isEnabled())

    def testStopCaptureHideAndCloseReleaseVideoOnce(self):
        for action in ("preview", "capture", "hide", "close"):
            with self.subTest(action=action):
                self.send.reset_mock()
                self.camera.reset_mock()
                cameraDialog = self.preview()
                cameraDialog.share.click()
                if action == "preview":
                    cameraDialog.start.click()
                elif action == "capture":
                    cameraDialog.capture.click()
                else:
                    getattr(cameraDialog, action)()
                self.assertFalse(cameraDialog.timer.isActive())
                self.assertFalse(cameraDialog.sharing)
                self.camera.return_value.stop.assert_called_once()
                self.assertEqual(self.send.call_count, 2)
                self.send.assert_called_with(None)
                cameraDialog.close()
                self.assertEqual(self.send.call_count, 2)

    def testPreviewTimeoutAlsoStopsSharing(self):
        cameraDialog = self.preview()
        cameraDialog.share.click()
        self.frame.isValid.return_value = False
        self.clock.monotonic.return_value = 15.0
        cameraDialog._frame()
        self.assertFalse(cameraDialog.sharing)
        self.send.assert_called_with(None)
        self.assertIsNone(cameraDialog.session)
        self.assertTrue(cameraDialog.share.isEnabled())  # Retry without reselecting the camera.
        self.assertFalse(cameraDialog.share.isChecked())
