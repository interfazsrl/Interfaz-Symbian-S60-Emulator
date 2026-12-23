"""Connect the native EKA1 Bluetooth driver to a local H4 controller."""
import os
from pathlib import Path
import select
import socket
import tempfile
import threading

DCT4 = frozenset({'ngage', 'ngageqd', 'nokia3650', 'nokia7650', 'nokia6600'})
OMAP = frozenset({'nokia6630', 'nokian70'})


def attach_bluetooth(model, port):
    """Call before camera_engine chooses its private QEMU build."""
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError('Invalid Bluetooth controller port.')
    if model in DCT4:
        os.environ['IFZ_LPRF_PORT'] = str(port)
    elif model in OMAP:
        os.environ.pop('IFZ_LPRF_PORT', None)
    else:
        raise ValueError('Unknown EKA1 Bluetooth transport.')
    if model == 'nokia6630':
        os.environ['IFZ_OMAP_BC02'] = '1'
    else:
        os.environ.pop('IFZ_OMAP_BC02', None)


def patch_uart(source):
    """Provide UART1 mode registers that the 6630's BC02 driver reads back."""
    token = '    return s;'
    if source.count(token) != 1 or 'omap_uart_init(' not in source:
        raise RuntimeError('Unsupported OMAP UART source.')
    # serial_mm_init handles 8 registers at 4-byte spacing. The OMAP-specific
    # bank begins with MDR1 at 0xfffb0020. BC02 enters disable mode (7) and
    # polls those bits before programming the baud rate. UART2/3 are unchanged.
    # The BC02 physical driver reads IIR to check for a pending interrupt,
    # then reads it again to select the handler. Keep TX empty asserted on
    # UART1 until a THR write or IER disable. Other UARTs retain 16550 IIR.
    prefix = '''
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
'''
    code = '''
    if (base == 0xfffb0000) {
        MemoryRegion *extra = g_new0(MemoryRegion, 1);
        MemoryRegion *iir = g_new0(MemoryRegion, 1);
        memory_region_init_io(iir, NULL, &ifz_iir_ops, &s->serial->serial, "ifz-omap-iir", 4);
        memory_region_add_subregion_overlap(get_system_memory(), base + 8, iir, 1);
        memory_region_init_ram(extra, NULL, "ifz-omap-uart1", 0x80, &error_abort);
        memory_region_add_subregion(get_system_memory(), base + 0x20, extra);
    }
'''
    return prefix + source.replace(token, code + token)


# DCT4 uses H4 with one extra NUL after the type over CBus device 5.
# Keep the existing reset, MMIO, queue and deferred-interrupt code, replacing
# only the command interpreter. QEMU owns one controller per process.
_HCI = r'''
#include <netinet/tcp.h>
static int ifz_fd = -1;
static uint8_t ifz_rx[LPRF_MAX_PACKET], ifz_tx[16 * LPRF_MAX_PACKET];
static unsigned ifz_in, ifz_out;

static void ifz_read(void *opaque);
static void ifz_write(void *opaque);

static void ifz_watch(NgageLprf *s)
{
    if (ifz_fd >= 0) {
        qemu_set_fd_handler(ifz_fd, s->rx_count < LPRF_RXQ ? ifz_read : NULL,
                            ifz_out ? ifz_write : NULL, s);
    }
}

static void ifz_disconnect(NgageLprf *s)
{
    qemu_set_fd_handler(ifz_fd, NULL, NULL, NULL);
    close(ifz_fd);
    ifz_fd = -1;
    ifz_in = ifz_out = 0;
    lprf_log(s, "Bluetooth controller disconnected");
}

static void ifz_connect(NgageLprf *s)
{
    const char *port = getenv("IFZ_LPRF_PORT");
    struct sockaddr_in addr = { .sin_family = AF_INET };
    int one = 1;
    if (!port || ifz_fd >= 0) {
        return;
    }
    addr.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    addr.sin_port = htons(atoi(port));
    ifz_fd = socket(AF_INET, SOCK_STREAM | SOCK_CLOEXEC | SOCK_NONBLOCK, 0);
    if (ifz_fd < 0) {
        return;
    }
    if (connect(ifz_fd, (struct sockaddr *)&addr, sizeof(addr)) < 0 && errno != EINPROGRESS) {
        ifz_disconnect(s);
        return;
    }
    setsockopt(ifz_fd, IPPROTO_TCP, TCP_NODELAY, &one, sizeof(one));
    ifz_watch(s);
}

static bool ifz_waiting(void)
{
    return errno == EINTR || errno == EAGAIN || errno == EWOULDBLOCK;
}

static void ifz_write(void *opaque)
{
    NgageLprf *s = opaque;
    ssize_t n = send(ifz_fd, ifz_tx, ifz_out, MSG_NOSIGNAL);
    if (n < 0 && ifz_waiting()) {
        ifz_watch(s);
        return;
    }
    if (n <= 0) {
        ifz_disconnect(s);
        return;
    }
    ifz_out -= n;
    memmove(ifz_tx, ifz_tx + n, ifz_out);
    ifz_watch(s);
}

static bool ifz_send(NgageLprf *s, const uint8_t *pkt, unsigned len)
{
    if (ifz_fd < 0) {
        return false;
    }
    if (len < 2 || len - 1 > sizeof(ifz_tx) - ifz_out || pkt[1] ||
        (pkt[0] != H4_CMD && pkt[0] != H4_ACL && pkt[0] != 3)) {
        ifz_disconnect(s);
        return false;
    }
    ifz_tx[ifz_out++] = pkt[0];
    memcpy(ifz_tx + ifz_out, pkt + 2, len - 2);
    ifz_out += len - 2;
    ifz_write(s);
    return ifz_fd >= 0;
}

static void ifz_read(void *opaque)
{
    NgageLprf *s = opaque;
    while (s->rx_count < LPRF_RXQ) {
        unsigned want = 1;
        if (ifz_in) {
            switch (ifz_rx[0]) {
            case H4_EVENT: want = 3 + (ifz_in >= 3 ? ifz_rx[2] : 0); break;
            case H4_ACL: want = 5 + (ifz_in >= 5 ? ifz_rx[3] + 256 * ifz_rx[4] : 0); break;
            case 3: want = 4 + (ifz_in >= 4 ? ifz_rx[3] : 0); break;
            default: ifz_disconnect(s); return;
            }
        }
        if (want + 1 > sizeof(ifz_rx)) {
            ifz_disconnect(s);
            return;
        }
        if (ifz_in == want) {
            memmove(ifz_rx + 2, ifz_rx + 1, want - 1);
            ifz_rx[1] = 0;
            lprf_queue(s, ifz_rx, want + 1);
            ifz_in = 0;
            continue;
        }
        ssize_t n = recv(ifz_fd, ifz_rx + ifz_in, want - ifz_in, 0);
        if (n < 0 && ifz_waiting()) {
            return;
        }
        if (n <= 0) {
            ifz_disconnect(s);
            return;
        }
        ifz_in += n;
    }
    /* Stop reading until the guest makes room for another event or ACL. */
    ifz_watch(s);
}
'''


def patch_lprf(source):
    """Run the transport in QEMU's main loop, alongside its Bluetooth IRQ timer."""
    before = 'static void lprf_event('
    hooks = [
        ('#include <string.h>', '#include "qemu/osdep.h"\n#include "qemu/main-loop.h"\n#include <string.h>'),
        ('void ngage_lprf_init(NgageLprf *s)\n{',
         'static void ifz_connect(NgageLprf *s);\nvoid ngage_lprf_init(NgageLprf *s)\n{'),
        ('s->reset_reason = 0x0008;', 's->reset_reason = 0x0008;\n    ifz_connect(s);'),
        (before, _HCI + '\n' + before),
        ('    switch (pkt[0]) {', '    if (ifz_send(s, pkt, len)) { return; }\n    switch (pkt[0]) {'),
        ('s->rx_count--;', 's->rx_count--;\n            if (s->rx_count == LPRF_RXQ - 1) { ifz_watch(s); }'),
    ]
    for token, code in hooks:
        if source.count(token) != 1:
            raise RuntimeError('Unsupported EKA1 Bluetooth controller source.')
        source = source.replace(token, code)
    return source


def packets(buf, from_uart):
    """Split H4+ (phone) or H4 (controller) without assuming TCP packet boundaries."""
    while buf:
        if from_uart and not buf[0]:  # H4+ pads to even size on UART1.
            del buf[0]
            continue
        header = {1: 4, 2: 5, 3: 4, 4: 3, 6: 2, 7: 2}.get(buf[0])
        if header is None:
            raise ValueError('Unknown H4+ packet type.')
        if len(buf) < header:
            break
        size = int.from_bytes(buf[3:5], 'little') if buf[0] == 2 else buf[header - 1]
        if size > 4096:
            raise ValueError('Invalid H4+ payload size.')
        if len(buf) < header + size:
            break
        yield bytes(buf[:header+size])
        del buf[:header+size]


_RESET_COMPLETE = b'\x04\x0e\x04\x01\x03\x0c\x00\x00'
_CSR_COMMAND_STATUS = b'\x04\x0f\x04\x00\x01\x00\xfc\x00'


def local_reply(packet, *, bc02=False):
    """Keep H4+ negotiation and CSR controller setup local to the UART."""
    if packet[:3] == b'\x06\x0a\x00':
        return b'\x06\x0c\x20' + packet[3:] + b'\x02\x00'
    if packet[:3] == b'\x06\x08\x00':
        return b'\x06\x08\x20' + packet[3:]
    if packet[:3] == b'\x07\x02\x55':
        # RM-1 reads a separate reset completion after the Alive handshake.
        return b'\x07\x02\xcc\x00' + (_RESET_COMPLETE if bc02 else b'')
    if packet == b'\x01\x00\xfc\x03\xf3\x21\x01':
        # RM-1 requests an eight-byte command status before the debug event.
        status = _CSR_COMMAND_STATUS if bc02 else b''
        return status + b'\x04\xff\x0a\xf3\x00\x21\x00\x01\x04' + b'04db'
    if len(packet) >= 15 and packet[:3] == b'\x01\x00\xfc' and packet[4] == 0xc2:
        if bc02 and packet[11:13] == b'\x02\x40':  # CSR WARM_RESET
            return _RESET_COMPLETE
        # BCCMD responses preserve the request's sequence, variable ID and
        # payload. The host controller does not need the physical UART trim.
        return b'\x04\xff' + packet[3:5] + b'\x01\x00' + packet[7:13] + b'\x00\x00' + packet[15:]
    return None


def uart_arguments(args, endpoint, table, address):
    """Keep the original modem responses and add BC02's two local queries."""
    args[args.index('-serial') + 1] = endpoint
    index = args.index('-M') + 1
    machine = args[index].split(',')
    if machine[0] == 'nokia6630' and address is not None:
        if not isinstance(address, bytes) or len(address) != 6:
            raise ValueError('Invalid BC02 address.')
        # A private copy is local to this phone. The original ISI table and
        # the firmware are never written. PN_INFO sends the address MSB first.
        original = next(i for i, part in enumerate(machine) if part.startswith('isi='))
        base = Path(machine[original][4:]).read_bytes()
        replies = ('\nreply 1B 07 08 00 01 49 0C 00 05 34 30 30 31 00 00 00 00\n'
                   'reply 1B 17 18 00 01 01 0C 00 06 ' + address[::-1].hex(' ') + ' 00 00\n')
        Path(table).write_bytes(base + replies.encode('ascii'))
        machine[original] = 'isi=' + str(table)
        args[index] = ','.join(machine)
    return args


class OmapTransport:
    """Supply the OMAP board's BC02 UART without changing the engine session tool."""
    def __init__(self, here, port, address=None):
        self.port = port
        self.previous = os.environ.get('NGAGE_QEMU')
        executable = self.previous or str(here / 'build/qemu-ngage/build/qemu-system-arm')
        self.stop = threading.Event()
        self.thread = None
        self.temp = tempfile.TemporaryDirectory(prefix='ifz-bc02-')
        self.path = Path(self.temp.name) / 'uart'
        self.listener = socket.socket()
        try:
            self.listener.bind(('127.0.0.1', 0))
            self.listener.listen(1)
            endpoint = 'tcp:127.0.0.1:%d,nodelay=on' % self.listener.getsockname()[1]
            # ngage_sess assigns UART1 to a log file by default. Keep UART2/3,
            # QMP and the selected private camera or packet data build intact.
            self.path.write_text(
                '#!/usr/bin/python3\nimport os, sys\n'
                f'sys.path.insert(0, {str(Path(__file__).resolve().parent)!r})\n'
                'from legacy_bluetooth import uart_arguments\n'
                f'args = [{executable!r}, *sys.argv[1:]]\n'
                f'uart_arguments(args, {endpoint!r}, {str(self.path.with_name("isi.txt"))!r}, {address!r})\n'
                'os.execv(args[0], args)\n', encoding='utf-8')
            self.path.chmod(0o700)
            self.thread = threading.Thread(target=self._serve, name='legacy-bc02', daemon=True)
            self.thread.start()
            os.environ['NGAGE_QEMU'] = str(self.path)
        except BaseException:
            self.close()
            raise

    def _serve(self):
        try:
            while not self.stop.is_set():
                if select.select([self.listener], [], [], 0.1)[0]:
                    uart, _ = self.listener.accept()
                    self.listener.close()
                    with uart, socket.create_connection(('127.0.0.1', self.port), timeout=1) as radio:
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
            for source in select.select(list(buffers), [], [], .1)[0]:
                data = source.recv(4096)
                if not data:
                    return
                buffers[source].extend(data)
                for packet in packets(buffers[source], source is uart):
                    if source is uart:
                        if packet[0] == 6:
                            bc02 = packet[1] == 8  # RM-1 uses the short H4+ negotiation.
                        response = local_reply(packet, bc02=bc02)
                        if response is None:
                            if packet[0] in (1, 2, 3):
                                radio.sendall(packet)
                            continue
                        # Allow the Nokia serial driver to finish switching baud.
                        if self.stop.wait(.015):
                            return
                    else:
                        response = packet
                    uart.sendall(response + bytes(len(response) & 1))

    def close(self):
        self.stop.set()
        if self.thread and self.thread.is_alive():
            self.thread.join(1.5)
        self.listener.close()
        if os.environ.get('NGAGE_QEMU') == str(self.path):
            if self.previous is None:
                os.environ.pop('NGAGE_QEMU', None)
            else:
                os.environ['NGAGE_QEMU'] = self.previous
        self.temp.cleanup()


def omap_transport(here, port, address=None):
    return OmapTransport(here, port, address)
