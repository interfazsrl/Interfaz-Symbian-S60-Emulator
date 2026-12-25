"""Synthetic, two-piece RM-38 core and variant. No Nokia files are required."""

import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

TOOLS = Path(__file__).resolve().parents[1] / "vendor/qembian/tools"
with patch.object(sys, "path", [str(TOOLS), *sys.path]):
    import romcompose
    import romimg

    from guest.xip3250 import reconstruct


CORE = 0xF8001000
EXT = 0xFC000000
FLASH_HEADER = b"\xb2" + bytes(4)


def block(address, payload, name=None):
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


def segment(name, loadAddress, payload, gap=0):
    # Physical order differs from file order. The metadata spans two records.
    data = bytes(0xC00) + payload
    return (
        block(loadAddress, b"record", name)
        + block(loadAddress + 0x400 + gap, data[0x400:])
        + block(loadAddress, data[:0x400])
    )


def directory(data, base, entries, offset):
    tree = romcompose.build_tree(entries)
    raw, root, _ = romcompose.emit_dirs(tree, base + 0x400)
    data[0x400 : 0x400 + len(raw)] = raw
    struct.pack_into("<III", data, offset, 1, 0, root)


def images():
    body = bytearray(0x8000)
    overlay = bytearray(0x4000)
    struct.pack_into("<Q", body, 128, 12345)
    struct.pack_into("<III", body, 140, CORE, len(body), CORE + 0x200)
    struct.pack_into("<I", body, 168, 0x11223344)
    struct.pack_into("<II", body, 188, CORE + 0x300, 0x200)
    struct.pack_into("<II", body, 240, len(body), len(body))
    struct.pack_into("<III", body, 0x300, 1, CORE + 0x1080, CORE + 0x1100)
    struct.pack_into("<III", overlay, 4, EXT, len(overlay), EXT + 0x80)
    struct.pack_into("<QI", overlay, 0x20, 12345, 0x11223344)
    struct.pack_into("<III", overlay, 0x30, len(overlay), len(overlay), EXT + 0x300)
    struct.pack_into("<III", overlay, 0x300, 1, EXT + 0x1080, EXT + 0x1100)

    entries = []
    for segmentIndex, name in enumerate(
        (
            "ekern.exe",
            "EUser.dll",
            "efile.exe",
            "EStart.exe",
            "EwSrv.exe",
            "EikSrvs.exe",
            "Menu.exe",
            "Starter.exe",
            "startup.exe",
            "SysAp.exe",
        )
    ):
        loadAddress = 0x1000 + segmentIndex * 0x100
        if name.endswith(".dll"):
            struct.pack_into("<I", body, loadAddress, 0x10000079)
        else:
            struct.pack_into("<I", body, loadAddress, 0x1000007A)
        struct.pack_into("<III", body, loadAddress + 20, CORE + loadAddress + 0x80, 0, 0x80)
        entries.append(("sys/bin/" + name, CORE + loadAddress, 0x100, 1))
    softwareVersion = "\ufeffV 04.60\\n20-09-07\\nRM-38\\n".encode("utf-16le")
    body[0x6000 : 0x6000 + len(softwareVersion)] = softwareVersion
    entries.append(("resource/versions/sw.txt", CORE + 0x6000, len(softwareVersion), 1))
    directory(body, CORE, entries, 0x200)
    lang = "\ufeffV TEST\\nRM-38".encode("utf-16le")
    overlay[0x2000 : 0x2000 + len(lang)] = lang
    entries.append(("resource/versions/langsw.txt", EXT + 0x2000, len(lang), 1))
    directory(overlay, EXT, entries, 0x80)
    return body, overlay


class SplitXipTests(unittest.TestCase):
    def setUp(self):
        temp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.core, self.pack = temp / "input1", temp / "input2"
        self.body, self.overlay = images()

    def write(self, gap=0):
        self.core.write_bytes(
            FLASH_HEADER
            + segment(b"MCUSW", 0x300400, self.body[:0x4000])
            + segment(b"SOS+CORE1", 0x568F400, self.body[0x4000:], gap)
            + block(0x400, bytes(0x280))
        )
        self.pack.write_bytes(FLASH_HEADER + segment(b"SOS+EXT0", 0x4A00400, self.overlay))

    def testComposerSeesBothSegmentsExtensionAndOneExceptionTable(self):
        self.write()
        originals = self.core.read_bytes(), self.pack.read_bytes()
        flat = reconstruct(self.core, self.pack)
        self.assertEqual(originals, (self.core.read_bytes(), self.pack.read_bytes()))
        rom = romimg.Rom(flat)
        self.assertEqual((rom.base, rom.rootlist), (0xF8000000, EXT + 0x80))
        self.assertEqual((rom.size, rom.compsize, rom.uncompsize), (len(flat),) * 3)
        self.assertEqual(rom.bytes(CORE, len(self.body)), self.body)
        self.assertEqual(rom.bytes(EXT, len(self.overlay)), self.overlay)
        self.assertEqual(
            struct.unpack_from("<4I", flat, rom.excsearch - rom.base),
            (2, CORE + 0x1080, EXT + 0x1080, EXT + 0x1100),
        )
        files = {fileEntry["path"]: fileEntry["addr"] for fileEntry in rom.walk()}
        self.assertEqual(files["sys/bin/ekern.exe"], CORE + 0x1000)
        self.assertEqual(files["resource/versions/sw.txt"], CORE + 0x6000)
        self.assertEqual(files["resource/versions/langsw.txt"], EXT + 0x2000)

    def testSwappedRolesAreRejected(self):
        self.write()
        with self.assertRaisesRegex(ValueError, "MCUSW"):
            reconstruct(self.pack, self.core)

    def testWrongCoreBuildIsRejected(self):
        for offset in (0x20, 0x28):
            with self.subTest(offset=offset):
                self.overlay[offset] = self.overlay[offset] ^ 1
                self.write()
                with self.assertRaisesRegex(ValueError, "does not match"):
                    reconstruct(self.core, self.pack)
                self.overlay[offset] = self.overlay[offset] ^ 1

    def testGapInSecondPartitionIsRejected(self):
        self.write(gap=1)
        with self.assertRaisesRegex(ValueError, "Noncontiguous"):
            reconstruct(self.core, self.pack)

    def testTruncatedExtensionIsRejected(self):
        self.write()
        self.pack.write_bytes(self.pack.read_bytes()[:-1])
        with self.assertRaisesRegex(ValueError, "Truncated"):
            reconstruct(self.core, self.pack)

    def testWrongModelIsRejected(self):
        self.body = self.body.replace("RM-38".encode("utf-16le"), "RM-55".encode("utf-16le"))
        self.write()
        with self.assertRaisesRegex(ValueError, "Expected Nokia 3250"):
            reconstruct(self.core, self.pack)

    def testCorruptPrimaryExecutableIsRejected(self):
        struct.pack_into("<I", self.body, 0x1000, 0)
        self.write()
        with self.assertRaisesRegex(ValueError, "ekern.exe"):
            reconstruct(self.core, self.pack)

    def testExceptionTableOutsideExtensionIsRejected(self):
        struct.pack_into("<I", self.overlay, 0x38, EXT - 4)
        self.write()
        with self.assertRaisesRegex(ValueError, "exception table"):
            reconstruct(self.core, self.pack)


if __name__ == "__main__":
    unittest.main()
