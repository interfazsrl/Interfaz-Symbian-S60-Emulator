"""Use generated LCD frames and PCM. No host camera, microphone, or live phone."""
import json
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
import threading
from unittest import TestCase
from unittest.mock import patch
import wave

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

from studio import devices
from studio.canvas import Face
from studio.recorder import open_recorder
from studio.recording_media import FRAME, RATE, Media, render
from studio.runner import Runner


def picture():
    image = QImage(100, 160, QImage.Format_RGB32)
    image.fill(Qt.blue)
    return image


def chunks(path):
    data = path.read_bytes()
    assert data[:4] == b'RIFF' and data[8:12] == b'AVI '
    assert struct.unpack_from('<I', data, 4)[0] == len(data) - 8
    origin = data.index(b'movi')
    index = origin + struct.unpack_from('<I', data, origin - 4)[0]
    assert data[index:index+4] == b'idx1'
    for tag, flags, offset, length in struct.iter_unpack('<4sIII', data[index+8:]):
        p = origin + offset
        assert struct.unpack_from('<4sI', data, p) == (tag, length)
        yield tag, data[p+8:p+8+length]


class MediaTests(TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))

    def test_seekable_video_and_aligned_phone_pcm(self):
        media = Media(self.folder, (100, 160), True)
        image = picture()
        media.tick(0, image)
        media.tick(.4, image)
        image.fill(Qt.red)
        media.tick(.5, image)
        pcm = b'\x11\x22\x33\x44' * 4410
        media.audio(.7, pcm)
        media.close(1.0)
        stream = list(chunks(self.folder / 'Screen.avi'))
        video = [b for tag, b in stream if tag == b'00dc']
        sound = b''.join(b for tag, b in stream if tag == b'01wb')
        self.assertEqual(len(video), 30)
        self.assertGreater(QImage.fromData(video[0]).pixelColor(20, 20).blue(), 250)
        self.assertGreater(QImage.fromData(video[15]).pixelColor(20, 20).red(), 250)
        self.assertEqual(len(sound), RATE * FRAME)
        self.assertEqual(sound.find(pcm), 26460 * FRAME)

    def test_record_audio_without_screen(self):
        media = Media(self.folder, None, True)
        media.audio(.01, b'\1\2\3\4' * 441)
        media.close(.2)
        with wave.open(str(self.folder / 'Audio.wav')) as wav:
            self.assertEqual(wav.getnframes(), RATE // 5)
            self.assertEqual(wav.getnchannels(), 2)
            self.assertEqual(wav.readframes(1), b'\1\2\3\4')
        self.assertFalse((self.folder / 'Screen.avi').exists())

    def test_avi_rollover_restarts_with_keyframe(self):
        with patch('studio.recording_media.SEGMENT_BYTES', 1200):
            media = Media(self.folder, (100, 160), True)
            media.tick(0, picture())
            media.tick(.2, picture())
            media.close(.3)
        parts = list(self.folder.glob('Screen*.avi'))
        self.assertGreater(len(parts), 1)
        for part in parts:
            self.assertFalse(QImage.fromData(next(chunks(part))[1]).isNull())

    def test_touch_rotates_with_lcd_and_gravity_is_independent(self):
        im = picture()
        down = render((160, 100), im, 1, (8192, 8192), None)
        up = render((160, 100), im, 1, None, None)
        self.assertNotEqual(up.pixel(120, 25), down.pixel(120, 25))
        self.assertEqual(up.pixel(120, 25), im.pixel(25, 40))
        dot = render((160, 100), im, 1, None, (1000, 0, 0))
        self.assertNotEqual(dot.pixel(144, 11), up.pixel(144, 11))
        self.assertEqual(dot.pixel(80, 50), up.pixel(80, 50))


class RecorderTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        directory = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(devices, 'DATA', directory))
        self.warning = self.enterContext(patch('studio.recorder.QMessageBox.warning'))
        host = self.host = QWidget()
        host.setAttribute(Qt.WA_DontShowOnScreen)
        host.project_dir = directory
        host.phone = next(m for m in devices.PHONES if m.code == 'RM-807')
        host.face = Face()
        host.face.frame = picture()
        host.worker = None
        self.addCleanup(host.close)
        self.dialog = open_recorder(host)
        self.app.processEvents()
        self.addCleanup(self.close_dialog)
        self.worker = Runner(host.phone)
        self.worker.audio.configure(0, 100)

    def close_dialog(self):
        if self.host.recorder_window:
            self.host.recorder_window.close()
        QTest.qWait(8)

    def test_start_keys_and_gravity_stop_on_phone_exit(self):
        d = self.dialog
        self.assertFalse(d.start_button.isEnabled())
        self.assertIs(d, open_recorder(self.host))
        d.bind(self.worker)
        d.inputs.setChecked(True)
        d.gravity.setChecked(True)
        d.touch.setChecked(True)
        d.start()
        self.assertFalse(d.start_button.isEnabled())
        self.worker.send('key', 'up', True)
        self.worker.send('ptr', 13700, 6400, True)
        self.worker.send('gravity-preview', dict(accelerometer='manual', angle=270, tilt=0))
        self.worker.send('bt-send', 'do-not-log')
        pcm = b'\x11\x22\x33\x44' * 300
        t = threading.Thread(target=self.worker.audio.submit, args=(pcm,))
        t.start()
        t.join()
        QTest.qWait(90)
        self.worker.send('ptr', 13700, 6400, False)
        self.worker.finished.emit()
        self.warning.assert_not_called()
        self.assertIsNone(d.capture)
        self.assertFalse(d.stop_button.isEnabled())
        self.assertEqual(d.last_folder.parent, self.host.project_dir / 'Recordings')
        audio = b''.join(b for tag, b in chunks(d.last_folder / 'Screen.avi') if tag == b'01wb')
        self.assertIn(pcm, audio)
        events = [json.loads(x) for x in (d.last_folder / 'Events.jsonl').read_text().splitlines()]
        self.assertEqual([x['type'] for x in events], ['session','gravity','key','touch','gravity','touch','stop'])
        self.assertEqual(events[4]['milli_g'], [1000, 0, 0])
        times = [x['t_us'] for x in events]
        self.assertEqual(times, sorted(times))

    def test_events_only_close_and_reopen(self):
        d = self.dialog
        d.bind(self.worker)
        d.screen.setChecked(False)
        d.sound.setChecked(False)
        self.assertFalse(d.start_button.isEnabled())
        d.inputs.setChecked(True)
        d.start()
        d.stop()
        first = d.last_folder
        d.start()
        d.close()
        self.assertIsNone(self.host.recorder_window)
        self.assertNotEqual(d.last_folder, first)
        self.assertEqual([f.name for f in first.iterdir()], ['Events.jsonl'])
        self.warning.assert_not_called()
