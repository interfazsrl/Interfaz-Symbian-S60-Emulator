// RM-38 RLcd. The Syborg FB is always scanned out, so a dirty-list
// submission can complete immediately. Scratch storage belongs to the channel.
#include "tablestub.h"
#include "syborg.h"
#include <videodriver.h>

class DLcd3250 : public DTableStubChannel
{
    enum
    {
        scratchPageBytes = 4096,
        defaultMode = 11
    };

public:
    DLcd3250(DTableStubFactory* factory)
        : DTableStubChannel(factory), scratchPage(NULL), displayMode(defaultMode), rotation(0)
    {
    }

    virtual ~DLcd3250()
    {
        if (scratchPage)
        {
            NKern::ThreadEnterCS();
            scratchPage->Close(NULL);
            Epoc::FreePhysicalRam(physicalAddress, scratchPageBytes);
            NKern::ThreadLeaveCS();
        }
    }

    virtual TInt DoCreate(TInt unit, const TDesC8* channelInfo, const TVersion& version)
    {
        TInt result = DTableStubChannel::DoCreate(unit, channelInfo, version);
        if (result)
        {
            return result;
        }
        frameBufferAddress = 0;
        NKern::ThreadEnterCS();
        result = Epoc::AllocPhysicalRam(scratchPageBytes, physicalAddress);
        if (result == KErrNone)
        {
            result = DPlatChunkHw::New(scratchPage, physicalAddress, scratchPageBytes,
                                       EMapAttrUserRw | EMapAttrBufferedC);
            if (result)
            {
                Epoc::FreePhysicalRam(physicalAddress, scratchPageBytes);
            }
        }
        NKern::ThreadLeaveCS();
        if (result)
        {
            return result;
        }
        scratchWords = (volatile TUint32*)scratchPage->LinearAddress();
        memclr((TAny*)scratchWords, scratchPageBytes);
        return KErrNone;
    }

    virtual TInt Request(TInt requestCode, TAny* firstArgument, TAny* secondArgument)
    {
        switch (requestCode)
        {
            case 0x1001:
                return writeBufferAddresses(firstArgument);
            case 0x1002:
                return KErrNone;
            case 0x100c:
                scratchWords[0] = frameBufferAddress;
                return KErrNone;
            case 0x2001:
                if (!isModeSupported(scratchWords[9]))
                {
                    return KErrNotSupported;
                }
                scratchWords[0] = (TUint32)scratchWords + 0x8e0;
                scratchWords[1] = 0;
                scratchWords[2] = defaultMode;
                scratchWords[3] = 0xc80;
                // Keep the original write and read order on the shared page.
                scratchWords[8] = 1;
                for (TInt wordIndex = 7; wordIndex >= 4; wordIndex = wordIndex - 1)
                {
                    scratchWords[wordIndex] = scratchWords[wordIndex + 1];
                }
                return KErrNone;
            case 0x2002:
                return KErrNotSupported;
            case 0x2003:
            case 0x2005:
                scratchWords[0] = displayMode;
                return KErrNone;
            case 0x2004:
                scratchWords[0xf60 / 4] = 0;
                return KErrNone;
            case 0x2006:
                scratchWords[0] = defaultMode;
                return KErrNone;
            case 0x2007:
                scratchWords[1] = isModeSupported(scratchWords[0]);
                return KErrNone;
            case 0x2008:
                if (!isModeSupported(scratchWords[0]))
                {
                    return KErrNotSupported;
                }
                displayMode = scratchWords[0];
                return KErrNone;
            case 0x2009:
                scratchWords[0] = rotation;
                return KErrNone;
            case 0x200a:
                if (scratchWords[0] > 3)
                {
                    return KErrArgument;
                }
                // ScDv writes 208 pixels per row in landscape and 176 in
                // portrait. The virtual LCD rotates that memory layout
                // back onto the portrait panel, including on camera exit.
                rotation = scratchWords[0];
                WriteReg(KHwBaseClcd, 4, (4 - rotation) & 3);
                return KErrNone;
            default:
                return DTableStubChannel::Request(requestCode, firstArgument, secondArgument);
        }
    }

private:
    TInt writeBufferAddresses(TAny* outputAddresses)
    {
        TVideoInfoV01Buf displayInfo;
        TInt result =
            Kern::HalFunction(EHalGroupDisplay, EDisplayHalCurrentModeInfo, &displayInfo, NULL);
        if (result)
        {
            return result;
        }
        frameBufferAddress = displayInfo().iVideoAddress;
        if (!frameBufferAddress)
        {
            return KErrNotReady;
        }
        // ScDv reserves a 32-byte prefix. The page-rounded panel has
        // 1024 spare bytes and the HAL mapping remains page-aligned.
        TUint32 panelBaseAddress = ReadReg(KHwBaseClcd, 1);
        if (panelBaseAddress && (panelBaseAddress & (scratchPageBytes - 1)) == 0)
        {
            WriteReg(KHwBaseClcd, 1, panelBaseAddress + 32);
        }
        TUint32 addresses[2] = {frameBufferAddress, (TUint32)scratchWords};
        return Kern::ThreadRawWrite(&Kern::CurrentThread(), outputAddresses, addresses,
                                    sizeof(addresses));
    }

    static TBool isModeSupported(TUint32 requestedMode)
    {
        return requestedMode == 7 || requestedMode == 10 || requestedMode == defaultMode;
    }

    TPhysAddr physicalAddress;
    DPlatChunkHw* scratchPage;
    TUint32 frameBufferAddress;
    TUint32 displayMode;
    TUint32 rotation;
    volatile TUint32* scratchWords;
};

class DLcd3250Factory : public DTableStubFactory
{
public:
    DLcd3250Factory(const TDesC& name) : DTableStubFactory(name, NULL, 0, ETrue, ETrue)
    {
    }

    virtual TInt Create(DLogicalChannelBase*& channel)
    {
        channel = new DLcd3250(this);
        if (!channel)
        {
            return KErrNoMemory;
        }
        return KErrNone;
    }
};

_LIT(driverName, "Lcd");
DECLARE_STANDARD_LDD()
{
    return new DLcd3250Factory(driverName);
}
