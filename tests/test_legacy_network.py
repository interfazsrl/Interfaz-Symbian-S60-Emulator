"""Offline checks for the DCT4 GPRS transport."""

import shutil
import socket
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from guest import legacy_network as net
from guest import legacy_sound
from guest.camera_engine import _plan

SOURCE = Path(__file__).resolve().parents[1] / "vendor/qembian/src/qemu-ngage"
ARM_HARDWARE_DIR = SOURCE / "hw/arm"


def ipv4(sourceFile, destinationPath, payload, protocol=17, flags=0):
    head = struct.pack(
        "!BBHHHBBH4s4s",
        0x45,
        0,
        len(payload) + 20,
        1,
        flags,
        64,
        protocol,
        0,
        sourceFile,
        destinationPath,
    )
    return head[:10] + net._sum(head) + head[12:] + payload


class Dct4(unittest.TestCase):
    def testIsolatedModemTableKeepsCameraAndTones(self):
        base = (SOURCE / "isi-replies-nhl10.txt").read_text(encoding="utf-8")
        table = net.modemTable(base, "nokia6600")
        self.assertIn("reply+ 59 01 01", table)
        self.assertIn("reply 1F 01 03", table)
        self.assertEqual(table.count("reply 0A 00 01"), 1)
        self.assertEqual(table.count("reply 31 19 1A"), 1)
        self.assertIn("reply+ D9 06 46", table)
        self.assertIn("reply+ 31 08 0A", table)
        with self.assertRaises(ValueError):
            net.modemTable(base, "unknown")

    def testBoardAndModemHooksWithTones(self):
        board = net.patchBoard((ARM_HARDWARE_DIR / "ngage.c").read_text(encoding="utf-8"))
        isi = net.patchModem((ARM_HARDWARE_DIR / "ngage_isi.c").read_text(encoding="utf-8"))
        tones = legacy_sound.injectTones(isi)
        self.assertIn("ifz_poll_modem();", board)
        self.assertIn("ifz_modem_receive();", isi)
        self.assertIn("ifz_port(c, 2)", isi)
        self.assertIn("ifz_port(c, 1)", isi)
        self.assertIn("ifz_ppp(dataPort, replyHeader", isi)
        self.assertIn("uint8_t f[2048]", board)
        self.assertIn("IFZ_MODEM_LINK", tones)
        self.assertIn("IFZ_MODEM_TONES", tones)
        for hook in (net.patchBoard, net.patchModem):
            with self.assertRaises(RuntimeError):
                hook("unknown version")

    def testSsiModemsHaveTheirOwnNetworkAndDisplayChannels(self):
        for model, variant, channel, screen, pipe in (
            ("nokia6630", "rm1", 86, 119, 108),
            ("nokian70", "rm84", 7, 24, 13),
        ):
            with self.subTest(model=model):
                base = (SOURCE / f"isi-replies-{variant}.txt").read_text(encoding="utf-8")
                table = net.modemTable(base, model)
                self.assertEqual(table.count("reply 0A 00 01"), 1)
                self.assertEqual(table.count("reply 31 19 1A"), 1)
                self.assertIn(f"ind {channel} {channel:02X} 0A 02", table)
                self.assertIn(f"ind {screen} {screen:02X} 0A 1E", table)
                self.assertIn(f"reply+ D9 06 46 rq10 00 robj={pipe:02X}", table)
                self.assertIn("reply+ D9 47 60", table)
                self.assertIn("05 0C 08 69 6E 74 65 72 6E 65 74", table)
                self.assertNotIn("reply+ 31 08 1E", table)
                self.assertNotIn("robj=46", table)

    def testFirstEditionUsesNosAndAnIndependentDataPort(self):
        base = (SOURCE / "isi-replies.txt").read_text(encoding="utf-8")
        for model in ("ngage", "ngageqd", "nokia3650", "nokia7650"):
            with self.subTest(model=model):
                table = net.modemTable(base, model)
                self.assertEqual(table.count("reply 0A 00 01"), 1)
                self.assertEqual(table.count("reply 31 19 1A"), 1)
                self.assertIn("reply+ 0A 00 1E", table)
                self.assertIn("reply DB 01 02 00 01 00 01 00 00 00 01 04 D9 00 33 00 00", table)
                self.assertIn("reply+ D9 06 46 rq10 00", table)
                self.assertIn("reply+ D9 06 60 rq10 00", table)
                self.assertNotIn("robj=46", table)

    @unittest.skipUnless(
        shutil.which("cc") and Path("/dev/shm").is_dir(),
        "Requires a C compiler inside the appliance",
    )
    def testNativePppHandshakeAndMalformedRequests(self):
        source = net._MODEM
        ppp = source[source.index("static void ifz_ppp(") : source.index("static bool ifz_bind(")]
        harness = (
            r"""
#include <assert.h>
#include <stdint.h>
#include <string.h>

typedef int NgageIsiChan;
#define lduw_be_p(buffer) ((buffer)[0] * 256 + (buffer)[1])
#define ldl_be_p(buffer) ((uint32_t)lduw_be_p(buffer) << 16 | lduw_be_p((buffer) + 2))

static void stw_be_p(uint8_t* buffer, unsigned value)
{
    buffer[0] = value >> 8;
    buffer[1] = value;
}

static void stl_be_p(uint8_t* buffer, unsigned value)
{
    stw_be_p(buffer, value >> 16);
    stw_be_p(buffer + 2, value);
}

static unsigned replyCount;
static unsigned replyLengths[2];
static uint8_t replies[2][256];

static void ifz_reply(NgageIsiChan* port, const uint8_t* header, unsigned headerSize,
                      const uint8_t* payload, unsigned payloadSize)
{
    assert(replyCount < 2 && payloadSize <= sizeof(replies[0]) && headerSize == 11);
    replyLengths[replyCount] = payloadSize;
    memcpy(replies[replyCount], payload, payloadSize);
    replyCount = replyCount + 1;
}
"""
            + ppp
            + r"""
int main(void)
{
    uint8_t linkControlPacket[] = {0xc0, 0x21, 1, 1, 0, 8, 7, 2, 8, 2};
    uint8_t networkOptions[] = {0x80, 0x21, 1, 4, 0, 16, 3, 6, 0, 0, 0, 0, 129, 6, 0, 0, 0, 0};

    ifz_ppp(NULL, NULL, linkControlPacket, sizeof(linkControlPacket));
    assert(replyCount == 2 && replies[0][2] == 2 && replies[1][2] == 1);
    assert(replyLengths[0] == sizeof(linkControlPacket) &&
           !memcmp(replies[0] + 3, linkControlPacket + 3, sizeof(linkControlPacket) - 3));

    replyCount = 0;
    ifz_ppp(NULL, NULL, networkOptions, sizeof(networkOptions));
    assert(replyCount == 1 && replies[0][2] == 3 && replyLengths[0] == sizeof(networkOptions));
    assert(ldl_be_p(replies[0] + 8) == 0x0a00020f && ldl_be_p(replies[0] + 14) == 0x0a000203);
    memcpy(networkOptions + 6, replies[0] + 6, sizeof(networkOptions) - 6);

    replyCount = 0;
    ifz_ppp(NULL, NULL, networkOptions, sizeof(networkOptions));
    assert(replyCount == 2 && replies[0][2] == 2 && replies[1][2] == 1);
    assert(ldl_be_p(replies[1] + 8) == 0x0a000202);

    replyCount = 0;
    for (unsigned prefixLength = 0; prefixLength < sizeof(networkOptions);
         prefixLength = prefixLength + 1)
    {
        ifz_ppp(NULL, NULL, networkOptions, prefixLength);
    }
    networkOptions[7] = 0;
    ifz_ppp(NULL, NULL, networkOptions, sizeof(networkOptions));
    networkOptions[7] = 255;
    ifz_ppp(NULL, NULL, networkOptions, sizeof(networkOptions));
    assert(replyCount == 0);
    return 0;
}
"""
        )
        with tempfile.TemporaryDirectory() as temp:
            target = Path(temp) / "ppp"
            subprocess.run(
                ["cc", "-std=c11", "-x", "c", "-", "-o", str(target)],
                input=harness,
                text=True,
                check=True,
                timeout=30,
            )
            subprocess.run([str(target)], cwd=temp, check=True, timeout=5)

    def testAudioClockCanWakeTheBoardOffline(self):
        plan = """
rule c_COMPILER
 command = cc $in -o $out
rule c_LINKER_RSP
 command = cc $in -o $out
build hw_arm_ngage.c.o: c_COMPILER hw/arm/ngage.c
 ARGS = -Iinclude
build hw_arm_ngage_isi.c.o: c_COMPILER hw/arm/ngage_isi.c
build qemu-system-arm: c_LINKER_RSP hw_arm_ngage.c.o hw_arm_ngage_isi.c.o
"""
        for online in (False, True):
            sources, rules = _plan(
                plan, "qemu-system-arm", "temp", camera=False, tones=True, network=online
            )
            self.assertIn("board", sources)
            self.assertIn("-Ihw/arm", rules)
            self.assertIn("build temp/tones.o: c_COMPILER temp/tones.c", rules)
        board = (ARM_HARDWARE_DIR / "ngage.c").read_text(encoding="utf-8")
        combined = legacy_sound.injectAudioClock(net.patchBoard(board))
        self.assertIn("pollPhoneAudio();", combined)
        self.assertIn("ifz_poll_modem();", combined)

    def testDnsDatagramsAndShortPackets(self):
        server = socket.inet_aton("10.0.2.3")
        packet = ipv4(net._PHONE_ADDRESS, server, b"\x10\x00\x00\x35\x00\x08\x00\x00")
        self.assertEqual(
            net._ethernet(packet), net._GATEWAY_ADDRESS + net._MAC + b"\x08\x00" + packet
        )
        for prefixLength in range(len(packet)):
            self.assertFalse(net._ethernet(packet[:prefixLength]))
        self.assertFalse(net._ethernet(ipv4(server, net._PHONE_ADDRESS, b"bad")))

    def testArpStaysInsideGateway(self):
        request = bytes.fromhex(
            "ffffffffffff52550a0002020806000108000604000152550a0002020a0002020000000000000a00020f"
        )
        (response,) = net._receive(request)
        self.assertTrue(response[0])
        self.assertEqual(response[1][21], 2)
        self.assertEqual(response[1][22:32], net._MAC + net._PHONE_ADDRESS)
        self.assertEqual(response[1][32:], request[22:32])
        for prefixLength in range(len(request)):
            self.assertFalse(list(net._receive(request[:prefixLength])))

    def testOversizePayloadIsFragmentedToFitIsiAndDfRespected(self):
        data = bytes(range(251)) * 5
        ethernet = net._MAC + net._GATEWAY_ADDRESS + b"\x08\x00"
        packet = ipv4(net._PHONE_ADDRESS, net._PHONE_ADDRESS, data)
        fragments = list(net._receive(ethernet + packet))
        self.assertEqual(len(fragments), 3)
        offset = 0
        for toHost, frame in fragments:
            self.assertFalse(toHost)
            self.assertLessEqual(len(frame), 480)
            self.assertEqual(net._sum(frame[:20]), bytes(2))
            self.assertEqual(struct.unpack_from("!H", frame, 2)[0], len(frame))
            field = struct.unpack_from("!H", frame, 6)[0]
            self.assertEqual((field & 0x1FFF) * 8, offset)
            self.assertEqual(frame[20:], data[offset : offset + len(frame) - 20])
            offset = offset + (len(frame) - 20)
            self.assertEqual(bool(field & 0x2000), offset < len(data))
        self.assertEqual(offset, len(data))
        self.assertFalse(
            list(
                net._receive(
                    ethernet + ipv4(net._PHONE_ADDRESS, net._PHONE_ADDRESS, data, flags=0x4000)
                )
            )
        )

    def testTcpMssAndChecksum(self):
        server = socket.inet_aton("192.0.2.1")
        segment = bytes(12) + bytes.fromhex("6002450000000000020405b4")
        packet = ipv4(net._PHONE_ADDRESS, server, segment, 6)
        sent = net._ethernet(packet)
        self.assertEqual(int.from_bytes(sent[-2:], "big"), 440)
        pseudo = net._PHONE_ADDRESS + server + struct.pack("!HH", 6, len(segment))
        self.assertEqual(net._sum(pseudo + sent[34:]), bytes(2))

    @unittest.skipUnless(
        hasattr(socket, "AF_UNIX") and Path("/dev/shm").is_dir(),
        "Requires the appliance Unix socket backend",
    )
    def testIsolatedModemRoundtrip(self):
        with patch("guest.camera_engine.cameraEngine", return_value="test-engine"):
            netdev = net.LegacyNetwork(SOURCE.parents[1], "nokia6600")
        self.addCleanup(netdev.close)
        with (
            socket.create_connection(("127.0.0.1", netdev.port), timeout=1) as stream,
            socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as phone,
        ):
            phone.settimeout(1)
            phone.bind(netdev.link + ".ip")
            server = socket.inet_aton("10.0.2.3")
            packet = ipv4(net._PHONE_ADDRESS, server, b"\x10\x00\x00\x35\x00\x08\x00\x00")
            phone.sendto(packet, netdev.link)
            with stream.makefile("rb") as wire:
                (size,) = struct.unpack("!I", wire.read(4))
                self.assertEqual(wire.read(size), net._ethernet(packet))
                reply = ipv4(server, net._PHONE_ADDRESS, b"\x00\x35\x10\x00\x00\x08\x00\x00")
                frame = net._MAC + net._GATEWAY_ADDRESS + b"\x08\x00" + reply
                data = struct.pack("!I", len(frame)) + frame
                stream.sendall(data[:3])
                stream.sendall(data[3:] + data)
                self.assertEqual(phone.recv(1024), reply)
                self.assertEqual(phone.recv(1024), reply)
