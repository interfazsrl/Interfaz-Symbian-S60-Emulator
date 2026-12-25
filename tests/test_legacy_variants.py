"""Use small synthetic EKA1 images with the actual Qembian extraction tools."""

import struct
import subprocess
import sys
import tempfile
import unittest
import zlib
from contextlib import chdir
from pathlib import Path

from studio.devices import PHONES
from studio.variants import prepare, route, variantId
from studio_variants_legacy import buildLegacy, legacyOptions

ROOT = Path(__file__).resolve().parents[1]
VENDOR = ROOT / "vendor/qembian"
NAND_BYTES = 4096 * 32 * 528
CUSTOM = ["Core file.custom", "my language pack.bin"]


def rom():
    data = bytearray(4096)
    struct.pack_into("<I", data, 0, 0xEA000086)
    struct.pack_into(
        "<8I",
        data,
        0x8C,
        0x50000000,
        len(data),
        0x50000200,
        0x80000000,
        0x80400000,
        0x50000500,
        0x50000600,
        0,
    )
    struct.pack_into("<III", data, 0x200, 1, 0, 0x50000220)
    return data


def dct4(payload, address):
    head = (
        address.to_bytes(4, "big")
        + bytes([255 - sum(payload) % 256])
        + len(payload).to_bytes(3, "big")
    )
    return b"\xa2\0\0\0\x04\0\0\0\0\x14" + head + bytes([255 - sum(head) % 256]) + payload


def n70():
    def block(payload, address, header=False):
        if header:
            desc = bytes(20) + b"SOS_CORE".ljust(12, b"\0") + bytes(5)
        else:
            desc = bytes(6)
        desc = desc + struct.pack(">II", len(payload), address)
        if header:
            tag = b"\x5d\x01\x27"
        else:
            tag = b"\x54\x01\x17"
        return tag + bytes([len(desc)]) + desc + b"\0" + payload

    compressor = zlib.compressobj(9, zlib.DEFLATED, -15)
    stream = compressor.compress(bytes(0x30) + rom()) + compressor.flush()
    prefix = bytes.fromhex("a3959780").ljust(0x3D0, b"\0") + stream
    rofs = bytearray(512)
    rofs[:4] = b"ROFS"
    struct.pack_into("<I", rofs, 0x24, len(rofs))
    struct.pack_into("<I", rofs, 0x2C, 0x1000)
    part = prefix.ljust(0x10000, b"\xff") + rofs
    # Deliberately use different flash addresses from RM-84 5.1003.3.0.1.
    flashHeader = b"\xb2" + bytes(4)
    return (
        flashHeader + block(part[:0x400], 0x80000, True) + block(part[0x400:], 0x80400),
        flashHeader + block(b"ROFx" + bytes(508), 0x1AF0000),
    )


class LegacyVariants(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(chdir(self.root))
        self.inbox = self.root / "incoming"
        self.inbox.mkdir()
        self.calls = []

    def tool(self, python, script, *args):
        self.calls.append(script)
        self.assertEqual(python, "python3")
        if script == "studio_nand.py":
            entry = ROOT / script
        else:
            entry = VENDOR / script
        result = subprocess.run(
            [sys.executable, "-B", entry, *args],
            cwd=VENDOR,
            capture_output=True,
            stdin=subprocess.DEVNULL,
            timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr[-1000:])

    def pair(self, files=CUSTOM, language=b"pack"):
        (self.inbox / files[0]).write_bytes(dct4(rom(), 0))
        (self.inbox / files[1]).write_bytes(dct4(language, 0x1000000))

    def testExplicitRolesSelectOnlyThisProfilesRomAndSegments(self):
        self.pair()
        for model, default in [("ngage", "snem4"), ("ngageqd", "srh29"), ("nokia6600", "snhl10")]:
            with self.subTest(model=model):
                phone = next(
                    candidatePhone for candidatePhone in PHONES if candidatePhone.engine == model
                )
                assigned = {"core": self.inbox / CUSTOM[0], "ppm": self.inbox / CUSTOM[1]}
                pairs = prepare(phone, assigned, "3.2.1")
                engine, name = route(phone, "3.2.1", variantId(phone, "3.2.1", pairs))
                buildLegacy(
                    engine, name, self.inbox, [selectedName for _, selectedName in pairs], self.tool
                )
                base = self.root / "build/legacy-variants" / name
                image, ppm = base / "output/rom/ROM.bin", base / "extracted" / CUSTOM[1]
                self.assertEqual(
                    legacyOptions(model, name), ["--rom", str(image), "--ppm", str(ppm)]
                )
                self.assertEqual(image.read_bytes(), rom())
                self.assertEqual(next(ppm.glob("segment_*.bin")).read_bytes(), b"pack")
                self.assertEqual(legacyOptions(model, default), [])
        self.assertFalse((self.root / "eka1").exists())

    def testStockKeepsVendorLayout(self):
        files = ["nem440.3c1", "nem440.326"]
        self.pair(files)
        buildLegacy("ngage", "snem4", self.inbox, files, self.tool)
        self.assertEqual(Path("eka1/nem4/output/rom/ROM.bin").read_bytes(), rom())
        self.assertTrue(Path("eka1/nem4/extracted/nem440.326").is_dir())
        self.assertFalse(Path("build/legacy-variants").exists())

    def testStock3650ReimportRecoversPartialExtractionWithoutReplacingData(self):
        files = ["NHL83041.7C1", "NHL83041.726"]
        self.pair(files)

        def reimport():
            buildLegacy("nokia3650", "snhl8", self.inbox, files, self.tool)

        folder = Path("eka1/nhl8")
        (folder / "extracted" / files[0]).mkdir(parents=True)
        flash = Path("build/ngage/phones/snhl8.flash")
        flash.parent.mkdir(parents=True)
        flash.write_bytes(b"preserve my data")
        reimport()
        segment = next((folder / "extracted" / files[1]).glob("segment_*.bin"))
        stamp = segment.stat().st_mtime_ns
        reimport()
        self.assertEqual(stamp, segment.stat().st_mtime_ns)
        segment.unlink()
        reimport()
        self.pair(files, b"different")
        with self.assertRaisesRegex(ValueError, "different firmware"):
            reimport()
        self.assertEqual(segment.read_bytes(), b"pack")
        self.assertEqual(flash.read_bytes(), b"preserve my data")

    def testN70UsesIsolatedNandSeedAndPreservesSavedFlash(self):
        for fname, payload in zip(CUSTOM, n70()):
            (self.inbox / fname).write_bytes(payload)
        name = "srm84v0123456789ab"
        core = self.root / "build/legacy-variants" / name / "core"
        flash = self.root / "build/ngage/phones" / (name + ".flash")
        buildLegacy("nokian70", name, self.inbox, CUSTOM, self.tool)
        options = ["--rom", str(core / "ROM.bin"), "--ppm", str(core), "--catch", "pabt,dabt"]
        self.assertEqual(legacyOptions("nokian70", name), options)
        self.assertEqual((core / "ROM.bin").read_bytes(), rom())
        self.assertEqual((core / "nand.img").stat().st_size, NAND_BYTES)
        self.assertEqual(legacyOptions("nokian70", "srm84"), [])
        self.assertFalse(Path("eka1/rm84").exists())
        self.assertFalse(flash.exists())  # QEMU will seed this from --ppm/nand.img
        flash.parent.mkdir(parents=True)
        with flash.open("wb") as stream:
            stream.write(b"kept")
            stream.truncate(NAND_BYTES)
        self.assertEqual(legacyOptions("nokian70", name), options)
        with flash.open("rb") as stream:
            self.assertEqual(stream.read(4), b"kept")
        flash.write_bytes(b"partial")
        with self.assertRaisesRegex(ValueError, "saved N70 flash"):
            legacyOptions("nokian70", name)
        self.assertEqual(flash.read_bytes(), b"partial")
        (core / "nand.img").write_bytes(b"partial")
        with self.assertRaisesRegex(ValueError, "NAND image"):
            legacyOptions("nokian70", name)

    def test6630StockAndVariantUseRm1PartitionTable(self):
        phone = next(
            candidatePhone for candidatePhone in PHONES if candidatePhone.engine == "nokia6630"
        )
        for name, files, folder in [
            ("srm1", phone.legacy, self.root / "eka1/rm1"),
            ("srm1v0123456789ab", CUSTOM, self.root / "build/legacy-variants/srm1v0123456789ab"),
        ]:
            for filename, image in zip(files, n70()):
                (self.inbox / filename).write_bytes(image)
            buildLegacy("nokia6630", name, self.inbox, list(files), self.tool)
            core = folder / "core"
            self.assertEqual((core / "ROM.bin").read_bytes(), rom())
            with (core / "nand.img").open("rb") as image:
                # The second 32-byte TOC entry names the user partition.
                image.seek(0x100 * 528 + 32)
                user = image.read(32)
            self.assertEqual(user[20:28], b"SOS-USER")
            self.assertEqual(
                struct.unpack_from("<II", user), (0x1000000, (4096 - 76) * 16384 - 0x1000000)
            )
            if name == "srm1":
                expected = []
            else:
                expected = ["--rom", str(core / "ROM.bin"), "--ppm", str(core)]
            self.assertEqual(legacyOptions("nokia6630", name), expected)
        self.assertTrue((self.root / "eka1/rm1/fiasco/v27").is_dir())
        self.assertFalse((self.root / "eka1/rm84").exists())

    def testStagedFailureRetryAndIndependentFirmware(self):
        self.pair()
        first, second = "snem4v111111111111", "snem4v222222222222"
        with self.assertRaises(ValueError):

            def ignoreBuildCommand(*args):
                return None

            buildLegacy("ngage", first, self.inbox, CUSTOM, ignoreBuildCommand)
        self.assertEqual(list(Path("build/legacy-variants").iterdir()), [])
        with self.assertRaises(ValueError):
            legacyOptions("ngage", first)
        buildLegacy("ngage", first, self.inbox, CUSTOM, self.tool)
        buildLegacy("ngage", first, self.inbox, CUSTOM, self.tool)
        self.assertEqual(len(self.calls), 2)
        self.pair(language=b"other")
        with self.assertRaisesRegex(ValueError, "different firmware"):
            buildLegacy("ngage", first, self.inbox, CUSTOM, self.tool)
        buildLegacy("ngage", second, self.inbox, CUSTOM, self.tool)
        for name, pack in [(first, b"pack"), (second, b"other")]:
            ppm = Path(legacyOptions("ngage", name)[3])
            self.assertEqual(next(ppm.glob("segment_*.bin")).read_bytes(), pack)

    def testInvalidProfilesAndPairsFailBeforeExtraction(self):
        self.pair()
        for name in ["snem4", "snem4v", "../snem4", "srh29vaabbccddeeff"]:
            with self.assertRaises(ValueError):
                buildLegacy("ngage", name, self.inbox, CUSTOM, self.tool)
        for files in [
            [],
            ["x", "X"],
            ["", "x"],
            ["a.pm", "b"],
            [CUSTOM[0], "../pack"],
            [CUSTOM[0], r"..\file"],
            [CUSTOM[0], "missing"],
        ]:
            with self.assertRaises(ValueError):
                buildLegacy("ngage", "snem4v123456789abc", self.inbox, files, self.tool)
        self.assertEqual(self.calls, [])
