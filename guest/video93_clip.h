#ifndef IFZ_VIDEO93_CLIP_H
#define IFZ_VIDEO93_CLIP_H

#include <e32base.h>
#include <f32file.h>

// One silent ISO media video track. Each 640x480 JPEG is a sync sample.
// Use a single contiguous chunk so the index costs just 8 RAM bytes/frame.
class CVideo93Clip : public CBase
    {
public:
    static CVideo93Clip* NewL(const TDesC& requestedPath, TInt maxBytes)
        {
        if (!requestedPath.Length() || requestedPath.Length()>KMaxFileName)
            User::Leave(KErrBadName);
        CVideo93Clip* clip=new(ELeave) CVideo93Clip;
        clip->iPath.Copy(requestedPath);
        clip->iMax=maxBytes>0 ? maxBytes : KMaxTInt;
        return clip;
        }

    ~CVideo93Clip()
        {
        // Only a file opened exclusively and verified empty can reach this path.
        if (iActive) iFile.SetSize(0);
        iFile.Close();
        if (iActive && iCreated) iFs.Delete(iPath);
        // Symbian 9.1 predates RFs::Close. Use the original session API.
        iFs.RSessionBase::Close();
        iFrames.Close();
        }

    void AppendL(const TDesC8& jpeg, TUint32 elapsedMs)
        {
        if (iFinished || iFailed) User::Leave(KErrNotReady);
        const TInt size=jpeg.Length();
        if (size<4 || jpeg[0]!=255 || jpeg[1]!=216 ||
            jpeg[size-2]!=255 || jpeg[size-1]!=217)
            User::Leave(KErrCorrupt);
        const TInt count=iFrames.Count();
        // Preflight the complete movie, including index growth and the mdat header.
        if (elapsedMs>=0x7fffffffU || count>=((iMax-KData-KMovie)/12) ||
            size>iMax-KData-KMovie-12*(count+1)-iBytes)
            User::Leave(KErrOverflow);
        if (!iActive) OpenL();
        TSample sample;
        sample.iSize=size;
        sample.iStart=count ? elapsedMs : 0;
        if (count && sample.iStart<=iFrames[count-1].iStart)
            sample.iStart=iFrames[count-1].iStart+1;
        if (sample.iStart>=0x7fffffffU) User::Leave(KErrOverflow);
        User::LeaveIfError(iFrames.Append(sample));
        TInt err=iFile.Write(jpeg);
        if (err!=KErrNone)
            {
            iFrames.Remove(count);
            iFailed=ETrue;
            User::Leave(err);
            }
        iBytes+=size;
        }

    void FinishL(TUint32 elapsedMs)
        {
        if (iFinished) return;
        const TInt count=iFrames.Count();
        if (!count) User::Leave(KErrNotReady);
        iFailed=ETrue;
        TUint32 last=iFrames[count-1].iStart;
        TUint32 duration=elapsedMs>last ? elapsedMs : last+1;
        TInt position=KData+iBytes;
        User::LeaveIfError(iFile.Seek(ESeekStart,position));
        iBuffer.Zero();
        MovieL(duration);
        FlushL();
        User::LeaveIfError(iFile.SetSize(KData+iBytes+KMovie+12*count));
        position=KData-8;
        User::LeaveIfError(iFile.Seek(ESeekStart,position));
        Box(iBytes+8,"mdat");
        FlushL();
        User::LeaveIfError(iFile.Flush());
        iActive=EFalse;
        iFinished=ETrue;
        iFile.Close();
        }

private:
    // ftyp + mdat header, then the fixed part of moov (stts and stsz add 12/sample).
    enum { KData=32, KMovie=547 };
    struct TSample { TUint32 iStart; TInt iSize; };

    void OpenL()
        {
        User::LeaveIfError(iFs.Connect());
        const TUint mode=EFileWrite|EFileShareExclusive;
        TInt err=iFile.Open(iFs,iPath,mode);
        if (err==KErrNotFound)
            {
            User::LeaveIfError(iFile.Create(iFs,iPath,mode));
            iCreated=ETrue;
            }
        else
            {
            User::LeaveIfError(err);
            TInt size;
            User::LeaveIfError(iFile.Size(size));
            if (size) User::Leave(KErrAlreadyExists);
            }
        iActive=ETrue;
        Box(24,"ftyp"); Code("isom"); U32(512); Code("isom"); Code("mp41");
        Box(8,"mdat");
        FlushL();
        }

    void FlushL()
        {
        User::LeaveIfError(iFile.Write(iBuffer));
        iBuffer.Zero();
        }
    void Byte(TUint v)
        {
        if (iBuffer.Length()==iBuffer.MaxLength()) FlushL();
        iBuffer.Append(TUint8(v));
        }
    void U16(TUint v) { Byte(v>>8); Byte(v); }
    void U32(TUint32 v) { U16(v>>16); U16(v); }
    void Zeros(TInt n) { while (n-->0) Byte(0); }
    void Code(const char* type) { for (TInt i=0;i<4;i++) Byte(type[i]); }
    void Box(TInt size,const char* type) { U32(size); Code(type); }
    void Full(TInt size,const char* type,TUint flags=0) { Box(size,type); U32(flags); }
    void Matrix()
        {
        U32(65536); Zeros(12); U32(65536); Zeros(12); U32(0x40000000);
        }

    void MovieL(TUint32 duration)
        {
        const TInt n=iFrames.Count(), index=12*n;
        Box(KMovie+index,"moov");
        Full(108,"mvhd"); Zeros(8); U32(1000); U32(duration);
        U32(65536); U16(256); Zeros(10); Matrix(); Zeros(24); U32(2);
        Box(431+index,"trak");
        Full(92,"tkhd",7); Zeros(8); U32(1); U32(0); U32(duration);
        Zeros(16); Matrix(); U32(640<<16); U32(480<<16);
        Box(331+index,"mdia");
        Full(32,"mdhd"); Zeros(8); U32(1000); U32(duration); U16(0x55c4); U16(0);
        Full(33,"hdlr"); U32(0); Code("vide"); Zeros(13);
        Box(258+index,"minf");
        Full(20,"vmhd",1); Zeros(8);
        Box(36,"dinf"); Full(28,"dref"); U32(1); Full(12,"url ",1);
        Box(194+index,"stbl");
        Full(102,"stsd"); U32(1);
        Box(86,"jpeg"); Zeros(6); U16(1); Zeros(16); U16(640); U16(480);
        U32(72<<16); U32(72<<16); U32(0); U16(1); Zeros(32); U16(24); U16(65535);
        Full(16+8*n,"stts"); U32(n);
        for (TInt i=0;i<n;++i)
            {
            TUint32 end=i+1<n ? iFrames[i+1].iStart : duration;
            U32(1); U32(end-iFrames[i].iStart);
            }
        Full(28,"stsc"); U32(1); U32(1); U32(n); U32(1);
        Full(20+4*n,"stsz"); U32(0); U32(n);
        for (TInt i=0;i<n;++i) U32(iFrames[i].iSize);
        Full(20,"stco"); U32(1); U32(KData);
        }

    TFileName iPath;
    RFs iFs;
    RFile iFile;
    RArray<TSample> iFrames;
    TBuf8<1024> iBuffer;
    TInt iMax,iBytes;
    TBool iActive,iCreated,iFailed,iFinished;
    };

#endif
