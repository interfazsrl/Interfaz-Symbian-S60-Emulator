// Local camera transport shared with camera93_sensor.py. Symbian 9.1, C++98.
#ifndef IFZ_CAMERA93_SENSOR_H
#define IFZ_CAMERA93_SENSOR_H

#include <e32std.h>

class RCamera93Sensor
{
public:
    enum
    {
        KFrameWidth = 320,
        KFrameHeight = 240,
        KFrameBytes = KFrameWidth * KFrameHeight * 2,
        KMaxJpegBytes = 256 * 1024
    };

    RCamera93Sensor() : iChunkBase(NULL), iLastSequence(0), iLastFrameTick(0)
    {
    }

    TInt open()
    {
        if (iChunkBase)
        {
            return KErrNone;
        }
        const TInt chunkBytes = KPageCount * KPageBytes;
        const TInt error = iChunk.CreateLocal(chunkBytes, chunkBytes);
        if (error != KErrNone)
        {
            return error;
        }
        iChunkBase = iChunk.Base();
        Mem::FillZ(iChunkBase, chunkBytes);
        iLastSequence = 0;

        // A local chunk is virtually contiguous. Its physical pages can be in
        // any order, so identify every page independently before arming it.
        const TUint32 token = User::FastCounter() | 1u;
        const TUint32 owner = RThread().Id().Id() ^ (TUint32)this;
        for (TInt pageIndex = 0; pageIndex < KPageCount; pageIndex = pageIndex + 1)
        {
            TPage& page = pageHeader(pageIndex);
            Mem::Copy(page.iTag, "IFZ.N93.CAMERA.1", sizeof(page.iTag));
            page.iToken = token;
            page.iOwner = owner;
            page.iPageIndex = pageIndex;
            page.iPageCount = KPageCount;
        }
        compilerBarrier();
        pageHeader(0).iOpenToken = token;
        return KErrNone;
    }

    void close()
    {
        if (!iChunkBase)
        {
            return;
        }
        // The host acquires iWriterBusy only by comparing the adjacent pair
        // (iOpenToken, iWriterBusy) atomically against (token, 0). Revoke first.
        TPage& controlPage = pageHeader(0);
        controlPage.iOpenToken = 0;
        compilerBarrier();
        for (TInt attempt = 0; attempt < KCloseAttempts && controlPage.iWriterBusy;
             attempt = attempt + 1)
        {
            User::After(KRetryDelayMicroseconds);
        }
        Mem::FillZ(iChunkBase, KPageCount * KPageBytes);
        iChunkBase = NULL;
        iChunk.Close();
    }

    // Poll on the viewfinder timer, even while the host has no picture.
    // A JPEG is optional and comes from the same exposure as the RGB565 data.
    TBool readFrame(TDes8& pixels, TDes8* jpeg = NULL)
    {
        // The producer can be halfway through replacing a frame at a timer
        // tick. Retry only that race, never a cleared or expired exposure.
        for (TInt attempt = 0;; attempt = attempt + 1)
        {
            TUint32 initialSequence = 0;
            if (iChunkBase)
            {
                initialSequence = pageHeader(0).iSequence;
            }
            if (tryReadFrame(pixels, jpeg))
            {
                return ETrue;
            }
            if (!iChunkBase || attempt >= KMaxReadRetries ||
                (!pageHeader(0).iWriterBusy && pageHeader(0).iSequence == initialSequence))
            {
                return EFalse;
            }
            User::After(KRetryDelayMicroseconds);
        }
    }

private:
    TBool tryReadFrame(TDes8& pixels, TDes8* jpeg)
    {
        pixels.Zero();
        if (jpeg)
        {
            jpeg->Zero();
        }
        if (!iChunkBase || pixels.MaxLength() < KFrameBytes)
        {
            return EFalse;
        }
        TPage& controlPage = pageHeader(0);
        controlPage.iFrameRequests = controlPage.iFrameRequests + 1;
        const TUint32 sequence = controlPage.iSequence;
        if (!sequence || controlPage.iWriterBusy)
        {
            return EFalse;
        }
        const TUint32 currentTick = User::NTickCount();
        if (iLastSequence != sequence)
        {
            iLastSequence = sequence;
            iLastFrameTick = currentTick;
        }
        else if (currentTick - iLastFrameTick >= KMaxFrameAgeTicks)
        {
            return EFalse;
        }
        const TInt jpegBytes = controlPage.iJpegBytes;
        if (jpegBytes <= 0 || jpegBytes > KMaxJpegBytes || (jpeg && jpegBytes > jpeg->MaxLength()))
        {
            return EFalse;
        }
        copyPageData(pixels, 0, KFrameBytes);
        if (jpeg)
        {
            copyPageData(*jpeg, KFrameBytes, jpegBytes);
        }
        compilerBarrier();
        if (!controlPage.iWriterBusy && controlPage.iSequence == sequence)
        {
            return ETrue;
        }
        pixels.Zero();
        if (jpeg)
        {
            jpeg->Zero();
        }
        return EFalse;
    }

    // Syborg ticks every millisecond.
    enum
    {
        KMaxReadRetries = 2,
        KCloseAttempts = 80,
        KRetryDelayMicroseconds = 1000,
        KMaxFrameAgeTicks = 2000
    };

    // Preserve the wire layout shared with camera93_sensor.py.
    enum
    {
        KPageBytes = 4096,
        KPageHeaderBytes = 64,
        KPagePayloadBytes = KPageBytes - KPageHeaderBytes,
        KPageCount = (KFrameBytes + KMaxJpegBytes + KPagePayloadBytes - 1) / KPagePayloadBytes
    };

    struct TPage
    {
        TUint8 iTag[16];
        TUint32 iToken;
        TUint32 iOwner;
        TUint32 iPageIndex;
        TUint32 iPageCount;
        volatile TUint32 iOpenToken;
        volatile TUint32 iWriterBusy;
        volatile TUint32 iFrameRequests;
        volatile TUint32 iSequence;
        volatile TUint32 iJpegBytes;
    };

    static void compilerBarrier()
    {
        __asm__ volatile("" ::: "memory");
    }

    TPage& pageHeader(TInt pageIndex)
    {
        return *reinterpret_cast<TPage*>(iChunkBase + pageIndex * KPageBytes);
    }

    void copyPageData(TDes8& destination, TInt offset, TInt remainingBytes)
    {
        TInt pageIndex = offset / KPagePayloadBytes;
        TInt pageOffset = offset % KPagePayloadBytes;
        while (remainingBytes > 0)
        {
            const TInt bytesToCopy = Min(remainingBytes, KPagePayloadBytes - pageOffset);
            destination.Append(iChunkBase + pageIndex * KPageBytes + KPageHeaderBytes + pageOffset,
                               bytesToCopy);
            remainingBytes = remainingBytes - bytesToCopy;
            pageOffset = 0;
            pageIndex = pageIndex + 1;
        }
    }

    RChunk iChunk;
    TUint8* iChunkBase;
    TUint32 iLastSequence;
    TUint32 iLastFrameTick;
};

#endif
