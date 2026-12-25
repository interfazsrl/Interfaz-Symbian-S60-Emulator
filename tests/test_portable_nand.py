"""Verify the RM-84 writer against Qembian's scalar reference using synthetic pages."""

import importlib.util
import random
import struct
import tempfile
from pathlib import Path
from unittest import TestCase

from studio_nand import pageEcc, writeNand

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "rm1_nand", ROOT / "vendor/qembian/eka1/tools/rm1_nand.py"
)
nand = importlib.util.module_from_spec(spec)
spec.loader.exec_module(nand)


class PortableNand(TestCase):
    def testAllBitAddressesAndTheirComplements(self):
        # A page with a single set bit encodes that bit's address in the
        # low half and its 12-bit complement in the high half.
        for address in range(4096):
            page = (1 << address).to_bytes(512, "little")
            self.assertEqual(pageEcc(page), address | ((address ^ 0xFFF) << 16), address)

    def testPageParityMatchesScalarReference(self):
        rng = random.Random(84)
        pages = [bytes(512), b"\xff" * 512, (b"Nokia 6630 NAND" * 40)[:512]]
        pages.extend(rng.randbytes(512) for _ in range(8))
        for pageIndex, page in enumerate(pages):
            with self.subTest(page=pageIndex):
                self.assertEqual(pageEcc(page), nand.ecc(page))

    def testN70ImageLayoutSparesAndErasedPages(self):
        # Match the sizes from Qembian's Rm84UserStart regression, leaving
        # most of each partition erased so no firmware data is needed.
        core = bytearray(b"\xff") * 0x1346ED4
        core[:4] = b"ROFS"
        struct.pack_into("<I", core, 0x2C, 0x13F0000)
        core[-8:] = b"core end"
        variant = bytearray(b"\xff") * 0xBA1800
        variant[:4] = b"ROFx"
        variant[-9:] = b"pack tail"
        parts, records = nand.layout(core, variant, 0x2600000)
        self.assertEqual(
            records,
            [
                ("SOS-ROFS", 0x100000, 0x13F0000 + len(variant)),
                ("SOS-USER", 0x2600000, (4096 - 0x4C) * 0x4000 - 0x2600000),
            ],
        )
        self.assertEqual([offset for offset, _ in parts], [0x100 * 512, 0x100000, 0x14F0000])

        # Compare every raw page. Only the TOC and the first and last pages
        # of each synthetic partition should have data and spare codes.
        written = {0x100: nand.toc(records)[:512]}
        for start, data in parts[1:]:
            last = (len(data) - 1) // 512
            written[start // 512] = data[:512]
            written[start // 512 + last] = data[last * 512 :].ljust(512, b"\xff")

        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "nand.img"
            writeNand(nand, target, core, variant)
            self.assertEqual(target.stat().st_size, 4096 * 32 * 528)
            blank = b"\xff" * 528
            with target.open("rb") as stream:
                for number in range(4096 * 32):
                    raw = stream.read(528)
                    if number not in written:
                        self.assertEqual(raw, blank, number)
                        continue
                    main = written[number]
                    self.assertEqual(raw[:512], main, number)
                    self.assertEqual(raw[512:], nand.spare_for_ecc(nand.ecc(main)), number)

    def testInvalidLayoutKeepsExistingImage(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "nand.img"
            target.write_bytes(b"previous image")
            core = bytearray(b"ROFS" + bytes(508))
            for maximum in (0x100, 0x201, 0x2500000):
                with self.subTest(maximum=maximum):
                    struct.pack_into("<I", core, 0x2C, maximum)
                    with self.assertRaises(ValueError):
                        writeNand(nand, target, core, b"variant")
                    self.assertEqual(target.read_bytes(), b"previous image")
