"""Exercise the camera handoff without starting a thread, VM or camera."""

import json
from base64 import b64decode
from unittest import TestCase
from unittest.mock import Mock, patch

from PySide6.QtGui import QColor, QImage, QPainter

from studio import runner
from studio.devices import PHONES


class RunnerCameraFrames(TestCase):
    def setUp(self):

        def readActiveVersion(selectedPhone):
            return (selectedPhone.version, "")

        def readStorageSizes(selectedPhone):
            return (0, 0)

        def readPhoneMemory(selectedPhone):
            return 0

        self.enterContext(
            patch.multiple(
                runner,
                active=readActiveVersion,
                storageMb=readStorageSizes,
                phoneMb=readPhoneMemory,
            )
        )
        self.channel = Mock()
        self.image = QImage(320, 240, QImage.Format_RGB888)
        self.image.fill(QColor("red"))

    def ready(self, code="RM-84"):
        session = runner.Runner(
            next(selectedPhone for selectedPhone in PHONES if selectedPhone.code == code)
        )
        session.readNotifications(b'STUDIO ["cam')
        self.assertFalse(session.cameraFrame(self.image))
        session.readNotifications(b'era",true]\n')
        return session

    def testRequiresSupportedModelAndValidFrame(self):
        unsupported = self.ready("NEM-4")
        self.assertFalse(unsupported.cameraAvailable)
        self.assertFalse(unsupported.cameraFrame(self.image))
        self.assertFalse(unsupported.cameraFrame(None))
        self.assertTrue(unsupported.pending.empty())
        for code in (
            "RM-84",
            "RM-1",
            "NHL-10",
            "NHL-8",
            "NHL-2NA",
            "RM-55",
            "RM-320",
            "RM-159",
            "RM-132",
            "RM-346",
            "RM-38",
            "RM-356",
            "RM-530",
            "RM-807",
        ):
            with self.subTest(code=code):
                session = self.ready(code)
                self.assertTrue(session.cameraAvailable)
                self.assertFalse(session.cameraFrame(QImage()))
                self.assertFalse(session.wake.is_set())
                session.readNotifications(b'STUDIO ["camera",false]\n')
                self.assertFalse(session.cameraFrame(self.image))

    def testHighDetailSensorFrameFitsTheNativeCameraBuffer(self):
        from random import Random

        pixels = Random(31).randbytes(640 * 480 * 3)
        frame = QImage(pixels, 640, 480, QImage.Format_RGB888)
        jpeg = b64decode(runner._sensorJpeg(frame), validate=True)
        self.assertLessEqual(len(jpeg), 256 * 1024)
        self.assertEqual(QImage.fromData(jpeg).size(), frame.size())

    def testOnlyLatestSnapshotSentOnceAsCenterCroppedJpeg(self):
        for width, height in ((1280, 480), (640, 960)):
            with self.subTest(size=(width, height)):
                session = self.ready()
                self.channel.reset_mock()
                self.assertTrue(session.cameraFrame(self.image))
                latest = QImage(width, height, QImage.Format_RGB32)
                latest.fill(QColor("blue"))
                painter = QPainter(latest)
                painter.fillRect((width - 640) // 2, (height - 480) // 2, 640, 480, QColor("lime"))
                painter.end()
                self.assertTrue(session.cameraFrame(latest))
                latest.fill(QColor("red"))
                self.assertTrue(session.wake.is_set())
                self.assertTrue(session.pending.empty())
                session._cameraUpdate(self.channel)
                session._cameraUpdate(self.channel)
                self.channel.sendall.assert_called_once()
                (wire,) = self.channel.sendall.call_args.args
                self.assertTrue(wire.endswith(b"\n"))
                name, data = json.loads(wire)
                self.assertEqual(name, "camera")
                jpeg = b64decode(data, validate=True)
                self.assertTrue(jpeg.startswith(b"\xff\xd8"))
                decoded = QImage.fromData(jpeg)
                self.assertEqual((decoded.width(), decoded.height()), (640, 480))
                for positionX, positionY in ((5, 5), (320, 240), (634, 474)):
                    self.assertGreater(decoded.pixelColor(positionX, positionY).green(), 245)

    def testStopSharingDropsPendingImageAndEnqueuesClear(self):
        session = self.ready()
        self.assertTrue(session.cameraFrame(self.image))
        self.assertTrue(session.cameraFrame(None))
        self.assertEqual(session.pending.get_nowait(), ("camera", ""))
        self.assertTrue(session.pending.empty())
        session._cameraUpdate(self.channel)
        self.channel.sendall.assert_not_called()
        self.assertTrue(session.cameraFrame(self.image))
        session._cameraUpdate(self.channel)
        self.channel.sendall.assert_called_once()

    def testStoppingPhoneNeverFlushesAPendingFrame(self):
        session = self.ready()
        session.cameraFrame(self.image)
        session.stop()
        self.assertFalse(session.cameraFrame(self.image))
        self.assertFalse(session.cameraFrame(None))
        session._cameraUpdate(self.channel)
        self.channel.sendall.assert_not_called()
        self.assertEqual(session.pending.get_nowait(), ("quit",))
        self.assertTrue(session.pending.empty())
