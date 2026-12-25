"""Synthetic firmware fixtures. These tests never access an appliance or device."""

import io
import json
import struct
import subprocess
import sys
import tempfile
import unittest
import wave
from contextlib import chdir
from pathlib import Path

from guest import ringtone_library as library
from studio_variants_legacy import _profile

HELPER = Path(library.__file__).resolve()
MIDI = (
    b"MThd\x00\x00\x00\x06\x00\x00\x00\x01\x00\x60"
    b"MTrk\x00\x00\x00\x0c\x00\x90\x3c\x40\x60\x80\x3c\x00\x00\xff\x2f\x00"
)
RTTTL = b"Test:d=8,o=5,b=120:c,d,e,2f#"


def makeWave():
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as stream:
        stream.setparams((1, 1, 8000, 0, "NONE", "uncompressed"))
        stream.writeframes(b"\x80" * 40)
    return buffer.getvalue()


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


class RingtoneLibraryTests(unittest.TestCase):
    def setUp(self):
        temporary = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(chdir(temporary))
        self.output = Path("eka1/nhl8/output")
        self.rom = self.output / "rom/files"
        self.variant = self.output / "variant/files"
        self.phone = ("nokia3650", "snhl8")

    def tracks(self):
        return json.loads(library.response(*self.phone))

    def command(self, *arguments):
        return subprocess.run(
            [sys.executable, "-B", "-", *arguments],
            input=HELPER.read_bytes(),
            capture_output=True,
            timeout=10,
            check=False,
        )

    def testStandaloneStdinListAndFetch(self):
        write(self.rom / "Nokia/Överseas.mid", MIDI)
        result = self.command(*self.phone)
        self.assertEqual(result.returncode, 0, result.stderr)
        (track,) = json.loads(result.stdout)
        self.assertEqual(set(track), {"id", "name"})
        self.assertRegex(track["id"], "^[0-9a-f]{32}$")
        self.assertEqual(track["name"], "Överseas.mid")
        audio = self.command(*self.phone, track["id"])
        self.assertEqual(audio.returncode, 0, audio.stderr)
        self.assertEqual(audio.stdout, MIDI)
        self.assertFalse(Path("__pycache__").exists())

    def testAllFirstEditionPathsMatchImporter(self):
        for model, stock in [
            ("ngage", "snem4"),
            ("ngageqd", "srh29"),
            ("nokia3650", "snhl8"),
            ("nokia7650", "snhl2na"),
        ]:
            for instance in (stock, stock + "v0123456789ab"):
                with self.subTest(instance=instance):
                    folder, default = _profile(model, instance)
                    if not default:
                        write(folder / "variant.json", json.dumps({"model": model}).encode())
                    name = instance + ".mid"
                    write(folder / "output/rom/files/Sounds" / name, MIDI)
                    (entry,) = json.loads(library.response(model, instance))
                    self.assertEqual(entry["name"], name)
                    self.assertEqual(library.response(model, instance, entry["id"]), MIDI)

    def testVariantPrecedenceIsPerPathAndCaseInsensitive(self):
        write(self.rom / "Sounds/A.mid", MIDI)
        write(self.rom / "Sounds/B.mid", MIDI)
        write(self.variant / "sounds/a.MID", MIDI.replace(b"\x3c", b"\x40"))
        write(self.variant / "Additional/B.mid", MIDI)
        tracks = self.tracks()
        self.assertEqual([entry["name"] for entry in tracks], ["a.MID", "B.mid", "B.mid"])
        self.assertEqual(len({entry["id"] for entry in tracks}), 3)
        self.assertEqual(
            library.response(*self.phone, tracks[0]["id"]), MIDI.replace(b"\x3c", b"\x40")
        )

    def testSupportedSignaturesAndRejectedInvalidRng(self):
        wrapped = b"RMIDdata" + struct.pack("<I", len(MIDI)) + MIDI
        riff = b"RIFF" + struct.pack("<I", len(wrapped)) + wrapped
        supported = {
            "A.mid": MIDI,
            "B.midi": MIDI,
            "C.kar": MIDI,
            "D.rmi": riff,
            "E.wav": makeWave(),
            "F.rtx": RTTTL,
            "G.rtttl": RTTTL,
            "H.rng": RTTTL,
            "I.rng": MIDI,
            "J.rng": riff,
            "K.rng": makeWave(),
            "L.rng": bytes.fromhex("024a3a515195cdd004000b20922c20c30c00"),
        }
        for name, data in supported.items():
            write(self.rom / name, data)
        for name, data in [
            ("Fake.mid", b"not MIDI"),
            ("Binary.rng", b"\x02\x55\x1f"),
            ("Empty.wav", b""),
            ("Text.rng", b"junk:foo:bar"),
            ("Other.txt", MIDI),
        ]:
            write(self.rom / name, data)
        actual = {
            entry["name"]: library.response(*self.phone, entry["id"]) for entry in self.tracks()
        }
        self.assertEqual(actual, supported)

    def testSizesAndTrackCount(self):
        for name, data, limit in [
            ("Big.mid", MIDI, 2 << 20),
            ("Big.wav", makeWave(), 8 << 20),
            ("Big.rng", RTTTL, 65536),
            ("Large.rng", MIDI, 2 << 20),
        ]:
            path = write(self.rom / name, data)
            with path.open("r+b") as stream:
                stream.truncate(limit + 1)
        self.assertEqual(self.tracks(), [])
        for index in range(513):
            write(self.rom / f"{index:03d}.mid", MIDI)
        payload = library.response(*self.phone)
        self.assertLessEqual(len(payload), 256 * 1024)
        self.assertEqual(len(json.loads(payload)), 512)

    def testNoOtherProfilesUnrelatedFilesOrStaleIds(self):
        write(Path("build/ngage/phones/User.mid"), MIDI)
        write(self.output / "Elsewhere.mid", MIDI)
        self.assertEqual(self.tracks(), [])
        source = write(self.rom / "First.mid", MIDI)
        identifier = self.tracks()[0]["id"]
        source.rename(self.rom / "Second.mid")
        for invalid in [identifier, "0" * 32, "../First.mid", "", "A" * 32]:
            with self.assertRaises(ValueError):
                library.response(*self.phone, invalid)
        for model, instance in [
            ("nokia3650", "../snhl8"),
            ("nokia3650", "snhl8vabc"),
            ("nokia7650", "snhl8"),
            ("nokia6600", "snhl10"),
        ]:
            with self.assertRaises(ValueError):
                library.response(model, instance)
        variant = "snhl8v000000000001"
        write(Path("build/legacy-variants") / variant / "variant.json", b'{"model":"ngage"}')
        result = self.command("nokia3650", variant)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, b"")
        self.assertNotIn(variant.encode(), result.stderr)

    def testRejectHardLinks(self):
        outside = write(Path("other/Only.mid"), MIDI)
        self.rom.mkdir(parents=True)
        (self.rom / "Alias.mid").hardlink_to(outside.absolute())
        self.assertEqual(self.tracks(), [])

    def testRejectSymlinksAtAllLevels(self):
        outside = write(Path("other/Only.mid"), MIDI).absolute()
        self.rom.mkdir(parents=True)
        try:
            (self.rom / "Alias.mid").symlink_to(outside)
        except OSError as error:
            self.skipTest(f"Symbolic links unavailable: {error}")
        (self.rom / "nested").symlink_to(outside.parent, target_is_directory=True)
        self.variant.parent.mkdir(parents=True)
        self.variant.symlink_to(outside.parent, target_is_directory=True)
        self.assertEqual(self.tracks(), [])
