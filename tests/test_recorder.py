"""Use generated LCD frames and PCM. No host camera, microphone, or live phone."""

import json
import struct
import threading
import wave
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

from studio import devices
from studio.canvas import Face
from studio.recorder import openRecorder
from studio.recording_media import FRAME, RATE, Media, render
from studio.runner import Runner


def picture():
    image = QImage(100, 160, QImage.Format_RGB32)
    image.fill(Qt.blue)
    return image


def chunks(path):
    data = path.read_bytes()
    assert data[:4] == b"RIFF" and data[8:12] == b"AVI "
    assert struct.unpack_from("<I", data, 4)[0] == len(data) - 8
    origin = data.index(b"movi")
    index = origin + struct.unpack_from("<I", data, origin - 4)[0]
    assert data[index : index + 4] == b"idx1"
    for tag, flags, offset, length in struct.iter_unpack("<4sIII", data[index + 8 :]):
        chunkPosition = origin + offset
        assert struct.unpack_from("<4sI", data, chunkPosition) == (tag, length)
        yield tag, data[chunkPosition + 8 : chunkPosition + 8 + length]


class MediaTests(TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))

    def testSeekableVideoAndAlignedPhonePcm(self):
        media = Media(self.folder, (100, 160), True)
        image = picture()
        media.tick(0, image)
        media.tick(0.4, image)
        image.fill(Qt.red)
        media.tick(0.5, image)
        pcm = b"\x11\x22\x33\x44" * 4410
        media.audio(0.7, pcm)
        media.close(1.0)
        stream = list(chunks(self.folder / "Screen.avi"))
        video = [audioChunk for tag, audioChunk in stream if tag == b"00dc"]
        sound = b"".join(audioChunk for tag, audioChunk in stream if tag == b"01wb")
        self.assertEqual(len(video), 30)
        self.assertGreater(QImage.fromData(video[0]).pixelColor(20, 20).blue(), 250)
        self.assertGreater(QImage.fromData(video[15]).pixelColor(20, 20).red(), 250)
        self.assertEqual(len(sound), RATE * FRAME)
        self.assertEqual(sound.find(pcm), 26460 * FRAME)

    def testRecordAudioWithoutScreen(self):
        media = Media(self.folder, None, True)
        media.audio(0.01, b"\1\2\3\4" * 441)
        media.close(0.2)
        with wave.open(str(self.folder / "Audio.wav")) as wav:
            self.assertEqual(wav.getnframes(), RATE // 5)
            self.assertEqual(wav.getnchannels(), 2)
            self.assertEqual(wav.readframes(1), b"\1\2\3\4")
        self.assertFalse((self.folder / "Screen.avi").exists())

    def testAviRolloverRestartsWithKeyframe(self):
        with patch("studio.recording_media.SEGMENT_BYTES", 1200):
            media = Media(self.folder, (100, 160), True)
            media.tick(0, picture())
            media.tick(0.2, picture())
            media.close(0.3)
        parts = list(self.folder.glob("Screen*.avi"))
        self.assertGreater(len(parts), 1)
        for part in parts:
            self.assertFalse(QImage.fromData(next(chunks(part))[1]).isNull())

    def testTouchRotatesWithLcdAndGravityIsIndependent(self):
        sourceImage = picture()
        down = render((160, 100), sourceImage, 1, (8192, 8192), None)
        releasedFrame = render((160, 100), sourceImage, 1, None, None)
        self.assertNotEqual(releasedFrame.pixel(120, 25), down.pixel(120, 25))
        self.assertEqual(releasedFrame.pixel(120, 25), sourceImage.pixel(25, 40))
        dot = render((160, 100), sourceImage, 1, None, (1000, 0, 0))
        self.assertNotEqual(dot.pixel(144, 11), releasedFrame.pixel(144, 11))
        self.assertEqual(dot.pixel(80, 50), releasedFrame.pixel(80, 50))


class RecorderTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        directory = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(devices, "DATA", directory))
        self.warning = self.enterContext(patch("studio.recorder.QMessageBox.warning"))
        host = self.host = QWidget()
        host.setAttribute(Qt.WA_DontShowOnScreen)
        host.projectDir = directory
        host.phone = next(
            candidatePhone for candidatePhone in devices.PHONES if candidatePhone.code == "RM-807"
        )
        host.face = Face()
        host.face.frame = picture()
        host.worker = None
        self.addCleanup(host.close)
        self.dialog = openRecorder(host)
        self.app.processEvents()
        self.addCleanup(self.closeDialog)
        self.worker = Runner(host.phone)
        self.worker.audio.configure(0, 100)

    def closeDialog(self):
        if self.host.recorderWindow:
            self.host.recorderWindow.close()
        QTest.qWait(8)

    def testStartKeysAndGravityStopOnPhoneExit(self):
        recorderDialog = self.dialog
        self.assertFalse(recorderDialog.startButton.isEnabled())
        self.assertIs(recorderDialog, openRecorder(self.host))
        recorderDialog.bind(self.worker)
        recorderDialog.inputs.setChecked(True)
        recorderDialog.gravity.setChecked(True)
        recorderDialog.touch.setChecked(True)
        recorderDialog.start()
        self.assertFalse(recorderDialog.startButton.isEnabled())
        self.worker.send("key", "up", True)
        self.worker.send("ptr", 13700, 6400, True)
        self.worker.send("gravity-preview", dict(accelerometer="manual", angle=270, tilt=0))
        self.worker.send("bt-send", "do-not-log")
        pcm = b"\x11\x22\x33\x44" * 300
        audioThread = threading.Thread(target=self.worker.audio.submit, args=(pcm,))
        audioThread.start()
        audioThread.join()
        QTest.qWait(90)
        self.worker.send("ptr", 13700, 6400, False)
        self.worker.finished.emit()
        self.warning.assert_not_called()
        self.assertIsNone(recorderDialog.capture)
        self.assertFalse(recorderDialog.stopButton.isEnabled())
        self.assertEqual(recorderDialog.lastFolder.parent, self.host.projectDir / "Recordings")
        audio = b"".join(
            audioChunk
            for tag, audioChunk in chunks(recorderDialog.lastFolder / "Screen.avi")
            if tag == b"01wb"
        )
        self.assertIn(pcm, audio)
        events = [
            json.loads(eventData)
            for eventData in (recorderDialog.lastFolder / "Events.jsonl").read_text().splitlines()
        ]
        self.assertEqual(
            [eventData["type"] for eventData in events],
            ["session", "gravity", "key", "touch", "gravity", "touch", "stop"],
        )
        self.assertEqual(events[4]["milli_g"], [1000, 0, 0])
        times = [eventData["t_us"] for eventData in events]
        self.assertEqual(times, sorted(times))

    def testEventsOnlyCloseAndReopen(self):
        recorderDialog = self.dialog
        recorderDialog.bind(self.worker)
        recorderDialog.screen.setChecked(False)
        recorderDialog.sound.setChecked(False)
        self.assertFalse(recorderDialog.startButton.isEnabled())
        recorderDialog.inputs.setChecked(True)
        recorderDialog.start()
        recorderDialog.stop()
        first = recorderDialog.lastFolder
        recorderDialog.start()
        recorderDialog.close()
        self.assertIsNone(self.host.recorderWindow)
        self.assertNotEqual(recorderDialog.lastFolder, first)
        self.assertEqual([eventFile.name for eventFile in first.iterdir()], ["Events.jsonl"])
        self.warning.assert_not_called()
