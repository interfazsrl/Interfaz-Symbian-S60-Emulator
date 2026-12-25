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
const TInt KMaxRxMsg = 2048, KMaxHandles = 8;
// REGISTERS
namespace Kern { void Printf(const char*, ...) {} }
static unsigned regs[8192];
static unsigned ModemRead(int key) { return regs[key]; }
static void ModemWrite(int key, unsigned value) {
    regs[key] = value;
    if (key == KMRxPop) regs[KMRxCount] = 0;
}
class DIscPeerChannel;
struct DIscPeerFactory {
    TUint8 iBuf[KMaxRxMsg+4];
    DIscPeerChannel* iChannels[KMaxHandles];
    void Drain(TInt handle = 0);
};
static TInt present = 1;
static const char* config = "004103a90042";
static int BoardConfigInt(const char*, int) { return present; }
static int BoardConfig(const char* key, char* out, int size) {
    assert(!strcmp(key, "iscdriver.operator") && strlen(config) < (unsigned)size);
    strcpy(out, config);
    return (int)strlen(config);
}
static int queued, response, listReceived;
class DIscPeerChannel {
public:
    enum { iChannel = 7, iSlot = 2 };
    DIscPeerFactory* iF;
    TInt Channel() const { return iChannel; }
    void QueueData(const TUint8*, TInt) { assert(false); }
    void Log(const char*, const TUint8*, TInt) {}
    void Queue(const TUint8* msg, TInt n) {
        if (msg[3] == 10) { response = msg[9]; return; }
        if (msg[10] == 1) {
            assert(n == 100 && msg[4] == 94 && msg[6] == 7 && msg[8] == 55);
            assert(msg[9] == 0x22 && msg[11] == 1);
            for (int i = 12; i < n; ++i) assert(!msg[i]);
            ++listReceived;
            return;
        }
        ++queued;
        assert(n == 48 && msg[6] == 7 && msg[8] == 42 && msg[9] == 0x22);
        assert(!memcmp(msg + 10, "\x2c\x01\x00\x41\x03\xa9\x00\x42", 8));
        for (int i = 18; i < n; ++i) assert(!msg[i]);
    }
    void Forward(TInt, const TUint8*, TInt);
    void HandleSend(const TUint8*, TInt);
};
"""

_TEST = r"""
int main() {
    DIscPeerChannel c;
    DIscPeerFactory factory;
    c.iF = &factory;
    factory.iChannels[c.iSlot] = &c;
    TUint8 req[12] = {0,0,0,9,6,0,0,0,42,0x21,0x2c};
    c.HandleSend(req, 12);
    TUint8 list[12] = {0,0,0,9,6,0,0,0,55,0x21,1};
    c.HandleSend(list, 12);
    assert(listReceived == 1);
    c.HandleSend(req, 10);
    assert(regs[KMTxLen] == 10);
    TUint8 m[80] = {0,0x6c,0,10,38,0,7,0,42,1,0,2,0,8,0,2};
    TUint8 gsm[24] = {9,24,1,2,3,4,5,6,0x21,0xf3,0x54,0,0,1,1,1};
    memcpy(m+20, gsm, 24);
    TUint8 nitz[96];
    int len = 44;
    present = 0;
    c.HandleSend(req, 12);
    assert(queued == 1 && regs[KMTxLen] == 12);
    c.HandleSend(list, 12);
    assert(listReceived == 1);
    assert(IfzRegistration(m,len,nitz) == 0 && len == 44);
    req[3] = 10; req[9] = 0xe0;
    c.HandleSend(req, 12);
    assert(regs[KMTxLen] == 12 && (regs[KMTxBuf+8] & 0xff00) == 0xe000);
    present = 1;
    regs[KMRxCount] = 1; regs[KMRxKind] = KMDeliver;
    regs[KMRxChannel] = (c.iSlot << 8) | c.iChannel; regs[KMRxLen] = len;
    for (int i = 0; i < len; i+=4) memcpy(&regs[KMRxBuf+i], m + i, 4);
    c.HandleSend(req, 12);
    assert(regs[KMTxLen] == 10 && regs[KMTxBuf+8] == 42 && response == 0xe1);
    regs[KMRxCount] = 1;
    factory.Drain();
    assert(response == 1);
    assert(IfzRegistration(m,len,nitz) == 0 && len == 52);
    assert(m[4] == 46 && m[8] == 42 && m[13] == 16 && m[16] == 1 && m[19] == 3);
    assert(!memcmp(m+20, "\x00\x41\x03\xa9\x00\x42\x00\x00", 8));
    assert(!memcmp(m+28, gsm, 24));
    TUint8 ind[80] = {0,0x6c,0,10,38,0,7,0,0,2,0,2,0,8,0,2};
    memcpy(ind+20, gsm, 24);
    len = 44;
    assert(IfzRegistration(ind,len,nitz) == 12 && len == 52);
    assert(!memcmp(nitz, "\x00\x6c\x00\x0a\x06\x00\x07\x00\x00\x1e\x64\x46", 12));
    assert(!memcmp(ind+28, gsm, 24));
    TUint8 rssi[16] = {0,0x6c,0,10,10,0,7,0,4,0x0c,0,1,4,4,0,0};
    TUint8 ons[62] = {0,0x6c,0,9,56,0,7,0,3,0x34,0x3e,1};
    for (present = 0; present < 2; ++present) {
        for (int on = 0; on < 2; ++on) {
            TUint8 rf[12] = {0,0x6c,0,0x15,6,0,7,0,7,0x79,0,(TUint8)on};
            len = sizeof(rf);
            assert(!IfzRegistration(rf,len,nitz));
            assert(len == 12 && rf[10] == present * on && rf[11] == on);
            rf[10] = 2;
            assert(!IfzRegistration(rf,len,nitz) && rf[10] == 2);
            rf[10] = 0;
            rf[9] = 0x65;
            assert(!IfzRegistration(rf,len,nitz) && !rf[10]);
        }
        len = sizeof(rssi);
        assert(!IfzRegistration(rssi,len,nitz));
        assert(rssi[14] == present * 100 && rssi[15] == present * 70);
        len = sizeof(ons);
        assert(!IfzRegistration(ons,len,nitz));
        if (present)
            assert(!memcmp(ons+12, "\x00\x41\x03\xa9\x00\x42", 6));
        for (int i = 12 + present * 6; i < len; ++i) assert(!ons[i]);
    }
    present = 1;
    m[3] = 0xc8; m[4] = 34; m[13] = 4;
    memcpy(m+16, gsm, 24);
    len = 40;
    assert(IfzRegistration(m,len,nitz) == 48 && len == 40);
    assert(nitz[4] == 42 && nitz[8] == 0 && nitz[9] == 0x43 && nitz[15] == 2);
    assert(!memcmp(nitz+10, gsm+8, 3) && !memcmp(m+16, gsm, 24));
    assert(!memcmp(nitz+16, "\x48\x10\x09\x00\x43\x07\x90\x00\x41\x03\xa9\x00\x42", 13));
    assert(nitz[32] == 0x49 && nitz[36] == 0x45 && !memcmp(nitz+39, nitz+23, 6));
    config = "004100420043004400450046004700480049004a004b004c004d004e004f0050";
    assert(IfzRegistration(m,len,nitz) == 96 && nitz[94] == 'P' && nitz[95] == 0);
    config = "abcd123";
    assert(!IfzRegistration(m,len,nitz));
    return 0;
}
"""
