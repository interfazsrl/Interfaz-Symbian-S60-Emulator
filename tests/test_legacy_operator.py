"""Verify the SIM and serving-network name on each EKA1 transport."""

import os
import unittest
from pathlib import Path
from unittest.mock import patch

from guest import legacy_network as legacyNetwork

SOURCE = Path(__file__).resolve().parents[1] / "vendor/qembian/src/qemu-ngage"
SSI_MODELS = ("nokia6630", "nokian70")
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
    def singleMessage(self, lines, prefix):
        matchingLines = []
        for line in lines:
            if line.startswith(prefix):
                matchingLines.append(line)
        self.assertEqual(len(matchingLines), 1, prefix)
        return matchingLines[0]

    def registrationReply(self, lines):
        prefix = "reply 0A 00 01 "
        return self.singleMessage(lines, prefix).removeprefix(prefix)

    def testOperatorIsReadAtEachBoot(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(legacyNetwork.operatorName(), "Interfaz NET")
            os.environ["IFZ_OPERATOR"] = "   Cafe\u0301 NET   "
            self.assertEqual(legacyNetwork.operatorName(), "Café NET")
            os.environ["IFZ_OPERATOR"] = "Private operator plus"
            self.assertEqual(legacyNetwork.operatorName(), "Private operator")
            os.environ["IFZ_OPERATOR"] = " \t\U00010400\n"
            self.assertEqual(legacyNetwork.operatorName(), "Interfaz NET")

    def testSimNameMatchesNetworkOnEveryBoard(self):
        self.assertEqual(set(BOARDS), legacyNetwork.LEGACY_NETWORK_MODELS)
        for model, (suffix, channel) in BOARDS.items():
            path = SOURCE / f"isi-replies{suffix}.txt"
            base = path.read_text(encoding="utf-8")
            for name in ("Interfaz NET", "München #1+", "0123456789ABCDEF"):
                with (
                    self.subTest(model=model, name=name),
                    patch.dict(os.environ, IFZ_OPERATOR=name),
                ):
                    lines = legacyNetwork.modemTable(base, model).splitlines()
                    # SIM service 2C returns a 17-code-unit terminated name,
                    # the home display flag, then padding. rq10 echoes service 2C.
                    (service,) = (
                        line
                        for line in lines
                        if line.startswith("reply 09 21 22 ") and "@01" not in line
                    )
                    fields = service.split()[4:]
                    self.assertIn(fields[0], ("2C", "rq10"))
                    serviceProviderName = bytes.fromhex(" ".join(fields[1:]))
                    self.assertEqual(
                        serviceProviderName,
                        b"\x01" + name.encode("utf-16-be").ljust(34, b"\0") + b"\0\0",
                    )
                    self.assertIn("reply 09 13 14 11 01 00 00 00 00 03", lines)
                    self.assertIn("reply 09 19 1A 2F 01 00 F1 10 00", lines)

                    reply = self.registrationReply(lines)
                    if model in SSI_MODELS:
                        self.assertIn(f"reply+ 0A 00 02 {reply}", lines)
                    elif channel:
                        self.assertIn(f"ind {channel} 0A 02 {reply} media=00", lines)
                    data = bytes.fromhex(reply)
                    self.assertEqual(data[:3], b"\0\x02\0")
                    blockLength = data[3]
                    self.assertEqual(blockLength % 4, 0)
                    if model in SSI_MODELS:
                        self.assertEqual(data[4:8], bytes((0, 2, 1, len(name))))
                        nameStart = 8
                    else:
                        self.assertEqual(data[4:10], bytes((0, 2, 1, 0, 1, len(name))))
                        nameStart = 10
                    nameEnd = nameStart + len(name) * 2
                    self.assertEqual(data[nameStart:nameEnd].decode("utf-16-be"), name)
                    self.assertEqual(data[nameEnd : 2 + blockLength], bytes((2 - nameEnd) % 4))
                    gsmRegistration = data[2 + blockLength :]
                    self.assertEqual(gsmRegistration[:2], b"\x09\x18")
                    self.assertEqual(len(gsmRegistration), 24)
                    self.assertEqual(gsmRegistration[8:11], b"\x00\xf1\x10")
                    self.assertEqual(gsmRegistration[13:16], b"\x01\x01\x01")
                    self.assertEqual(path.read_text(encoding="utf-8"), base)

    def testLongRegistrationIndicationFitsTheController(self):
        sourceFile = (SOURCE / "hw/arm/ngage_isi.c").read_text(encoding="utf-8")
        self.assertIn(
            "uint8_t data[sizeof(((NgageIsiReply *)0)->data)];",
            legacyNetwork.patchModem(sourceFile),
        )
        with patch.dict(os.environ, IFZ_OPERATOR="ABCDEFGHIJKLMNOP"):
            lines = legacyNetwork.modemTable("", "nokia6600").splitlines()
        line = self.singleMessage(lines, "ind 69 45 0A 02 ")
        self.assertEqual(len(line.split()[5:-1]), 66)

    def testSsiOperatorNameQueryReturnsTheConfiguredName(self):
        # SIM service 3E requests the operator name separately from service 2C.
        for model in SSI_MODELS:
            suffix, _ = BOARDS[model]
            base = (SOURCE / f"isi-replies{suffix}.txt").read_text(encoding="utf-8")
            for name in ("Interfaz NET", "Café", "0123456789ABCDEF"):
                with (
                    self.subTest(model=model, name=name),
                    patch.dict(os.environ, IFZ_OPERATOR=name),
                ):
                    lines = legacyNetwork.modemTable(base, model).splitlines()
                    prefix = "reply 09 33 34 "
                    reply = self.singleMessage(lines, prefix)
                    payload = bytes.fromhex(reply.removeprefix(prefix))
                    self.assertEqual(
                        payload, b"\x3e\x01" + name.encode("utf-16-be").ljust(50, b"\0")
                    )

    def testSsiIdleReceivesCellLocationAfterRegistration(self):
        for model in SSI_MODELS:
            suffix, channel = BOARDS[model]
            base = (SOURCE / f"isi-replies{suffix}.txt").read_text(encoding="utf-8")
            for name in ("Interfaz NET", "NET", "0123456789ABCDEF"):
                with (
                    self.subTest(model=model, name=name),
                    patch.dict(os.environ, IFZ_OPERATOR=name),
                ):
                    lines = legacyNetwork.modemTable(base, model).splitlines()
                    simReady = f"ind {channel} 09 EF 0D 0B 08 00 00 media=00"
                    gsmReady = f"ind {channel} 0A 35 00 01 2C 08 01 01 00 00 00 00 media=00"
                    prefix = f"ind {channel} 0A 02 "
                    indication = self.singleMessage(lines, prefix)
                    self.assertLess(lines.index(simReady), lines.index(gsmReady))
                    self.assertLess(lines.index(gsmReady), lines.index(indication))
                    initial = bytes.fromhex(
                        indication.removeprefix(prefix).removesuffix(" media=00")
                    )
                    reply = self.registrationReply(lines)
                    self.assertIn("reply+ 0A 00 02 " + reply, lines)
                    current = bytes.fromhex(reply)
                    # The repeated registration changes only the location area and cell ID.
                    locationStart = 2 + current[3] + 2
                    locationEnd = locationStart + 6
                    self.assertEqual(current[locationStart:locationEnd], b"\0\1\0\0\0\1")
                    self.assertEqual(
                        initial, current[:locationStart] + bytes(6) + current[locationEnd:]
                    )
                    self.assertIn(f"ind {channel} 0A 1E 64 46 media=00", lines)
