#ifndef IFZ_VIDEO93_CLIP_H
#define IFZ_VIDEO93_CLIP_H

#include <e32base.h>
#include <f32file.h>

// One silent ISO media video track. Each 640x480 JPEG is a sync sample.
// Use a single contiguous chunk so the index costs just 8 RAM bytes/frame.
class CVideo93Clip : public CBase
{
public:
    static CVideo93Clip* NewL(const TDesC& requestedPath, TInt maximumBytes)
    {
        if (!requestedPath.Length() || requestedPath.Length() > KMaxFileName)
        {
            User::Leave(KErrBadName);
        }
        CVideo93Clip* clip = new (ELeave) CVideo93Clip;
        clip->iPath.Copy(requestedPath);
        if (maximumBytes > 0)
        {
            clip->iMaximumBytes = maximumBytes;
        }
        else
        {
            clip->iMaximumBytes = KMaxTInt;
        }
        return clip;
    }

    ~CVideo93Clip()
    {
        // Only a file opened exclusively and verified empty can reach this path.
        if (iFilePending)
        {
            iFile.SetSize(0);
        }
        iFile.Close();
        if (iFilePending && iCreatedFile)
        {
            iFileServer.Delete(iPath);
        }
        // Symbian 9.1 predates RFs::Close. Use the original session API.
        iFileServer.RSessionBase::Close();
        iSamples.Close();
    }

    void AppendL(const TDesC8& jpeg, TUint32 elapsedMilliseconds)
    {
        if (iFinalized || iWriteFailed)
        {
            User::Leave(KErrNotReady);
        }
        const TInt jpegBytes = jpeg.Length();
        if (jpegBytes < 4 || jpeg[0] != 0xff || jpeg[1] != 0xd8 || jpeg[jpegBytes - 2] != 0xff ||
            jpeg[jpegBytes - 1] != 0xd9)
        {
            User::Leave(KErrCorrupt);
        }
        const TInt sampleCount = iSamples.Count();
        const TInt payloadBudget = iMaximumBytes - KMediaDataOffset - KMovieHeaderBytes;

        // Preflight the complete movie, including index growth and the mdat header.
        if (elapsedMilliseconds >= 0x7fffffffU ||
            sampleCount >= payloadBudget / KSampleIndexBytes ||
            jpegBytes > payloadBudget - KSampleIndexBytes * (sampleCount + 1) - iJpegBytes)
        {
            User::Leave(KErrOverflow);
        }
        if (!iFilePending)
        {
            openFileL();
        }
        TSample sample;
        sample.iSizeBytes = jpegBytes;
        sample.iStartMilliseconds = 0;
        if (sampleCount)
        {
            const TUint32 previousStartMilliseconds = iSamples[sampleCount - 1].iStartMilliseconds;
            sample.iStartMilliseconds = elapsedMilliseconds;
            if (sample.iStartMilliseconds <= previousStartMilliseconds)
            {
                sample.iStartMilliseconds = previousStartMilliseconds + 1;
            }
        }
        if (sample.iStartMilliseconds >= 0x7fffffffU)
        {
            User::Leave(KErrOverflow);
        }
        User::LeaveIfError(iSamples.Append(sample));
        TInt fileError = iFile.Write(jpeg);
        if (fileError != KErrNone)
        {
            iSamples.Remove(sampleCount);
            iWriteFailed = ETrue;
            User::Leave(fileError);
        }
        iJpegBytes = iJpegBytes + jpegBytes;
    }

    void FinishL(TUint32 elapsedMilliseconds)
    {
        if (iFinalized)
        {
            return;
        }
        const TInt sampleCount = iSamples.Count();
        if (!sampleCount)
        {
            User::Leave(KErrNotReady);
        }
        iWriteFailed = ETrue;
        const TUint32 lastStartMilliseconds = iSamples[sampleCount - 1].iStartMilliseconds;
        TUint32 durationMilliseconds = elapsedMilliseconds;
        if (durationMilliseconds <= lastStartMilliseconds)
        {
            durationMilliseconds = lastStartMilliseconds + 1;
        }
        TInt filePosition = KMediaDataOffset + iJpegBytes;
        User::LeaveIfError(iFile.Seek(ESeekStart, filePosition));
        iHeaderBuffer.Zero();
        writeMovieL(durationMilliseconds);
        flushHeadersL();
        User::LeaveIfError(iFile.SetSize(KMediaDataOffset + iJpegBytes + KMovieHeaderBytes +
                                         KSampleIndexBytes * sampleCount));
        filePosition = KMediaDataOffset - KBoxHeaderBytes;
        User::LeaveIfError(iFile.Seek(ESeekStart, filePosition));
        writeBoxHeaderL(iJpegBytes + KBoxHeaderBytes, "mdat");
        flushHeadersL();
        User::LeaveIfError(iFile.Flush());
        iFilePending = EFalse;
        iFinalized = ETrue;
        iFile.Close();
    }

private:
    // ftyp + mdat header, then the fixed part of moov (stts and stsz add 12/sample).
    enum
    {
        KMediaDataOffset = 32,
        KMovieHeaderBytes = 547,
        KSampleIndexBytes = 12,
        KBoxHeaderBytes = 8,
        KFrameWidth = 640,
        KFrameHeight = 480,
        KMillisecondsPerSecond = 1000
    };

    struct TSample
    {
        TUint32 iStartMilliseconds;
        TInt iSizeBytes;
    };

    void openFileL()
    {
        User::LeaveIfError(iFileServer.Connect());
        const TUint openMode = EFileWrite | EFileShareExclusive;
        TInt fileError = iFile.Open(iFileServer, iPath, openMode);
        if (fileError == KErrNotFound)
        {
            User::LeaveIfError(iFile.Create(iFileServer, iPath, openMode));
            iCreatedFile = ETrue;
        }
        else
        {
            User::LeaveIfError(fileError);
            TInt sizeBytes;
            User::LeaveIfError(iFile.Size(sizeBytes));
            if (sizeBytes)
            {
                User::Leave(KErrAlreadyExists);
            }
        }
        iFilePending = ETrue;
        writeBoxHeaderL(24, "ftyp");
        writeFourCharacterCodeL("isom");
        writeUint32L(512);
        writeFourCharacterCodeL("isom");
        writeFourCharacterCodeL("mp41");
        writeBoxHeaderL(KBoxHeaderBytes, "mdat");
        flushHeadersL();
    }

    void flushHeadersL()
    {
        User::LeaveIfError(iFile.Write(iHeaderBuffer));
        iHeaderBuffer.Zero();
    }

    void writeByteL(TUint value)
    {
        if (iHeaderBuffer.Length() == iHeaderBuffer.MaxLength())
        {
            flushHeadersL();
        }
        iHeaderBuffer.Append(TUint8(value));
    }

    void writeUint16L(TUint value)
    {
        writeByteL(value >> 8);
        writeByteL(value);
    }

    void writeUint32L(TUint32 value)
    {
        writeUint16L(value >> 16);
        writeUint16L(value);
    }

    void writeZeroBytesL(TInt byteCount)
    {
        while (byteCount > 0)
        {
            writeByteL(0);
            byteCount = byteCount - 1;
        }
    }

    void writeFourCharacterCodeL(const char* boxType)
    {
        for (TInt characterIndex = 0; characterIndex < 4; characterIndex = characterIndex + 1)
        {
            writeByteL(boxType[characterIndex]);
        }
    }

    void writeBoxHeaderL(TInt sizeBytes, const char* boxType)
    {
        writeUint32L(sizeBytes);
        writeFourCharacterCodeL(boxType);
    }

    void writeFullBoxHeaderL(TInt sizeBytes, const char* boxType, TUint flags = 0)
    {
        writeBoxHeaderL(sizeBytes, boxType);
        writeUint32L(flags);
    }

    void writeIdentityMatrixL()
    {
        writeUint32L(65536);
        writeZeroBytesL(12);
        writeUint32L(65536);
        writeZeroBytesL(12);
        writeUint32L(0x40000000);
    }

    void writeMovieL(TUint32 durationMilliseconds)
    {
        const TInt sampleCount = iSamples.Count();
        const TInt indexBytes = KSampleIndexBytes * sampleCount;
        writeBoxHeaderL(KMovieHeaderBytes + indexBytes, "moov");
        writeMovieHeaderL(durationMilliseconds);
        writeBoxHeaderL(431 + indexBytes, "trak");
        writeTrackHeaderL(durationMilliseconds);
        writeMediaInfoL(durationMilliseconds, indexBytes);
        writeSampleTableL(durationMilliseconds, sampleCount, indexBytes);
    }

    void writeMovieHeaderL(TUint32 durationMilliseconds)
    {
        writeFullBoxHeaderL(108, "mvhd");
        writeZeroBytesL(8);
        writeUint32L(KMillisecondsPerSecond);
        writeUint32L(durationMilliseconds);
        writeUint32L(65536);
        writeUint16L(256);
        writeZeroBytesL(10);
        writeIdentityMatrixL();
        writeZeroBytesL(24);
        writeUint32L(2);
    }

    void writeTrackHeaderL(TUint32 durationMilliseconds)
    {
        writeFullBoxHeaderL(92, "tkhd", 7);
        writeZeroBytesL(8);
        writeUint32L(1);
        writeUint32L(0);
        writeUint32L(durationMilliseconds);
        writeZeroBytesL(16);
        writeIdentityMatrixL();
        writeUint32L(KFrameWidth << 16);
        writeUint32L(KFrameHeight << 16);
    }

    void writeMediaInfoL(TUint32 durationMilliseconds, TInt indexBytes)
    {
        writeBoxHeaderL(331 + indexBytes, "mdia");
        writeFullBoxHeaderL(32, "mdhd");
        writeZeroBytesL(8);
        writeUint32L(KMillisecondsPerSecond);
        writeUint32L(durationMilliseconds);
        writeUint16L(0x55c4);
        writeUint16L(0);

        writeFullBoxHeaderL(33, "hdlr");
        writeUint32L(0);
        writeFourCharacterCodeL("vide");
        writeZeroBytesL(13);

        writeBoxHeaderL(258 + indexBytes, "minf");
        writeFullBoxHeaderL(20, "vmhd", 1);
        writeZeroBytesL(8);
        writeBoxHeaderL(36, "dinf");
        writeFullBoxHeaderL(28, "dref");
        writeUint32L(1);
        writeFullBoxHeaderL(12, "url ", 1);
    }

    void writeSampleTableL(TUint32 durationMilliseconds, TInt sampleCount, TInt indexBytes)
    {
        writeBoxHeaderL(194 + indexBytes, "stbl");
        writeSampleDescriptionL();
        writeSampleDurationsL(durationMilliseconds, sampleCount);

        // All JPEGs form a single chunk starting immediately after the mdat header.
        writeFullBoxHeaderL(28, "stsc");
        writeUint32L(1);
        writeUint32L(1);
        writeUint32L(sampleCount);
        writeUint32L(1);

        writeFullBoxHeaderL(20 + 4 * sampleCount, "stsz");
        writeUint32L(0);
        writeUint32L(sampleCount);
        for (TInt sampleIndex = 0; sampleIndex < sampleCount; sampleIndex = sampleIndex + 1)
        {
            writeUint32L(iSamples[sampleIndex].iSizeBytes);
        }

        writeFullBoxHeaderL(20, "stco");
        writeUint32L(1);
        writeUint32L(KMediaDataOffset);
    }

    void writeSampleDescriptionL()
    {
        writeFullBoxHeaderL(102, "stsd");
        writeUint32L(1);
        writeBoxHeaderL(86, "jpeg");
        writeZeroBytesL(6);
        writeUint16L(1);
        writeZeroBytesL(16);
        writeUint16L(KFrameWidth);
        writeUint16L(KFrameHeight);
        writeUint32L(72 << 16);
        writeUint32L(72 << 16);
        writeUint32L(0);
        writeUint16L(1);
        writeZeroBytesL(32);
        writeUint16L(24);
        writeUint16L(65535);
    }

    void writeSampleDurationsL(TUint32 durationMilliseconds, TInt sampleCount)
    {
        writeFullBoxHeaderL(16 + 8 * sampleCount, "stts");
        writeUint32L(sampleCount);
        for (TInt sampleIndex = 0; sampleIndex < sampleCount; sampleIndex = sampleIndex + 1)
        {
            TUint32 endMilliseconds = durationMilliseconds;
            if (sampleIndex + 1 < sampleCount)
            {
                endMilliseconds = iSamples[sampleIndex + 1].iStartMilliseconds;
            }
            writeUint32L(1);
            writeUint32L(endMilliseconds - iSamples[sampleIndex].iStartMilliseconds);
        }
    }

    TFileName iPath;
    RFs iFileServer;
    RFile iFile;
    RArray<TSample> iSamples;
    TBuf8<1024> iHeaderBuffer;
    TInt iMaximumBytes;
    TInt iJpegBytes;
    TBool iFilePending;
    TBool iCreatedFile;
    TBool iWriteFailed;
    TBool iFinalized;
};

#endif
