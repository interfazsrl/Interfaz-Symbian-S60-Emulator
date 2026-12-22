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
        self.image.fill('#FF4800')
        mocks = patch.multiple(camera, DATA=self.data, QMediaCaptureSession=Session,
                               QVideoSink=Sink, QMediaDevices=type('Devices', (), {}),
                               QCamera=Source)
        mocks.start()
        self.addCleanup(mocks.stop)
        self.sources = [Device('Built-in'), Device('USB')]
        camera.QMediaDevices.videoInputs = lambda: self.sources

    def dialog(self, can_transfer=True):
        d = camera.CameraDialog(None, can_transfer)
        d.setStyleSheet(STYLE)
        self.addCleanup(d.close)
        d.setAttribute(Qt.WA_DontShowOnScreen)
        d.show()
        self.app.processEvents()
        self.assertFalse(d.grab().isNull())
        return d

    def start(self, d):
        d.source.setCurrentIndex(1)
        self.assertIsNone(d.camera)
        d.start.click()
        self.assertEqual(d.camera.device.id(), b'USB')
        self.assertTrue(d.camera.running)
        self.assertFalse(d.capture.isEnabled())
        self.assertFalse(d.send.isEnabled())

    def test_explicit_capture_release_and_transfer(self):
        d = self.dialog()
        self.assertIsNone(d.camera)
        self.assertIsNone(d.transfer_path)
        self.assertFalse(d.start.isEnabled())
        self.start(d)
        source = d.camera
        session = d.session
        d.sink.image = self.image
        d._frame()
        self.assertFalse(d.grab().isNull())
        self.assertTrue(d.capture.isEnabled())
        d.capture.click()
        self.assertFalse(source.running)
        self.assertIsNone(session.sink)
        self.assertIsNone(session.source)
        self.assertFalse(d.timer.isActive())
        self.assertIsNone(d.transfer_path)
        self.assertEqual(d.photo.parent, self.data / 'photos')
        self.assertEqual(camera.read_photo(d.photo).size(), self.image.size())
        d.send.click()
        self.assertEqual(d.result(), QDialog.Accepted)
        self.assertEqual(d.transfer_path, d.photo)

    def test_capture_is_unique_and_no_overwrite(self):
        first = camera.save_photo(self.image)
        second = camera.save_photo(self.image)
        self.assertNotEqual(first, second)
        self.assertEqual(first.read_bytes(), second.read_bytes())
        with patch.object(camera, 'datetime') as clock, patch.object(camera, 'uuid4') as uid:
            clock.now.return_value.strftime.return_value = 'same'
            uid.return_value.hex = '12345678'
            captured = camera.save_photo(self.image)
            before = captured.read_bytes()
            self.image.fill('#000000')
            with self.assertRaises(FileExistsError):
                camera.save_photo(self.image)
            self.assertEqual(before, captured.read_bytes())

    def test_timeout_and_hidden_dialog_stop_preview(self):
        d = self.dialog()
        self.start(d)
        first = d.camera
        d.deadline = 0
        d._frame()
        self.assertFalse(first.running)
        self.assertFalse(d.capture.isEnabled())
        self.start(d)
        second = d.camera
        d.hide()
        self.assertFalse(second.running)
        self.assertIsNone(d.transfer_path)

    def test_stop_disconnect_close_and_error(self):
        d = self.dialog(False)
        self.start(d)
        first = d.camera
        d.start.click()
        self.assertFalse(first.running)
        self.assertIsNone(d.camera)
        self.start(d)
        second = d.camera
        second.errorOccurred.emit(1, 'No camera permission')
        self.app.processEvents()
        self.assertFalse(second.running)
        self.assertIn('permission', d.status.text())
        self.sources.pop()
        d.start.click()
        self.assertIsNone(d.camera)
        self.assertIn('disconnected', d.status.text())
        d.source.setCurrentIndex(0)
        d.start.click()
        third = d.camera
        d.close()
        self.assertFalse(third.running)
        self.assertFalse(d.timer.isActive())
        self.assertIsNone(d.transfer_path)

    def test_existing_jpeg_needs_no_camera(self):
        self.sources.clear()
        d = self.dialog()
        self.assertFalse(d.start.isEnabled())
        p = self.data / 'old.JPEG'
        self.image.save(str(p), 'JPEG')
        with patch.object(camera.QFileDialog, 'getOpenFileName', return_value=(str(p), '')):
            d.choose.click()
        self.assertIsNone(d.transfer_path)
        self.assertTrue(d.send.isEnabled())
        d.send.click()
        self.assertEqual(d.transfer_path, p)

    def test_reject_invalid_jpeg(self):
        d = self.dialog()
        p = self.data / 'png.jpg'
        self.image.save(str(p), 'PNG')
        with patch.object(camera.QFileDialog, 'getOpenFileName', return_value=(str(p), '')):
            d.choose.click()
        self.assertFalse(d.send.isEnabled())
        self.assertIn('JPEG', d.status.text())
        self.assertIsNone(d.transfer_path)

    def test_transfer_disabled_capture_still_works(self):
        d = self.dialog(False)
        self.start(d)
        d.sink.image = self.image
        d._frame()
        d.capture.click()
        self.assertTrue(d.photo.is_file())
        self.assertFalse(d.send.isEnabled())
        d._send()
        self.assertIsNone(d.transfer_path)
        self.assertTrue(d.isVisible())
