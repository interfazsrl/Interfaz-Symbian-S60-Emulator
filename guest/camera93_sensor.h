// Local camera transport shared with camera93_sensor.py. Symbian 9.1, C++98.
#ifndef IFZ_CAMERA93_SENSOR_H
#define IFZ_CAMERA93_SENSOR_H

#include <e32std.h>

class RCamera93Sensor
    {
public:
    enum { KWidth = 320, KHeight = 240, KPixels = KWidth * KHeight * 2, KMaxJpeg = 256 * 1024 };

    RCamera93Sensor() : iBase(NULL), iLastSequence(0), iLastTick(0) {}

    TInt Open()
        {
        if (iBase) return KErrNone;
        const TInt bytes = KPageCount * KPage;
        TInt error = iChunk.CreateLocal(bytes, bytes);
        if (error != KErrNone) return error;
        iBase = iChunk.Base();
        Mem::FillZ(iBase, bytes);
        iLastSequence = 0;
        // A local chunk is virtually contiguous. Its physical pages can be in
        // any order, so identify every page independently before arming it.
        const TUint32 token = User::FastCounter() | 1u;
        const TUint32 owner = RThread().Id().Id() ^ (TUint32)this;
        for (TInt i = 0; i < KPageCount; ++i)
            {
            TPage& page = Page(i);
            Mem::Copy(page.iTag, "IFZ.N93.CAMERA.1", sizeof(page.iTag));
            page.iToken = token;
            page.iOwner = owner;
            page.iIndex = i;
            page.iCount = KPageCount;
            }
        Barrier();
        Page(0).iOpen = token;
        return KErrNone;
        }

    void Close()
        {
        if (!iBase) return;
        // The host acquires iBusy only by comparing the adjacent pair
        // (iOpen, iBusy) atomically against (token, 0). Revoke first.
        TPage& ctrl = Page(0);
        ctrl.iOpen = 0;
        Barrier();
        for (TInt i = 0; i < 80 && ctrl.iBusy; ++i) User::After(1000);
        Mem::FillZ(iBase, KPageCount * KPage);
        iBase = NULL;
        iChunk.Close();
        }

    // Poll on the viewfinder timer, even while the host has no picture.
    // A JPEG is optional and comes from the same exposure as the RGB565 data.
    TBool Read(TDes8& aPixels, TDes8* aJpeg = NULL)
        {
        // The producer can be halfway through replacing a frame at a timer
        // tick. Retry only that race, never a cleared or expired exposure.
        for (TInt attempt = 0; ; ++attempt)
            {
            const TUint32 before = iBase ? Page(0).iSeq : 0;
            if (ReadOnce(aPixels, aJpeg)) return ETrue;
            if (!iBase || attempt >= 2 || (!Page(0).iBusy && Page(0).iSeq == before))
                return EFalse;
            User::After(1000);
            }
        }

private:
    TBool ReadOnce(TDes8& aPixels, TDes8* aJpeg)
        {
        aPixels.Zero();
        if (aJpeg) aJpeg->Zero();
        if (!iBase || aPixels.MaxLength() < KPixels) return EFalse;
        TPage& ctrl = Page(0);
        ++ctrl.iDemand;
        const TUint32 seq = ctrl.iSeq;
        if (!seq || ctrl.iBusy) return EFalse;
        const TUint32 now = User::NTickCount();
        if (iLastSequence != seq)
            {
            iLastSequence = seq;
            iLastTick = now;
            }
        else if (now - iLastTick >= 2000) return EFalse; // Syborg ticks every millisecond.
        TInt size = ctrl.iJpegBytes;
        if (size <= 0 || size > KMaxJpeg || (aJpeg && size > aJpeg->MaxLength()))
            return EFalse;
        Copy(aPixels, 0, KPixels);
        if (aJpeg) Copy(*aJpeg, KPixels, size);
        Barrier();
        if (!ctrl.iBusy && ctrl.iSeq == seq) return ETrue;
        aPixels.Zero();
        if (aJpeg) aJpeg->Zero();
        return EFalse;
        }

    enum { KPage = 4096, KHeader = 64, KData = KPage - KHeader,
           KPageCount = (KPixels + KMaxJpeg + KData - 1) / KData };
    struct TPage
        {
        TUint8 iTag[16];
        TUint32 iToken, iOwner, iIndex, iCount;
        volatile TUint32 iOpen, iBusy, iDemand, iSeq, iJpegBytes;
        };
    static void Barrier() { __asm__ volatile ("" ::: "memory"); }
    TPage& Page(TInt aIndex) { return *reinterpret_cast<TPage*>(iBase + aIndex * KPage); }
    void Copy(TDes8& aDest, TInt aOffset, TInt aSize)
        {
        TInt index = aOffset / KData;
        TInt skip = aOffset % KData;
        while (aSize > 0)
            {
            const TInt length = Min(aSize, KData - skip);
            aDest.Append(iBase + index * KPage + KHeader + skip, length);
            aSize -= length;
            skip = 0;
            ++index;
            }
        }
    RChunk iChunk;
    TUint8* iBase;
    TUint32 iLastSequence;
    TUint32 iLastTick;
    };

#endif
