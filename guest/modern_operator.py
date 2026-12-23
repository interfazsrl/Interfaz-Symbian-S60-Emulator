"""Operator names for the virtual SIM and the two BB5 network protocols."""
import os
import unicodedata


_MODEMS = ('iscdriver', 'nokiaiscdriver', 'isaaccessldd')


def modem(profile):
    return next((d['name'] for d in profile.get('standins', ()) if d['name'] in _MODEMS), None)


def configure(staged, profile):
    """Set boot-only SIM fields. Keep delimiters and non-ASCII out of the board options."""
    raw = unicodedata.normalize('NFC', os.environ.get('IFZ_OPERATOR', ''))
    clean = ''.join(c if c.isprintable() and ord(c) <= 0xffff else ' ' for c in raw)
    name = clean.strip()[:16].rstrip() or 'Interfaz NET'
    overrides = staged.setdefault('overrides', {})
    # The UICC EF_SPN in the board's modem accepts single-byte GSM characters.
    # The network and PN_SIM messages below carry the full UCS-2 name.
    plain = ''.join(c for c in unicodedata.normalize('NFKD', name) if not unicodedata.combining(c))
    spn = ''.join(c if c.isascii() and (c.isalnum() or c in " !#%&'()*+-./:<>?") else '?'
                  for c in plain[:16])
    overrides.setdefault('sim', {})['spn'] = spn or 'Interfaz NET'
    driver = modem(profile)
    if driver:
        drivers = overrides.setdefault('standins', [])
        target = next((d for d in drivers if d['name'] == driver), None)
        if target is None:
            target = {'name': driver}
            drivers.append(target)
        target.setdefault('config', {})['operator'] = name.encode('utf-16-be').hex()


# The modem config's unsolicited indications are capped at 24 bytes. Use the
# actual registration on each channel so the PLMN, transaction and radio
# capabilities stay in sync with the virtual modem, including after a reconnect.
_HELPERS = r'''
#include "boardconfig.h"

static TInt IfzOperator(TUint8* name)
    {
    char hex[66];
    if (!BoardConfigInt("sim.present", 0))
        return 0;
    TInt n = BoardConfig("IFZ_DRIVER.operator", hex, sizeof(hex));
    if (n <= 0 || n > 64 || n % 4)
        return 0;
    for (TInt i = 0; i < n; ++i)
        {
        TInt digit = hex[i];
        if (digit >= '0' && digit <= '9')
            digit -= '0';
        else if (digit >= 'a' && digit <= 'f')
            digit -= 'a' - 10;
        else
            return 0;
        if (i & 1)
            name[i/2] |= digit;
        else
            name[i/2] = (TUint8)(digit << 4);
        }
    return n / 2;
    }

static TInt IfzRegistration(TUint8* m, TInt& len, TUint8* nitz)
    {
    // The older TSY caches the operator string separately from the service
    // provider. Its SIM 33/3e response reserves 50 bytes for that string.
    if (len == 62 && m[3] == 9 && m[9] == 0x34 && m[10] == 0x3e && m[11] == 1)
        {
        TUint8 ons[32];
        const TInt size = IfzOperator(ons);
        if (size)
            {
            memcpy(m + 12, ons, size);
            memset(m + 12 + size, 0, 50 - size);
            }
        return 0;
        }
    // MTC_RF_STATUS_QUERY_RESP. BB5 telephony reads the current RF state
    // from byte 10. The modem reports it in byte 11, leaving the first
    // byte zero even in General mode. A zero there makes ETel reject
    // GetCurrentNetwork with location, which idle uses for the operator.
    if (len == 12 && m[3] == 0x15 && m[9] == 0x79 && !m[10] && m[11] == 1 &&
        BoardConfigInt("sim.present", 0))
        {
        m[10] = m[11];
        return 0;
        }
    // NET_RSSI_CURRENT, as signal percentage and magnitude in dBm.
    const TUint8 strength = 100, dbm = 70;
    if (len == 16 && m[3] == 0x0a && m[9] == 0x0c && !m[10] && m[11] == 1 &&
        m[12] == 4 && m[13] == 4 && BoardConfigInt("sim.present", 0))
        {
        m[14] = strength;
        m[15] = dbm;
        return 0;
        }
    // PN_NETWORK uses an 8-byte NET_REG_INFO_COMMON followed by NET_GSM_REG_INFO.
    // PN_MODEM_NETWORK uses a 4-byte common block and a separate NITZ indication.
    if (len != 40 && len != 44)
        return 0;
    const TInt common = m[3] == 0x0a ? 8 : 4;
    const TInt gsm = 12 + common;
    if ((m[3] != 0x0a && m[3] != 0xc8) || (m[9] != 1 && m[9] != 2) ||
        len != gsm + 24 || m[10] || m[11] != 2 || m[12] || m[13] != common ||
        m[14] || m[gsm] != 9 || m[gsm+1] != 24)
        return 0;
    TUint8 name[32];
    const TInt n = IfzOperator(name);
    if (!n)
        return 0;
    if (m[3] == 0x0a)
        {
        // Add one UCS-2 name on GET and IND. Move the entire GSM block,
        // including the packet data flags, within the factory receive buffer.
        const TInt extra = (n + 3) & ~3;
        if (m[16] || len + extra > KMaxRxMsg)
            return 0;
        for (TInt i = len - 1; i >= gsm; --i)
            m[i+extra] = m[i];
        m[13] += extra;
        m[16] = 1;
        m[18] = 1;
        m[19] = (TUint8)(n / 2);
        memcpy(m + gsm, name, n);
        memset(m + gsm + n, 0, extra - n);
        len += extra;
        m[4] = (TUint8)(len - 6);
        if (m[9] != 2)
            return 0;
        // NET_RSSI_IND is needed after registration even if the phone made
        // the initial signal-strength request before switching the radio on.
        memcpy(nitz, m, 10);
        nitz[4] = 6;
        nitz[8] = 0;
        nitz[9] = 0x1e;
        nitz[10] = strength;
        nitz[11] = dbm;
        return 12;
        }
    if (m[9] != 1)
        return 0;
    // NET_NITZ_NAME_IND, for the PLMN that just registered. Both network
    // name information elements use the GSM 24.008 UCS-2 coding scheme.
    memcpy(nitz, m, 10);
    nitz[8] = 0;
    nitz[9] = 0x43;
    memcpy(nitz + 10, m + gsm + 8, 3);
    nitz[13] = nitz[14] = 0;
    nitz[15] = 2;
    const TInt size = (7 + n + 3) & ~3;
    for (TInt k = 0; k < 2; ++k)
        {
        TUint8* sb = nitz + 16 + k * size;
        sb[0] = (TUint8)(0x48 + k);
        sb[1] = (TUint8)size;
        sb[2] = (TUint8)(3 + n);
        sb[3] = 0;
        sb[4] = k ? 0x45 : 0x43;
        sb[5] = (TUint8)(1 + n);
        sb[6] = 0x90;
        memcpy(sb + 7, name, n);
        memset(sb + 7 + n, 0, size - 7 - n);
        }
    nitz[4] = (TUint8)(16 + 2 * size - 6);
    return 16 + 2 * size;
    }
'''

_REG93 = r'''
    // The 9.3 TSY sends E0 instead of 00. The stock E0 table always reports
    // no SIM. Ask the same live modem for this SIM's real PLMN and cell.
    const TBool net93 = aKind == KMSend && aLen >= 10 && aData[3] == 0x0a &&
                        aData[9] == 0xe0 && BoardConfigInt("sim.present", 0);
    TUint8 query[10];
    if (net93)
        {
        memcpy(query, aData, sizeof(query));
        query[4] = sizeof(query) - 6;
        query[5] = query[9] = 0;
        aData = query;
        aLen = sizeof(query);
        }
'''

_SIM = r'''
    if (aLen >= 11 && m[3] == 9 && m[9] == 0x21 && m[10] == 1 &&
        BoardConfigInt("sim.present", 0))
        {
        // After reading the name, NOKIATSY asks for the optional service
        // provider display list. An unanswered read stalls the SPN request.
        // Complete the read successfully, with zero additional PLMNs.
        TUint8 list[100] = {0, 0x6c, 0, 9, 94, 0, (TUint8)iChannel, 0, m[8], 0x22, 1, 1};
        Queue(list, sizeof(list));
        return;
        }
    if (aLen >= 11 && m[3] == 9 && m[9] == 0x21 && m[10] == 0x2c)
        {
        // PN_SIM: 16 UCS-2 characters, terminator and home display flag.
        TUint8 spn[48] = {0, 0x6c, 0, 9, 42, 0, (TUint8)iChannel, 0, m[8], 0x22, 0x2c, 1};
        if (IfzOperator(spn + 12))
            {
            Queue(spn, sizeof(spn));
            return;
            }
        }
'''

_QUEUE = r'''            {
            TUint8 nitz[96]; // 16-byte header and two blocks of at most 40 bytes
            TInt n = IfzRegistration(m, len, nitz);
            if (h == aReg93Handle && len >= 10 && m[3] == 0x0a && m[9] == 1)
                m[9] = 0xe1;
            c->Queue(m, len);
            if (n)
                c->Queue(nitz, n);
            }'''


def patch_driver(source, driver):
    """Adapt only the privately built modem peer. The operator is read at boot."""
    forward = 'void DIscPeerChannel::Forward(TInt aKind, const TUint8* aData, TInt aLen)\n\t{'
    send = 'Forward(KMSend, m, aLen);'
    hooks = {
        # Forward drains synchronous replies under the factory lock. Restrict
        # the E1 conversion to this handle and leave asynchronous messages alone.
        'void Drain();': 'void Drain(TInt aReg93Handle = 0);',
        'void DIscPeerFactory::Drain()': 'void DIscPeerFactory::Drain(TInt aReg93Handle)',
        'iF->Drain();': 'iF->Drain(net93 ? iSlot : 0);',
        forward: _HELPERS.replace('IFZ_DRIVER', driver or '') + forward + _REG93,
        send: _SIM + '\t' + send,
        '\t\t\tc->Queue(m, len);': _QUEUE,
    }
    if driver not in _MODEMS or any(source.count(hook) != 1 for hook in hooks):
        raise ValueError('This engine has an incompatible operator interface.')
    for hook, replacement in hooks.items():
        source = source.replace(hook, replacement)
    return source
