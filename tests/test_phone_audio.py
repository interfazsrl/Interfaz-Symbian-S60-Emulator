"""Synthetic phone PCM and transport tests. Never open a real output device."""
from enum import Enum
import os
from pathlib import Path
import struct
import threading
import time
from unittest import TestCase
from unittest.mock import Mock, patch

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication

from guest import studio_audio as guest, legacy_sound
from guest.camera_engine import _plan
from studio import audio


HEADER = b'RIFF\0\0\0\0WAVE' + guest.FORMAT + b'\0\0\0\0'
PACKET = struct.Struct('!HHI')
FRAME = b'\x11\x12\x13\x14'


class AudioPackets(TestCase):
    def setUp(self):
        self.sender = guest.PhoneSound()
        self.addCleanup(self.sender.close)

    def test_fragmented_header_and_stereo_pairs(self):
        data = HEADER + FRAME * 3
        for byte in data:
            self.sender.consume(bytes([byte]))
        self.assertEqual(list(self.sender.queue), [PACKET.pack(0, 0, 4)+FRAME]*3)
        self.assertFalse(self.sender.pending)

    def test_bad_wave_data_rejected(self):
        with self.assertRaises(ValueError):
            self.sender.consume(HEADER.replace(b'WAVE', b'bad!') + FRAME)
        self.assertFalse(self.sender.queue)

    def test_silence_tail_and_bounded_backlog(self):
        silence = bytes(guest.CHUNK)
        self.sender.consume(HEADER + silence)
        self.assertFalse(self.sender.queue)
        self.sender.consume(FRAME + silence*16)
        self.assertLess(len(self.sender.queue), 8)
        self.assertTrue(self.sender.queue[0].endswith(FRAME+silence[:-4]))
        for i in range(50):
            self.sender.consume(bytes([i])*guest.CHUNK)
        self.assertEqual(len(self.sender.queue), 8)
        self.assertEqual(self.sender.queue[-1][8:], bytes([49])*guest.CHUNK)


class ModemTones(TestCase):
    ui = bytes.fromhex('00 00 00 1f 22 00 00 56 00 01 7f fd 19 01 50 f0 06 00 00 00 '
                       '00 00 00 01 02 00 00 0c 00 06 00 11 06 76 02 0b 00 00 00 00')
    dtmf = bytes.fromhex('00 00 00 1f 2a 00 00 56 00 01 7f fd 18 ff 00 40 06 00 00 31 '
                         '00 00 00 01 02 00 00 18 00 12 0c 11 05 0f 04 ff 0a 0d 04 '
                         '00 0a 0e 10 0b 00 00 00 00')

    def test_ui_request_frequency_duration_and_stereo(self):
        pcm = legacy_sound.render(self.ui, guest.RATE)
        ngage = bytes.fromhex('00 00 00 1f 1e 00 00 4e 00 01 7f fd 19 01 50 f0 06 00 00 00 '
                              'ff ff ff 01 02 ff 00 0c 00 06 00 11 06 76 02 0b')
        self.assertEqual(legacy_sound.render(ngage, guest.RATE), pcm)
        self.assertEqual(len(pcm), guest.RATE * 2 // 100 * 4)
        left = memoryview(pcm).cast('h')[::2]
        self.assertEqual(left, memoryview(pcm).cast('h')[1::2])
        self.assertEqual(left[0], left[-1])
        self.assertEqual(sum(a < 0 <= b for a, b in zip(left, left[1:])), 33)

    def test_dtmf_and_unsupported_or_silent_requests(self):
        pcm = legacy_sound.render(self.dtmf, guest.RATE)
        self.assertEqual(len(pcm), guest.RATE // 10 * 4)
        self.assertTrue(any(pcm))
        for request, index in ((self.ui, 3), (self.ui, 9), (self.ui, 16),
                               (self.ui, 31), (self.dtmf, 19), (self.dtmf, 15)):
            invalid = bytearray(request)
            invalid[index] = 0
            self.assertFalse(legacy_sound.render(invalid, guest.RATE))
        self.assertFalse(legacy_sound.render(b'', guest.RATE))

    def _program(self, *notes):
        pulses = b''.join(struct.pack('>BHB', 0x11, frequency, duration)
                          for frequency, duration in notes)
        body = b'\x00' + pulses + b'\x0b'
        request = bytearray(self.ui[:30]) + body
        struct.pack_into('<H', request, 4, len(request) - 6)
        struct.pack_into('>HH', request, 26, len(body) + 6, len(body))
        return bytes(request)

    @staticmethod
    def _record(request):
        return struct.pack('>H', len(request)) + request.ljust(legacy_sound.MAX_REQUEST, b'\0')

    def test_multi_note_stream_is_paced_and_keeps_all_notes(self):
        notes = [(440, 2), (660, 1), (880, 3)] * 21
        request = self._program(*notes)
        self.assertGreater(len(request), 256)
        expected = b''.join(legacy_sound.render(self._program(note), guest.RATE) for note in notes)
        self.assertEqual(legacy_sound.render(request, guest.RATE), expected)
        stream = legacy_sound.ToneStream(guest.RATE)
        record = self._record(request)
        stream.feed(record[:100])
        self.assertFalse(stream.pull(10))
        stream.feed(record[100:])
        pcm = bytearray(stream.pull(10))
        self.assertEqual(len(pcm), guest.RATE * 4 // 50)
        self.assertFalse(stream.pull(10.001))
        self.assertAlmostEqual(stream.timeout(10.001), 0.019)
        for _ in range(63):
            pcm.extend(stream.pull(stream.deadline))
        self.assertEqual(pcm, expected)
        self.assertFalse(stream.voices)

    def test_stop_matches_sender_and_rejects_invalid_programs(self):
        stream = legacy_sound.ToneStream(guest.RATE)
        melody = self._program((440, 100), (880, 100))
        stop = bytearray(self.ui[:10])
        stop[9] = 4
        stop[7] += 1
        stream.feed(self._record(melody) + self._record(stop))
        self.assertTrue(stream.pull(12))
        stop[7] -= 1
        stream.feed(self._record(stop))
        self.assertFalse(stream.pull(12.02))
        self.assertFalse(stream.voices)
        for bad in (melody[:-1], melody[:-1] + b'\xff', self._program((19, 2)),
                    self._program((440, 0)), self._program(*([(880, 255)] * 12)),
                    self._program(*([(880, 1)] * 121)), melody[:35] + b'\x12' + melody[36:]):
            self.assertFalse(legacy_sound.render(bad, guest.RATE))

    def test_multiple_senders_stay_bounded_and_bad_frames_do_not_desync(self):
        stream = legacy_sound.ToneStream(guest.RATE)
        stream.feed(b'\xff\xff' + bytes(legacy_sound.MAX_REQUEST))
        for sender in range(10):
            request = bytearray(self.ui)
            request[7] = sender
            stream.feed(self._record(request))
        self.assertEqual(len(stream.voices), legacy_sound.MAX_VOICES)
        self.assertFalse(stream.buffer)
        samples = memoryview(stream.pull(5)).cast('h')
        single = memoryview(legacy_sound.render(self.ui, guest.RATE)).cast('h')
        self.assertEqual(list(samples), [legacy_sound.MAX_VOICES * value for value in single])

    def test_idle_fifo_continues_playback_until_stop(self):
        sender = guest.PhoneSound()
        sender.tones = legacy_sound.ToneStream(guest.RATE)
        sender.header = False
        melody = self._program((440, 2), (880, 7))
        stop = bytearray(self.ui[:10])
        stop[9] = 4
        reads = [self._record(melody), self._record(stop)]
        ready = iter((True, False, True))

        def select_step(*args):
            state = next(ready, None)
            if state is None:
                sender.done.set()
            return ([1] if state else [], [], [])

        with patch.object(guest.os, 'read', side_effect=reads), \
                patch.object(guest.select, 'select', side_effect=select_step), \
                patch.object(guest.time, 'monotonic', side_effect=[1, 1, 1, 1.02, 1.02, 1.03, 1.03]):
            sender._read()
        pcm = b''.join(packet[8:] for packet in sender.queue)
        self.assertEqual(pcm, legacy_sound.render(melody, guest.RATE)[:guest.RATE * 4 // 25])
        self.assertFalse(sender.tones.voices)

    def test_keypad_and_melody_share_sender_and_respect_volume(self):
        stream = legacy_sound.ToneStream(guest.RATE)
        melody = self._program((440, 5), (660, 5))
        stream.feed(self._record(self.dtmf) + self._record(melody))
        first = stream.pull(1)
        expected = [memoryview(legacy_sound.render(request, guest.RATE)).cast('h')
                    for request in (self.dtmf, melody)]
        mixed = list(memoryview(first).cast('h'))
        self.assertEqual(mixed, [a + b for a, b in zip(*expected)][:len(mixed)])
        quiet = bytearray(melody)
        quiet[16] = 1
        self.assertEqual(max(memoryview(legacy_sound.render(quiet, guest.RATE)).cast('h')), 650)
        quiet[16] = 0
        self.assertFalse(legacy_sound.render(quiet, guest.RATE))

    def test_modem_hook_uses_only_the_known_request_handler(self):
        root = Path(__file__).resolve().parents[1]
        source = (root / 'vendor/qembian/src/qemu-ngage/hw/arm/ngage_isi.c').read_text(encoding='utf-8')
        staged = legacy_sound.inject_tones(source)
        self.assertEqual(staged.count('IFZ_MODEM_TONES'), 1)
        self.assertIn('O_NONBLOCK', staged)
        self.assertIn('b[9] == 0x04', staged)
        self.assertIn(f'packet[{legacy_sound.RECORD_SIZE}]', staged)
        with self.assertRaises(RuntimeError):
            legacy_sound.inject_tones('unknown modem')

    def test_only_one_combined_engine_per_session(self):
        sound = Mock()
        sound.sample_rate = guest.RATE
        sound.open_pipe.return_value = 'pipe'
        with patch.dict(os.environ, {}, clear=True), patch('guest.camera_engine.camera_engine') as build:
            build.return_value = 'offline'
            legacy_sound.connect_tones(sound, Path('engine'), 'nokia6600', online=True)
            os.environ['IFZ_CAMERA_FRAME'] = 'sensor'
            legacy_sound.connect_tones(sound, Path('engine'), 'nokia6600')
            build.assert_not_called()
            del os.environ['IFZ_CAMERA_FRAME']
            legacy_sound.connect_tones(sound, Path('engine'), 'ngage')
            build.assert_called_once()
            self.assertEqual(os.environ['NGAGE_QEMU'], 'offline')
            self.assertEqual(os.environ['IFZ_MODEM_TONES'], 'pipe')
            stream = sound.open_pipe.call_args.args[0]
            self.assertIsInstance(stream, legacy_sound.ToneStream)
            self.assertEqual(stream.rate, guest.RATE)
            with self.assertRaises(ValueError):
                legacy_sound.connect_tones(sound, Path('engine'), 'nokian70')

    def test_tones_can_coexist_with_camera_without_editing_the_base_engine(self):
        plan = '''
rule c_COMPILER
 command = cc $in -o $out
rule c_LINKER_RSP
 command = cc $in -o $out
build hw_arm_ngage_cam.c.o: c_COMPILER hw/arm/ngage_cam.c
build hw_arm_ngage_isi.c.o: c_COMPILER hw/arm/ngage_isi.c
build qemu-system-arm: c_LINKER_RSP soc.o hw_arm_ngage_cam.c.o hw_arm_ngage_isi.c.o
'''
        for camera in (False, True):
            sources, rules = _plan(plan, 'qemu-system-arm', 'temp', camera=camera, tones=True)
            self.assertEqual('camera' in sources, camera)
            self.assertIn('build temp/tones.o: c_COMPILER temp/tones.c', rules)
            self.assertNotIn('hw_arm_ngage_isi.c.o', rules)
            obj = 'temp/camera.o' if camera else 'hw_arm_ngage_cam.c.o'
            self.assertIn(f'build temp/engine: c_LINKER_RSP soc.o {obj} temp/tones.o', rules)
        with self.assertRaises(RuntimeError):
            _plan(plan.replace('ngage_isi', 'unknown'), 'qemu-system-arm', 'temp', tones=True)


class Worker(QObject):
    finished = Signal()
    message = Signal(str)


class State(Enum):
    ActiveState = 1
    StoppedState = 2


class PhonePlayback(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.runner = Worker()
        self.audio = audio.PhoneAudio(self.runner)
        self.addCleanup(self.audio.close)
        self.sink = Mock()
        self.sink.state.return_value = State.ActiveState
        self.sink.bufferSize.return_value = audio.BUFFER
        self.sink.bytesFree.return_value = 7
        self.output = self.sink.start.return_value
        self.output.write.side_effect = len
        self.open = self.enterContext(patch('studio.audio._sink', return_value=self.sink))

    def test_change_phone_volume_and_mute_without_replaying_muted_audio(self):
        self.audio.configure(35, 100)
        self.assertEqual(self.audio.stats(), dict(volume=35, buffer_ms=100, queued_ms=0, active=False))
        self.open.assert_not_called()
        self.audio.submit(FRAME*2)
        self.app.processEvents()
        self.sink.setBufferSize.assert_called_once_with(audio.BUFFER)
        self.sink.setVolume.assert_called_once_with(.35)
        self.audio.configure(72, 100)
        self.sink.setVolume.assert_called_with(.72)
        self.sink.reset.assert_not_called()
        self.audio.configure(0, 100)
        self.audio.submit(FRAME * 100)
        self.app.processEvents()
        self.assertEqual(self.audio.stats()['queued_ms'], 0)
        self.assertFalse(self.audio.stats()['active'])
        self.sink.reset.assert_called_once()
        self.audio.configure(60, 100)
        self.app.processEvents()
        self.open.assert_called_once()
        self.audio.submit(FRAME)
        self.app.processEvents()
        self.assertEqual(self.open.call_count, 2)
        self.sink.setVolume.assert_called_with(.60)
        self.output.write.assert_called_with(FRAME)

    def test_buffer_resize_restarts_sink_and_bounds_the_pending_queue(self):
        self.sink.bytesFree.return_value = 0
        self.audio.submit(FRAME * 4410)
        self.app.processEvents()
        self.assertEqual(self.audio.stats()['queued_ms'], 200)
        self.sink.bufferSize.return_value = 1764 * 4
        self.audio.configure(90, 40)
        self.sink.reset.assert_called_once()
        self.sink.setBufferSize.assert_called_with(1764 * 4)
        self.assertEqual(self.audio.stats(), dict(volume=90, buffer_ms=40, queued_ms=120, active=True))
        self.assertEqual(len(self.audio.pending), 2 * 1764 * 4)
        self.audio.submit(FRAME*5000)
        self.assertEqual(len(self.audio.pending), 2 * 1764 * 4)

    def test_mute_during_queued_wake_and_reject_invalid_settings(self):
        self.audio.submit(FRAME)
        self.audio.configure(0, 100)
        self.audio.configure(35, 55)
        self.app.processEvents()
        self.open.assert_not_called()
        for pair in ((101, 100), (-1, 100), (1, 501), (0, 19), (True, 150), (80, 40.1)):
            with self.assertRaises(ValueError):
                self.audio.configure(*pair)
        self.assertEqual(self.audio.stats(), dict(volume=35, buffer_ms=55, queued_ms=0, active=False))

    def test_worker_buffer_is_bounded_even_when_blocked(self):
        def receive():
            for _ in range(50):
                self.audio.submit(FRAME*4096)
        worker = threading.Thread(target=receive)
        worker.start()
        worker.join()
        self.assertEqual(self.audio.pending, FRAME*(audio.LIMIT//4))
        self.open.assert_not_called()
        self.audio.close()
        self.app.processEvents()
        self.open.assert_not_called()

    def test_partial_writes_keep_stereo_alignment_and_stop_with_runner(self):
        self.audio.submit(FRAME * 2)
        self.app.processEvents()
        self.output.write.assert_called_once_with(FRAME)
        self.assertEqual(self.audio.pending, FRAME)
        self.audio._pump()
        self.assertFalse(self.audio.pending)
        self.runner.finished.emit()
        self.assertTrue(self.audio.closed)
        self.sink.reset.assert_called_once()
        self.audio.submit(FRAME)
        self.assertFalse(self.audio.pending)

    def test_no_device_or_disconnection_cannot_block_a_phone(self):
        self.sink.state.return_value = State.StoppedState
        with self.assertLogs(level='WARNING'):
            self.audio.submit(FRAME)
            self.app.processEvents()
        self.assertFalse(self.audio.pending)
        self.assertIsNone(self.audio.sink)
        self.assertGreater(self.audio.retry, time.monotonic())
        self.audio.submit(FRAME)
        self.assertFalse(self.audio.pending)

    def test_empty_oversized_and_incomplete_pcm_rejected(self):
        for packet in (b'', FRAME[:3], FRAME*8193):
            with self.assertRaises(ValueError):
                self.audio.submit(packet)
