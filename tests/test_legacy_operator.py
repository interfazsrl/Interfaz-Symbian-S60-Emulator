"""Verify the SIM and serving-network name on each EKA1 transport."""

import os
import unittest
from pathlib import Path
from unittest.mock import patch

from guest import legacy_network as net

SOURCE = Path(__file__).resolve().parents[1] / "vendor/qembian/src/qemu-ngage"
BOARDS = {
    "ngage": ("", None),
    "ngageqd": ("", None),
    "nokia3650": ("", None),
    "nokia7650": ("", None),
    "nokia6600": ("-nhl10", "69 45"),
    "nokia6630": ("-rm1", "86 56"),
    "nokian70": ("-rm84", "7 07"),
}


class OperatorTests(unittest.TestCase):
    def testOperatorIsReadAtEachBoot(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(net.operatorName(), "Interfaz NET")
            os.environ["IFZ_OPERATOR"] = "   Cafe\u0301 NET   "
            self.assertEqual(net.operatorName(), "Café NET")
            os.environ["IFZ_OPERATOR"] = "Private operator plus"
            self.assertEqual(net.operatorName(), "Private operator")
            os.environ["IFZ_OPERATOR"] = " \t\U00010400\n"
            self.assertEqual(net.operatorName(), "Interfaz NET")

    def testSimNameMatchesNetworkOnEveryBoard(self):
        self.assertEqual(set(BOARDS), net.LEGACY_NETWORK_MODELS)
        for model, (suffix, channel) in BOARDS.items():
            path = SOURCE / f"isi-replies{suffix}.txt"
            base = path.read_text(encoding="utf-8")
            for name in ("Interfaz NET", "München #1+", "0123456789ABCDEF"):
                with (
                    self.subTest(model=model, name=name),
                    patch.dict(os.environ, IFZ_OPERATOR=name),
                ):
                    lines = net.modemTable(base, model).splitlines()
                    # SIM service 2C returns a 17-code-unit terminated name,
                    # the home display flag, then padding. rq10 echoes service 2C.
                    (service,) = (
                        line
                        for line in lines
                        if line.startswith("reply 09 21 22 ") and "@01" not in line
                    )
                    fields = service.split()[4:]
                    self.assertIn(fields[0], ("2C", "rq10"))
                    spn = bytes.fromhex(" ".join(fields[1:]))
                    self.assertEqual(
                        spn, b"\x01" + name.encode("utf-16-be").ljust(34, b"\0") + b"\0\0"
                    )
                    self.assertIn("reply 09 13 14 11 01 00 00 00 00 03", lines)
                    self.assertIn("reply 09 19 1A 2F 01 00 F1 10 00", lines)

                    (reply,) = (
                        line.removeprefix("reply 0A 00 01 ")
                        for line in lines
                        if line.startswith("reply 0A 00 01 ")
                    )
                    if channel:
                        self.assertIn(f"ind {channel} 0A 02 {reply} media=00", lines)
                    data = bytes.fromhex(reply)
                    self.assertEqual(data[:3], b"\0\x02\0")
                    size = data[3]
                    self.assertEqual(size % 4, 0)
                    self.assertEqual(data[4:10], bytes((0, 2, 1, 0, 1, len(name))))
                    self.assertEqual(data[10 : 10 + len(name) * 2].decode("utf-16-be"), name)
                    gsm = data[2 + size :]
                    self.assertEqual(gsm[:2], b"\x09\x18")
                    self.assertEqual(len(gsm), 24)
                    self.assertEqual(gsm[8:11], b"\x00\xf1\x10")
                    self.assertEqual(gsm[13:16], b"\x01\x01\x01")
                    self.assertEqual(path.read_text(encoding="utf-8"), base)

    def testLongRegistrationIndicationFitsTheController(self):
        sourceFile = (SOURCE / "hw/arm/ngage_isi.c").read_text(encoding="utf-8")
        self.assertIn(
            "uint8_t data[sizeof(((NgageIsiReply *)0)->data)];", net.patchModem(sourceFile)
        )
        with patch.dict(os.environ, IFZ_OPERATOR="ABCDEFGHIJKLMNOP"):
            lines = net.modemTable("", "nokia6600").splitlines()
        (line,) = (line for line in lines if line.startswith("ind 69 45 0A 02 "))
        self.assertEqual(len(line.split()[5:-1]), 66)
