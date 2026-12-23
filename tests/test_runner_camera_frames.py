"""Exercise the camera handoff without starting a thread, VM or camera."""
from base64 import b64decode
import json
from unittest import TestCase
from unittest.mock import Mock, patch

from PySide6.QtGui import QColor, QImage, QPainter

from studio import runner
from studio.devices import PHONES


class RunnerCameraFrames(TestCase):
    def setUp(self):
        self.enterContext(patch.multiple(runner, active=lambda p: (p.version, ''),
                                         storage_mb=lambda p: (0, 0), phone_mb=lambda p: 0))
        self.channel = Mock()
        self.image = QImage(320, 240, QImage.Format_RGB888)
        self.image.fill(QColor('red'))

    def ready(self, code='RM-84'):
        session = runner.Runner(next(p for p in PHONES if p.code == code))
        session.read_notifications(b'STUDIO ["cam')
        self.assertFalse(session.camera_frame(self.image))
        session.read_notifications(b'era",true]\n')
        return session

    def test_requires_supported_model_and_valid_frame(self):
        unsupported = self.ready('NEM-4')
        self.assertFalse(unsupported.camera_available)
        self.assertFalse(unsupported.camera_frame(self.image))
        self.assertFalse(unsupported.camera_frame(None))
        self.assertTrue(unsupported.pending.empty())
        for code in ('RM-84', 'RM-1', 'NHL-10', 'NHL-8', 'NHL-2NA', 'RM-55', 'RM-320', 'RM-159',
                     'RM-132', 'RM-346', 'RM-38', 'RM-356', 'RM-530', 'RM-807'):
            with self.subTest(code=code):
                session = self.ready(code)
                self.assertTrue(session.camera_available)
                self.assertFalse(session.camera_frame(QImage()))
                self.assertFalse(session.wake.is_set())
                session.read_notifications(b'STUDIO ["camera",false]\n')
                self.assertFalse(session.camera_frame(self.image))

    def test_high_detail_sensor_frame_fits_the_native_camera_buffer(self):
        from random import Random
        pixels = Random(31).randbytes(640 * 480 * 3)
        frame = QImage(pixels, 640, 480, QImage.Format_RGB888)
        jpeg = b64decode(runner._sensor_jpeg(frame), validate=True)
        self.assertLessEqual(len(jpeg), 256 * 1024)
        self.assertEqual(QImage.fromData(jpeg).size(), frame.size())

    def test_only_latest_snapshot_sent_once_as_center_cropped_jpeg(self):
        for width, height in ((1280, 480), (640, 960)):
            with self.subTest(size=(width, height)):
                session = self.ready()
                self.channel.reset_mock()
                self.assertTrue(session.camera_frame(self.image))
                latest = QImage(width, height, QImage.Format_RGB32)
                latest.fill(QColor('blue'))
                painter = QPainter(latest)
                painter.fillRect((width - 640)//2, (height - 480)//2, 640, 480, QColor('lime'))
                painter.end()
                self.assertTrue(session.camera_frame(latest))
                latest.fill(QColor('red'))
                self.assertTrue(session.wake.is_set())
                self.assertTrue(session.pending.empty())
                session._camera_update(self.channel)
                session._camera_update(self.channel)
                self.channel.sendall.assert_called_once()
                wire, = self.channel.sendall.call_args.args
                self.assertTrue(wire.endswith(b'\n'))
                name, data = json.loads(wire)
                self.assertEqual(name, 'camera')
                jpeg = b64decode(data, validate=True)
                self.assertTrue(jpeg.startswith(b'\xff\xd8'))
                decoded = QImage.fromData(jpeg)
                self.assertEqual((decoded.width(), decoded.height()), (640, 480))
                for x, y in ((5, 5), (320, 240), (634, 474)):
                    self.assertGreater(decoded.pixelColor(x, y).green(), 245)

    def test_stop_sharing_drops_pending_image_and_enqueues_clear(self):
        session = self.ready()
        self.assertTrue(session.camera_frame(self.image))
        self.assertTrue(session.camera_frame(None))
        self.assertEqual(session.pending.get_nowait(), ('camera', ''))
        self.assertTrue(session.pending.empty())
        session._camera_update(self.channel)
        self.channel.sendall.assert_not_called()
        self.assertTrue(session.camera_frame(self.image))
        session._camera_update(self.channel)
        self.channel.sendall.assert_called_once()

    def test_stopping_phone_never_flushes_a_pending_frame(self):
        session = self.ready()
        session.camera_frame(self.image)
        session.stop()
        self.assertFalse(session.camera_frame(self.image))
        self.assertFalse(session.camera_frame(None))
        session._camera_update(self.channel)
        self.channel.sendall.assert_not_called()
        self.assertEqual(session.pending.get_nowait(), ('quit',))
        self.assertTrue(session.pending.empty())
