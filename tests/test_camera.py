"""Qt camera dialog tests. All capture devices and sources are synthetic."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QDialog

from studio import camera
from studio.design import STYLE


class Device:
    def __init__(self, value):
        self.value = value

    def id(self):
        return self.value.encode()

    def description(self):
        return self.value


class Source(QObject):
    errorOccurred = Signal(int, str)

    def __init__(self, device, session):
        super().__init__(session)
        self.device = device
        self.running = False

    def start(self):
        self.running = True

    def stop(self):
        self.running = False

    def isActive(self):
        return self.running


class Session(QObject):
    def setCamera(self, source):
        self.source = source

    def setVideoSink(self, sink):
        self.sink = sink


class Sink(QObject):
    def __init__(self, parent):
        super().__init__(parent)
        self.image = QImage()

    def videoFrame(self):
        return self

    def isValid(self):
        return not self.image.isNull()

    def toImage(self):
        return self.image


class TestCamera(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.data = Path(temp.name)
        self.image = QImage(320, 240, QImage.Format_RGB32)
        self.image.fill("#FF4800")
        mocks = patch.multiple(
            camera,
            DATA=self.data,
            QMediaCaptureSession=Session,
            QVideoSink=Sink,
            QMediaDevices=type("Devices", (), {}),
            QCamera=Source,
        )
        mocks.start()
        self.addCleanup(mocks.stop)
        self.sources = [Device("Built-in"), Device("USB")]

        def listVideoInputs():
            return self.sources

        camera.QMediaDevices.videoInputs = listVideoInputs

    def dialog(self, canTransfer=True):
        cameraDialog = camera.CameraDialog(None, canTransfer)
        cameraDialog.setStyleSheet(STYLE)
        self.addCleanup(cameraDialog.close)
        cameraDialog.setAttribute(Qt.WA_DontShowOnScreen)
        cameraDialog.show()
        self.app.processEvents()
        self.assertFalse(cameraDialog.grab().isNull())
        return cameraDialog

    def start(self, cameraDialog):
        cameraDialog.source.setCurrentIndex(1)
        self.assertIsNone(cameraDialog.camera)
        cameraDialog.start.click()
        self.assertEqual(cameraDialog.camera.device.id(), b"USB")
        self.assertTrue(cameraDialog.camera.running)
        self.assertFalse(cameraDialog.capture.isEnabled())
        self.assertFalse(cameraDialog.send.isEnabled())

    def testExplicitCaptureReleaseAndTransfer(self):
        cameraDialog = self.dialog()
        self.assertIsNone(cameraDialog.camera)
        self.assertIsNone(cameraDialog.transferPath)
        self.assertFalse(cameraDialog.start.isEnabled())
        self.start(cameraDialog)
        source = cameraDialog.camera
        session = cameraDialog.session
        cameraDialog.sink.image = self.image
        cameraDialog._frame()
        self.assertFalse(cameraDialog.grab().isNull())
        self.assertTrue(cameraDialog.capture.isEnabled())
        cameraDialog.capture.click()
        self.assertFalse(source.running)
        self.assertIsNone(session.sink)
        self.assertIsNone(session.source)
        self.assertFalse(cameraDialog.timer.isActive())
        self.assertIsNone(cameraDialog.transferPath)
        self.assertEqual(cameraDialog.photo.parent, self.data / "photos")
        self.assertEqual(camera.readPhoto(cameraDialog.photo).size(), self.image.size())
        cameraDialog.send.click()
        self.assertEqual(cameraDialog.result(), QDialog.Accepted)
        self.assertEqual(cameraDialog.transferPath, cameraDialog.photo)

    def testCaptureIsUniqueAndNoOverwrite(self):
        first = camera.savePhoto(self.image)
        second = camera.savePhoto(self.image)
        self.assertNotEqual(first, second)
        self.assertEqual(first.read_bytes(), second.read_bytes())
        with patch.object(camera, "datetime") as clock, patch.object(camera, "uuid4") as uid:
            clock.now.return_value.strftime.return_value = "same"
            uid.return_value.hex = "12345678"
            captured = camera.savePhoto(self.image)
            before = captured.read_bytes()
            self.image.fill("#000000")
            with self.assertRaises(FileExistsError):
                camera.savePhoto(self.image)
            self.assertEqual(before, captured.read_bytes())

    def testTimeoutAndHiddenDialogStopPreview(self):
        cameraDialog = self.dialog()
        self.start(cameraDialog)
        first = cameraDialog.camera
        cameraDialog.deadline = 0
        cameraDialog._frame()
        self.assertFalse(first.running)
        self.assertFalse(cameraDialog.capture.isEnabled())
        self.start(cameraDialog)
        second = cameraDialog.camera
        cameraDialog.hide()
        self.assertFalse(second.running)
        self.assertIsNone(cameraDialog.transferPath)

    def testStopDisconnectCloseAndError(self):
        cameraDialog = self.dialog(False)
        self.start(cameraDialog)
        first = cameraDialog.camera
        cameraDialog.start.click()
        self.assertFalse(first.running)
        self.assertIsNone(cameraDialog.camera)
        self.start(cameraDialog)
        second = cameraDialog.camera
        second.errorOccurred.emit(1, "No camera permission")
        self.app.processEvents()
        self.assertFalse(second.running)
        self.assertIn("permission", cameraDialog.status.text())
        self.sources.pop()
        cameraDialog.start.click()
        self.assertIsNone(cameraDialog.camera)
        self.assertIn("disconnected", cameraDialog.status.text())
        cameraDialog.source.setCurrentIndex(0)
        cameraDialog.start.click()
        third = cameraDialog.camera
        cameraDialog.close()
        self.assertFalse(third.running)
        self.assertFalse(cameraDialog.timer.isActive())
        self.assertIsNone(cameraDialog.transferPath)

    def testExistingJpegNeedsNoCamera(self):
        self.sources.clear()
        cameraDialog = self.dialog()
        self.assertFalse(cameraDialog.start.isEnabled())
        imagePath = self.data / "old.JPEG"
        self.image.save(str(imagePath), "JPEG")
        with patch.object(camera.QFileDialog, "getOpenFileName", return_value=(str(imagePath), "")):
            cameraDialog.choose.click()
        self.assertIsNone(cameraDialog.transferPath)
        self.assertTrue(cameraDialog.send.isEnabled())
        cameraDialog.send.click()
        self.assertEqual(cameraDialog.transferPath, imagePath)

    def testRejectInvalidJpeg(self):
        cameraDialog = self.dialog()
        imagePath = self.data / "png.jpg"
        self.image.save(str(imagePath), "PNG")
        with patch.object(camera.QFileDialog, "getOpenFileName", return_value=(str(imagePath), "")):
            cameraDialog.choose.click()
        self.assertFalse(cameraDialog.send.isEnabled())
        self.assertIn("JPEG", cameraDialog.status.text())
        self.assertIsNone(cameraDialog.transferPath)

    def testTransferDisabledCaptureStillWorks(self):
        cameraDialog = self.dialog(False)
        self.start(cameraDialog)
        cameraDialog.sink.image = self.image
        cameraDialog._frame()
        cameraDialog.capture.click()
        self.assertTrue(cameraDialog.photo.is_file())
        self.assertFalse(cameraDialog.send.isEnabled())
        cameraDialog._send()
        self.assertIsNone(cameraDialog.transferPath)
        self.assertTrue(cameraDialog.isVisible())
