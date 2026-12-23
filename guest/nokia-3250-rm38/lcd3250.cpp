// RM-38 RLcd. The Syborg FB is always scanned out, so a dirty-list
// submission can complete immediately. Scratch storage belongs to the channel.
#include "tablestub.h"
#include "syborg.h"
#include <videodriver.h>

class DLcd3250 : public DTableStubChannel
    {
public:
    DLcd3250(DTableStubFactory* f) : DTableStubChannel(f), page(NULL), mode(11), rotation(0) {}
    virtual ~DLcd3250()
        {
        if (page)
            {
            NKern::ThreadEnterCS();
            page->Close(NULL);
            Epoc::FreePhysicalRam(phys, 4096);
            NKern::ThreadLeaveCS();
            }
        }
    virtual TInt DoCreate(TInt unit, const TDesC8* info, const TVersion& version)
        {
        TInt r = DTableStubChannel::DoCreate(unit, info, version);
        if (r) return r;
        fb = 0;
        NKern::ThreadEnterCS();
        r = Epoc::AllocPhysicalRam(4096, phys);
        if (r == KErrNone)
            {
            r = DPlatChunkHw::New(page, phys, 4096, EMapAttrUserRw | EMapAttrBufferedC);
            if (r) Epoc::FreePhysicalRam(phys, 4096);
            }
        NKern::ThreadLeaveCS();
        if (r) return r;
        s = (volatile TUint32*)page->LinearAddress();
        memclr((TAny*)s, 4096);
        return KErrNone;
        }
    virtual TInt Request(TInt fn, TAny* a1, TAny* a2)
        {
        switch (fn)
            {
            case 0x1001:
                {
                TVideoInfoV01Buf buf;
                TInt r = Kern::HalFunction(EHalGroupDisplay, EDisplayHalCurrentModeInfo, &buf, NULL);
                if (r) return r;
                fb = buf().iVideoAddress;
                if (!fb) return KErrNotReady;
                // ScDv reserves a 32-byte prefix. The page-rounded panel has
                // 1024 spare bytes and the HAL mapping remains page-aligned.
                TUint32 base = ReadReg(KHwBaseClcd, 1);
                if (base && (base & 4095) == 0) WriteReg(KHwBaseClcd, 1, base + 32);
                TUint32 addresses[2] = {fb, (TUint32)s};
                return Kern::ThreadRawWrite(&Kern::CurrentThread(), a1, addresses, sizeof(addresses));
                }
            case 0x1002: return KErrNone;
            case 0x100c: s[0] = fb; return KErrNone;
            case 0x2001:
                if (!Supported(s[9])) return KErrNotSupported;
                s[0] = (TUint32)s + 0x8e0;
                s[1] = 0;
                s[2] = 11;
                s[3] = 0xc80;
                s[4] = s[5] = s[6] = s[7] = s[8] = 1;
                return KErrNone;
            case 0x2002: return KErrNotSupported;
            case 0x2003: case 0x2005: s[0] = mode; return KErrNone;
            case 0x2004: s[0xf60/4] = 0; return KErrNone;
            case 0x2006: s[0] = 11; return KErrNone;
            case 0x2007: s[1] = Supported(s[0]); return KErrNone;
            case 0x2008:
                if (!Supported(s[0])) return KErrNotSupported;
                mode = s[0]; return KErrNone;
            case 0x2009: s[0] = rotation; return KErrNone;
            case 0x200a:
                if (s[0] > 3) return KErrArgument;
                // ScDv writes 208 pixels per row in landscape and 176 in
                // portrait. The virtual LCD rotates that memory layout
                // back onto the portrait panel, including on camera exit.
                rotation = s[0];
                WriteReg(KHwBaseClcd, 4, (4 - rotation) & 3);
                return KErrNone;
            default: return DTableStubChannel::Request(fn, a1, a2);
            }
        }
private:
    static TBool Supported(TUint32 m) { return m == 7 || m == 10 || m == 11; }
    TPhysAddr phys;
    DPlatChunkHw* page;
    TUint32 fb, mode, rotation;
    volatile TUint32* s;
    };

class DLcd3250Factory : public DTableStubFactory
    {
public:
    DLcd3250Factory(const TDesC& name) : DTableStubFactory(name, NULL, 0, ETrue, ETrue) {}
    virtual TInt Create(DLogicalChannelBase*& channel)
        {
        channel = new DLcd3250(this);
        return channel ? KErrNone : KErrNoMemory;
        }
    };

_LIT(KLcdName, "Lcd");
DECLARE_STANDARD_LDD()
    {
    return new DLcd3250Factory(KLcdName);
    }
