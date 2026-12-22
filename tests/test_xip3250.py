"""Synthetic, two-piece RM-38 core and variant. No Nokia files are required."""

from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch


TOOLS = Path(__file__).resolve().parents[1] / "vendor/qembian/tools"
with patch.object(sys, "path", [str(TOOLS), *sys.path]):
    import romcompose
    import romimg
    from guest.xip3250 import reconstruct


CORE = 0xF8001000
EXT = 0xFC000000
B2 = b"\xb2" + bytes(4)


def block(address, payload, name=None):
    head = (bytes(20) + name.ljust(12, b"\0") + bytes(5)) if name else bytes(6)
    head += struct.pack(">II", len(payload), address)
    marker = b"\x5d\x01\x27" if name else b"\x54\x01\x17"
    return marker + bytes([len(head)]) + head + b"\0" + payload


def segment(name, at, payload, gap=0):
    # Physical order differs from file order. The metadata spans two records.
    data = bytes(0xC00) + payload
    return (block(at, b"record", name) + block(at + 0x400 + gap, data[0x400:])
            + block(at, data[:0x400]))


def directory(data, base, entries, offset):
    tree = romcompose.build_tree(entries)
    raw, root, _ = romcompose.emit_dirs(tree, base + 0x400)
    data[0x400:0x400 + len(raw)] = raw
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
    for i, name in enumerate(("ekern.exe", "EUser.dll", "efile.exe", "EStart.exe",
                              "EwSrv.exe", "EikSrvs.exe", "Menu.exe", "Starter.exe",
                              "startup.exe", "SysAp.exe")):
        at = 0x1000 + i * 0x100
        struct.pack_into("<I", body, at, 0x10000079 if name.endswith(".dll") else 0x1000007A)
        struct.pack_into("<III", body, at + 20, CORE + at + 0x80, 0, 0x80)
        entries.append(("sys/bin/" + name, CORE + at, 0x100, 1))
    sw = "\ufeffV 04.60\\n20-09-07\\nRM-38\\n".encode("utf-16le")
    body[0x6000:0x6000 + len(sw)] = sw
    entries.append(("resource/versions/sw.txt", CORE + 0x6000, len(sw), 1))
    directory(body, CORE, entries, 0x200)
    lang = "\ufeffV TEST\\nRM-38".encode("utf-16le")
    overlay[0x2000:0x2000 + len(lang)] = lang
    entries.append(("resource/versions/langsw.txt", EXT + 0x2000, len(lang), 1))
    directory(overlay, EXT, entries, 0x80)
    return body, overlay


class SplitXipTests(unittest.TestCase):
    def setUp(self):
        temp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.core, self.pack = temp / "input1", temp / "input2"
        self.body, self.overlay = images()

    def write(self, gap=0):
        self.core.write_bytes(B2 + segment(b"MCUSW", 0x300400, self.body[:0x4000])
                              + segment(b"SOS+CORE1", 0x568F400, self.body[0x4000:], gap)
                              + block(0x400, bytes(0x280)))
        self.pack.write_bytes(B2 + segment(b"SOS+EXT0", 0x4A00400, self.overlay))

    def test_composer_sees_both_segments_extension_and_one_exception_table(self):
        self.write()
        originals = self.core.read_bytes(), self.pack.read_bytes()
        flat = reconstruct(self.core, self.pack)
        self.assertEqual(originals, (self.core.read_bytes(), self.pack.read_bytes()))
        rom = romimg.Rom(flat)
        self.assertEqual((rom.base, rom.rootlist), (0xF8000000, EXT + 0x80))
        self.assertEqual((rom.size, rom.compsize, rom.uncompsize), (len(flat),) * 3)
        self.assertEqual(rom.bytes(CORE, len(self.body)), self.body)
        self.assertEqual(rom.bytes(EXT, len(self.overlay)), self.overlay)
        self.assertEqual(struct.unpack_from("<4I", flat, rom.excsearch - rom.base),
                         (2, CORE + 0x1080, EXT + 0x1080, EXT + 0x1100))
        files = {f["path"]: f["addr"] for f in rom.walk()}
        self.assertEqual(files["sys/bin/ekern.exe"], CORE + 0x1000)
        self.assertEqual(files["resource/versions/sw.txt"], CORE + 0x6000)
        self.assertEqual(files["resource/versions/langsw.txt"], EXT + 0x2000)

    def test_swapped_roles_are_rejected(self):
        self.write()
        with self.assertRaisesRegex(ValueError, "MCUSW"):
            reconstruct(self.pack, self.core)

    def test_wrong_core_build_is_rejected(self):
        for offset in (0x20, 0x28):
            with self.subTest(offset=offset):
                self.overlay[offset] ^= 1
                self.write()
                with self.assertRaisesRegex(ValueError, "does not match"):
                    reconstruct(self.core, self.pack)
                self.overlay[offset] ^= 1

    def test_gap_in_second_partition_is_rejected(self):
        self.write(gap=1)
        with self.assertRaisesRegex(ValueError, "Noncontiguous"):
            reconstruct(self.core, self.pack)

    def test_truncated_extension_is_rejected(self):
        self.write()
        self.pack.write_bytes(self.pack.read_bytes()[:-1])
        with self.assertRaisesRegex(ValueError, "Truncated"):
            reconstruct(self.core, self.pack)

    def test_wrong_model_is_rejected(self):
        self.body = self.body.replace("RM-38".encode("utf-16le"), "RM-55".encode("utf-16le"))
        self.write()
        with self.assertRaisesRegex(ValueError, "Expected Nokia 3250"):
            reconstruct(self.core, self.pack)

    def test_corrupt_primary_executable_is_rejected(self):
        struct.pack_into("<I", self.body, 0x1000, 0)
        self.write()
        with self.assertRaisesRegex(ValueError, "ekern.exe"):
            reconstruct(self.core, self.pack)

    def test_exception_table_outside_extension_is_rejected(self):
        struct.pack_into("<I", self.overlay, 0x38, EXT - 4)
        self.write()
        with self.assertRaisesRegex(ValueError, "exception table"):
            reconstruct(self.core, self.pack)


if __name__ == "__main__":
    unittest.main()
