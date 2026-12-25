"""N93 synthetic compressed core and separate language extension, no firmware required."""

import struct
import sys
import zlib
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from guest import build93
from studio.devices import PHONES
from studio.variants import variantId

TOOLS = Path(__file__).resolve().parents[1] / "vendor/qembian/tools"
with patch.object(sys, "path", [str(TOOLS), *sys.path]):
    import rofs

    from guest.xip93 import extract

FLASH_HEADER = b"\xb2" + bytes(4)


def block(payload, address=0, name=None):
    if name:
        head = bytes(20) + name.ljust(12, b"\0") + bytes(5)
    else:
        head = bytes(6)
    head = head + struct.pack(">II", len(payload), address)
    if name:
        marker = b"\x5d\x01\x27"
    else:
        marker = b"\x54\x01\x17"
    return marker + bytes([len(head)]) + head + b"\0" + payload


def filesystem(version, base=0, model="RM-55"):
    text = f"V {version}\n17-08-06\n{model}\n".encode("utf-16le")
    if base:
        resourceName = "langsw.txt"
    else:
        resourceName = "sw.txt"
    entry = dict(
        uids=bytes(16),
        attx=255,
        att=1,
        name=resourceName,
        addr=base + 512,
        size=len(text),
    )
    node = dict(files=[entry], dirs=[])
    for name in ["Versions", "Resource"]:
        node["entry"] = dict(uids=bytes(16), attx=255, att=16, name=name)
        node = dict(files=[], dirs=[node])
    tree, _, _ = rofs.serialize_tree(node, base + 48)
    data = bytearray(512) + text
    if base:
        data[:4] = b"ROFx"
    else:
        data[:4] = b"ROFS"
    data[4] = 48
    struct.pack_into("<I", data, 8, base + 48)
    struct.pack_into("<III", data, 36, len(data), 0, 0x2900000)
    data[48 : 48 + len(tree)] = tree
    return data


class N93ExtractTests(TestCase):
    def testGuestValidatesActiveVariantAndDetectsChanges(self):
        phone = next(candidatePhone for candidatePhone in PHONES if candidatePhone.code == "RM-55")
        pairs = [(candidatePhone, candidatePhone.name) for candidatePhone in self.paths.values()]
        profile = "11.0.034-ifz-" + variantId(phone, "11.0.034", pairs)
        names = {role: path.name for role, path in self.paths.items()}
        folder = self.paths["core"].parent
        self.assertEqual(build93._inputs(folder, names, profile), (self.paths, "11.0.034"))
        for bad in (
            dict(names, core="../file"),
            dict(names, rofs2=names["core"]),
            dict(names, extra="unknown"),
            {"core": names["core"]},
        ):
            with self.assertRaises(ValueError):
                build93._inputs(folder, bad, profile)
        self.paths["core"].write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "changed"):
            build93._inputs(folder, names, profile)

    def testN93DisplayHasAnIndependentCoverDriver(self):
        source = (TOOLS.parent / "src/standins/d_display/d_display.cpp").read_text(encoding="utf-8")
        result = build93._displaySource(source)
        self.assertIn("if (iScreen == 1)", result)
        self.assertIn("ThreadRawWrite(client, a1, &coverRotation, sizeof(TInt))", result)
        self.assertIn("ThreadRawWrite(client, a1, &Rotation, sizeof(TInt))", result)
        self.assertIn("coverRotation = orientation;", result)
        self.assertEqual(result.count("SetFbOrientation();"), source.count("SetFbOrientation();"))
        with self.assertRaises(ValueError):
            build93._displaySource(result)

    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.out = root / "out"
        self.paths = {"core": root / "RM55PE110034.C0", "rofs2": root / "RM55PE110034.V01"}
        self.flat = bytearray(4096)
        struct.pack_into("<III", self.flat, 140, 0x80000000, 0xC00000, 0x80000200)
        struct.pack_into("<III", self.flat, 512, 1, 0, 0x80000300)
        struct.pack_into("<II", self.flat, 240, 4096, 4096)
        self.primary = filesystem("11.0.034")
        self.lang = filesystem("11.0.034", 0x2900000)
        header = bytearray(32)
        header[:4] = b"\xa3\x95\x97\x80"
        struct.pack_into("<I", header, 28, len(header))
        packed = zlib.compress(self.flat, wbits=-15)
        self.paths["core"].write_bytes(
            FLASH_HEADER
            + block(header, 0x400000, b"SOS*CORE")
            + block(packed + self.primary, 0x400020)
        )
        self.paths["rofs2"].write_bytes(FLASH_HEADER + block(self.lang + bytes(50), 0x3500000))

    def testCompressedCoreAndBareExtensionWithoutContent(self):
        originals = {
            fileRole: firmwarePath.read_bytes() for fileRole, firmwarePath in self.paths.items()
        }
        extract(self.paths, self.out, "11.0.034")
        self.assertEqual((self.out / "core-flat.img").read_bytes(), self.flat)
        self.assertEqual((self.out / "rofs1.img").read_bytes(), self.primary)
        self.assertEqual((self.out / "rofs2.img").read_bytes(), self.lang)
        self.assertFalse((self.out / "uda-c.img").exists())
        self.assertEqual(
            originals,
            {fileRole: firmwarePath.read_bytes() for fileRole, firmwarePath in self.paths.items()},
        )

    def testOptionalContentByPartNumber(self):
        boot = bytearray(512)
        struct.pack_into("<HBHBHH", boot, 11, 512, 8, 1, 2, 512, 128)
        boot[510:] = b"\x55\xaa"
        self.paths["uda"] = self.out.parent / "rm55_8495417_V2.00.fpsx"
        self.paths["uda"].write_bytes(FLASH_HEADER + block(boot))
        extract(self.paths, self.out, "11.0.034")
        self.assertEqual((self.out / "uda-c.img").stat().st_size, 512 * 128)

    def testNamedPartitionsUseEmbeddedVersions(self):
        primary = filesystem("20.0.058")
        extension = filesystem("20.0.058.01", 0x2900000)
        self.paths["core"].write_bytes(
            FLASH_HEADER
            + block(b"header", name=b"SOS+CORE")
            + block(self.flat)
            + block(b"header", name=b"SOS+ROFS")
            + block(primary)
        )
        self.paths["rofs2"].write_bytes(
            FLASH_HEADER + block(b"header", name=b"SOS+ROFX") + block(extension)
        )
        extract(self.paths, self.out, "20.0.058")
        self.assertEqual((self.out / "rofs1.img").read_bytes(), primary)
        self.assertEqual((self.out / "rofs2.img").read_bytes(), extension)

    def testWrongReleaseModelOffsetAndTruncatedDataAreNotPublished(self):
        for data in (
            block(filesystem("20.0.058", 0x2900000)),
            block(filesystem("11.0.034", 0x2900000, "RM-132")),
            block(filesystem("11.0.034", 0x2800000)),
            block(self.lang)[:-1],
        ):
            self.paths["rofs2"].write_bytes(FLASH_HEADER + data)
            with self.assertRaises(ValueError):
                extract(self.paths, self.out, "11.0.034")
            self.assertEqual(list(self.out.iterdir()), [])
