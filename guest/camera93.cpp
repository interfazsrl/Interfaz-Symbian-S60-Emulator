// RM-55 CCamera adapter. The phone owns the UI, the active scheduler and the
// viewfinder window. The host supplies only sensor pixels and still images.
#include <e32svr.h>
#include <ecam.h>
#include "camera93_base.h"
#include <fbs.h>
#include <bitdev.h>
#include <bitstd.h>
#include <w32std.h>
#include "camera93_sensor.h"

#define CAMLOG(...) RDebug::Printf("IFZCAM: " __VA_ARGS__)

EXPORT_C TECAMEvent::TECAMEvent(TUid type, TInt error)
    : iEventType(type), iErrorCode(error) {}
EXPORT_C TECAMEvent::TECAMEvent() : iEventType(KNullUid), iErrorCode(KErrNone) {}

namespace
{
const TInt KImageFormats = CCamera::EFormatJpeg | CCamera::EFormatExif |
    CCamera::EFormatFbsBitmapColor64K;
const TInt KFrameBytes = 320*240*2;
const TInt KMaxJpeg = 256*1024;

class TImageBuffer : public MCameraBuffer
    {
public:
    TImageBuffer() : iBitmap(NULL), iJpeg(NULL) {}
    ~TImageBuffer() { delete iJpeg; }
    TInt NumFrames() { return 1; }
    TDesC8* DataL(TInt index)
        {
        if (index || !iJpeg) User::Leave(KErrNotSupported);
        return iJpeg;
        }
    CFbsBitmap& BitmapL(TInt index)
        {
        if (index || !iBitmap) User::Leave(KErrNotSupported);
        return *iBitmap;
        }
    RChunk& ChunkL() { User::Leave(KErrNotSupported); return iUnused; }
    TInt ChunkOffsetL(TInt) { User::Leave(KErrNotSupported); return 0; }
    TInt FrameSize(TInt) { return iJpeg ? iJpeg->Length() : KFrameBytes; }
    void Release() { delete iJpeg; iJpeg=NULL; iBitmap=NULL; }

    CFbsBitmap* iBitmap;
    HBufC8* iJpeg;
    RChunk iUnused;
    };

class CPhoneCamera : public CPhoneCameraBase, public MDirectScreenAccess
    {
public:
    static CCamera* OpenL(MCameraObserver* first, MCameraObserver2* second, TInt index)
        {
        CAMLOG("open lens=%d observer=%d", index, first ? 1 : 2);
        if (index<0 || index>1) User::Leave(KErrArgument);
        CPhoneCamera* self = new(ELeave) CPhoneCamera;
        CleanupStack::PushL(self);
        self->iFirst=first;
        self->iSecond=second;
        self->iIndex=index;
        self->iQuality=86;
        self->iEvents=new(ELeave) CAsyncCallBack(TCallBack(Dispatch,self),CActive::EPriorityStandard);
        self->iTimer=CPeriodic::NewL(CActive::EPriorityLow);
        self->iPixels=HBufC8::NewL(KFrameBytes);
        User::LeaveIfError(self->iSensor.Open());
        CleanupStack::Pop(self);
        return self;
        }

    ~CPhoneCamera()
        {
        CAMLOG("close");
        StopViewFinder();
        delete iTimer;
        delete iEvents;
        delete iPixels;
        iSensor.Close();
        }
    void CameraInfo(TCameraInfo& info) const
        {
        CAMLOG("camera info");
        Mem::FillZ(&info,sizeof(info));
        info.iHardwareVersion=TVersion(1,0,0);
        info.iSoftwareVersion=TVersion(1,0,0);
        info.iOrientation=iIndex ? TCameraInfo::EOrientationInwards : TCameraInfo::EOrientationOutwards;
        // The native front viewfinder requests mirroring as soon as it starts.
        info.iOptionsSupported=TCameraInfo::EViewFinderMirrorSupported |
            TCameraInfo::EViewFinderDirectSupported |
            TCameraInfo::EViewFinderBitmapsSupported | TCameraInfo::EImageCaptureSupported;
        info.iMinZoomFactor=info.iMaxZoomFactor=info.iMaxDigitalZoomFactor=1.0f;
        info.iImageFormatsSupported=KImageFormats;
        info.iNumImageSizesSupported=1;
        info.iMaxBuffersSupported=1;
        info.iMaxFramesPerBufferSupported=1;
        }
    enum TNotify { EReserve=1, EPower=2, EPhoto=4 };
    void Enqueue(TInt flag) { iPending |= flag; iEvents->CallBack(); }
    void Reserve() { CAMLOG("reserve"); Enqueue(EReserve); }
    void Release() { PowerOff(); iPending=0; }
    void PowerOn() { CAMLOG("power"); Enqueue(EPower); }
    void PowerOff() { StopViewFinder(); iPending &= ~(EPower|EPhoto); }
    TInt Handle() { return iIndex+1; }
    static TInt Dispatch(TAny* p)
        {
        CPhoneCamera& self=*static_cast<CPhoneCamera*>(p);
        TInt flag=self.iPending & -self.iPending;
        self.iPending &= ~flag;
        if (self.iPending) self.iEvents->CallBack();
        if (flag==EPhoto) self.DeliverStill();
        else if (flag==EReserve || flag==EPower)
            {
            if (self.iFirst)
                {
                if (flag==EReserve) self.iFirst->ReserveComplete(KErrNone);
                else self.iFirst->PowerOnComplete(KErrNone);
                }
            else
                {
                TECAMEvent event(flag==EReserve ? KUidECamEventReserveComplete :
                                 KUidECamEventPowerOnComplete,KErrNone);
                self.iSecond->HandleEvent(event);
                }
            }
        return KErrNone;
        }

    void StartViewFinderDirectL(RWsSession& ws,CWsScreenDevice& dev,RWindowBase& win,TRect& area)
        {
        CAMLOG("direct %d %d %d %d",area.iTl.iX,area.iTl.iY,area.Width(),area.Height());
        StopViewFinder();
        iArea=area;
        iDirect=CDirectScreenAccess::NewL(ws,dev,win,*this);
        iDirect->StartL();
        StartL(TSize(320,240));
        }
    void StartViewFinderDirectL(RWsSession& ws,CWsScreenDevice& dev,RWindowBase& win,TRect& area,TRect&)
        { StartViewFinderDirectL(ws,dev,win,area); }
    void StartViewFinderBitmapsL(TSize& size)
        {
        CAMLOG("bitmaps %d %d",size.iWidth,size.iHeight);
        StopViewFinder();
        if (size.iWidth<1 || size.iHeight<1 || size.iWidth>640 || size.iHeight>480)
            size=TSize(320,240);
        StartL(size);
        }
    void StartViewFinderBitmapsL(TSize& size,TRect&) { StartViewFinderBitmapsL(size); }
    void StartViewFinderL(TFormat,TSize& size) { StartViewFinderBitmapsL(size); }
    void StartViewFinderL(TFormat,TSize& size,TRect&) { StartViewFinderBitmapsL(size); }
    void StartL(TSize size)
        {
        iBitmap=new(ELeave) CFbsBitmap;
        TInt error=iBitmap->Create(size,EColor64K);
        CAMLOG("bitmap err=%d",error);
        User::LeaveIfError(error);
        iWaiting=ETrue;
        iTimer->Start(1,100000,TCallBack(Tick,this));
        }
    void AbortNow(RDirectScreenAccess::TTerminationReasons)
        {
        iTimer->Cancel();
        if (iDirect) iDirect->Cancel();
        }
    void Restart(RDirectScreenAccess::TTerminationReasons)
        {
        if (!iDirect || !iBitmap) return;
        TRAPD(err,iDirect->StartL());
        if (!err && !iTimer->IsActive()) iTimer->Start(1,100000,TCallBack(Tick,this));
        }
    void StopViewFinder()
        {
        if (iBitmap) CAMLOG("stopped");
        if (iTimer) iTimer->Cancel();
        delete iDirect; iDirect=NULL;
        iViewBuffer.Release();
        delete iBitmap; iBitmap=NULL;
        }
    TBool ViewFinderActive() const { return iBitmap!=NULL; }
    void SetViewFinderMirrorL(TBool value) { iMirror=value; }
    TBool ViewFinderMirror() const { return iMirror; }
    static TInt Tick(TAny* p)
        {
        CPhoneCamera& self=*static_cast<CPhoneCamera*>(p);
        self.Frame();
        return 1;
        }
    static void CopyFrame(CFbsBitmap& bitmap, const TUint8* pixels, TBool mirror)
        {
        const TSize size=bitmap.SizeInPixels();
        const TInt stride=CFbsBitmap::ScanLineLength(size.iWidth,EColor64K);
        bitmap.LockHeap();
        TUint8* dest=(TUint8*)bitmap.DataAddress();
        if (!pixels) Mem::FillZ(dest,stride*size.iHeight);
        else if (size==TSize(320,240) && !mirror) Mem::Copy(dest,pixels,KFrameBytes);
        else
            {
            TInt step=(320<<16)/size.iWidth;
            for (TInt y=0;y<size.iHeight;++y)
                {
                const TUint16* row=(const TUint16*)pixels + (y*240/size.iHeight)*320;
                TUint16* out=(TUint16*)(dest+y*stride);
                for (TInt x=0;x<size.iWidth;++x)
                    {
                    TInt offset=(x*step)>>16;
                    out[x]=row[mirror ? 319-offset : offset];
                    }
                }
            }
        bitmap.UnlockHeap();
        }
    void Frame()
        {
        TPtr8 bytes=iPixels->Des();
        TBool live=iSensor.Read(bytes) && bytes.Length()==KFrameBytes;
        if (live!=iLive)
            {
            CAMLOG("sensor live=%d",live);
            iLive=live;
            }
        CopyFrame(*iBitmap,live ? bytes.Ptr() : NULL,iMirror);
        if (iWaiting) { CAMLOG("first viewfinder frame"); iWaiting=EFalse; }
        if (iDirect)
            {
            iDirect->Gc()->DrawBitmap(iArea,iBitmap);
            iDirect->ScreenDevice()->Update();
            }
        else if (iFirst) iFirst->ViewFinderFrameReady(*iBitmap);
        else
            {
            iViewBuffer.iBitmap=iBitmap;
            iSecond->ViewFinderReady(iViewBuffer,KErrNone);
            }
        }

    void EnumerateCaptureSizes(TSize& size,TInt n,TFormat fmt) const
        {
        size=n || !(fmt & KImageFormats) ? TSize(0,0) :
            (fmt==EFormatFbsBitmapColor64K ? TSize(320,240) : TSize(640,480));
        }
    void PrepareImageCaptureL(TFormat fmt,TInt index)
        {
        CAMLOG("prepare format=%x size=%d",fmt,index);
        if (!(fmt & KImageFormats) || index) User::Leave(KErrNotSupported);
        iFormat=fmt;
        }
    void PrepareImageCaptureL(TFormat fmt,TInt index,const TRect&) { PrepareImageCaptureL(fmt,index); }
    void CaptureImage() { Enqueue(EPhoto); }
    void CancelCaptureImage() { iPending &= ~EPhoto; }
    void DeliverStill()
        {
        if (iFormat==EFormatFbsBitmapColor64K && iFirst)
            {
            TPtr8 bytes=iPixels->Des();
            CFbsBitmap* bitmap=new CFbsBitmap;
            TInt err=bitmap ? bitmap->Create(TSize(320,240),EColor64K) : KErrNoMemory;
            if (!err && (!iSensor.Read(bytes) || bytes.Length()!=KFrameBytes)) err=KErrNotReady;
            if (!err) CopyFrame(*bitmap,bytes.Ptr(),EFalse);
            else { delete bitmap; bitmap=NULL; }
            CAMLOG("capture bitmap err=%d",err);
            iFirst->ImageReady(bitmap,NULL,err);
            return;
            }
        HBufC8* jpeg=HBufC8::New(KMaxJpeg);
        TInt err=KErrNoMemory;
        if (jpeg)
            {
            TPtr8 pixels=iPixels->Des();
            TPtr8 data=jpeg->Des();
            err=iSensor.Read(pixels,&data) && data.Length()>0 ? KErrNone : KErrNotReady;
            if (err) { delete jpeg; jpeg=NULL; }
            }
        CAMLOG("capture err=%d",err);
        if (iFirst) iFirst->ImageReady(NULL,jpeg,err);
        else
            {
            iPhotoBuffer.Release();
            iPhotoBuffer.iJpeg=jpeg;
            iSecond->ImageBufferReady(iPhotoBuffer,err);
            }
        }

    void SetZoomFactorL(TInt) {}
    TInt ZoomFactor() const { return 0; }
    void SetDigitalZoomFactorL(TInt) {}
    TInt DigitalZoomFactor() const { return 0; }
    void SetContrastL(TInt v) { iContrast=v; }
    TInt Contrast() const { return iContrast; }
    void SetBrightnessL(TInt v) { iBrightness=v; }
    TInt Brightness() const { return iBrightness; }
    void SetFlashL(TFlash) {}
    TFlash Flash() const { return EFlashNone; }
    void SetExposureL(TExposure) {}
    TExposure Exposure() const { return EExposureAuto; }
    void SetWhiteBalanceL(TWhiteBalance) {}
    TWhiteBalance WhiteBalance() const { return EWBAuto; }
    void PrepareVideoCaptureL(TFormat,TInt,TInt,TInt,TInt) { User::Leave(KErrNotSupported); }
    void PrepareVideoCaptureL(TFormat,TInt,TInt,TInt,TInt,const TRect&) { User::Leave(KErrNotSupported); }
    void StartVideoCapture() {}
    void StopVideoCapture() {}
    TBool VideoCaptureActive() const { return EFalse; }
    void EnumerateVideoFrameSizes(TSize& size,TInt,TFormat) const { size=TSize(0,0); }
    void EnumerateVideoFrameRates(TReal32& r,TInt,TFormat,TInt,TExposure) const { r=0; }
    void GetFrameSize(TSize& size) const { size=TSize(320,240); }
    TReal32 FrameRate() const { return 10; }
    TInt BuffersInUse() const { return 1; }
    TInt FramesPerBuffer() const { return 1; }
    void SetJpegQuality(TInt v) { iQuality=v; }
    TInt JpegQuality() const { return iQuality; }
    TAny* CustomInterface(TUid uid) { CAMLOG("extension %x",uid.iUid); return NULL; }

private:
    MCameraObserver* iFirst;
    MCameraObserver2* iSecond;
    CAsyncCallBack* iEvents;
    CPeriodic* iTimer;
    CDirectScreenAccess* iDirect;
    TRect iArea;
    TInt iIndex,iQuality,iPending,iContrast,iBrightness;
    TBool iMirror,iLive,iWaiting;
    TFormat iFormat;
    CFbsBitmap* iBitmap;
    HBufC8* iPixels;
    TImageBuffer iViewBuffer,iPhotoBuffer;
    RCamera93Sensor iSensor;
    };
}

EXPORT_C TInt CCamera::CamerasAvailable() { CAMLOG("enumerate"); return 2; }
EXPORT_C CCamera* CCamera::NewL(MCameraObserver& obs,TInt lens)
    { return CPhoneCamera::OpenL(&obs,NULL,lens); }
EXPORT_C CCamera* CCamera::NewL(MCameraObserver2& obs,TInt lens,TInt)
    { return CPhoneCamera::OpenL(NULL,&obs,lens); }
EXPORT_C CCamera* CCamera::NewDuplicateL(MCameraObserver& obs,TInt handle)
    { return NewL(obs,handle-1); }
EXPORT_C CCamera* CCamera::NewDuplicateL(MCameraObserver2& obs,TInt handle)
    { return NewL(obs,handle-1,0); }
