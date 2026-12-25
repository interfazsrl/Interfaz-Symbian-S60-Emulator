"""Operator names for the virtual SIM and the two BB5 network protocols."""

import os
import unicodedata

_MODEMS = ("iscdriver", "nokiaiscdriver", "isaaccessldd")


def modem(profile):
    return next(
        (
            driverEntry["name"]
            for driverEntry in profile.get("standins", ())
            if driverEntry["name"] in _MODEMS
        ),
        None,
    )


def configure(staged, profile):
    """Set boot-only SIM fields. Keep delimiters and non-ASCII out of the board options."""
    raw = unicodedata.normalize("NFC", os.environ.get("IFZ_OPERATOR", ""))
    printableCharacters = []
    for character in raw:
        if character.isprintable() and ord(character) <= 0xFFFF:
            printableCharacters.append(character)
        else:
            printableCharacters.append(" ")
    clean = "".join(printableCharacters)
    name = clean.strip()[:16].rstrip() or "Interfaz NET"
    overrides = staged.setdefault("overrides", {})
    # The UICC EF_SPN in the board's modem accepts single-byte GSM characters.
    # The network and PN_SIM messages below carry the full UCS-2 name.
    plain = "".join(
        character
        for character in unicodedata.normalize("NFKD", name)
        if not unicodedata.combining(character)
    )
    providerCharacters = []
    for character in plain[:16]:
        if character.isascii() and (character.isalnum() or character in " !#%&'()*+-./:<>?"):
            providerCharacters.append(character)
        else:
            providerCharacters.append("?")
    spn = "".join(providerCharacters)
    overrides.setdefault("sim", {})["spn"] = spn or "Interfaz NET"
    driver = modem(profile)
    if driver:
        drivers = overrides.setdefault("standins", [])
        target = next(
            (driverEntry for driverEntry in drivers if driverEntry["name"] == driver), None
        )
        if target is None:
            target = {"name": driver}
            drivers.append(target)
        target.setdefault("config", {})["operator"] = name.encode("utf-16-be").hex()


# The modem config's unsolicited indications are capped at 24 bytes. Use the
# actual registration on each channel so the PLMN, transaction and radio
# capabilities stay in sync with the virtual modem, including after a reconnect.
_HELPERS = r"""
#include "boardconfig.h"

static TInt IfzOperator(TUint8* operatorName)
{
    char hexDigits[66];
    if (!BoardConfigInt("sim.present", 0)) {
        return 0;
    }
    TInt hexLength = BoardConfig("IFZ_DRIVER.operator", hexDigits, sizeof(hexDigits));
    if (hexLength <= 0 || hexLength > 64 || hexLength % 4) {
        return 0;
    }
    for (TInt digitIndex = 0; digitIndex < hexLength; digitIndex = digitIndex + 1) {
        TInt digit = hexDigits[digitIndex];
        if (digit >= '0' && digit <= '9') {
            digit = digit - '0';
        } else if (digit >= 'a' && digit <= 'f') {
            digit = digit - ('a' - 10);
        } else {
            return 0;
        }
        if (digitIndex & 1) {
            operatorName[digitIndex / 2] = operatorName[digitIndex / 2] | digit;
        } else {
            operatorName[digitIndex / 2] = (TUint8)(digit << 4);
        }
    }
    return hexLength / 2;
}

static TInt IfzRegistration(TUint8* message, TInt& messageLength, TUint8* indication)
{
    // The older TSY caches the operator string separately from the service
    // provider. Its SIM 33/3e response reserves 50 bytes for that string.
    if (messageLength == 62 && message[3] == 9 && message[9] == 0x34 && message[10] == 0x3e &&
        message[11] == 1) {
        TUint8 operatorName[32];
        const TInt size = IfzOperator(operatorName);
        if (size) {
            memcpy(message + 12, operatorName, size);
            memset(message + 12 + size, 0, 50 - size);
        }
        return 0;
    }
    // MTC_RF_STATUS_QUERY_RESP. BB5 telephony reads the current RF state
    // from byte 10. The modem reports it in byte 11, leaving the first
    // byte zero even in General mode. A zero there makes ETel reject
    // GetCurrentNetwork with location, which idle uses for the operator.
    if (messageLength == 12 && message[3] == 0x15 && message[9] == 0x79 && !message[10] &&
        message[11] == 1 && BoardConfigInt("sim.present", 0)) {
        message[10] = message[11];
        return 0;
    }
    // NET_RSSI_CURRENT, as signal percentage and magnitude in dBm.
    const TUint8 signalPercentage = 100;
    const TUint8 signalMagnitude = 70;
    if (messageLength == 16 && message[3] == 0x0a && message[9] == 0x0c && !message[10] &&
        message[11] == 1 && message[12] == 4 && message[13] == 4 &&
        BoardConfigInt("sim.present", 0)) {
        message[14] = signalPercentage;
        message[15] = signalMagnitude;
        return 0;
    }
    // PN_NETWORK uses an 8-byte NET_REG_INFO_COMMON followed by NET_GSM_REG_INFO.
    // PN_MODEM_NETWORK uses a 4-byte common block and a separate NITZ indication.
    if (messageLength != 40 && messageLength != 44) {
        return 0;
    }
    TInt commonBlockSize = 4;
    if (message[3] == 0x0a) {
        commonBlockSize = 8;
    }
    const TInt gsmOffset = 12 + commonBlockSize;
    if ((message[3] != 0x0a && message[3] != 0xc8) || (message[9] != 1 && message[9] != 2) ||
        messageLength != gsmOffset + 24 || message[10] || message[11] != 2 || message[12] ||
        message[13] != commonBlockSize || message[14] || message[gsmOffset] != 9 ||
        message[gsmOffset + 1] != 24) {
        return 0;
    }
    TUint8 name[32];
    const TInt nameLength = IfzOperator(name);
    if (!nameLength) {
        return 0;
    }
    if (message[3] == 0x0a) {
        // Add one UCS-2 name on GET and IND. Move the entire GSM block,
        // including the packet data flags, within the factory receive buffer.
        const TInt paddedNameSize = (nameLength + 3) & ~3;
        if (message[16] || messageLength + paddedNameSize > KMaxRxMsg) {
            return 0;
        }
        for (TInt byteIndex = messageLength - 1; byteIndex >= gsmOffset; byteIndex = byteIndex - 1) {
            message[byteIndex + paddedNameSize] = message[byteIndex];
        }
        message[13] = message[13] + paddedNameSize;
        message[16] = 1;
        message[18] = 1;
        message[19] = (TUint8)(nameLength / 2);
        memcpy(message + gsmOffset, name, nameLength);
        memset(message + gsmOffset + nameLength, 0, paddedNameSize - nameLength);
        messageLength = messageLength + paddedNameSize;
        message[4] = (TUint8)(messageLength - 6);
        if (message[9] != 2) {
            return 0;
        }
        // NET_RSSI_IND is needed after registration even if the phone made
        // the initial signal-strength request before switching the radio on.
        memcpy(indication, message, 10);
        indication[4] = 6;
        indication[8] = 0;
        indication[9] = 0x1e;
        indication[10] = signalPercentage;
        indication[11] = signalMagnitude;
        return 12;
    }
    if (message[9] != 1) {
        return 0;
    }
    // NET_NITZ_NAME_IND, for the PLMN that just registered. Both network
    // name information elements use the GSM 24.008 UCS-2 coding scheme.
    memcpy(indication, message, 10);
    indication[8] = 0;
    indication[9] = 0x43;
    memcpy(indication + 10, message + gsmOffset + 8, 3);
    indication[13] = 0;
    indication[14] = 0;
    indication[15] = 2;
    const TInt size = (7 + nameLength + 3) & ~3;
    for (TInt blockIndex = 0; blockIndex < 2; blockIndex = blockIndex + 1) {
        TUint8* nameBlock = indication + 16 + blockIndex * size;
        nameBlock[0] = (TUint8)(0x48 + blockIndex);
        nameBlock[1] = (TUint8)size;
        nameBlock[2] = (TUint8)(3 + nameLength);
        nameBlock[3] = 0;
        if (blockIndex == 0) {
            nameBlock[4] = 0x43;
        } else {
            nameBlock[4] = 0x45;
        }
        nameBlock[5] = (TUint8)(1 + nameLength);
        nameBlock[6] = 0x90;
        memcpy(nameBlock + 7, name, nameLength);
        memset(nameBlock + 7 + nameLength, 0, size - 7 - nameLength);
    }
    indication[4] = (TUint8)(16 + 2 * size - 6);
    return 16 + 2 * size;
}
"""

_REG93 = r"""
    // The 9.3 TSY sends E0 instead of 00. The stock E0 table always reports
    // no SIM. Ask the same live modem for this SIM's real PLMN and cell.
    const TBool net93 = aKind == KMSend && aLen >= 10 && aData[3] == 0x0a && aData[9] == 0xe0 &&
                        BoardConfigInt("sim.present", 0);
    TUint8 registrationQuery[10];
    if (net93) {
        memcpy(registrationQuery, aData, sizeof(registrationQuery));
        registrationQuery[4] = sizeof(registrationQuery) - 6;
        registrationQuery[5] = 0;
        registrationQuery[9] = 0;
        aData = registrationQuery;
        aLen = sizeof(registrationQuery);
    }
"""

_SIM = r"""
    if (aLen >= 11 && m[3] == 9 && m[9] == 0x21 && m[10] == 1 && BoardConfigInt("sim.present", 0)) {
        // After reading the name, NOKIATSY asks for the optional service
        // provider display list. An unanswered read stalls the SPN request.
        // Complete the read successfully, with zero additional PLMNs.
        TUint8 list[100] = {0, 0x6c, 0, 9, 94, 0, (TUint8)iChannel, 0, m[8], 0x22, 1, 1};
        Queue(list, sizeof(list));
        return;
    }
    if (aLen >= 11 && m[3] == 9 && m[9] == 0x21 && m[10] == 0x2c) {
        // PN_SIM: 16 UCS-2 characters, terminator and home display flag.
        TUint8 providerNameResponse[48] = {0, 0x6c, 0,    9,    42, 0, (TUint8)iChannel,
                                           0, m[8], 0x22, 0x2c, 1};
        if (IfzOperator(providerNameResponse + 12)) {
            Queue(providerNameResponse, sizeof(providerNameResponse));
            return;
        }
    }
"""

_QUEUE = r"""            {
                TUint8 indication[96]; // 16-byte header and two blocks of at most 40 bytes
                TInt indicationLength = IfzRegistration(m, len, indication);
                if (h == aReg93Handle && len >= 10 && m[3] == 0x0a && m[9] == 1) {
                    m[9] = 0xe1;
                }
                c->Queue(m, len);
                if (indicationLength) {
                    c->Queue(indication, indicationLength);
                }
            }"""


def patchDriver(source, driver):
    """Adapt only the privately built modem peer. The operator is read at boot."""
    forward = "void DIscPeerChannel::Forward(TInt aKind, const TUint8* aData, TInt aLen)\n\t{"
    send = "Forward(KMSend, m, aLen);"
    hooks = {
        # Forward drains synchronous replies under the factory lock. Restrict
        # the E1 conversion to this handle and leave asynchronous messages alone.
        "void Drain();": "void Drain(TInt aReg93Handle = 0);",
        "void DIscPeerFactory::Drain()": "void DIscPeerFactory::Drain(TInt aReg93Handle)",
        "iF->Drain();": """if (net93) {
        iF->Drain(iSlot);
    } else {
        iF->Drain(0);
    }""",
        forward: _HELPERS.replace("IFZ_DRIVER", driver or "") + forward + _REG93,
        send: _SIM + "\t" + send,
        "\t\t\tc->Queue(m, len);": _QUEUE,
    }
    if driver not in _MODEMS or any(source.count(hook) != 1 for hook in hooks):
        raise ValueError("This engine has an incompatible operator interface.")
    for hook, replacement in hooks.items():
        source = source.replace(hook, replacement)
    return source
