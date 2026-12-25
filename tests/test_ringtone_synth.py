"""Synthetic phone ringtone tests. Do not open a sound device or use phone files."""

import io
import struct
import wave
from unittest import TestCase

from studio.ringtone_synth import renderRingtone


def midi(*tracks, division=96):
    layout = int(len(tracks) > 1)
    data = struct.pack(">4sIHHH", b"MThd", 6, layout, len(tracks), division)
    for track in tracks:
        data = data + struct.pack(">4sI", b"MTrk", len(track)) + track
    return data


def leftChannel(pcm):
    return [left for left, right in struct.iter_unpack("<hh", pcm)]


def risingEdges(samples):
    return sum(before <= 0 < after for before, after in zip(samples, samples[1:]))


def waveFile(samples, rate=8000, channels=1, width=1):
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as output:
        output.setframerate(rate)
        output.setnchannels(channels)
        output.setsampwidth(width)
        output.writeframes(samples)
    return buffer.getvalue()


class RingtoneTests(TestCase):
    def testNokiaSmartMessagingPreview(self):
        song = bytes.fromhex("024a3a515195cdd004000b20922c20c30c00")
        pcm = renderRingtone(song)
        self.assertEqual(len(pcm), 99224)
        self.assertTrue(any(pcm))
        self.assertEqual(renderRingtone(song, maxSeconds=0.25), pcm[:44100])
        with self.assertRaises(ValueError):
            renderRingtone(song[:-1])

    def testSystemPulseMonoWavAtEightKilohertz(self):
        source = waveFile(bytes([128, 255, 128, 0]) * 200)
        rendered = renderRingtone(source)
        self.assertEqual(len(rendered), 4410 * 4)
        self.assertTrue(all(left == right for left, right in struct.iter_unpack("<hh", rendered)))
        samples = leftChannel(rendered)
        self.assertEqual(samples[0], 0)
        self.assertAlmostEqual(risingEdges(samples), 200, delta=1)
        self.assertLessEqual(max(map(abs, samples)), 8192)
        self.assertGreater(max(samples), 7000)
        self.assertTrue(0 < samples[1] < samples[2])

    def testStereoPcmRetainsChannelsAndClipsDuration(self):
        raw = struct.pack("<hh", -32000, 8000) * 441
        for rate in (22050, 44100, 48000):
            with self.subTest(sampleRate=rate):
                source = waveFile(raw, rate, channels=2, width=2)
                rendered = renderRingtone(source, maxSeconds=0.005)
                self.assertEqual(rendered, struct.pack("<hh", -8000, 2000) * round(44100 * 0.005))

    def testPcmRejectsBadHeadersAndLimitsLargerFilesToWav(self):
        source = waveFile(bytes([140]) * (2 * 1024 * 1024 + 16))
        self.assertEqual(len(renderRingtone(source, maxSeconds=0.01)), 441 * 4)
        for invalid in [
            source[:-10],
            source.replace(b"WAVE", b"RMID", 1),
            waveFile(bytes(48), width=3),
            waveFile(bytes(48), channels=3),
            waveFile(bytes(8 * 1024 * 1024)),
            b"RIFF\x04\x00\x00\x00WAVE",
        ]:
            with self.assertRaises(ValueError):
                renderRingtone(invalid)

    def testMIDIChannelPitchAndRunningStatus(self):
        track = bytes.fromhex("00 90 45 64 60 45 00 60 51 64 60 51 00 00 ff 2f 00")
        rendered = renderRingtone(midi(track), rate=8000)
        self.assertEqual(len(rendered), 12000 * 4)
        self.assertTrue(all(left == right for left, right in struct.iter_unpack("<hh", rendered)))
        samples = leftChannel(rendered)
        self.assertAlmostEqual(risingEdges(samples[:4000]), 220, delta=1)
        self.assertEqual(max(map(abs, samples[4000:8000])), 0)
        self.assertAlmostEqual(risingEdges(samples[8000:]), 440, delta=1)

    def testMultitrackTempoChangesAndPolyphony(self):
        conductor = bytes.fromhex("00 ff 51 03 07 a1 20 60 ff 51 03 0f 42 40 60 ff 2f 00")
        first = bytes.fromhex("00 90 45 60 81 40 80 45 00 00 ff 2f 00")
        second = bytes.fromhex("60 91 4c 60 60 81 4c 00 00 ff 2f 00")
        chord = leftChannel(renderRingtone(midi(conductor, first, second), 8000))
        melody = leftChannel(renderRingtone(midi(conductor, first), 8000))
        harmony = leftChannel(renderRingtone(midi(conductor, second), 8000))
        self.assertEqual(len(chord), 12000)
        self.assertEqual(chord[:4000], melody[:4000])
        self.assertNotEqual(chord[4000:], melody[4000:])
        self.assertEqual(chord, [low + high for low, high in zip(melody, harmony)])

    def testVelocityVolumeProgramsAndDrums(self):
        def samples(program=0, velocity=100, volume=100, channel=0):
            track = bytes(
                [
                    0,
                    0xC0 + channel,
                    program,
                    0,
                    0xB0 + channel,
                    7,
                    volume,
                    0,
                    0x90 + channel,
                    42,
                    velocity,
                    96,
                    0x80 + channel,
                    42,
                    0,
                ]
            )
            return leftChannel(renderRingtone(midi(track), 8000))

        normal = samples()
        self.assertGreater(max(normal), max(samples(velocity=40)))
        self.assertGreater(max(normal), max(samples(volume=20)))
        self.assertEqual(max(samples(volume=0)), 0)
        self.assertNotEqual(normal, samples(program=40))
        drum = samples(channel=9)
        self.assertNotEqual(drum, normal)
        self.assertGreater(max(drum), 0)
        self.assertFalse(any(drum[2000:]))

    def testSustainAndPreviewLimit(self):
        track = bytes.fromhex("00 b0 40 7f 00 90 45 64 30 80 45 00 30 b0 40 00 60 ff 2f 00")
        rendered = leftChannel(renderRingtone(midi(track), 8000))
        self.assertTrue(any(rendered[2000:4000]))
        self.assertFalse(any(rendered[4000:]))
        trimmed = leftChannel(renderRingtone(midi(track), 8000, maxSeconds=0.25))
        self.assertEqual(len(trimmed), 2000)
        self.assertEqual(trimmed[-1], 0)

    def testRiffContainerAndFrameTiming(self):
        # 25 frames per second and 40 ticks per frame, 500 ticks.
        tune = midi(bytes.fromhex("00 90 3c 60 83 74 80 3c 00"), division=0xE728)
        payload = b"RMIDJUNK\x01\x00\x00\x00A\x00data" + struct.pack("<I", len(tune)) + tune
        wrapped = b"RIFF" + struct.pack("<I", len(payload)) + payload
        rendered = renderRingtone(wrapped)
        self.assertEqual(len(rendered), 44100 * 4 // 2)
        self.assertEqual(rendered, renderRingtone(tune))

    def testRtttlDefaultsRestsSharpsAndDottedLengths(self):
        melody = b"Preview:d=4,o=4,b=120:a,8p,8a#5.,8a#.5"
        samples = leftChannel(renderRingtone(melody, 8000))
        self.assertEqual(len(samples), 12000)
        self.assertAlmostEqual(risingEdges(samples[:4000]), 207, delta=1)
        self.assertFalse(any(samples[4000:6000]))
        self.assertEqual(samples[6000:9000], samples[9000:])
        self.assertGreater(risingEdges(samples[6000:9000]), 300)

    def testMalformedFilesAndBounds(self):
        for invalid in [
            b"",
            b"MThd",
            b"RIFF\xff\xff\xff\xffRMID",
            b"missing notes",
            b"Invalid:b=0:c",
            b"Invalid:d=4:o",
            b"Invalid::3a",
            b"X" * 2097153,
            midi(b"\x00\x90\x41"),
            midi(b"\x00\x41\x7f"),
            midi(b"\x00\xff\x51\x03\x00"),
            midi(b"\xff\xff\xff\xff\x00\x90\x40\x50"),
            midi(b"\x00\x90\x40\x50\x10\x80\x40\x00", division=0),
        ]:
            with self.subTest(data=invalid[:32]):
                with self.assertRaises(ValueError):
                    renderRingtone(invalid)
        with self.assertRaises(ValueError):
            renderRingtone(b"Test::a", rate=1000000000)
        with self.assertRaises(ValueError):
            renderRingtone(b"Test::a", maxSeconds=9999)

    def testDenseFileHasBoundedOutput(self):
        onsets = b"".join(bytes([0, 0x90, note, 127]) for note in range(32, 90))
        track = onsets + bytes.fromhex("ff ff ff 7f ff 2f 00")
        samples = leftChannel(renderRingtone(midi(track), 8000, maxSeconds=1))
        self.assertEqual(len(samples), 8000)
        self.assertLessEqual(max(map(abs, samples)), 12000)
        self.assertTrue(any(samples))
