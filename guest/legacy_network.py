"""Opt-in packet data on EKA1 boards. Keep the factory SIM/ISI tables read-only."""

import os
import re
import select
import socket
import struct
import tempfile
import threading
import unicodedata
from pathlib import Path

_SSI = {"nokian70": ("rm84", 7, 24, 13), "nokia6630": ("rm1", 86, 119, 108)}
_FIRST_EDITION = frozenset({"ngage", "ngageqd", "nokia3650", "nokia7650"})
LEGACY_NETWORK_MODELS = frozenset({"nokia6600", *_SSI, *_FIRST_EDITION})

# Home registration on a synthetic test PLMN, GPRS, one IPv4 PDP context.
# Same modem network and DNS as the Syborg boards. No wireless hardware.
_GSM_REG = bytes.fromhex("09 18 00 01 00 00 00 01 00 F1 10 00 00 01 01 01 00 00 00 00 00 00 00 00")
_STATUS = "01 00 00 00 00 00 00 00 00 00 01 02"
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


def operatorName():
    """The S60 SIM client accepts 16 UCS-2 characters and a terminator."""
    raw = unicodedata.normalize("NFC", os.environ.get("IFZ_OPERATOR", ""))
    printableCharacters = []
    for character in raw:
        if character.isprintable() and ord(character) <= 0xFFFF:
            printableCharacters.append(character)
        else:
            printableCharacters.append(" ")
    clean = "".join(printableCharacters)
    return clean.strip()[:16].rstrip() or "Interfaz NET"


def _registration(model, encodedName, *, includeLocation=True):
    """Build NET_REG_INFO_COMMON followed by word-aligned NET_GSM_REG_INFO."""
    # SSI boards omit the two-byte count before the UCS-2 name.
    if model in _SSI:
        nameCount = b""
    else:
        nameCount = b"\x01\x00"
    nameFields = nameCount + bytes((1, len(encodedName) // 2)) + encodedName
    headerLength = 4
    blockLength = headerLength + len(nameFields)
    alignedLength = blockLength + (-blockLength % 4)
    header = bytes((0, alignedLength, 0, 2))
    commonRegistration = (header + nameFields).ljust(alignedLength, b"\0")

    gsmRegistration = _GSM_REG
    if not includeLocation:
        # Clear only the location area and cell ID in the initial indication.
        gsmRegistration = _GSM_REG[:2] + bytes(6) + _GSM_REG[8:]
    return (b"\0\x02" + commonRegistration + gsmRegistration).hex(" ").upper()


def _operatorTable(original, model, encodedName):
    # MMGSMWCDMA 0x51433154 (NHL-10) reads 34 bytes at offset 12 and a
    # display flag at 46. isimsg 0x5034784c converts big-endian UCS-2.
    # A clear display bit selects the SIM name on the home network.
    serviceProviderName = encodedName.ljust(34, b"\0").hex(" ").upper()
    if model in _SSI:
        prefix = "rq10"
    else:
        prefix = "2C"
    base = re.sub(
        r"^reply 09 21 22 len=38 2C 01.*$",
        f"reply 09 21 22 {prefix} 01 {serviceProviderName} 00 00",
        original,
        flags=re.MULTILINE,
    )
    if model in _SSI:
        # SIM service 3E reads a separate operator name with 25 UCS-2 code units.
        simOperatorName = encodedName.ljust(50, b"\0").hex(" ").upper()
        base = re.sub(
            r"^reply 09 33 34 len=52 3E 01.*$",
            f"reply 09 33 34 3E 01 {simOperatorName}",
            base,
            flags=re.MULTILINE,
        )
    # Service 17 (SPN) allocated and active in the GSM SIM service table.
    base = re.sub(
        r"^reply 09 13 14 len=7 11 01.*$",
        "reply 09 13 14 11 01 00 00 00 00 03",
        base,
        flags=re.MULTILINE,
    )
    # SIM_NETWORK_INFO read 2F returns the three-byte home PLMN in BCD.
    # Match the registered 001/01 so the handset applies its home SPN rule.
    return re.sub(
        r"^reply 09 19 1A 2F 24.*$", "reply 09 19 1A 2F 01 00 F1 10 00", base, flags=re.MULTILINE
    )


def modemTable(original, model):
    if model not in LEGACY_NETWORK_MODELS:
        raise ValueError("This phone has no virtual GPRS modem.")
    base = re.sub(r"^reply (?:0A 00|31 19) .*$", "", original, flags=re.MULTILINE | re.IGNORECASE)
    encodedName = operatorName().encode("utf-16-be")
    base = _operatorTable(base, model, encodedName)
    registration = _registration(model, encodedName)
    if model in _SSI:
        activationBytes = "01 05 0C 08 69 6E 74 65 72 6E 65 74 00"
        replyPattern = ""
    else:
        activationBytes = "00"
        replyPattern = "reply+ 31 08 1E 01 02"
    sim = _SIM.format(
        registration=registration,
        status=_STATUS,
        activation=activationBytes,
        indication=replyPattern,
    )
    if model in _SSI:
        _, channel, display, pipe = _SSI[model]
        # Signal SIM and GSM readiness first. The idle screen gets the cell
        # location when the phone queries its registration.
        initialRegistration = _registration(model, encodedName, includeLocation=False)
        return (
            base
            + sim
            + f"""
ind {channel} {channel:02X} 09 EF 0D 0B 08 00 00 media=00
ind {channel} {channel:02X} 0A 35 00 01 2C 08 01 01 00 00 00 00 media=00
ind {channel} {channel:02X} 0A 02 {initialRegistration} media=00
reply+ 0A 00 02 {registration}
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
        )
    if model == "nokia6600":
        settings = _ISA.format(registration=registration, status=_STATUS)
    else:
        settings = _NOS
    return base + sim + settings


def _insert(source, token, replacement):
    if source.count(token) != 1:
        raise RuntimeError("Unsupported DCT4 modem core.")
    return source.replace(token, replacement)


def patchBoard(source):
    """Raise the same RX flag used by synchronous responses on a packet arrival."""
    source = _insert(source, "uint8_t f[512];", "uint8_t f[2048];")
    entry = "static uint64_t ngage_intc_read(void *opaque, hwaddr addr, unsigned size)\n{"
    source = _insert(
        source, entry, "static void ifz_poll_modem(void);\n" + entry + "\n    ifz_poll_modem();"
    )
    source = _insert(
        source,
        "} NgageNos;",
        """} NgageNos;
static NgageNos *ifz_board_nos;
extern bool ifz_modem_receive(void);

static void ifz_poll_modem(void)
{
    NgageNos *modemState = ifz_board_nos;
    if (modemState && !modemState->rx_flag && !modemState->rx_dfc_busy &&
        !modemState->dfc && current_cpu && ngm->nos_rx_flag && ifz_modem_receive()) {
        uint32_t receiveFlag = cpu_to_le32(1);
        if (!cpu_memory_rw_debug(current_cpu, ngm->nos_rx_flag, &receiveFlag, 4, true)) {
            modemState->rx_flag = receiveFlag;
        }
    }
}""",
    )
    setup = "NgageNos *n = g_new0(NgageNos, 1);"
    return _insert(source, setup, setup + "\n        ifz_board_nos = n;")


_MODEM = r"""
#include <sys/un.h>
static int modemSocket = -1;
static NgageIsiChan *dataChannel;
static uint8_t responseHeader[13];
static unsigned responseHeaderSize;

static void ifz_reply(NgageIsiChan *port, const uint8_t *header, unsigned headerSize,
                      const uint8_t *payload, unsigned payloadSize)
{
    if (!port || headerSize + payloadSize > sizeof(((NgageIsiMsg *)0)->b)) {
        return;
    }
    NgageIsiMsg *message = g_new0(NgageIsiMsg, 1);
    message->c = port;
    message->len = headerSize + payloadSize;
    if (port == &isa_chan) {
        memcpy(message->b, header, headerSize);
        stw_le_p(message->b + 4, message->len - 6);
        memcpy(message->b + headerSize, payload, payloadSize);
    } else {
        /* NOS request 1 delivers just the data field to DATAPORT.CSY. */
        message->len = message->len - 11;
        memcpy(message->b, header + 11, headerSize - 11);
        memcpy(message->b + headerSize - 11, payload, payloadSize);
    }
    NgageIsiMsg **queueTail = &queue;
    while (*queueTail) {
        queueTail = &(*queueTail)->next;
    }
    *queueTail = message;
}

/* First edition sends unescaped PPP over the data port. Negotiate LCP
   and IPCP locally, assigning the same private subnet as raw GPDS. */
static void ifz_ppp(NgageIsiChan *port, const uint8_t *header, const uint8_t *packet,
                    unsigned packetSize)
{
    static const uint8_t linkControlRequest[] = {0xc0, 0x21, 1, 0x70, 0, 4};
    static const uint8_t ipControlRequest[] = {0x80, 0x21, 1, 0x71, 0, 10, 3, 6, 10, 0, 2, 2};
    uint8_t reply[256];
    if (packetSize < 6 || packetSize > sizeof(reply) || lduw_be_p(packet + 4) != packetSize - 2) {
        return;
    }
    uint16_t protocol = lduw_be_p(packet);
    memcpy(reply, packet, packetSize);
    if (packet[2] == 1) {
        reply[2] = 2;
        if (protocol == 0x8021) {
            unsigned replySize = 6;
            /* Reject truncated options before accessing their type or payload. */
            for (unsigned optionOffset = 6; optionOffset < packetSize;
                 optionOffset = optionOffset + packet[optionOffset + 1]) {
                if (optionOffset + 2 > packetSize || packet[optionOffset + 1] < 2 ||
                    optionOffset + packet[optionOffset + 1] > packetSize) {
                    return;
                }
                unsigned optionType = packet[optionOffset];
                if ((optionType == 3 || optionType == 129 || optionType == 131) &&
                    packet[optionOffset + 1] == 6) {
                    uint32_t expectedAddress = 0x0a000203;
                    if (optionType == 3) {
                        expectedAddress = 0x0a00020f;
                    }
                    if (ldl_be_p(packet + optionOffset + 2) != expectedAddress) {
                        reply[2] = 3;
                        reply[replySize] = optionType;
                        reply[replySize + 1] = 6;
                        stl_be_p(reply + replySize + 2, expectedAddress);
                        replySize = replySize + 6;
                    }
                }
            }
            if (reply[2] == 3) {
                packetSize = replySize;
                stw_be_p(reply + 4, packetSize - 2);
            }
        } else if (protocol != 0xc021) {
            reply[2] = 4;
        }
    } else if (packet[2] == 5) {
        reply[2] = 6;
    } else if (packet[2] == 9 && packetSize >= 10) {
        reply[2] = 10;
        memset(reply + 6, 0, 4);
    } else {
        return;
    }
    ifz_reply(port, header, 11, reply, packetSize);
    if (packet[2] == 1 && protocol == 0xc021) {
        ifz_reply(port, header, 11, linkControlRequest, sizeof(linkControlRequest));
    } else if (packet[2] == 1 && protocol == 0x8021 && reply[2] == 2) {
        ifz_reply(port, header, 11, ipControlRequest, sizeof(ipControlRequest));
    }
}

static bool ifz_bind(void)
{
    const char *socketPath = getenv("IFZ_MODEM_LINK");
    struct sockaddr_un socketAddress = {.sun_family = AF_UNIX};
    if (!socketPath || strlen(socketPath) + 4 >= sizeof(socketAddress.sun_path)) {
        return false;
    }
    modemSocket = socket(AF_UNIX, SOCK_DGRAM | SOCK_NONBLOCK | SOCK_CLOEXEC, 0);
    if (modemSocket < 0) {
        return false;
    }
    snprintf(socketAddress.sun_path, sizeof(socketAddress.sun_path), "%s.ip", socketPath);
    if (!bind(modemSocket, (struct sockaddr *)&socketAddress, sizeof(socketAddress))) {
        pstrcpy(socketAddress.sun_path, sizeof(socketAddress.sun_path), socketPath);
        if (!connect(modemSocket, (struct sockaddr *)&socketAddress, sizeof(socketAddress))) {
            return true;
        }
    }
    close(modemSocket);
    modemSocket = -1;
    return false;
}

bool ifz_modem_receive(void);
bool ifz_modem_receive(void)
{
    static int64_t nextPollTime;
    if (!dataChannel || !dataChannel->rx_pending || modemSocket < 0) {
        return false;
    }
    int64_t currentTime = g_get_monotonic_time();
    if (currentTime < nextPollTime) {
        return false;
    }
    nextPollTime = currentTime + 2500;
    uint8_t packet[481];
    ssize_t packetSize = recv(modemSocket, packet, sizeof(packet), MSG_DONTWAIT);
    if (packetSize < 20 || packetSize > 480 || (packet[0] >> 4) != 4) {
        return false;
    }
    ifz_reply(dataChannel, responseHeader, responseHeaderSize, packet, packetSize);
    return true;
}

static void ifz_send(NgageIsiChan *channel, const uint8_t *message, uint32_t messageSize)
{
    if (!channel || messageSize < 10) {
        return;
    }
    if (channel->unit == 1 && message[3] == 0xdb && message[9] == 0x05) {
        ifz_dataport = channel;
        ifz_port_id = message[7];
    }
    /* The DSY listens for signal strength only after start-up.
       Publish the registration on the phone's SIM and SMS initialization. */
    if (channel == &isa_chan && ((message[3] == 9 && message[9] == 0x29) ||
                                 (message[3] == 2 && (message[9] == 0x16 || message[9] == 6)))) {
        for (unsigned indicationIndex = 0; indicationIndex < ninds; indicationIndex = indicationIndex + 1) {
            if ((inds[indicationIndex].unit != 0x45 && inds[indicationIndex].unit != 0x54 &&
                 inds[indicationIndex].unit != 7 && inds[indicationIndex].unit != 0x18 &&
                 inds[indicationIndex].unit != 0x56 && inds[indicationIndex].unit != 0x77) ||
                (inds[indicationIndex].res != 0x0a && inds[indicationIndex].res != 0x31)) {
                continue;
            }
            uint8_t replyHeader[10] = {
                0, 0, 0, inds[indicationIndex].res, 0, 0, 0, inds[indicationIndex].unit, 0, 0};
            NgageIsiReply indicationReply = {.res = inds[indicationIndex].res,
                                             .resp = inds[indicationIndex].msg,
                                             .len = inds[indicationIndex].len,
                                             .media = 0,
                                             .sobj = -1,
                                             .robj = -1};
            memcpy(indicationReply.data, inds[indicationIndex].data, indicationReply.len);
            enqueue(channel, replyHeader, sizeof(replyHeader), &indicationReply);
        }
    }
    if ((message[3] == 0x31 && (message[9] == 0x0b || message[9] == 0x16)) ||
        (message[3] == 0xd9 && (message[9] == 0x02 || message[9] == 0x0a))) {
        dataChannel = NULL;
    }
    if (message[3] == 0xd9 && message[9] == 0x20 && messageSize >= 13 && messageSize <= 1513) {
        NgageIsiChan *dataPort = ifz_port(channel, 1);
        unsigned payloadOffset = 11;
        uint8_t replyHeader[13];
        /* Route the reply to the sender by swapping device and object IDs. */
        memcpy(replyHeader, message, 11);
        replyHeader[1] = message[2];
        replyHeader[2] = message[1];
        replyHeader[6] = message[7];
        replyHeader[7] = message[6];
        if (channel != &isa_chan) {
            if (message[payloadOffset] == 0x21) {
                payloadOffset = payloadOffset + 1;
            } else if (lduw_be_p(message + payloadOffset) == 0x21) {
                payloadOffset = payloadOffset + 2;
            } else {
                ifz_ppp(dataPort, replyHeader, message + payloadOffset,
                        messageSize - payloadOffset);
                return;
            }
            replyHeader[11] = 0;
            replyHeader[12] = 0x21;
        }
        if (messageSize < payloadOffset + 20 || (message[payloadOffset] >> 4) != 4 ||
            (modemSocket < 0 && !ifz_bind())) {
            return;
        }
        if (channel == &isa_chan) {
            responseHeaderSize = 11;
        } else {
            responseHeaderSize = 13;
        }
        dataChannel = dataPort;
        memcpy(responseHeader, replyHeader, responseHeaderSize);
        ssize_t bytesSent =
            send(modemSocket, message + payloadOffset, messageSize - payloadOffset, MSG_DONTWAIT);
        (void)bytesSent;
    }
}
"""


_NOS_PORTS = r"""
/* NOSDriver has distinct outstanding receives on one DLC: 0 = ISI,
   1 = packet data, 2 = PhoNet name service and pipe control. */
static NgageIsiChan ifz_ports[NGAGE_ISI_CHANS][2];
static NgageIsiChan *ifz_dataport;
static uint8_t ifz_port_id;

static NgageIsiChan *ifz_port(NgageIsiChan *channel, unsigned requestType)
{
    if (!channel || channel == &isa_chan || requestType < 1 || requestType > 2) {
        return channel;
    }
    return &ifz_ports[channel - chans][requestType - 1];
}
"""


def patchModem(source):
    # Registration grows to 66 bytes with a 16-character operator name.
    # ngage_isi_load silently truncates indications at the array boundary.
    source = _insert(
        source, "    uint8_t data[64];", "    uint8_t data[sizeof(((NgageIsiReply *)0)->data)];"
    )
    decl = "static NgageIsiReply *replies;"
    source = _insert(source, decl, _NOS_PORTS + decl)
    source = _insert(
        source,
        "        c->obj = obj;",
        """        c->obj = obj;
        memset(ifz_ports[c - chans], 0, sizeof(ifz_ports[0]));""",
    )
    source = _insert(
        source,
        "            c->rx_pending = false;",
        """            c->rx_pending = false;
            ifz_port(c, 1)->rx_pending = false;
            ifz_port(c, 2)->rx_pending = false;""",
    )
    source = _insert(
        source,
        "            c->rx_pending = true;",
        """            if (r1 == 1 || r1 == 2) {
                NgageIsiChan *requestPort = ifz_port(c, r1);
                *requestPort = *c;
                c = requestPort;
            }
            c->rx_pending = true;""",
    )
    source = _insert(
        source,
        "    m->c = c;",
        """    m->c = c;
    if (c != &isa_chan && (req[3] == 0xdb || req[3] == 0xd9)) {
        m->c = ifz_port(c, 2);
    }""",
    )
    source = _insert(
        source,
        "    m->b[9] = r->resp;",
        """    m->b[9] = r->resp;
    if (c != &isa_chan && ifz_dataport && req[3] == 0xd9 && r->more && r->resp >= 0x40) {
        m->c = ifz_dataport;
        m->b[6] = ifz_port_id;
    }""",
    )
    entry = "static void on_send(NgageIsiChan *c, unsigned unit, const uint8_t *b, uint32_t len)\n{"
    source = _insert(source, entry, _MODEM + "\n" + entry + "\n    ifz_send(c, b, len);")
    poll = "uint32_t ngage_isi_isa_take(uint8_t *buf, uint32_t cap)\n{"
    source = _insert(source, poll, poll + "\n    ifz_modem_receive();")
    return _insert(
        source,
        "    uint8_t b[512];\n    uint32_t len = 0, max = 0;",
        "    uint8_t b[2048];\n    uint32_t len = 0;\n    uint32_t max = 0;",
    )


_GATEWAY_ADDRESS = bytes.fromhex("52550a000202")
_MAC = bytes.fromhex("525400123499")
_PHONE_ADDRESS = bytes((10, 0, 2, 15))
_MTU = 480  # 512-byte NOS receive buffer includes the ISI pipe header.


def _sum(data):
    data = bytes(data)
    if len(data) % 2:
        data = data + b"\0"
    value = sum(struct.unpack(f"!{len(data) // 2}H", data))
    while value > 65535:
        value = (value & 65535) + (value >> 16)
    return struct.pack("!H", value ^ 65535)


def _ethernet(ipPacket):
    """Advertise a TCP segment size that the DCT4 receive ring can hold."""
    if len(ipPacket) < 20 or ipPacket[0] >> 4 != 4 or ipPacket[12:16] != _PHONE_ADDRESS:
        return b""
    size = int.from_bytes(ipPacket[2:4], "big")
    offset = (ipPacket[0] & 15) * 4
    if not 20 <= offset <= size <= len(ipPacket):
        return b""
    ipPacket = bytearray(ipPacket[:size])
    if (
        ipPacket[9] == 6
        and offset + 20 <= size
        and ipPacket[offset + 13] & 2
        and not int.from_bytes(ipPacket[6:8], "big") & 0x3FFF
    ):
        index = offset + 20
        end = offset + (ipPacket[offset + 12] >> 4) * 4
        while index < end <= size:
            kind = ipPacket[index]
            if kind == 0:
                break
            if kind == 1:
                index = index + 1
                continue
            if index + 1 == end or not 2 <= ipPacket[index + 1] <= end - index:
                break
            if kind == 2 and ipPacket[index + 1] == 4:
                if int.from_bytes(ipPacket[index + 2 : index + 4], "big") > _MTU - 40:
                    struct.pack_into("!H", ipPacket, index + 2, _MTU - 40)
                    ipPacket[offset + 16 : offset + 18] = b"\0\0"
                    pseudo = ipPacket[12:20] + struct.pack("!HH", 6, size - offset)
                    ipPacket[offset + 16 : offset + 18] = _sum(pseudo + ipPacket[offset:])
                break
            index = index + ipPacket[index + 1]
    return _GATEWAY_ADDRESS + _MAC + b"\x08\x00" + ipPacket


def _receive(frame):
    """Return ARP responses to the gateway and IPv4 fragments to the phone."""
    if len(frame) < 34:
        return
    if frame[12:14] == b"\x08\x06":
        if (
            len(frame) >= 42
            and frame[14:22] == bytes.fromhex("0001080006040001")
            and frame[38:42] == _PHONE_ADDRESS
        ):
            yield (
                True,
                frame[6:12] + _MAC + frame[12:21] + b"\x02" + _MAC + _PHONE_ADDRESS + frame[22:32],
            )
        return
    if frame[12:14] != b"\x08\x00" or frame[14] >> 4 != 4 or frame[30:34] != _PHONE_ADDRESS:
        return
    length = int.from_bytes(frame[16:18], "big")
    header = (frame[14] & 15) * 4
    ipPacket = frame[14 : 14 + length]
    if not 20 <= header <= length or len(ipPacket) != length:
        return
    if length <= _MTU:
        yield False, ipPacket
        return
    flags = int.from_bytes(ipPacket[6:8], "big")
    if flags & 0x4000 or header != 20:
        return
    step = (_MTU - header) // 8 * 8
    for start in range(0, length - header, step):
        data = ipPacket[header + start : header + start + step]
        fragment = bytearray(ipPacket[:header])
        field = (flags & 0x1FFF) + start // 8
        if field > 0x1FFF:
            return
        if flags & 0x2000 or header + start + len(data) < length:
            field = field | 0x2000
        struct.pack_into("!H", fragment, 2, header + len(data))
        struct.pack_into("!H", fragment, 6, field)
        fragment[10:12] = b"\0\0"
        fragment[10:12] = _sum(fragment)
        yield False, fragment + data


class LegacyNetwork:
    """Transport raw IPv4 between a private modem socket and the Studio gateway."""

    def __init__(self, here, model):
        if __package__:
            from .camera_engine import cameraEngine
        else:
            from camera_engine import cameraEngine
        if model not in LEGACY_NETWORK_MODELS:
            raise ValueError("This phone has no virtual GPRS modem.")
        if model in _SSI:
            engine = "qemu-studio-n70"
        else:
            engine = "qemu-system-arm"
        binary = cameraEngine(
            here / "build/qemu-ngage/build" / engine,
            camera=bool(os.environ.get("IFZ_CAMERA_FRAME")),
            tones=bool(os.environ.get("IFZ_MODEM_TONES")),
            network=True,
        )
        if model in _FIRST_EDITION:
            variant = ""
        else:
            variant = "-nhl10"
        if model in _SSI:
            variant = "-" + _SSI[model][0]
        table = here / "src/qemu-ngage" / f"isi-replies{variant}.txt"
        text = modemTable(table.read_text(encoding="utf-8"), model)
        self.temp = tempfile.TemporaryDirectory(prefix="studio-gprs-", dir="/dev/shm")
        self.link = str(Path(self.temp.name) / "link")
        self.previous = {key: os.environ.get(key) for key in ("NGAGE_QEMU", "IFZ_MODEM_LINK")}
        self.stop = threading.Event()
        self.thread = None
        self.sock = self.listener = None
        try:
            path = Path(self.temp.name) / "sim.txt"
            path.write_text(text, encoding="utf-8")
            self.options = ["--isi", str(path)]
            self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
            self.sock.bind(self.link)
            self.sock.setblocking(False)
            self.listener = socket.socket()
            self.listener.bind(("127.0.0.1", 0))
            self.listener.listen(1)
            self.port = self.listener.getsockname()[1]
            os.environ["IFZ_MODEM_LINK"] = self.link
            os.environ["NGAGE_QEMU"] = binary
            self.thread = threading.Thread(target=self._serve, name="legacy-gprs", daemon=True)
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
            conn.sendall(struct.pack("!I", len(frame)) + frame)

        data = bytearray()
        while not self.stop.is_set():
            ready = select.select([conn, self.sock], [], [], 0.1)[0]
            if self.sock in ready:
                ipPacket = self.sock.recv(2048)
                frame = _ethernet(ipPacket)
                if frame:
                    send(frame)
            if conn in ready:
                block = conn.recv(65536)
                if not block:
                    return
                data.extend(block)
                while len(data) >= 4:
                    (size,) = struct.unpack_from("!I", data)
                    if not 14 <= size <= 2048:
                        return
                    if len(data) < size + 4:
                        break
                    frame = bytes(data[4 : 4 + size])
                    del data[: 4 + size]
                    for gateway, payload in _receive(frame):
                        if gateway:
                            send(payload)
                        else:
                            try:
                                self.sock.sendto(payload, self.link + ".ip")
                            except (BlockingIOError, FileNotFoundError, ConnectionRefusedError):
                                pass  # The modem may be busy or have disconnected.

    def close(self):
        self.stop.set()
        if self.thread and self.thread.is_alive():
            self.thread.join(1.5)
        for sock in (self.sock, self.listener):
            if sock is not None:
                sock.close()
        if os.environ.get("IFZ_MODEM_LINK") == self.link:
            for key, value in self.previous.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value
        self.temp.cleanup()
