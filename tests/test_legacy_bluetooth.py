"""Synthetic checks of the EKA1 HCI transports. No radio or phone is needed."""

import os
import shutil
import socket
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from guest import legacy_bluetooth as bluetooth
from guest.camera_engine import _plan

ARM = Path(__file__).resolve().parents[1] / "vendor/qembian/src/qemu-ngage/hw/arm"


class BluetoothTests(unittest.TestCase):
    def testSelectTransport(self):
        with patch.dict(os.environ, {}, clear=True):
            for name in sorted(bluetooth.DCT4):
                bluetooth.attachBluetooth(name, 9900)
                self.assertEqual(os.environ["IFZ_LPRF_PORT"], "9900")
            for name in sorted(bluetooth.OMAP):
                bluetooth.attachBluetooth(name, 9900)
                self.assertNotIn("IFZ_LPRF_PORT", os.environ)
                self.assertEqual("IFZ_OMAP_BC02" in os.environ, name == "nokia6630")
            for name, port in [("invalid", 2), ("ngage", 0), ("ngage", 65536), ("ngage", True)]:
                with self.assertRaises(ValueError):
                    bluetooth.attachBluetooth(name, port)

    def testIsolatedLprfBuild(self):
        obj = "libsystem_arm.a.p/hw_arm_ngage_lprf.c.o"
        plan = f"""
rule c_COMPILER
 command = cc $in -o $out
rule c_LINKER_RSP
 command = cc @$out.rsp -o $out
build {obj}: c_COMPILER hw/arm/ngage_lprf.c || generate
 ARGS = -O2
build qemu-system-arm: c_LINKER_RSP soc.o {obj} | unneeded
 LINK_ARGS = -lm
"""
        source, rules = _plan(plan, "qemu-system-arm", ".private", camera=False, bluetooth=True)
        self.assertEqual(source, {"bluetooth": "hw/arm/ngage_lprf.c"})
        self.assertNotIn(obj, rules)
        self.assertIn("soc.o .private/bluetooth.o", rules)
        native = (ARM / "ngage_lprf.c").read_text(encoding="utf-8")
        text = bluetooth.patchLprf(native)
        self.assertIn("ifz_send(s, pkt, len)", text)
        self.assertIn("lprf_queue(controller, receiveBuffer, expectedLength + 1)", text)
        with self.assertRaises(RuntimeError):
            bluetooth.patchLprf(native.replace("s->rx_count--;", ""))

    def testIsolatedOmapUart(self):
        obj = "libsystem.a.p/hw_char_omap_uart.c.o"
        plan = f"""
rule c_COMPILER
 command = cc $in -o $out
rule c_LINKER_RSP
 command = cc @$out.rsp -o $out
build {obj}: c_COMPILER hw/char/omap_uart.c || generate
 ARGS = -O2
build qemu-system-arm: c_LINKER_RSP soc.o {obj} | unneeded
 LINK_ARGS = -lm
"""
        source, rules = _plan(plan, "qemu-system-arm", ".private", camera=False, bc02=True)
        self.assertEqual(source, {"uart": "hw/char/omap_uart.c"})
        self.assertNotIn(obj, rules)
        self.assertIn("soc.o .private/uart.o", rules)
        staged = bluetooth.patchUart("void *omap_uart_init(...) {\n    return s;\n}")
        self.assertIn("base == 0xfffb0000", staged)
        self.assertIn("base + 0x20", staged)
        self.assertIn("base + 8, iir, 1", staged)
        self.assertIn("return uart->iir;", staged)
        self.assertIn("serial_io_ops.write(opaque, 2, value & 255, 1);", staged)
        with self.assertRaises(RuntimeError):
            bluetooth.patchUart("")

    def testUartNegotiationAndPadding(self):
        bufferData = bytearray()
        frames = []
        raw = bytes.fromhex(
            "06 0a 00 a1 01 00 00 4c 00 96 ff ff 07 02 55 00 01 00 fc 03 f3 21 01 00 01 03 0c 00"
        )
        for packetByte in raw:
            bufferData.append(packetByte)
            frames.extend(bluetooth.packets(bufferData, True))
        self.assertEqual(bufferData, b"")
        self.assertEqual(bluetooth.localReply(frames[0])[:3], b"\x06\x0c\x20")
        self.assertEqual(bluetooth.localReply(frames[1]), b"\x07\x02\xcc\x00")
        rm1 = bytes.fromhex("06 08 00 a0 01 00 00 4c 00 96")
        self.assertEqual(bluetooth.localReply(rm1), bytes.fromhex("06 08 20 a0 01 00 00 4c 00 96"))
        self.assertEqual(frames[2:], [b"\x01\x00\xfc\x03\xf3\x21\x01", b"\x01\x03\x0c\x00"])
        acl = b"\x02\x01\x20\x04\x01" + bytes(260)
        event = b"\x04\x01\x01\x00"
        self.assertEqual(list(bluetooth.packets(bytearray(acl + event), False)), [acl, event])
        with self.assertRaises(ValueError):
            list(bluetooth.packets(bytearray(b"\x02\x01\x20\xff\xff"), False))

    def testCsrStartup(self):
        debug = bluetooth.localReply(bytes.fromhex("01 00 fc 03 f3 21 01"))
        self.assertEqual(len(debug), debug[2] + 3)
        self.assertEqual(debug[5:9], b"\x21\x00\x01\x04")
        req = bytes.fromhex("01 00 fc 13 c2 02 00 09 00 01 00 03 70 00 00 76 00 00 00 00 00 00 00")
        ans = bluetooth.localReply(req)
        self.assertEqual(ans, b"\x04\xff\x13\xc2\x01\x00" + req[7:])
        self.assertIsNone(bluetooth.localReply(b"\x01\x03\x0c\x00"))

    def test6630PrivateModemInfo(self):
        with tempfile.TemporaryDirectory() as folder:
            sourceFile = Path(folder) / "source"
            sourceFile.write_bytes(b"reply 1B 02 03 echo\n")
            destinationPath = Path(folder) / "isi.txt"
            args = [
                "engine",
                "-M",
                "nokia6630,isi=" + str(sourceFile) + ",ppm=phone",
                "-serial",
                "file:log",
                "-serial",
                "file:log2",
            ]
            address = bytes.fromhex("01 23 45 67 89 ab")
            bluetooth.uartArguments(args, "tcp:local", destinationPath, address)
            self.assertEqual(args[2], "nokia6630,isi=" + str(destinationPath) + ",ppm=phone")
            self.assertEqual(args[4:], ["tcp:local", "-serial", "file:log2"])
            self.assertEqual(sourceFile.read_bytes(), b"reply 1B 02 03 echo\n")
            self.assertTrue(destinationPath.read_bytes().startswith(sourceFile.read_bytes()))
            self.assertIn(b"ab 89 67 45 23 01", destinationPath.read_bytes())
            n70 = ["engine", "-M", "nokian70", "-serial", "file:log"]
            bluetooth.uartArguments(n70, "tcp:local", destinationPath, address)
            self.assertEqual(n70[2], "nokian70")

    def testUartRelay(self):
        with (
            tempfile.TemporaryDirectory() as folder,
            socket.socket() as radio,
            patch.dict(os.environ, {"NGAGE_QEMU": "original"}),
        ):
            radio.bind(("127.0.0.1", 0))
            radio.listen(1)
            radio.settimeout(3)
            link = bluetooth.omapTransport(Path(folder), radio.getsockname()[1])
            try:
                self.assertTrue(link.path.exists())
                with (
                    socket.create_connection(link.listener.getsockname(), timeout=3) as phone,
                    radio.accept()[0] as ctrl,
                ):
                    ctrl.settimeout(3)
                    phone.sendall(b"\x07\x02\x55\x00" + b"\x01\x03\x0c\x00")
                    self.assertEqual(phone.makefile("rb").read(4), b"\x07\x02\xcc\x00")
                    self.assertEqual(ctrl.makefile("rb").read(4), b"\x01\x03\x0c\x00")
                    ctrl.sendall(bytes.fromhex("04 0e 04 01 03 0c 00 04 01 01 00"))
                    self.assertEqual(
                        phone.makefile("rb").read(12),
                        bytes.fromhex("04 0e 04 01 03 0c 00 00 04 01 01 00"),
                    )
                    # The 6630 reads an extra reset event after Alive, another
                    # after WARM_RESET and a status before its CSR revision.
                    phone.sendall(
                        bytes.fromhex(
                            "06 08 00 a0 01 00 00 4c 00 96 07 02 55 00 "
                            "01 00 fc 13 c2 02 00 09 00 00 00 02 40 00 00 00 00 00 00 00 00 00 00 00 "
                            "01 00 fc 03 f3 21 01 00"
                        )
                    )
                    reply = bytes.fromhex(
                        "06 08 20 a0 01 00 00 4c 00 96 07 02 cc 00 "
                        "04 0e 04 01 03 0c 00 00 04 0e 04 01 03 0c 00 00 "
                        "04 0f 04 00 01 00 fc 00 04 ff 0a f3 00 21 00 01 04 30 34 64 62 00"
                    )
                    self.assertEqual(phone.makefile("rb").read(len(reply)), reply)
            finally:
                link.close()
            self.assertFalse(link.path.exists())
            self.assertEqual(os.environ["NGAGE_QEMU"], "original")

    @unittest.skipUnless(sys.platform == "linux", "The UART launch helper runs in Linux.")
    def testGuestUartLauncher(self):
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.dict(os.environ, {"NGAGE_QEMU": "/usr/bin/echo"}),
        ):
            root = Path(folder)
            table = root / "isi"
            table.write_text("reply 1B 02 03 echo\n")
            link = bluetooth.omapTransport(root, 1, bytes.fromhex("01 23 45 67 89 ab"))
            try:
                serial = "tcp:127.0.0.1:%d,nodelay=on" % link.listener.getsockname()[1]
                result = subprocess.check_output(
                    [
                        link.path,
                        "-M",
                        "nokia6630,isi=" + str(table),
                        "-serial",
                        "file:log",
                        "-serial",
                        "file:log2",
                    ],
                    text=True,
                    timeout=5,
                )
                self.assertIn("nokia6630,isi=" + str(link.path.with_name("isi.txt")), result)
                self.assertIn("-serial " + serial + " -serial file:log2", result)
            finally:
                link.close()

    @unittest.skipUnless(sys.platform == "linux" and shutil.which("cc"), "Needs a Linux compiler")
    def testDct4IrqAndFragmentedTcpFrames(self):
        with tempfile.TemporaryDirectory() as folder:
            stage = Path(folder)
            (stage / "qemu").mkdir()
            (stage / "qemu/osdep.h").write_text(
                "#include <errno.h>\n#include <stdlib.h>\n#include <unistd.h>\n"
                "#include <sys/socket.h>\n#include <netinet/in.h>\n"
            )
            (stage / "qemu/main-loop.h").write_text(
                "typedef void IOHandler(void*);\n"
                "\n"
                "static void qemu_set_fd_handler(int descriptor, IOHandler* readHandler,\n"
                "                                IOHandler* writeHandler, void* context)\n"
                "{\n"
                "}\n"
            )
            shutil.copyfile(ARM / "ngage_lprf.h", stage / "ngage_lprf.h")
            staged = bluetooth.patchLprf((ARM / "ngage_lprf.c").read_text(encoding="utf-8"))
            (stage / "lprf.c").write_text(staged + PROGRAM)
            subprocess.run(["cc", "-I.", "lprf.c", "-o", "check"], cwd=stage, check=True)
            subprocess.run([stage / "check"], cwd=stage, check=True, timeout=5)


PROGRAM = r"""
#include <assert.h>

int main(void)
{
    NgageLprf controller = {0};
    int sockets[2];
    unsetenv("IFZ_LPRF_PORT");
    ngage_lprf_init(&controller);
    assert(!socketpair(AF_UNIX, SOCK_STREAM | SOCK_NONBLOCK, 0, sockets));
    ifz_fd = sockets[0];

    const uint8_t resetCommand[] = {1, 0, 3, 12, 0};
    uint8_t commandBytes[8];
    ngage_lprf_hci(&controller, resetCommand, sizeof(resetCommand));
    assert(read(sockets[1], commandBytes, sizeof(commandBytes)) == 4);
    assert(!memcmp(commandBytes, "\x01\x03\x0c\x00", 4));

    const uint8_t eventPackets[] = {4, 14, 4, 1, 3, 12, 0, 2, 1, 32, 1, 0, 99};
    assert(write(sockets[1], eventPackets, 2) == 2);
    ifz_read(&controller);
    assert(!controller.rx_count);

    assert(write(sockets[1], eventPackets + 2, sizeof(eventPackets) - 2) ==
           sizeof(eventPackets) - 2);
    ifz_read(&controller);
    assert(controller.rx_count == 2 && ngage_lprf_deliver(&controller));
    assert(ngage_lprf_read(&controller, LPRF_REG_IRQ) & LPRF_IRQ_RX);
    assert(ngage_lprf_read(&controller, LPRF_REG_RXLEN) == 8);
    assert(ngage_lprf_read(&controller, LPRF_REG_DATA) == 0x0400);
    assert(ngage_lprf_read(&controller, LPRF_REG_DATA) == 0x0e04);
    assert(ngage_lprf_read(&controller, LPRF_REG_DATA) == 0x0103);
    assert(ngage_lprf_read(&controller, LPRF_REG_DATA) == 0x0c00);

    assert(controller.rx_count == 1 && ngage_lprf_deliver(&controller));
    assert(ngage_lprf_read(&controller, LPRF_REG_RXLEN) == 7);
    assert(ngage_lprf_read(&controller, LPRF_REG_DATA) == 0x0200);

    close(sockets[1]);
    ifz_read(&controller);
    assert(ifz_fd == -1);
    return 0;
}
"""
