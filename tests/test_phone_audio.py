"""Synthetic phone PCM and transport tests. Never open a real output device."""

import os
import struct
import tempfile
import threading
import time
from enum import Enum
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock, patch

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication

from guest import legacy_sound
from guest import studio_audio as guest
from guest.camera_engine import _plan
from studio import audio

HEADER = b"RIFF\0\0\0\0WAVE" + guest.FORMAT + b"\0\0\0\0"
PACKET = struct.Struct("!HHI")
FRAME = b"\x11\x12\x13\x14"


class AudioPackets(TestCase):
    def setUp(self):
        self.sender = guest.PhoneSound()
        self.addCleanup(self.sender.close)

    def testFragmentedHeaderAndStereoPairs(self):
        data = HEADER + FRAME * 3
        for byte in data:
            self.sender.consume(bytes([byte]))
        self.assertEqual(list(self.sender.queue), [PACKET.pack(0, 0, 4) + FRAME] * 3)
        self.assertFalse(self.sender.pending)

    def testBadWaveDataRejected(self):
        with self.assertRaises(ValueError):
            self.sender.consume(HEADER.replace(b"WAVE", b"bad!") + FRAME)
        self.assertFalse(self.sender.queue)

    def testSilenceTailAndBoundedBacklog(self):
        silence = bytes(guest.CHUNK)
        self.sender.consume(HEADER + silence)
        self.assertFalse(self.sender.queue)
        self.sender.consume(FRAME + silence * 16)
        self.assertLess(len(self.sender.queue), 8)
        self.assertTrue(self.sender.queue[0].endswith(FRAME + silence[:-4]))
        for sampleByte in range(50):
            self.sender.consume(bytes([sampleByte]) * guest.CHUNK)
        self.assertEqual(len(self.sender.queue), 8)
        self.assertEqual(self.sender.queue[-1][8:], bytes([49]) * guest.CHUNK)


class ModemTones(TestCase):
    def testPreviewControlPreservesOfflineAndVirtualSimTables(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            stock = root / "src/qemu-ngage/isi-replies.txt"
            stock.parent.mkdir(parents=True)
            stock.write_text("reply 1F 04 06 0D 00\n")
            virtualSim = root / "mobile.txt"
            virtualSim.write_text("reply 31 19 1A 01\nreply 0B 19 1A 12 34\n")
            sound = Mock()
            sound.temp.name = folder
            for model in ("ngage", "ngageqd", "nokia7650", "nokia3650"):
                for source in (stock, virtualSim):
                    options = ["--debug", "guest_errors"]
                    if source == virtualSim:
                        options.extend(["--isi", str(source)])
                    original = source.read_text()
                    result = legacy_sound.audioOptions(root, model, sound, options)
                    self.assertEqual(result.count("--isi"), 1)
                    replies = Path(result[result.index("--isi") + 1]).read_text()
                    self.assertTrue(replies.startswith(original))
                    self.assertEqual(replies.count("reply 0B 19 "), 1)
                    self.assertIn("reply E8 2A 2B", replies)
                    self.assertIn("reply E8 27 2B", replies)
                    self.assertIn("reply E8 20 21", replies)
                    self.assertEqual(source.read_text(), original)
            self.assertEqual(legacy_sound.audioOptions(root, "nokia6600", sound, []), [])
            sound.temp = None
            self.assertEqual(legacy_sound.audioOptions(root, "ngage", sound, []), [])

    interfaceTone = bytes.fromhex(
        "00 00 00 1f 22 00 00 56 00 01 7f fd 19 01 50 f0 06 00 00 00 "
        "00 00 00 01 02 00 00 0c 00 06 00 11 06 76 02 0b 00 00 00 00"
    )
    dtmf = bytes.fromhex(
        "00 00 00 1f 2a 00 00 56 00 01 7f fd 18 ff 00 40 06 00 00 31 "
        "00 00 00 01 02 00 00 18 00 12 0c 11 05 0f 04 ff 0a 0d 04 "
        "00 0a 0e 10 0b 00 00 00 00"
    )

    def testUiRequestFrequencyDurationAndStereo(self):
        pcm = legacy_sound.render(self.interfaceTone, guest.RATE)
        ngage = bytes.fromhex(
            "00 00 00 1f 1e 00 00 4e 00 01 7f fd 19 01 50 f0 06 00 00 00 "
            "ff ff ff 01 02 ff 00 0c 00 06 00 11 06 76 02 0b"
        )
        self.assertEqual(legacy_sound.render(ngage, guest.RATE), pcm)
        self.assertEqual(len(pcm), guest.RATE * 2 // 100 * 4)
        left = memoryview(pcm).cast("h")[::2]
        self.assertEqual(left, memoryview(pcm).cast("h")[1::2])
        self.assertEqual(left[0], left[-1])
        self.assertEqual(
            sum(
                previousSample < 0 <= currentSample
                for previousSample, currentSample in zip(left, left[1:])
            ),
            33,
        )

    def testDtmfAndUnsupportedOrSilentRequests(self):
        pcm = legacy_sound.render(self.dtmf, guest.RATE)
        self.assertEqual(len(pcm), guest.RATE // 10 * 4)
        self.assertTrue(any(pcm))
        for request, index in (
            (self.interfaceTone, 3),
            (self.interfaceTone, 9),
            (self.interfaceTone, 16),
            (self.interfaceTone, 31),
            (self.dtmf, 19),
            (self.dtmf, 15),
        ):
            invalid = bytearray(request)
            invalid[index] = 0
            self.assertFalse(legacy_sound.render(invalid, guest.RATE))
        self.assertFalse(legacy_sound.render(b"", guest.RATE))

    def _program(self, *notes):
        pulses = b"".join(
            struct.pack(">BHB", 0x11, frequency, duration) for frequency, duration in notes
        )
        body = b"\x00" + pulses + b"\x0b"
        request = bytearray(self.interfaceTone[:30]) + body
        struct.pack_into("<H", request, 4, len(request) - 6)
        struct.pack_into(">HH", request, 26, len(body) + 6, len(body))
        return bytes(request)

    @staticmethod
    def _record(request):
        return struct.pack(">H", len(request)) + request.ljust(legacy_sound.MAX_REQUEST, b"\0")

    @staticmethod
    def _song(*patterns, title=None, unicode=False):
        """Generate synthetic Nokia Smart Messaging commands without a ROM."""
        if unicode:
            header = b"\x03\x4a\x44"
        else:
            header = b"\x02\x4a"
        bits = "0011101"  # Sound
        if title is None:
            bits = bits + "010"
        else:
            if unicode:
                width = 16
            else:
                width = 8
            bits = bits + (
                "001"
                + f"{len(title):04b}"
                + "".join(f"{ord(character):0{width}b}" for character in title)
            )
        bits = bits + f"{len(patterns):08b}"
        for number, loops, instructions in patterns:
            bits = bits + (
                f"000{number:02b}{loops:04b}{len(instructions):08b}" + "".join(instructions)
            )
        bits = bits + "0" * (-len(bits) % 8)
        return header + int(bits, 2).to_bytes(len(bits) // 8, "big") + b"\x00"

    def _songRequest(self, song, sender=0x56):
        request = bytearray(self.interfaceTone[:30]) + song
        request[7] = sender
        struct.pack_into("<H", request, 4, len(request) - 6)
        struct.pack_into(">HH", request, 26, len(song) + 6, len(song))
        return bytes(request)

    def testRtplBasicTemporaryAndUnicodeSharePcmAndTiming(self):
        # At 125 bpm a quarter note is 480 ms. Play A4, pause, then A5.
        pattern = (
            0,
            0,
            ["10001110", "01101", "01000", "001101001000", "001000001000", "01001", "001101001000"],
        )
        song = self._song(pattern, title="Example")
        request = self._songRequest(song)
        rate = 8000
        pcm = legacy_sound.renderRng(song, rate)
        beat = rate * 48 // 100
        self.assertEqual(len(pcm), beat * 3 * 4)
        self.assertEqual(legacy_sound.render(request, rate), pcm)
        self.assertEqual(legacy_sound.renderRng(self._song(pattern), rate), pcm)
        unicodeSong = self._song(pattern, title="\u03b1", unicode=True)
        self.assertEqual(legacy_sound.renderRng(unicodeSong, rate), pcm)
        samples = memoryview(pcm).cast("h")
        self.assertEqual(samples[::2], samples[1::2])
        left = samples[::2]
        self.assertFalse(any(left[beat : 2 * beat]))
        for region, expected in ((left[:beat], 440), (left[2 * beat :], 880)):
            cycles = sum(
                previousSample < 0 <= currentSample
                for previousSample, currentSample in zip(region, region[1:])
            )
            self.assertAlmostEqual(cycles, expected * 0.48, delta=1)

    def testRtplPatternReferenceArticulationVolumeAndTriplets(self):
        # 160 bpm, one dotted quarter, one double dotted quarter, one triplet.
        pattern = (
            1,
            1,
            [
                "10010000",
                "01110",
                "001101001001",
                "1010000",
                "001101001010",
                "1011111",
                "001101001011",
            ],
        )
        song = self._song(pattern, (1, 0, []))
        pcm = legacy_sound.renderRng(song, 8000)
        expected = 0.375 * (1.5 + 1.75 + 2 / 3) * 3
        self.assertEqual(len(pcm), round(expected * 8000) * 4)
        left = memoryview(pcm).cast("h")[::2]
        self.assertTrue(any(left[:2250]))
        self.assertFalse(any(left[2250:9750]))  # Staccato gap and muted beat.
        self.assertTrue(any(left[9750:10750]))
        triplets = self._song((0, 0, ["10010001"] + ["001101010011"] * 27))
        expected = 27 * 60 / 180 / 4 * (2 / 3)
        self.assertEqual(len(legacy_sound.renderRng(triplets, 8000)), round(expected * 8000) * 4)

    def testRtplRejectsTruncationUndefinedPatternsAndIllegalOpcodes(self):
        good = self._song((0, 0, ["001101001000"]))
        for data in (
            good[:3],
            good[:-1],
            good[:-3] + b"\x00",
            good + b"\x01",
            bytes(4097),
            self._song((1, 0, [])),
            self._song((0, 0, ["111"])),
            self._song((0, 0, ["001111101000"])),
            self._song((0, 0, ["01111"])),
            self._song((0, 15, ["01001"])),
        ):
            self.assertFalse(legacy_sound.renderRng(data, 8000))
        infinite = self._song((0, 15, ["001101001000"]))
        self.assertEqual(len(legacy_sound.renderRng(infinite, 8000)), 30 * 8000 * 4)

    def testRtplSelectionReplacesPreviewAndNavigationStopsIt(self):
        notes = self._song((0, 0, ["001101001000"]))
        stream = legacy_sound.ToneStream(8000)
        stream.feed(self._record(self._songRequest(notes, 0x4E)))
        stream.feed(self._record(self._songRequest(notes)))
        self.assertEqual(len(stream.voices), 1)
        stream.feed(self._record(self.interfaceTone))
        for _ in range(6):
            self.assertTrue(any(stream.pull(stream.deadline)))
        stream.feed(self._record(self.interfaceTone))
        self.assertEqual(
            stream.pull(stream.deadline), legacy_sound.render(self.interfaceTone, 8000)
        )
        self.assertFalse(stream.pull(stream.deadline))
        stream.feed(self._record(self._songRequest(notes)))
        stop = bytearray(self.interfaceTone[:10])
        stop[9] = 4
        stream.feed(self._record(stop))
        self.assertFalse(stream.pull(stream.deadline))

    def testMultiNoteStreamIsPacedAndKeepsAllNotes(self):
        notes = [(440, 2), (660, 1), (880, 3)] * 21
        request = self._program(*notes)
        self.assertGreater(len(request), 256)
        expected = b"".join(legacy_sound.render(self._program(note), guest.RATE) for note in notes)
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

    def testStopMatchesSenderAndRejectsInvalidPrograms(self):
        stream = legacy_sound.ToneStream(guest.RATE)
        melody = self._program((440, 100), (880, 100))
        stop = bytearray(self.interfaceTone[:10])
        stop[9] = 4
        stop[7] = stop[7] + 1
        stream.feed(self._record(melody) + self._record(stop))
        self.assertTrue(stream.pull(12))
        stop[7] = stop[7] - 1
        stream.feed(self._record(stop))
        self.assertFalse(stream.pull(12.02))
        self.assertFalse(stream.voices)
        for bad in (
            melody[:-1],
            melody[:-1] + b"\xff",
            self._program((19, 2)),
            self._program((440, 0)),
            self._program(*([(880, 255)] * 12)),
            self._program(*([(880, 1)] * 121)),
            melody[:35] + b"\x12" + melody[36:],
        ):
            self.assertFalse(legacy_sound.render(bad, guest.RATE))

    def testMultipleSendersStayBoundedAndBadFramesDoNotDesync(self):
        stream = legacy_sound.ToneStream(guest.RATE)
        stream.feed(b"\xff\xff" + bytes(legacy_sound.MAX_REQUEST))
        for sender in range(10):
            request = bytearray(self.interfaceTone)
            request[7] = sender
            stream.feed(self._record(request))
        self.assertEqual(len(stream.voices), legacy_sound.MAX_VOICES)
        self.assertFalse(stream.buffer)
        samples = memoryview(stream.pull(5)).cast("h")
        single = memoryview(legacy_sound.render(self.interfaceTone, guest.RATE)).cast("h")
        self.assertEqual(list(samples), [legacy_sound.MAX_VOICES * value for value in single])

    def testIdleFifoContinuesPlaybackUntilStop(self):
        sender = guest.PhoneSound()
        sender.tones = legacy_sound.ToneStream(guest.RATE)
        sender.header = False
        melody = self._program((440, 2), (880, 7))
        stop = bytearray(self.interfaceTone[:10])
        stop[9] = 4
        reads = [self._record(melody), self._record(stop)]
        ready = iter((True, False, True))

        def selectStep(*args):
            state = next(ready, None)
            if state is None:
                sender.done.set()
            if state:
                return ([1], [], [])
            else:
                return ([], [], [])

        with (
            patch.object(guest.os, "read", side_effect=reads),
            patch.object(guest.select, "select", side_effect=selectStep),
            patch.object(guest.time, "monotonic", side_effect=[1, 1, 1, 1.02, 1.02, 1.03, 1.03]),
        ):
            sender._read()
        pcm = b"".join(packet[8:] for packet in sender.queue)
        self.assertEqual(pcm, legacy_sound.render(melody, guest.RATE)[: guest.RATE * 4 // 25])
        self.assertFalse(sender.tones.voices)

    def testKeypadAndMelodyShareSenderAndRespectVolume(self):
        stream = legacy_sound.ToneStream(guest.RATE)
        melody = self._program((440, 5), (660, 5))
        stream.feed(self._record(self.dtmf) + self._record(melody))
        first = stream.pull(1)
        expected = [
            memoryview(legacy_sound.render(request, guest.RATE)).cast("h")
            for request in (self.dtmf, melody)
        ]
        mixed = list(memoryview(first).cast("h"))
        self.assertEqual(
            mixed,
            [keypadSample + melodySample for keypadSample, melodySample in zip(*expected)][
                : len(mixed)
            ],
        )
        quiet = bytearray(melody)
        quiet[16] = 1
        self.assertEqual(max(memoryview(legacy_sound.render(quiet, guest.RATE)).cast("h")), 650)
        quiet[16] = 0
        self.assertFalse(legacy_sound.render(quiet, guest.RATE))

    def testDigitalPreviewFollowsDevSoundStartAndStop(self):
        stream = legacy_sound.ToneStream(guest.RATE)
        sender = guest.PhoneSound()
        sender.header = False
        self.addCleanup(sender.close)
        block = struct.pack("<hh", 920, -920) * 960
        record = struct.pack(">H", legacy_sound.PCM_MARKER + len(block)) + block
        stream.feed(record[:517])
        self.assertFalse(stream.pull(1))
        stream.feed(record[517:])
        for _ in range(6):
            output = stream.pull(stream.deadline)
            self.assertEqual(len(output), guest.RATE // 50 * 4)
            samples = memoryview(output).cast("h")
            self.assertGreater(max(samples), 800)
            self.assertLess(min(samples), -800)
            self.assertEqual(samples[::2], samples[1::2])
            sender.consume(output)
        self.assertEqual(len(sender.queue), 6)
        self.assertFalse(stream.pull(stream.deadline))
        stream.feed(record + record)
        self.assertTrue(stream.pull(stream.deadline))
        stop = struct.pack(">H", legacy_sound.PCM_MARKER)
        stream.feed(stop)
        self.assertFalse(stream.pull(stream.deadline))
        self.assertFalse(stream.digital)
        stream.feed(self._record(self.interfaceTone))
        self.assertEqual(
            stream.pull(stream.deadline), legacy_sound.render(self.interfaceTone, guest.RATE)
        )

    def testModemHookUsesOnlyTheKnownRequestHandler(self):
        root = Path(__file__).resolve().parents[1]
        source = (root / "vendor/qembian/src/qemu-ngage/hw/arm/ngage_isi.c").read_text(
            encoding="utf-8"
        )
        staged = legacy_sound.injectTones(source)
        self.assertEqual(staged.count("IFZ_MODEM_TONES"), 1)
        self.assertIn("O_NONBLOCK", staged)
        self.assertIn("b[9] == 0x04", staged)
        self.assertIn(f"packet[{legacy_sound.RECORD_SIZE}]", staged)
        with self.assertRaises(RuntimeError):
            legacy_sound.injectTones("unknown modem")
        with self.assertRaises(RuntimeError):
            legacy_sound.injectAudioClock("unknown board")

    def testOnlyOneCombinedEnginePerSession(self):
        sound = Mock()
        sound.sampleRate = guest.RATE
        sound.openPipe.return_value = "pipe"
        with (
            patch.dict(os.environ, {}, clear=True),
            patch("guest.camera_engine.cameraEngine") as build,
        ):
            build.return_value = "offline"
            legacy_sound.connectTones(sound, Path("engine"), "nokia6600", online=True)
            self.assertNotIn("IFZ_DCT4_AUDIO", os.environ)
            os.environ["IFZ_CAMERA_FRAME"] = "sensor"
            legacy_sound.connectTones(sound, Path("engine"), "nokia6600")
            build.assert_not_called()
            del os.environ["IFZ_CAMERA_FRAME"]
            legacy_sound.connectTones(sound, Path("engine"), "ngage")
            build.assert_called_once()
            self.assertEqual(os.environ["NGAGE_QEMU"], "offline")
            self.assertEqual(os.environ["IFZ_MODEM_TONES"], "pipe")
            self.assertEqual(os.environ["IFZ_DCT4_AUDIO"], "1")
            stream = sound.openPipe.call_args.args[0]
            self.assertIsInstance(stream, legacy_sound.ToneStream)
            self.assertEqual(stream.rate, guest.RATE)
            with self.assertRaises(ValueError):
                legacy_sound.connectTones(sound, Path("engine"), "nokian70")

    def testTonesCanCoexistWithCameraWithoutEditingTheBaseEngine(self):
        plan = """
rule c_COMPILER
 command = cc $in -o $out
rule c_LINKER_RSP
 command = cc $in -o $out
build hw_arm_ngage_cam.c.o: c_COMPILER hw/arm/ngage_cam.c
build hw_arm_ngage_isi.c.o: c_COMPILER hw/arm/ngage_isi.c
build hw_arm_ngage.c.o: c_COMPILER hw/arm/ngage.c
build qemu-system-arm: c_LINKER_RSP hw_arm_ngage.c.o hw_arm_ngage_cam.c.o hw_arm_ngage_isi.c.o
"""
        for camera in (False, True):
            sources, rules = _plan(plan, "qemu-system-arm", "temp", camera=camera, tones=True)
            self.assertEqual("camera" in sources, camera)
            self.assertIn("build temp/tones.o: c_COMPILER temp/tones.c", rules)
            self.assertNotIn("hw_arm_ngage_isi.c.o", rules)
            if camera:
                obj = "temp/camera.o"
            else:
                obj = "hw_arm_ngage_cam.c.o"
            self.assertIn(f"build temp/engine: c_LINKER_RSP temp/board.o {obj} temp/tones.o", rules)
        with self.assertRaises(RuntimeError):
            _plan(plan.replace("ngage_isi", "unknown"), "qemu-system-arm", "temp", tones=True)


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
        self.open = self.enterContext(patch("studio.audio._sink", return_value=self.sink))

    def testChangePhoneVolumeAndMuteWithoutReplayingMutedAudio(self):
        self.audio.configure(35, 100)
        self.assertEqual(
            self.audio.stats(), dict(volume=35, buffer_ms=100, queued_ms=0, active=False)
        )
        self.open.assert_not_called()
        self.audio.submit(FRAME * 2)
        self.app.processEvents()
        self.sink.setBufferSize.assert_called_once_with(audio.BUFFER)
        self.sink.setVolume.assert_called_once_with(0.35)
        self.audio.configure(72, 100)
        self.sink.setVolume.assert_called_with(0.72)
        self.sink.reset.assert_not_called()
        self.audio.configure(0, 100)
        self.audio.submit(FRAME * 100)
        self.app.processEvents()
        self.assertEqual(self.audio.stats()["queued_ms"], 0)
        self.assertFalse(self.audio.stats()["active"])
        self.sink.reset.assert_called_once()
        self.audio.configure(60, 100)
        self.app.processEvents()
        self.open.assert_called_once()
        self.audio.submit(FRAME)
        self.app.processEvents()
        self.assertEqual(self.open.call_count, 2)
        self.sink.setVolume.assert_called_with(0.60)
        self.output.write.assert_called_with(FRAME)

    def testBufferResizeRestartsSinkAndBoundsThePendingQueue(self):
        self.sink.bytesFree.return_value = 0
        self.audio.submit(FRAME * 4410)
        self.app.processEvents()
        self.assertEqual(self.audio.stats()["queued_ms"], 200)
        self.sink.bufferSize.return_value = 1764 * 4
        self.audio.configure(90, 40)
        self.sink.reset.assert_called_once()
        self.sink.setBufferSize.assert_called_with(1764 * 4)
        self.assertEqual(
            self.audio.stats(), dict(volume=90, buffer_ms=40, queued_ms=120, active=True)
        )
        self.assertEqual(len(self.audio.pending), 2 * 1764 * 4)
        self.audio.submit(FRAME * 5000)
        self.assertEqual(len(self.audio.pending), 2 * 1764 * 4)

    def testMuteDuringQueuedWakeAndRejectInvalidSettings(self):
        self.audio.submit(FRAME)
        self.audio.configure(0, 100)
        self.audio.configure(35, 55)
        self.app.processEvents()
        self.open.assert_not_called()
        for pair in ((101, 100), (-1, 100), (1, 501), (0, 19), (True, 150), (80, 40.1)):
            with self.assertRaises(ValueError):
                self.audio.configure(*pair)
        self.assertEqual(
            self.audio.stats(), dict(volume=35, buffer_ms=55, queued_ms=0, active=False)
        )

    def testWorkerBufferIsBoundedEvenWhenBlocked(self):
        def receive():
            for _ in range(50):
                self.audio.submit(FRAME * 4096)

        worker = threading.Thread(target=receive)
        worker.start()
        worker.join()
        self.assertEqual(self.audio.pending, FRAME * (audio.LIMIT // 4))
        self.open.assert_not_called()
        self.audio.close()
        self.app.processEvents()
        self.open.assert_not_called()

    def testPartialWritesKeepStereoAlignmentAndStopWithRunner(self):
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

    def testNoDeviceOrDisconnectionCannotBlockAPhone(self):
        self.sink.state.return_value = State.StoppedState
        with self.assertLogs(level="WARNING"):
            self.audio.submit(FRAME)
            self.app.processEvents()
        self.assertFalse(self.audio.pending)
        self.assertIsNone(self.audio.sink)
        self.assertGreater(self.audio.retry, time.monotonic())
        self.audio.submit(FRAME)
        self.assertFalse(self.audio.pending)

    def testEmptyOversizedAndIncompletePcmRejected(self):
        for packet in (b"", FRAME[:3], FRAME * 8193):
            with self.assertRaises(ValueError):
                self.audio.submit(packet)
