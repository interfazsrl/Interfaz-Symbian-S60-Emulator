"""Opt-in packet data on EKA1 boards. Keep the factory SIM/ISI tables read-only."""
from pathlib import Path
import os
import re
import select
import socket
import struct
import tempfile
import threading
import unicodedata

_SSI = {'nokian70': ('rm84', 7, 24, 13), 'nokia6630': ('rm1', 86, 119, 108)}
_FIRST_EDITION = frozenset({'ngage', 'ngageqd', 'nokia3650', 'nokia7650'})
LEGACY_NETWORK_MODELS = frozenset({'nokia6600', *_SSI, *_FIRST_EDITION})

# Home registration on a synthetic test PLMN, GPRS, one IPv4 PDP context.
# Same modem network and DNS as the Syborg boards. No wireless hardware.
_GSM_REG = bytes.fromhex('09 18 00 01 00 00 00 01 00 F1 10 00 00 01 01 01 00 00 00 00 00 00 00 00')
_STATUS = '01 00 00 00 00 00 00 00 00 00 01 02'
_SIM = """
reply 0A 00 01 {registration}
reply 0A 0B 0C 00 01 04 04 64 46
reply 31 19 1A {status}
reply 31 11 12 01 00
reply 31 30 31 00 00 01 55 55 55
reply 31 02 03 01 01
reply+ 31 02 04 01 00
reply 31 13 14 01 01 00
reply+ 31 13 15 01 00
reply 31 00 01 rq10 01
reply 31 20 21 rq10 01
reply 31 06 07 rq10 01
reply 31 08 09 rq10 01 00
reply+ 31 08 25 rq10 00 21 00 00 {activation}
reply+ 31 08 0A rq10 03 04 08 00 04 0A 00 02 0F 0D 08 00 04 0A 00 02 03 0E 08 00 04 0A 00 02 03
{indication}
reply 31 0B 0C rq10 01
reply+ 31 0B 0D rq10 00
reply 31 16 17 01 00
reply+ 31 16 18 00 00
reply 31 33 34 rq10 01 00 00
reply 31 22 23 rq10 01 00 00
reply D9 00 01 01 00 00 00
reply D9 02 03 rq10 00
reply D9 04 05 rq10 00
reply D9 06 07 rq10 00
reply D9 0A 0B rq10 00
"""
_ISA = """
reply 09 09 0A 01 01
reply 0B 11 12 @01 01 01 02 08 00 00 00 00 00 00
reply 09 1D 1E 2D 01 08 09 10 10 00 00 00 00 00
reply 43 07 09 rq10 01 00 00 00 00
ind 69 45 0A 02 {registration} media=00
ind 69 45 0A 1E 64 46 media=00
ind 84 54 0A 1E 64 46 media=00
ind 69 45 09 EF 05 08 08 media=00
ind 69 45 15 C0 01 03 media=00
ind 69 45 31 15 01 00 media=00
ind 69 45 31 1A {status} media=00
ind 69 45 31 1E 01 02 media=00
reply+ D9 00 40 01 00 04 00 00 00 robj=46
reply+ D9 02 42 rq10 00 robj=46
reply+ D9 06 46 rq10 00 robj=46
reply+ D9 0A 4A rq10 00 robj=46
"""
_NOS = """
reply 09 23 24 @25 25 01 00
reply 09 29 2A len=16 rq10 01 00
reply+ 0A 00 1E 64 46
ind 9 4E 0A 1E 64 46
ind 10 4F 0A 1E 64 46
reply+ 31 11 15 01 00
reply+ 31 11 1E 01 02
reply DB 05 06 00 00
reply DB 07 08 00 00
reply DB 01 02 00 01 00 01 00 00 00 01 04 D9 00 33 00 00
reply+ D9 00 40 01 00 04 00 00 00
reply+ D9 02 42 rq10 00
reply+ D9 06 46 rq10 00
reply+ D9 0A 4A rq10 00
reply+ D9 06 60 rq10 00 00 00 02 00
"""


def operator_name():
    """The S60 SIM client accepts 16 UCS-2 characters and a terminator."""
    raw = unicodedata.normalize('NFC', os.environ.get('IFZ_OPERATOR', ''))
    clean = ''.join(c if c.isprintable() and ord(c) <= 0xffff else ' ' for c in raw)
    return clean.strip()[:16].rstrip() or 'Interfaz NET'


def _registration(name):
    """NET_REG_INFO_COMMON followed by NET_GSM_REG_INFO, as in the BB5 modem."""
    # One UCS-2 name, length in characters. The next sub-block is word aligned.
    size = (8 + len(name) + 3) & ~3
    fields = bytes((0, size, 0, 2, 1, 0, 1, len(name) // 2))
    common = (fields + name).ljust(size, b'\0')
    return (b'\0\x02' + common + _GSM_REG).hex(' ').upper()


def _operator_table(original, model, name):
    # MMGSMWCDMA 0x51433154 (NHL-10) reads 34 bytes at offset 12 and a
    # display flag at 46. isimsg 0x5034784c converts big-endian UCS-2.
    # A clear display bit selects the SIM name on the home network.
    spn = name.ljust(34, b'\0').hex(' ').upper()
    prefix = 'rq10' if model in _SSI else '2C'
    base = re.sub(r'^reply 09 21 22 len=38 2C 01.*$',
                  f'reply 09 21 22 {prefix} 01 {spn} 00 00', original, flags=re.MULTILINE)
    # Service 17 (SPN) allocated and active in the GSM SIM service table.
    base = re.sub(r'^reply 09 13 14 len=7 11 01.*$',
                  'reply 09 13 14 11 01 00 00 00 00 03', base, flags=re.MULTILINE)
    # SIM_NETWORK_INFO read 2F returns the three-byte home PLMN in BCD.
    # Match the registered 001/01 so the handset applies its home SPN rule.
    return re.sub(r'^reply 09 19 1A 2F 24.*$',
                  'reply 09 19 1A 2F 01 00 F1 10 00', base, flags=re.MULTILINE)


def modem_table(original, model):
    if model not in LEGACY_NETWORK_MODELS:
        raise ValueError('This phone has no virtual GPRS modem.')
    base = re.sub(r'^reply (?:0A 00|31 19) .*$', '', original, flags=re.MULTILINE | re.IGNORECASE)
    name = operator_name().encode('utf-16-be')
    base = _operator_table(base, model, name)
    registration = _registration(name)
    sim = _SIM.format(registration=registration, status=_STATUS,
                      activation='01 05 0C 08 69 6E 74 65 72 6E 65 74 00' if model in _SSI else '00',
                      indication='' if model in _SSI else 'reply+ 31 08 1E 01 02')
    if model in _SSI:
        _, channel, display, pipe = _SSI[model]
        return base + sim + f"""
ind {channel} {channel:02X} 0A 02 {registration} media=00
ind {channel} {channel:02X} 0A 1E 64 46 media=00
reply 09 21 22 @01 len=90 01 24
ind {channel} {channel:02X} 31 15 01 00 media=00
ind {channel} {channel:02X} 31 1A {_STATUS} media=00
ind {display} {display:02X} 0A 1E 64 46 media=00
reply+ D9 00 40 01 00 04 00 00 00 robj={pipe:02X}
reply+ D9 02 42 rq10 00 robj={pipe:02X}
reply+ D9 06 46 rq10 00 robj={pipe:02X}
reply+ D9 0A 4A rq10 00 robj={pipe:02X}
reply D9 41 61 01 00
reply D9 47 64 01 00
reply+ D9 47 60 01 00 00 00 02 00
"""
    settings = _ISA.format(registration=registration, status=_STATUS) if model == 'nokia6600' else _NOS
    return base + sim + settings


def _insert(source, token, replacement):
    if source.count(token) != 1:
        raise RuntimeError('Unsupported DCT4 modem core.')
    return source.replace(token, replacement)


def patch_board(source):
    """Raise the same RX flag used by synchronous responses on a packet arrival."""
    source = _insert(source, 'uint8_t f[512];', 'uint8_t f[2048];')
    entry = 'static uint64_t ngage_intc_read(void *opaque, hwaddr addr, unsigned size)\n{'
    source = _insert(source, entry, 'static void ifz_poll_modem(void);\n' + entry +
                     '\n    ifz_poll_modem();')
    source = _insert(source, '} NgageNos;', '''} NgageNos;
static NgageNos *ifz_board_nos;
extern bool ifz_modem_receive(void);

static void ifz_poll_modem(void)
{
    NgageNos *n = ifz_board_nos;
    if (n && !n->rx_flag && !n->rx_dfc_busy && !n->dfc && current_cpu &&
        ngm->nos_rx_flag && ifz_modem_receive()) {
        uint32_t flag = cpu_to_le32(1);
        if (!cpu_memory_rw_debug(current_cpu, ngm->nos_rx_flag, &flag, 4, true)) {
            n->rx_flag = flag;
        }
    }
}''')
    setup = 'NgageNos *n = g_new0(NgageNos, 1);'
    return _insert(source, setup, setup + '\n        ifz_board_nos = n;')


_MODEM = r'''
#include <sys/un.h>
static int ifz_link = -1;
static NgageIsiChan *ifz_data_channel;
static uint8_t ifz_header[13];
static unsigned ifz_header_size;

static void ifz_reply(NgageIsiChan *port, const uint8_t *header, unsigned len,
                      const uint8_t *payload, unsigned size)
{
    if (!port || len + size > sizeof(((NgageIsiMsg *)0)->b)) {
        return;
    }
    NgageIsiMsg *msg = g_new0(NgageIsiMsg, 1);
    msg->c = port;
    msg->len = len + size;
    if (port == &isa_chan) {
        memcpy(msg->b, header, len);
        stw_le_p(msg->b + 4, msg->len - 6);
        memcpy(msg->b + len, payload, size);
    } else {
        /* NOS request 1 delivers just the data field to DATAPORT.CSY. */
        msg->len -= 11;
        memcpy(msg->b, header + 11, len - 11);
        memcpy(msg->b + len - 11, payload, size);
    }
    NgageIsiMsg **last = &queue;
    while (*last) {
        last = &(*last)->next;
    }
    *last = msg;
}

/* First edition sends unescaped PPP over the data port. Negotiate LCP
   and IPCP locally, assigning the same private subnet as raw GPDS. */
static void ifz_ppp(NgageIsiChan *port, const uint8_t *header, const uint8_t *p, unsigned n)
{
    static const uint8_t lcp[] = { 0xc0, 0x21, 1, 0x70, 0, 4 };
    static const uint8_t ipcp[] = { 0x80, 0x21, 1, 0x71, 0, 10, 3, 6, 10, 0, 2, 2 };
    uint8_t reply[256];
    if (n < 6 || n > sizeof(reply) || lduw_be_p(p + 4) != n - 2) {
        return;
    }
    uint16_t protocol = lduw_be_p(p);
    memcpy(reply, p, n);
    if (p[2] == 1) {
        reply[2] = 2;
        if (protocol == 0x8021) {
            unsigned end = 6;
            for (unsigned i = 6; i < n; i += p[i + 1]) {
                if (i + 2 > n || p[i + 1] < 2 || i + p[i + 1] > n) {
                    return;
                }
                unsigned kind = p[i];
                if ((kind == 3 || kind == 129 || kind == 131) && p[i + 1] == 6) {
                    uint32_t wanted = kind == 3 ? 0x0a00020f : 0x0a000203;
                    if (ldl_be_p(p + i + 2) != wanted) {
                        reply[2] = 3;
                        reply[end++] = kind;
                        reply[end++] = 6;
                        stl_be_p(reply + end, wanted);
                        end += 4;
                    }
                }
            }
            if (reply[2] == 3) {
                n = end;
                stw_be_p(reply + 4, n - 2);
            }
        } else if (protocol != 0xc021) {
            reply[2] = 4;
        }
    } else if (p[2] == 5) {
        reply[2] = 6;
    } else if (p[2] == 9 && n >= 10) {
        reply[2] = 10;
        memset(reply + 6, 0, 4);
    } else {
        return;
    }
    ifz_reply(port, header, 11, reply, n);
    if (p[2] == 1 && protocol == 0xc021) {
        ifz_reply(port, header, 11, lcp, sizeof(lcp));
    } else if (p[2] == 1 && protocol == 0x8021 && reply[2] == 2) {
        ifz_reply(port, header, 11, ipcp, sizeof(ipcp));
    }
}

static bool ifz_bind(void)
{
    const char *path = getenv("IFZ_MODEM_LINK");
    struct sockaddr_un addr = { .sun_family = AF_UNIX };
    if (!path || strlen(path) + 4 >= sizeof(addr.sun_path)) {
        return false;
    }
    ifz_link = socket(AF_UNIX, SOCK_DGRAM | SOCK_NONBLOCK | SOCK_CLOEXEC, 0);
    if (ifz_link < 0) {
        return false;
    }
    snprintf(addr.sun_path, sizeof(addr.sun_path), "%s.ip", path);
    if (!bind(ifz_link, (struct sockaddr *)&addr, sizeof(addr))) {
        pstrcpy(addr.sun_path, sizeof(addr.sun_path), path);
        if (!connect(ifz_link, (struct sockaddr *)&addr, sizeof(addr))) {
            return true;
        }
    }
    close(ifz_link);
    ifz_link = -1;
    return false;
}

bool ifz_modem_receive(void);
bool ifz_modem_receive(void)
{
    static int64_t next;
    if (!ifz_data_channel || !ifz_data_channel->rx_pending || ifz_link < 0) {
        return false;
    }
    int64_t now = g_get_monotonic_time();
    if (now < next) {
        return false;
    }
    next = now + 2500;
    uint8_t packet[481];
    ssize_t n = recv(ifz_link, packet, sizeof(packet), MSG_DONTWAIT);
    if (n < 20 || n > 480 || (packet[0] >> 4) != 4) {
        return false;
    }
    ifz_reply(ifz_data_channel, ifz_header, ifz_header_size, packet, n);
    return true;
}

static void ifz_send(NgageIsiChan *c, const uint8_t *b, uint32_t len)
{
    if (!c || len < 10) {
        return;
    }
    if (c->unit == 1 && b[3] == 0xdb && b[9] == 0x05) {
        ifz_dataport = c;
        ifz_port_id = b[7];
    }
    /* The DSY listens for signal strength only after start-up.
       Publish the registration on the phone's SIM and SMS initialization. */
    if (c == &isa_chan && ((b[3] == 9 && b[9] == 0x29) ||
                           (b[3] == 2 && (b[9] == 0x16 || b[9] == 6)))) {
        for (unsigned i = 0; i < ninds; i++) {
            if ((inds[i].unit != 0x45 && inds[i].unit != 0x54 &&
                 inds[i].unit != 7 && inds[i].unit != 0x18 &&
                 inds[i].unit != 0x56 && inds[i].unit != 0x77) ||
                (inds[i].res != 0x0a && inds[i].res != 0x31)) {
                continue;
            }
            uint8_t h[10] = { 0, 0, 0, inds[i].res, 0, 0, 0, inds[i].unit, 0, 0 };
            NgageIsiReply ir = { .res = inds[i].res, .resp = inds[i].msg,
                                 .len = inds[i].len, .media = 0, .sobj = -1, .robj = -1 };
            memcpy(ir.data, inds[i].data, ir.len);
            enqueue(c, h, sizeof(h), &ir);
        }
    }
    if ((b[3] == 0x31 && (b[9] == 0x0b || b[9] == 0x16)) ||
        (b[3] == 0xd9 && (b[9] == 0x02 || b[9] == 0x0a))) {
        ifz_data_channel = NULL;
    }
    if (b[3] == 0xd9 && b[9] == 0x20 && len >= 13 && len <= 1513) {
        NgageIsiChan *port = ifz_port(c, 1);
        unsigned off = 11;
        uint8_t h[13];
        memcpy(h, b, 11);
        h[1] = b[2];
        h[2] = b[1];
        h[6] = b[7];
        h[7] = b[6];
        if (c != &isa_chan) {
            if (b[off] == 0x21) {
                off++;
            } else if (lduw_be_p(b + off) == 0x21) {
                off += 2;
            } else {
                ifz_ppp(port, h, b + off, len - off);
                return;
            }
            h[11] = 0;
            h[12] = 0x21;
        }
        if (len < off + 20 || (b[off] >> 4) != 4 || (ifz_link < 0 && !ifz_bind())) {
            return;
        }
        ifz_header_size = c == &isa_chan ? 11 : 13;
        ifz_data_channel = port;
        memcpy(ifz_header, h, ifz_header_size);
        ssize_t sent = send(ifz_link, b + off, len - off, MSG_DONTWAIT);
        (void)sent;
    }
}
'''


_NOS_PORTS = r"""
/* NOSDriver has distinct outstanding receives on one DLC: 0 = ISI,
   1 = packet data, 2 = PhoNet name service and pipe control. */
static NgageIsiChan ifz_ports[NGAGE_ISI_CHANS][2];
static NgageIsiChan *ifz_dataport;
static uint8_t ifz_port_id;

static NgageIsiChan *ifz_port(NgageIsiChan *c, unsigned request)
{
    if (!c || c == &isa_chan || request < 1 || request > 2) {
        return c;
    }
    return &ifz_ports[c - chans][request - 1];
}
"""


def patch_modem(source):
    # Registration grows to 66 bytes with a 16-character operator name.
    # ngage_isi_load silently truncates indications at the array boundary.
    source = _insert(source, '    uint8_t data[64];', '    uint8_t data[sizeof(((NgageIsiReply *)0)->data)];')
    decl = 'static NgageIsiReply *replies;'
    source = _insert(source, decl, _NOS_PORTS + decl)
    source = _insert(source, '        c->obj = obj;', '''        c->obj = obj;
        memset(ifz_ports[c - chans], 0, sizeof(ifz_ports[0]));''')
    source = _insert(source, '            c->rx_pending = false;', '''            c->rx_pending = false;
            ifz_port(c, 1)->rx_pending = false;
            ifz_port(c, 2)->rx_pending = false;''')
    source = _insert(source, '            c->rx_pending = true;', '''            if (r1 == 1 || r1 == 2) {
                NgageIsiChan *p = ifz_port(c, r1);
                *p = *c;
                c = p;
            }
            c->rx_pending = true;''')
    source = _insert(source, '    m->c = c;', '''    m->c = c;
    if (c != &isa_chan && (req[3] == 0xdb || req[3] == 0xd9)) {
        m->c = ifz_port(c, 2);
    }''')
    source = _insert(source, '    m->b[9] = r->resp;', '''    m->b[9] = r->resp;
    if (c != &isa_chan && ifz_dataport && req[3] == 0xd9 && r->more && r->resp >= 0x40) {
        m->c = ifz_dataport;
        m->b[6] = ifz_port_id;
    }''')
    entry = 'static void on_send(NgageIsiChan *c, unsigned unit, const uint8_t *b, uint32_t len)\n{'
    source = _insert(source, entry, _MODEM + '\n' + entry + '\n    ifz_send(c, b, len);')
    poll = 'uint32_t ngage_isi_isa_take(uint8_t *buf, uint32_t cap)\n{'
    source = _insert(source, poll, poll + '\n    ifz_modem_receive();')
    return _insert(source, '    uint8_t b[512];\n    uint32_t len = 0, max = 0;',
                   '    uint8_t b[2048];\n    uint32_t len = 0, max = 0;')


_GW = bytes.fromhex('52550a000202')
_MAC = bytes.fromhex('525400123499')
_IP = bytes((10, 0, 2, 15))
_MTU = 480  # 512-byte NOS receive buffer includes the ISI pipe header.


def _sum(data):
    data = bytes(data)
    if len(data) % 2:
        data += b'\0'
    value = sum(struct.unpack(f'!{len(data)//2}H', data))
    while value > 65535:
        value = (value & 65535) + (value >> 16)
    return struct.pack('!H', value ^ 65535)


def _ethernet(ip):
    """Advertise a TCP segment size that the DCT4 receive ring can hold."""
    if len(ip) < 20 or ip[0] >> 4 != 4 or ip[12:16] != _IP:
        return b''
    size = int.from_bytes(ip[2:4], 'big')
    offset = (ip[0] & 15) * 4
    if not 20 <= offset <= size <= len(ip):
        return b''
    ip = bytearray(ip[:size])
    if (ip[9] == 6 and offset + 20 <= size and ip[offset+13] & 2
            and not int.from_bytes(ip[6:8], 'big') & 0x3fff):
        i = offset + 20
        end = offset + (ip[offset+12] >> 4) * 4
        while i < end <= size:
            kind = ip[i]
            if kind == 0:
                break
            if kind == 1:
                i += 1
                continue
            if i + 1 == end or not 2 <= ip[i+1] <= end - i:
                break
            if kind == 2 and ip[i+1] == 4:
                if int.from_bytes(ip[i+2:i+4], 'big') > _MTU - 40:
                    struct.pack_into('!H', ip, i+2, _MTU - 40)
                    ip[offset+16:offset+18] = b'\0\0'
                    pseudo = ip[12:20] + struct.pack('!HH', 6, size - offset)
                    ip[offset+16:offset+18] = _sum(pseudo + ip[offset:])
                break
            i += ip[i+1]
    return _GW + _MAC + b'\x08\x00' + ip


def _receive(frame):
    """Return ARP responses to the gateway and IPv4 fragments to the phone."""
    if len(frame) < 34:
        return
    if frame[12:14] == b'\x08\x06':
        if (len(frame) >= 42 and frame[14:22] == bytes.fromhex('0001080006040001')
                and frame[38:42] == _IP):
            yield True, frame[6:12] + _MAC + frame[12:21] + b'\x02' + _MAC + _IP + frame[22:32]
        return
    if frame[12:14] != b'\x08\x00' or frame[14] >> 4 != 4 or frame[30:34] != _IP:
        return
    length = int.from_bytes(frame[16:18], 'big')
    header = (frame[14] & 15) * 4
    ip = frame[14:14+length]
    if not 20 <= header <= length or len(ip) != length:
        return
    if length <= _MTU:
        yield False, ip
        return
    flags = int.from_bytes(ip[6:8], 'big')
    if flags & 0x4000 or header != 20:
        return
    step = (_MTU - header) // 8 * 8
    for start in range(0, length-header, step):
        data = ip[header+start:header+start+step]
        fragment = bytearray(ip[:header])
        field = (flags & 0x1fff) + start // 8
        if field > 0x1fff:
            return
        if flags & 0x2000 or header + start + len(data) < length:
            field |= 0x2000
        struct.pack_into('!H', fragment, 2, header + len(data))
        struct.pack_into('!H', fragment, 6, field)
        fragment[10:12] = b'\0\0'
        fragment[10:12] = _sum(fragment)
        yield False, fragment + data


class LegacyNetwork:
    """Transport raw IPv4 between a private modem socket and the Studio gateway."""
    def __init__(self, here, model):
        if __package__:
            from .camera_engine import camera_engine
        else:
            from camera_engine import camera_engine
        if model not in LEGACY_NETWORK_MODELS:
            raise ValueError('This phone has no virtual GPRS modem.')
        engine = 'qemu-studio-n70' if model in _SSI else 'qemu-system-arm'
        binary = camera_engine(here / 'build/qemu-ngage/build' / engine,
                               camera=bool(os.environ.get('IFZ_CAMERA_FRAME')),
                               tones=bool(os.environ.get('IFZ_MODEM_TONES')), network=True)
        variant = '' if model in _FIRST_EDITION else '-nhl10'
        if model in _SSI:
            variant = '-' + _SSI[model][0]
        table = here / 'src/qemu-ngage' / f'isi-replies{variant}.txt'
        text = modem_table(table.read_text(encoding='utf-8'), model)
        self.temp = tempfile.TemporaryDirectory(prefix='studio-gprs-', dir='/dev/shm')
        self.link = str(Path(self.temp.name) / 'link')
        self.previous = {key: os.environ.get(key) for key in ('NGAGE_QEMU', 'IFZ_MODEM_LINK')}
        self.stop = threading.Event()
        self.thread = None
        self.sock = self.listener = None
        try:
            path = Path(self.temp.name) / 'sim.txt'
            path.write_text(text, encoding='utf-8')
            self.options = ['--isi', str(path)]
            self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
            self.sock.bind(self.link)
            self.sock.setblocking(False)
            self.listener = socket.socket()
            self.listener.bind(('127.0.0.1', 0))
            self.listener.listen(1)
            self.port = self.listener.getsockname()[1]
            os.environ['IFZ_MODEM_LINK'] = self.link
            os.environ['NGAGE_QEMU'] = binary
            self.thread = threading.Thread(target=self._serve, name='legacy-gprs', daemon=True)
            self.thread.start()
        except BaseException:
            self.close()
            raise

    def _serve(self):
        try:
            while not self.stop.is_set():
                if select.select([self.listener], [], [], 0.1)[0]:
                    conn, _ = self.listener.accept()
                    self.listener.close()
                    with conn:
                        conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                        conn.settimeout(1)
                        self._relay(conn)
                    return
        except OSError:
            return

    def _relay(self, conn):
        def send(frame):
            conn.sendall(struct.pack('!I', len(frame)) + frame)
        data = bytearray()
        while not self.stop.is_set():
            ready = select.select([conn, self.sock], [], [], 0.1)[0]
            if self.sock in ready:
                ip = self.sock.recv(2048)
                frame = _ethernet(ip)
                if frame:
                    send(frame)
            if conn in ready:
                block = conn.recv(65536)
                if not block:
                    return
                data.extend(block)
                while len(data) >= 4:
                    size, = struct.unpack_from('!I', data)
                    if not 14 <= size <= 2048:
                        return
                    if len(data) < size + 4:
                        break
                    frame = bytes(data[4:4+size])
                    del data[:4+size]
                    for gateway, payload in _receive(frame):
                        if gateway:
                            send(payload)
                        else:
                            try:
                                self.sock.sendto(payload, self.link + '.ip')
                            except (BlockingIOError, FileNotFoundError, ConnectionRefusedError):
                                pass  # The modem may be busy or have disconnected.

    def close(self):
        self.stop.set()
        if self.thread and self.thread.is_alive():
            self.thread.join(1.5)
        for sock in (self.sock, self.listener):
            if sock is not None:
                sock.close()
        if os.environ.get('IFZ_MODEM_LINK') == self.link:
            for key, value in self.previous.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value
        self.temp.cleanup()
