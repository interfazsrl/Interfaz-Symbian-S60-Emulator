"""Connect the native EKA1 Bluetooth driver to a local H4 controller."""

import os
import select
import socket
import tempfile
import threading
from pathlib import Path

DCT4 = frozenset({"ngage", "ngageqd", "nokia3650", "nokia7650", "nokia6600"})
OMAP = frozenset({"nokia6630", "nokian70"})


def attachBluetooth(model, port):
    """Call before camera_engine chooses its private QEMU build."""
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("Invalid Bluetooth controller port.")
    if model in DCT4:
        os.environ["IFZ_LPRF_PORT"] = str(port)
    elif model in OMAP:
        os.environ.pop("IFZ_LPRF_PORT", None)
    else:
        raise ValueError("Unknown EKA1 Bluetooth transport.")
    if model == "nokia6630":
        os.environ["IFZ_OMAP_BC02"] = "1"
    else:
        os.environ.pop("IFZ_OMAP_BC02", None)


def patchUart(source):
    """Provide UART1 mode registers that the 6630's BC02 driver reads back."""
    token = "    return s;"
    if source.count(token) != 1 or "omap_uart_init(" not in source:
        raise RuntimeError("Unsupported OMAP UART source.")
    # serial_mm_init handles 8 registers at 4-byte spacing. The OMAP-specific
    # bank begins with MDR1 at 0xfffb0020. BC02 enters disable mode (7) and
    # polls those bits before programming the baud rate. UART2/3 are unchanged.
    # The BC02 physical driver reads IIR to check for a pending interrupt,
    # then reads it again to select the handler. Keep TX empty asserted on
    # UART1 until a THR write or IER disable. Other UARTs retain 16550 IIR.
    prefix = """
#include "qemu/osdep.h"
#include "qapi/error.h"
#include "hw/char/serial-mm.h"

static uint64_t ifz_iir_read(void *opaque, hwaddr offset, unsigned size)
{
    SerialState *uart = opaque;
    return uart->iir;
}

static void ifz_fcr_write(void *opaque, hwaddr offset, uint64_t value, unsigned size)
{
    serial_io_ops.write(opaque, 2, value & 255, 1);
}

static const MemoryRegionOps ifz_iir_ops = {
    .read = ifz_iir_read,
    .write = ifz_fcr_write,
    .endianness = DEVICE_NATIVE_ENDIAN,
};
"""
    code = """
    if (base == 0xfffb0000) {
        MemoryRegion *extra = g_new0(MemoryRegion, 1);
        MemoryRegion *iir = g_new0(MemoryRegion, 1);
        memory_region_init_io(iir, NULL, &ifz_iir_ops, &s->serial->serial, "ifz-omap-iir", 4);
        memory_region_add_subregion_overlap(get_system_memory(), base + 8, iir, 1);
        memory_region_init_ram(extra, NULL, "ifz-omap-uart1", 0x80, &error_abort);
        memory_region_add_subregion(get_system_memory(), base + 0x20, extra);
    }
"""
    return prefix + source.replace(token, code + token)


# DCT4 uses H4 with one extra NUL after the type over CBus device 5.
# Keep the existing reset, MMIO, queue and deferred-interrupt code, replacing
# only the command interpreter. QEMU owns one controller per process.
_HCI = r"""
#include <netinet/tcp.h>
static int ifz_fd = -1;
static uint8_t receiveBuffer[LPRF_MAX_PACKET];
static uint8_t transmitBuffer[16 * LPRF_MAX_PACKET];
static unsigned receivedBytes;
static unsigned pendingBytes;

static void ifz_read(void *opaque);
static void ifz_write(void *opaque);

static void ifz_watch(NgageLprf *controller)
{
    if (ifz_fd >= 0) {
        void (*readHandler)(void *) = NULL;
        void (*writeHandler)(void *) = NULL;
        if (controller->rx_count < LPRF_RXQ) {
            readHandler = ifz_read;
        }
        if (pendingBytes > 0) {
            writeHandler = ifz_write;
        }
        qemu_set_fd_handler(ifz_fd, readHandler, writeHandler, controller);
    }
}

static void ifz_disconnect(NgageLprf *controller)
{
    qemu_set_fd_handler(ifz_fd, NULL, NULL, NULL);
    close(ifz_fd);
    ifz_fd = -1;
    receivedBytes = 0;
    pendingBytes = 0;
    lprf_log(controller, "Bluetooth controller disconnected");
}

static void ifz_connect(NgageLprf *controller)
{
    const char *port = getenv("IFZ_LPRF_PORT");
    struct sockaddr_in controllerAddress = {.sin_family = AF_INET};
    int enableNoDelay = 1;
    if (!port || ifz_fd >= 0) {
        return;
    }
    controllerAddress.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    controllerAddress.sin_port = htons(atoi(port));
    ifz_fd = socket(AF_INET, SOCK_STREAM | SOCK_CLOEXEC | SOCK_NONBLOCK, 0);
    if (ifz_fd < 0) {
        return;
    }
    if (connect(ifz_fd, (struct sockaddr *)&controllerAddress, sizeof(controllerAddress)) < 0 &&
        errno != EINPROGRESS) {
        ifz_disconnect(controller);
        return;
    }
    setsockopt(ifz_fd, IPPROTO_TCP, TCP_NODELAY, &enableNoDelay, sizeof(enableNoDelay));
    ifz_watch(controller);
}

static bool ifz_waiting(void)
{
    return errno == EINTR || errno == EAGAIN || errno == EWOULDBLOCK;
}

static void ifz_write(void *opaque)
{
    NgageLprf *controller = opaque;
    ssize_t bytesSent = send(ifz_fd, transmitBuffer, pendingBytes, MSG_NOSIGNAL);
    if (bytesSent < 0 && ifz_waiting()) {
        ifz_watch(controller);
        return;
    }
    if (bytesSent <= 0) {
        ifz_disconnect(controller);
        return;
    }
    pendingBytes = pendingBytes - bytesSent;
    memmove(transmitBuffer, transmitBuffer + bytesSent, pendingBytes);
    ifz_watch(controller);
}

static bool ifz_send(NgageLprf *controller, const uint8_t *packet, unsigned packetLength)
{
    if (ifz_fd < 0) {
        return false;
    }
    if (packetLength < 2 || packetLength - 1 > sizeof(transmitBuffer) - pendingBytes || packet[1] ||
        (packet[0] != H4_CMD && packet[0] != H4_ACL && packet[0] != 3)) {
        ifz_disconnect(controller);
        return false;
    }
    transmitBuffer[pendingBytes] = packet[0];
    pendingBytes = pendingBytes + 1;
    memcpy(transmitBuffer + pendingBytes, packet + 2, packetLength - 2);
    pendingBytes = pendingBytes + (packetLength - 2);
    ifz_write(controller);
    return ifz_fd >= 0;
}

static void ifz_read(void *opaque)
{
    NgageLprf *controller = opaque;
    while (controller->rx_count < LPRF_RXQ) {
        /* Read the type, then the header, then the remaining payload. */
        unsigned expectedLength = 1;
        if (receivedBytes) {
            switch (receiveBuffer[0]) {
                case H4_EVENT:
                    expectedLength = 3;
                    if (receivedBytes >= 3) {
                        expectedLength = expectedLength + receiveBuffer[2];
                    }
                    break;
                case H4_ACL:
                    expectedLength = 5;
                    if (receivedBytes >= 5) {
                        expectedLength = expectedLength + receiveBuffer[3] + 256 * receiveBuffer[4];
                    }
                    break;
                case 3:
                    expectedLength = 4;
                    if (receivedBytes >= 4) {
                        expectedLength = expectedLength + receiveBuffer[3];
                    }
                    break;
                default:
                    ifz_disconnect(controller);
                    return;
            }
        }
        if (expectedLength + 1 > sizeof(receiveBuffer)) {
            ifz_disconnect(controller);
            return;
        }
        if (receivedBytes == expectedLength) {
            /* The phone expects a zero byte between the H4 type and the header. */
            memmove(receiveBuffer + 2, receiveBuffer + 1, expectedLength - 1);
            receiveBuffer[1] = 0;
            lprf_queue(controller, receiveBuffer, expectedLength + 1);
            receivedBytes = 0;
            continue;
        }
        ssize_t bytesRead =
            recv(ifz_fd, receiveBuffer + receivedBytes, expectedLength - receivedBytes, 0);
        if (bytesRead < 0 && ifz_waiting()) {
            return;
        }
        if (bytesRead <= 0) {
            ifz_disconnect(controller);
            return;
        }
        receivedBytes = receivedBytes + bytesRead;
    }
    /* Stop reading until the guest makes room for another event or ACL. */
    ifz_watch(controller);
}
"""


def patchLprf(source):
    """Run the transport in QEMU's main loop, alongside its Bluetooth IRQ timer."""
    before = "static void lprf_event("
    hooks = [
        (
            "#include <string.h>",
            '#include "qemu/osdep.h"\n#include "qemu/main-loop.h"\n#include <string.h>',
        ),
        (
            "void ngage_lprf_init(NgageLprf *s)\n{",
            "static void ifz_connect(NgageLprf *controller);\nvoid ngage_lprf_init(NgageLprf *s)\n{",
        ),
        ("s->reset_reason = 0x0008;", "s->reset_reason = 0x0008;\n    ifz_connect(s);"),
        (before, _HCI + "\n" + before),
        (
            "    switch (pkt[0]) {",
            "    if (ifz_send(s, pkt, len)) {\n        return;\n    }\n    switch (pkt[0]) {",
        ),
        (
            "s->rx_count--;",
            "s->rx_count = s->rx_count - 1;\n            if (s->rx_count == LPRF_RXQ - 1) {\n                ifz_watch(s);\n            }",
        ),
    ]
    for token, code in hooks:
        if source.count(token) != 1:
            raise RuntimeError("Unsupported EKA1 Bluetooth controller source.")
        source = source.replace(token, code)
    return source


def packets(bufferData, fromUart):
    """Split H4+ (phone) or H4 (controller) without assuming TCP packet boundaries."""
    while bufferData:
        if fromUart and not bufferData[0]:  # H4+ pads to even size on UART1.
            del bufferData[0]
            continue
        header = {1: 4, 2: 5, 3: 4, 4: 3, 6: 2, 7: 2}.get(bufferData[0])
        if header is None:
            raise ValueError("Unknown H4+ packet type.")
        if len(bufferData) < header:
            break
        if bufferData[0] == 2:
            size = int.from_bytes(bufferData[3:5], "little")
        else:
            size = bufferData[header - 1]
        if size > 4096:
            raise ValueError("Invalid H4+ payload size.")
        if len(bufferData) < header + size:
            break
        yield bytes(bufferData[: header + size])
        del bufferData[: header + size]


_RESET_COMPLETE = b"\x04\x0e\x04\x01\x03\x0c\x00\x00"
_CSR_COMMAND_STATUS = b"\x04\x0f\x04\x00\x01\x00\xfc\x00"


def localReply(packet, *, bc02=False):
    """Keep H4+ negotiation and CSR controller setup local to the UART."""
    if packet[:3] == b"\x06\x0a\x00":
        return b"\x06\x0c\x20" + packet[3:] + b"\x02\x00"
    if packet[:3] == b"\x06\x08\x00":
        return b"\x06\x08\x20" + packet[3:]
    if packet[:3] == b"\x07\x02\x55":
        # RM-1 reads a separate reset completion after the Alive handshake.
        if bc02:
            resetEvent = _RESET_COMPLETE
        else:
            resetEvent = b""
        return b"\x07\x02\xcc\x00" + resetEvent
    if packet == b"\x01\x00\xfc\x03\xf3\x21\x01":
        # RM-1 requests an eight-byte command status before the debug event.
        if bc02:
            status = _CSR_COMMAND_STATUS
        else:
            status = b""
        return status + b"\x04\xff\x0a\xf3\x00\x21\x00\x01\x04" + b"04db"
    if len(packet) >= 15 and packet[:3] == b"\x01\x00\xfc" and packet[4] == 0xC2:
        if bc02 and packet[11:13] == b"\x02\x40":  # CSR WARM_RESET
            return _RESET_COMPLETE
        # BCCMD responses preserve the request's sequence, variable ID and
        # payload. The host controller does not need the physical UART trim.
        return b"\x04\xff" + packet[3:5] + b"\x01\x00" + packet[7:13] + b"\x00\x00" + packet[15:]
    return None


def uartArguments(args, endpoint, table, address):
    """Keep the original modem responses and add BC02's two local queries."""
    args[args.index("-serial") + 1] = endpoint
    index = args.index("-M") + 1
    machine = args[index].split(",")
    if machine[0] == "nokia6630" and address is not None:
        if not isinstance(address, bytes) or len(address) != 6:
            raise ValueError("Invalid BC02 address.")
        # A private copy is local to this phone. The original ISI table and
        # the firmware are never written. PN_INFO sends the address MSB first.
        original = next(
            argumentIndex for argumentIndex, part in enumerate(machine) if part.startswith("isi=")
        )
        base = Path(machine[original][4:]).read_bytes()
        replies = (
            "\nreply 1B 07 08 00 01 49 0C 00 05 34 30 30 31 00 00 00 00\n"
            "reply 1B 17 18 00 01 01 0C 00 06 " + address[::-1].hex(" ") + " 00 00\n"
        )
        Path(table).write_bytes(base + replies.encode("ascii"))
        machine[original] = "isi=" + str(table)
        args[index] = ",".join(machine)
    return args


class OmapTransport:
    """Supply the OMAP board's BC02 UART without changing the engine session tool."""

    def __init__(self, here, port, address=None):
        self.port = port
        self.previous = os.environ.get("NGAGE_QEMU")
        executable = self.previous or str(here / "build/qemu-ngage/build/qemu-system-arm")
        self.stop = threading.Event()
        self.thread = None
        self.temp = tempfile.TemporaryDirectory(prefix="ifz-bc02-")
        self.path = Path(self.temp.name) / "uart"
        self.listener = socket.socket()
        try:
            self.listener.bind(("127.0.0.1", 0))
            self.listener.listen(1)
            endpoint = "tcp:127.0.0.1:%d,nodelay=on" % self.listener.getsockname()[1]
            # ngage_sess assigns UART1 to a log file by default. Keep UART2/3,
            # QMP and the selected private camera or packet data build intact.
            self.path.write_text(
                f"""#!/usr/bin/python3
import os
import sys

sys.path.insert(0, {str(Path(__file__).resolve().parent)!r})
from legacy_bluetooth import uartArguments

arguments = [{executable!r}, *sys.argv[1:]]
uartArguments(
    arguments,
    {endpoint!r},
    {str(self.path.with_name("isi.txt"))!r},
    {address!r},
)
os.execv(arguments[0], arguments)
""",
                encoding="utf-8",
            )
            self.path.chmod(0o700)
            self.thread = threading.Thread(target=self._serve, name="legacy-bc02", daemon=True)
            self.thread.start()
            os.environ["NGAGE_QEMU"] = str(self.path)
        except BaseException:
            self.close()
            raise

    def _serve(self):
        try:
            while not self.stop.is_set():
                if select.select([self.listener], [], [], 0.1)[0]:
                    uart, _ = self.listener.accept()
                    self.listener.close()
                    with (
                        uart,
                        socket.create_connection(("127.0.0.1", self.port), timeout=1) as radio,
                    ):
                        self._relay(uart, radio)
                    return
        except (OSError, ValueError):
            return

    def _relay(self, uart, radio):
        buffers = {uart: bytearray(), radio: bytearray()}
        bc02 = False
        for stream in buffers:
            stream.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            stream.settimeout(1)
        while not self.stop.is_set():
            for source in select.select(list(buffers), [], [], 0.1)[0]:
                data = source.recv(4096)
                if not data:
                    return
                buffers[source].extend(data)
                for packet in packets(buffers[source], source is uart):
                    if source is uart:
                        if packet[0] == 6:
                            bc02 = packet[1] == 8  # RM-1 uses the short H4+ negotiation.
                        response = localReply(packet, bc02=bc02)
                        if response is None:
                            if packet[0] in (1, 2, 3):
                                radio.sendall(packet)
                            continue
                        # Allow the Nokia serial driver to finish switching baud.
                        if self.stop.wait(0.015):
                            return
                    else:
                        response = packet
                    uart.sendall(response + bytes(len(response) & 1))

    def close(self):
        self.stop.set()
        if self.thread and self.thread.is_alive():
            self.thread.join(1.5)
        self.listener.close()
        if os.environ.get("NGAGE_QEMU") == str(self.path):
            if self.previous is None:
                os.environ.pop("NGAGE_QEMU", None)
            else:
                os.environ["NGAGE_QEMU"] = self.previous
        self.temp.cleanup()


def omapTransport(here, port, address=None):
    return OmapTransport(here, port, address)
