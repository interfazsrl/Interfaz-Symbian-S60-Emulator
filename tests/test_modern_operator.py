"""Cold-boot operator settings and synthetic BB5 modem frames, without firmware."""

import os
import shutil
import subprocess
import tomllib
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from guest import access_point, modern_operator, studio_net
from vendor.qembian.tools import device, instance

ROOT = Path(__file__).resolve().parents[1]
ENGINE = ROOT / "vendor/qembian"
DRIVER = ENGINE / "src/standins/_shared/iscpeer.inl"


class OperatorTests(TestCase):
    def testAllModernProfilesRoundTripTheLongestName(self):
        boards = (
            "3250-rm38",
            "5800-rm356",
            "808-rm807",
            "e71-rm346",
            "e72-rm530",
            "n73-rm132",
            "n93-rm55",
            "n95-rm159",
            "n95-8gb-rm320",
        )
        name = "Ș;=,NET 12345678"
        for board in boards:
            model = "nokia-" + board
            with self.subTest(model=model), patch.dict(os.environ, IFZ_OPERATOR=name + "overflow"):
                if (ROOT / "guest" / model / "model.toml").exists():
                    with patch.object(device, "MODELS", str(ROOT / "guest")):
                        profile = device._load_model(model, [])
                else:
                    profile = device._load_model(model, [])
                original = deepcopy(profile)
                driver = modern_operator.modem(profile)
                self.assertIsNotNone(driver)
                phone = {
                    "overrides": {
                        "sim": {"present": True, "ip": "10.0.2.15", "dns": "10.0.2.3", "mtu": 1400}
                    }
                }
                studio_net._simReady(phone, profile)
                self.assertEqual(profile, original)
                lines = []
                instance._table("overrides", phone["overrides"], lines)
                saved = tomllib.loads("\n".join(lines))
                self.assertEqual(phone, saved)
                self.assertEqual(device.override_problems(saved["overrides"]), [])
                cfg = device.board_config(device._merge(profile, saved["overrides"]))
                self.assertLess(len(cfg.encode("ascii")), 1024)
                fields = dict(setting.split("=", 1) for setting in cfg.split(";"))
                self.assertEqual(fields["sim.spn"], "S???NET 12345678")
                self.assertEqual(
                    bytes.fromhex(fields[driver + ".operator"]).decode("utf-16-be"), name
                )

    def testReplacingTheNamePreservesOtherOverridesAndNeverDuplicatesTheModem(self):
        settings = {"name": "iscdriver", "config": {"key": 1}}
        phone = {"overrides": {"standins": [settings]}}
        for value, expected in (("  \n", "Interfaz NET"), ("A\u030a\nB", "Å B")):
            with patch.dict(os.environ, IFZ_OPERATOR=value):
                modern_operator.configure(phone, phone["overrides"])
                self.assertEqual(len(phone["overrides"]["standins"]), 1)
                self.assertEqual(
                    settings["config"], {"key": 1, "operator": expected.encode("utf-16-be").hex()}
                )

    def testBuildUsesNativePacketControlsOnIsaAndOldControlsOnIsc(self):
        with TemporaryDirectory() as temporaryPath:
            root = Path(temporaryPath)
            source = root / DRIVER.relative_to(ENGINE)
            source.parent.mkdir(parents=True)
            shutil.copyfile(DRIVER, source)
            (root / "gen").mkdir()
            for name in ("iscdriver", "nokiaiscdriver", "isaaccessldd"):
                stage = root / name
                stage.mkdir()
                if name == "iscdriver":
                    systemVersion = "9.1"
                else:
                    systemVersion = "9.3"
                profile = {
                    "standins": [{"name": name}],
                    "kernel": {"baseport": "syborg"},
                    "platform": {"os_version": systemVersion},
                    "_model": "example",
                }

                def ignoreModemCommand(*args):
                    return None

                access_point._buildModem(stage, root, profile, root, ignoreModemCommand)
                built = (stage / source.name).read_text(encoding="UTF-8")
                self.assertIn(name + ".operator", built)
                self.assertEqual("case 6: // RIscApi::DataReceive" in built, name != "isaaccessldd")
                self.assertEqual("q.iLen = 52;" in built, name == "iscdriver")
            self.assertEqual(source.read_bytes(), DRIVER.read_bytes())
        with self.assertRaises(ValueError):
            modern_operator.patchDriver("unsupported", "iscdriver")

    def testNativePacketLayouts(self):
        compiler = shutil.which("c++") or shutil.which("cl")
        if not compiler:
            self.skipTest("A C++ compiler is needed for the packet test.")
        source = modern_operator.patchDriver(DRIVER.read_text(encoding="utf-8"), "iscdriver")
        helpers = source[
            source.index('#include "boardconfig.h"') : source.index("void DIscPeerFactory::Isr(")
        ]
        registers = source[
            source.index("enum { KMTxChannel") : source.index("const TInt KDataQueue")
        ]
        with TemporaryDirectory() as temporaryPath:
            folder = Path(temporaryPath)
            (folder / "boardconfig.h").write_text("")
            (folder / "test.cpp").write_text(
                _STUB.replace("// REGISTERS", registers) + helpers + _TEST
            )
            if Path(compiler).stem == "cl":
                commandArguments = [compiler, "/nologo", "/Fetest.exe", "test.cpp"]
            else:
                commandArguments = [compiler, "-std=c++98", "test.cpp", "-o", "test.exe"]
            subprocess.run(commandArguments, check=True, cwd=folder)
            subprocess.run([folder / "test.exe"], check=True, cwd=folder)


_STUB = r"""
#include <assert.h>
#include <string.h>

typedef int TInt;
typedef bool TBool;
typedef unsigned char TUint8;
typedef unsigned int TUint32;

const TInt KMaxRxMsg = 2048;
const TInt KMaxHandles = 8;

// REGISTERS

namespace Kern
{
void Printf(const char*, ...)
{
}
} // namespace Kern

static unsigned modemRegisters[8192];

static unsigned ModemRead(int key)
{
    return modemRegisters[key];
}

static void ModemWrite(int key, unsigned value)
{
    modemRegisters[key] = value;
    if (key == KMRxPop)
    {
        modemRegisters[KMRxCount] = 0;
    }
}

class DIscPeerChannel;
struct DIscPeerFactory
{
    TUint8 iBuf[KMaxRxMsg + 4];
    DIscPeerChannel* iChannels[KMaxHandles];
    void Drain(TInt handle = 0);
};

static TInt simPresent = 1;
static const char* operatorNameHex = "004103a90042";

static int BoardConfigInt(const char*, int)
{
    return simPresent;
}

static int BoardConfig(const char* key, char* destination, int capacity)
{
    assert(!strcmp(key, "iscdriver.operator") && strlen(operatorNameHex) < (unsigned)capacity);
    strcpy(destination, operatorNameHex);
    return (int)strlen(operatorNameHex);
}

static int providerNameCount;
static int responseCode;
static int providerListCount;

class DIscPeerChannel
{
public:
    enum
    {
        iChannel = 7,
        iSlot = 2
    };
    DIscPeerFactory* iF;

    TInt Channel() const
    {
        return iChannel;
    }

    void QueueData(const TUint8*, TInt)
    {
        assert(false);
    }

    void Log(const char*, const TUint8*, TInt)
    {
    }

    void Queue(const TUint8* message, TInt messageLength)
    {
        if (message[3] == 10)
        {
            responseCode = message[9];
            return;
        }
        if (message[10] == 1)
        {
            assert(messageLength == 100 && message[4] == 94 && message[6] == 7 && message[8] == 55);
            assert(message[9] == 0x22 && message[11] == 1);
            for (int byteOffset = 12; byteOffset < messageLength; byteOffset = byteOffset + 1)
            {
                assert(!message[byteOffset]);
            }
            providerListCount = providerListCount + 1;
            return;
        }
        providerNameCount = providerNameCount + 1;
        assert(messageLength == 48 && message[6] == 7 && message[8] == 42 && message[9] == 0x22);
        assert(!memcmp(message + 10, "\x2c\x01\x00\x41\x03\xa9\x00\x42", 8));
        for (int byteOffset = 18; byteOffset < messageLength; byteOffset = byteOffset + 1)
        {
            assert(!message[byteOffset]);
        }
    }

    void Forward(TInt, const TUint8*, TInt);
    void HandleSend(const TUint8*, TInt);
};
"""

_TEST = r"""
int main()
{
    DIscPeerChannel channel;
    DIscPeerFactory factory;
    channel.iF = &factory;
    factory.iChannels[channel.iSlot] = &channel;

    TUint8 request[12] = {0, 0, 0, 9, 6, 0, 0, 0, 42, 0x21, 0x2c};
    channel.HandleSend(request, 12);
    TUint8 providerListRequest[12] = {0, 0, 0, 9, 6, 0, 0, 0, 55, 0x21, 1};
    channel.HandleSend(providerListRequest, 12);
    assert(providerListCount == 1);
    channel.HandleSend(request, 10);
    assert(modemRegisters[KMTxLen] == 10);

    TUint8 registrationReply[80] = {0, 0x6c, 0, 10, 38, 0, 7, 0, 42, 1, 0, 2, 0, 8, 0, 2};
    TUint8 gsmBlock[24] = {9, 24, 1, 2, 3, 4, 5, 6, 0x21, 0xf3, 0x54, 0, 0, 1, 1, 1};
    memcpy(registrationReply + 20, gsmBlock, 24);
    TUint8 networkIndication[96];
    int messageLength = 44;

    simPresent = 0;
    channel.HandleSend(request, 12);
    assert(providerNameCount == 1 && modemRegisters[KMTxLen] == 12);
    channel.HandleSend(providerListRequest, 12);
    assert(providerListCount == 1);
    assert(IfzRegistration(registrationReply, messageLength, networkIndication) == 0 &&
           messageLength == 44);
    request[3] = 10;
    request[9] = 0xe0;
    channel.HandleSend(request, 12);
    assert(modemRegisters[KMTxLen] == 12 && (modemRegisters[KMTxBuf + 8] & 0xff00) == 0xe000);

    simPresent = 1;
    modemRegisters[KMRxCount] = 1;
    modemRegisters[KMRxKind] = KMDeliver;
    modemRegisters[KMRxChannel] = (channel.iSlot << 8) | channel.iChannel;
    modemRegisters[KMRxLen] = messageLength;
    for (int byteOffset = 0; byteOffset < messageLength; byteOffset = byteOffset + 4)
    {
        memcpy(&modemRegisters[KMRxBuf + byteOffset], registrationReply + byteOffset, 4);
    }
    channel.HandleSend(request, 12);
    assert(modemRegisters[KMTxLen] == 10 && modemRegisters[KMTxBuf + 8] == 42 &&
           responseCode == 0xe1);
    modemRegisters[KMRxCount] = 1;
    factory.Drain();
    assert(responseCode == 1);
    assert(IfzRegistration(registrationReply, messageLength, networkIndication) == 0 &&
           messageLength == 52);
    assert(registrationReply[4] == 46 && registrationReply[8] == 42 &&
           registrationReply[13] == 16 && registrationReply[16] == 1 && registrationReply[19] == 3);
    assert(!memcmp(registrationReply + 20, "\x00\x41\x03\xa9\x00\x42\x00\x00", 8));
    assert(!memcmp(registrationReply + 28, gsmBlock, 24));

    TUint8 registrationIndication[80] = {0, 0x6c, 0, 10, 38, 0, 7, 0, 0, 2, 0, 2, 0, 8, 0, 2};
    memcpy(registrationIndication + 20, gsmBlock, 24);
    messageLength = 44;
    assert(IfzRegistration(registrationIndication, messageLength, networkIndication) == 12 &&
           messageLength == 52);
    assert(!memcmp(networkIndication, "\x00\x6c\x00\x0a\x06\x00\x07\x00\x00\x1e\x64\x46", 12));
    assert(!memcmp(registrationIndication + 28, gsmBlock, 24));

    TUint8 signalStrengthReply[16] = {0, 0x6c, 0, 10, 10, 0, 7, 0, 4, 0x0c, 0, 1, 4, 4, 0, 0};
    TUint8 operatorNameReply[62] = {0, 0x6c, 0, 9, 56, 0, 7, 0, 3, 0x34, 0x3e, 1};
    for (simPresent = 0; simPresent < 2; simPresent = simPresent + 1)
    {
        for (int radioEnabled = 0; radioEnabled < 2; radioEnabled = radioEnabled + 1)
        {
            TUint8 radioStatusReply[12] = {0, 0x6c, 0, 0x15, 6, 0,
                                           7, 0,    7, 0x79, 0, (TUint8)radioEnabled};
            messageLength = sizeof(radioStatusReply);
            assert(!IfzRegistration(radioStatusReply, messageLength, networkIndication));
            assert(messageLength == 12 && radioStatusReply[10] == simPresent * radioEnabled &&
                   radioStatusReply[11] == radioEnabled);
            radioStatusReply[10] = 2;
            assert(!IfzRegistration(radioStatusReply, messageLength, networkIndication) &&
                   radioStatusReply[10] == 2);
            radioStatusReply[10] = 0;
            radioStatusReply[9] = 0x65;
            assert(!IfzRegistration(radioStatusReply, messageLength, networkIndication) &&
                   !radioStatusReply[10]);
        }
        messageLength = sizeof(signalStrengthReply);
        assert(!IfzRegistration(signalStrengthReply, messageLength, networkIndication));
        assert(signalStrengthReply[14] == simPresent * 100 &&
               signalStrengthReply[15] == simPresent * 70);
        messageLength = sizeof(operatorNameReply);
        assert(!IfzRegistration(operatorNameReply, messageLength, networkIndication));
        if (simPresent)
        {
            assert(!memcmp(operatorNameReply + 12, "\x00\x41\x03\xa9\x00\x42", 6));
        }
        for (int byteOffset = 12 + simPresent * 6; byteOffset < messageLength;
             byteOffset = byteOffset + 1)
        {
            assert(!operatorNameReply[byteOffset]);
        }
    }

    simPresent = 1;
    registrationReply[3] = 0xc8;
    registrationReply[4] = 34;
    registrationReply[13] = 4;
    memcpy(registrationReply + 16, gsmBlock, 24);
    messageLength = 40;
    assert(IfzRegistration(registrationReply, messageLength, networkIndication) == 48 &&
           messageLength == 40);
    assert(networkIndication[4] == 42 && networkIndication[8] == 0 &&
           networkIndication[9] == 0x43 && networkIndication[15] == 2);
    assert(!memcmp(networkIndication + 10, gsmBlock + 8, 3) &&
           !memcmp(registrationReply + 16, gsmBlock, 24));
    assert(!memcmp(networkIndication + 16, "\x48\x10\x09\x00\x43\x07\x90\x00\x41\x03\xa9\x00\x42",
                   13));
    assert(networkIndication[32] == 0x49 && networkIndication[36] == 0x45 &&
           !memcmp(networkIndication + 39, networkIndication + 23, 6));

    operatorNameHex = "004100420043004400450046004700480049004a004b004c004d004e004f0050";
    assert(IfzRegistration(registrationReply, messageLength, networkIndication) == 96 &&
           networkIndication[94] == 'P' && networkIndication[95] == 0);
    operatorNameHex = "abcd123";
    assert(!IfzRegistration(registrationReply, messageLength, networkIndication));
    return 0;
}
"""
