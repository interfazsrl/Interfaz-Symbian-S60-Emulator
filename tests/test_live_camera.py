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
    camera_ready = Signal(bool)
    camera_receipt = Signal()

    def __init__(self):
        super().__init__()
        self.camera_available = True
        self.camera_frame = Mock(return_value=True)

    def available(self, ready):
        self.camera_available = ready
        self.camera_ready.emit(ready)


class LiveCameraTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        device = Mock()
        device.id.return_value = b'synthetic'
        device.description.return_value = 'Test camera'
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
        self.enterContext(patch.multiple(camera, DATA=folder, time=self.clock, QMediaDevices=devices,
                                         QCamera=self.camera, QMediaCaptureSession=Mock(), QVideoSink=sink))
        self.runner = Runner()
        self.send = self.runner.camera_frame

    def dialog(self):
        d = camera.CameraDialog(None, can_transfer=False, live_runner=self.runner)
        d.setAttribute(Qt.WA_DontShowOnScreen)
        d.setStyleSheet(STYLE)
        d.resize(580, 455)
        d.show()
        self.addCleanup(d.close)
        self.assertTrue(d.share.isVisible())
        self.assertEqual(d.share.isEnabled(), self.runner.camera_available)
        self.camera.assert_not_called()
        self.send.assert_not_called()
        return d

    def render(self, d, now=10.0, color='#123456'):
        self.clock.monotonic.return_value = now
        image = QImage(1280, 720, QImage.Format_RGB32)
        image.fill(color)
        self.frame.toImage.return_value = image
        d._frame()
        return image

    def preview(self):
        d = self.dialog()
        d.source.setCurrentIndex(0)
        self.camera.assert_not_called()
        d.start.click()
        self.assertEqual(d.share.isEnabled(), self.runner.camera_available)
        self.render(d)
        self.assertTrue(d.capture.isEnabled())
        self.send.assert_not_called()
        return d

    def test_automatic_capture_without_a_window_and_cleanup_on_close_or_revoke(self):
        d = camera.CameraDialog(None, can_transfer=False, live_runner=self.runner)
        self.addCleanup(d.close)
        events = []
        d.previewing.connect(events.append)
        d.start_automatic()
        self.assertFalse(d.isVisible())
        self.assertTrue(d.sharing)
        self.render(d)
        self.send.assert_called_once()
        d.end_automatic()
        self.send.assert_called_with(None)
        self.assertFalse(d.sharing)
        self.assertIsNone(d.camera)
        d.start_automatic()
        self.runner.camera_ready.emit(False)
        self.assertIsNone(d.camera)
        self.assertEqual(events, [True, False, True, False])

    def test_automatic_capture_uses_default_and_never_switches_a_missing_saved_camera(self):
        usb = Mock()
        usb.id.return_value = b'usb'
        usb.description.return_value = 'USB camera'
        built_in = camera.QMediaDevices.videoInputs.return_value[0]
        camera.QMediaDevices.videoInputs.return_value = [built_in, usb]
        camera.QMediaDevices.defaultVideoInput.return_value = usb
        d = self.dialog()
        self.assertEqual(d.source.currentIndex(), 1)
        d.settings = Mock()
        d._remember_source(0)
        d.settings.setValue.assert_called_once_with('cameraSource', b'synthetic'.hex())
        d.settings.value.return_value = b'synthetic'.hex()
        d._sources()
        self.assertEqual(d.source.currentIndex(), 0)
        camera.QMediaDevices.videoInputs.return_value = [usb]
        d._sources()
        self.assertEqual(d.source.currentIndex(), -1)
        errors = []
        d.camera_error.connect(errors.append)
        d.start_automatic()
        self.camera.assert_not_called()
        self.assertIn('No camera selected', errors[0])

    def test_one_click_starts_video_and_receipt_expires(self):
        d = self.dialog()
        d.share.click()
        self.assertTrue(d.sharing)
        self.assertTrue(d.timer.isActive())
        self.assertIn('Waiting', d.live_note.text())
        self.render(d)
        self.send.assert_called_once()
        self.runner.camera_receipt.emit()
        self.assertIn('receiving video', d.live_note.text())
        self.render(d, 12.5)
        self.assertIn('Waiting', d.live_note.text())
        d.close()
        self.send.assert_called_with(None)
        self.camera.return_value.stop.assert_called_once()

    def test_explicit_opt_in_native_size_and_latest_frame_at_most_ten_fps(self):
        d = self.preview()
        self.assertTrue(d.share.isEnabled())
        d.share.click()
        self.assertEqual(d.share.text(), 'Stop sharing')
        self.assertIn('Sharing', d.live_note.text())
        self.send.assert_called_once_with(d.preview.image)
        self.render(d, 10.04)
        self.render(d, 10.08)
        self.assertEqual(self.send.call_count, 1)
        latest = self.render(d, 10.12, '#def012')
        self.assertEqual(self.send.call_count, 2)
        sent = self.send.call_args.args[0]
        self.assertEqual(sent.size(), latest.size())
        self.assertEqual(sent.pixelColor(0, 0).name(), '#def012')
        d.share.click()
        self.send.assert_called_with(None)
        self.assertTrue(d.timer.isActive())
        self.render(d, 11)
        self.assertEqual(self.send.call_count, 3)
        d.start.click()
        self.assertEqual(self.send.call_count, 3)

    def test_negotiation_and_reconnect_never_start_sharing(self):
        self.runner.available(False)
        d = self.preview()
        self.assertFalse(d.share.isEnabled())
        self.assertIn('unavailable', d.live_note.text())
        self.runner.available(True)
        self.assertTrue(d.share.isEnabled())
        self.send.assert_not_called()
        d.share.click()
        self.runner.available(False)
        self.send.assert_called_with(None)
        self.assertFalse(d.share.isEnabled())
        self.runner.available(True)
        self.render(d, 11)
        self.assertEqual(self.send.call_count, 2)
        self.assertTrue(d.share.isEnabled())
        self.assertFalse(d.sharing)

    def test_failed_delivery_stops_feed_and_local_capture_still_works(self):
        d = self.preview()
        self.send.return_value = False
        d.share.click()
        self.assertFalse(d.sharing)
        self.assertFalse(d.share.isEnabled())
        self.assertIn('unavailable', d.live_note.text())
        self.send.assert_called_with(None)
        d.capture.click()
        self.assertTrue(d.photo.is_file())
        self.assertFalse(d.send.isEnabled())

    def test_stop_capture_hide_and_close_release_video_once(self):
        for action in ('preview', 'capture', 'hide', 'close'):
            with self.subTest(action=action):
                self.send.reset_mock()
                self.camera.reset_mock()
                d = self.preview()
                d.share.click()
                if action == 'preview':
                    d.start.click()
                elif action == 'capture':
                    d.capture.click()
                else:
                    getattr(d, action)()
                self.assertFalse(d.timer.isActive())
                self.assertFalse(d.sharing)
                self.camera.return_value.stop.assert_called_once()
                self.assertEqual(self.send.call_count, 2)
                self.send.assert_called_with(None)
                d.close()
                self.assertEqual(self.send.call_count, 2)

    def test_preview_timeout_also_stops_sharing(self):
        d = self.preview()
        d.share.click()
        self.frame.isValid.return_value = False
        self.clock.monotonic.return_value = 15.0
        d._frame()
        self.assertFalse(d.sharing)
        self.send.assert_called_with(None)
        self.assertIsNone(d.session)
        self.assertTrue(d.share.isEnabled())  # Retry without reselecting the camera.
        self.assertFalse(d.share.isChecked())
