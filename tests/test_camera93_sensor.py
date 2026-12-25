"""N93 camera exchange with anonymous memory and synthetic images only."""

import base64
import mmap
import struct
import sys
import threading
from unittest import TestCase
from unittest.mock import Mock, patch

from guest import camera93_sensor as cam


class SyntheticSensor(cam.Camera93Sensor):
    """Stand in for Linux tmpfs and libatomic on a single test thread."""

    def __init__(self):
        self.lock = threading.Lock()
        self.slots = None
        self.prior = {}
        self.nextScan = self.lastActive = 0
        self.fileDescriptor = -1
        self.ram = mmap.mmap(-1, (cam.COUNT * 2 + 1) * cam.PAGE)

    def _swap(self, base, expected, new):
        position = base + cam.IDENTITY.size
        if struct.unpack_from("<Q", self.ram, position)[0] != expected:
            return False
        struct.pack_into("<Q", self.ram, position, new)
        return True


class Camera93Exchange(TestCase):
    token = 0xA6974201
    pixels = b"\x00\xf8" * (320 * 240)

    def setUp(self):
        self.sensor = SyntheticSensor()
        self.ram = self.sensor.ram
        self.addCleanup(self.ram.close)
        self.enterContext(patch.object(cam, "_ranges", return_value=[(0, len(self.ram))]))
        self.pages = [pageIndex * cam.PAGE * 2 for pageIndex in range(cam.COUNT, 0, -1)]
        for index, position in enumerate(self.pages):
            cam.IDENTITY.pack_into(self.ram, position, cam.TAG, self.token, 42, index, cam.COUNT)
        self.ctrl = self.pages[0] + cam.IDENTITY.size
        cam.CONTROL.pack_into(self.ram, self.ctrl, self.token, 0, 1, 0, 0)

    def publish(self, demand, jpeg=b"jpeg"):
        self.sensor.nextScan = 0
        struct.pack_into("<I", self.ram, self.ctrl + 8, demand)
        with patch.object(cam, "_convert", return_value=self.pixels + jpeg):
            return self.sensor.publish("synthetic")

    def payload(self):
        return b"".join(
            self.ram[pageOffset + cam.HEADER : pageOffset + cam.PAGE] for pageOffset in self.pages
        )

    def testCameraDemandPrecedesTheFirstHostFrameAndExpires(self):
        self.assertFalse(self.sensor.requesting())
        self.sensor.nextScan = 0
        self.assertFalse(self.sensor.requesting())
        struct.pack_into("<I", self.ram, self.ctrl + 8, 2)
        self.sensor.nextScan = 0
        self.assertTrue(self.sensor.requesting())
        self.assertFalse(any(self.payload()))
        self.assertTrue(self.publish(3))
        self.sensor.lastActive = self.sensor.lastActive - 2
        self.assertFalse(self.sensor.requesting())

    def testStationaryFramesStillRequireALiveReader(self):
        self.assertFalse(self.publish(1))
        self.assertFalse(self.publish(1))
        self.assertFalse(any(self.payload()))
        for demand in range(2, 6):
            self.assertTrue(self.publish(demand))
            self.assertEqual(
                cam.CONTROL.unpack_from(self.ram, self.ctrl), (self.token, 0, demand, demand - 1, 4)
            )
            self.assertFalse(self.publish(demand))
        self.assertEqual(self.payload()[: cam.PIXELS + 4], self.pixels + b"jpeg")

    def testSmallerJpegAndStopEraseOldBytes(self):
        self.assertFalse(self.publish(1))
        self.assertTrue(self.publish(2, b"x" * cam.MAX_JPEG))
        self.assertTrue(self.publish(3))
        self.assertFalse(any(self.payload()[cam.PIXELS + 4 :]))
        self.assertTrue(self.sensor.publish(""))
        self.assertFalse(any(self.payload()))
        self.assertEqual(cam.CONTROL.unpack_from(self.ram, self.ctrl), (self.token, 0, 3, 0, 0))

    def testIncompleteOrDuplicateChunksAreIgnored(self):
        page = self.pages[-1]
        self.ram[: cam.PAGE] = self.ram[page : page + cam.PAGE]
        self.assertFalse(list(cam._pages(self.ram, -1)))
        self.ram[: cam.PAGE] = bytes(cam.PAGE)
        self.ram[page : page + cam.PAGE] = bytes(cam.PAGE)
        self.assertFalse(list(cam._pages(self.ram, -1)))

    def testNoWriteToAReallocatedPageOrClosedReader(self):
        self.assertFalse(self.publish(1))
        self.assertTrue(self.publish(2))
        page = self.pages[11]
        old = self.ram[page : page + cam.PAGE]
        self.ram[page : page + cam.PAGE] = b"x" * cam.PAGE
        before = self.payload()
        self.assertFalse(self.publish(3, b"new"))
        self.assertEqual(self.payload(), before)
        self.ram[page : page + cam.PAGE] = old
        struct.pack_into("<I", self.ram, self.ctrl, 0)
        self.assertFalse(self.sensor.publish(""))
        self.assertFalse(self.publish(4))
        self.assertEqual(self.payload()[: cam.PIXELS + 4], self.pixels + b"jpeg")

    def testCloseWhileWriterBusyRevokesFrame(self):
        self.assertFalse(self.publish(1))
        self.assertTrue(self.publish(2))
        swap = self.sensor._swap

        def revoke(base, expected, new):
            acquired = swap(base, expected, new)
            if acquired and expected == self.token:
                struct.pack_into("<I", self.ram, self.ctrl, 0)
            return acquired

        with patch.object(self.sensor, "_swap", revoke):
            self.assertFalse(self.publish(3))
        self.assertEqual(cam.CONTROL.unpack_from(self.ram, self.ctrl)[:4], (0, 0, 3, 0))

    def testPreviewConversionAndOriginalJpeg(self):
        # The Windows app uses PySide6, the appliance uses PyQt6.
        import PySide6
        from PySide6 import QtCore, QtGui

        image = QtGui.QImage(640, 480, QtGui.QImage.Format.Format_RGB32)
        image.fill(QtGui.QColor("red"))
        bufferData = QtCore.QBuffer()
        bufferData.open(QtCore.QIODevice.OpenModeFlag.WriteOnly)
        self.assertTrue(image.save(bufferData, "JPEG"))
        jpeg = bytes(bufferData.data())
        # Adapt PySide's memoryview to PyQt's pointer.asarray(length) API.
        bits = QtGui.QImage.constBits

        def pointer(image):

            def readImageBytes(length):
                return bits(image)[:length]

            return Mock(asarray=readImageBytes)

        with (
            patch.dict(sys.modules, PyQt6=PySide6),
            patch.object(QtGui.QImage, "constBits", pointer),
        ):
            frame = cam._convert(base64.b64encode(jpeg).decode("ascii"))
        self.assertEqual(frame, self.pixels + jpeg)
