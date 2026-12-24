// Native CCamera adapter. The phone owns the UI, the active scheduler and the
// viewfinder window. The host supplies only sensor pixels and still images.
#include <e32svr.h>
#include <ecam.h>
#include "camera93_base.h"
#include <fbs.h>
#include <bitdev.h>
#include <bitstd.h>
#include <w32std.h>
#include "camera93_sensor.h"
#ifdef IFZ_CAMERA_GCE
#include <graphics/surface.h>
#include <graphics/surfacemanager.h>
#include <graphics/surfaceupdateclient.h>
#include <pixelformats.h>
#endif

#define CAMLOG(...) RDebug::Printf("IFZCAM: " __VA_ARGS__)
#ifdef IFZ_CAMERA_RM55
#include "video93.h"
#endif

EXPORT_C TECAMEvent::TECAMEvent(TUid type, TInt error)
    : iEventType(type), iErrorCode(error) {}
EXPORT_C TECAMEvent::TECAMEvent() : iEventType(KNullUid), iErrorCode(KErrNone) {}

namespace
{
const TInt KImageFormats = CCamera::EFormatJpeg | CCamera::EFormatExif |
    CCamera::EFormatFbsBitmapColor64K;
const TInt KFrameBytes = 320*240*2;
const TInt KMaxJpeg = 256*1024;
const TInt KMojaveSizes = 5;

#ifdef IFZ_CAMERA_GCE
// Belle composes an application's window and the finder in separate
// layers. Publish the camera as the native window's background surface.
class CCameraSurface : public CBase
    {
public:
    static CCameraSurface* NewL(RWindowBase& window)
        {
        CCameraSurface* self = new(ELeave) CCameraSurface;
        CleanupStack::PushL(self);
        self->OpenL(window);
        CleanupStack::Pop(self);
        return self;
        }
    ~CCameraSurface()
        {
        if (iWindow) iWindow->RemoveBackgroundSurface(ETrue);
        if (iConnected) iUpdate.Close();
        iChunk.Close();
        if (iCreated) iManager.CloseSurface(iSurface);
        if (iOpened) iManager.Close();
        }
    void Submit(const TUint8* pixels)
        {
        TUint8* buffer=iChunk.Base()+iOffset;
        if (pixels) Mem::Copy(buffer,pixels,KFrameBytes);
        else Mem::FillZ(buffer,KFrameBytes);
        TInt err=iUpdate.SubmitUpdate(KAllScreens,iSurface,0);
        if (err!=iError) { CAMLOG("surface update %d",err); iError=err; }
        }
private:
    void OpenL(RWindowBase& window)
        {
        User::LeaveIfError(iManager.Open());
        iOpened=ETrue;
        RSurfaceManager::TSurfaceCreationAttributesBuf attrs;
        attrs().iSize=TSize(320,240);
        attrs().iPixelFormat=EUidPixelFormatRGB_565;
        attrs().iBuffers=1;
        attrs().iAlignment=4;
        attrs().iStride=640;
        attrs().iMappable=ETrue;
        attrs().iContiguous=EFalse;
        attrs().iCacheAttrib=RSurfaceManager::ECached;
        User::LeaveIfError(iManager.CreateSurface(attrs,iSurface));
        iCreated=ETrue;
        User::LeaveIfError(iManager.MapSurface(iSurface,iChunk));
        User::LeaveIfError(iManager.GetBufferOffset(iSurface,0,iOffset));
        if (iOffset<0 || iOffset>iChunk.Size()-KFrameBytes) User::Leave(KErrCorrupt);
        User::LeaveIfError(iUpdate.Connect());
        iConnected=ETrue;
        User::LeaveIfError(window.SetBackgroundSurface(iSurface));
        iWindow=&window;
        window.Session()->Flush();
        }
    RWindowBase* iWindow;
    RSurfaceManager iManager;
    RSurfaceUpdateSession iUpdate;
    TSurfaceId iSurface;
    RChunk iChunk;
    TInt iOffset,iError;
    TBool iConnected,iOpened,iCreated;
    };
#endif

// CamMojave on the N95 opens a private viewfinder extension instead of
// invoking StartViewFinderBitmapsL itself. Keep both paths on the same
// timer, buffers, and native MCameraObserver callbacks.
class MMojaveFinderObserver
    {
public:
    virtual void ViewFinderReady(TInt key,const TRect& area)=0;
    };

class TMojaveFinder
    {
public:
    CCamera* iCamera;
    MMojaveFinderObserver* iObserver;
    TInt iKey;
    TRect iBounds;
    virtual void StartL(MMojaveFinderObserver* observer,const TRect* area,TInt key)
        {
        if (observer && area) { iObserver=observer; iKey=key; iBounds=*area; }
        TSize size(320,240);
        iCamera->StartViewFinderBitmapsL(size);
        }
    virtual TInt Pause() { iCamera->StopViewFinder(); return KErrNone; }
    virtual TInt ResumeL() { StartL(NULL,NULL,0); return KErrNone; }
    virtual void Stop() { iCamera->StopViewFinder(); iObserver=NULL; }
    };

// The rear camera requires several Nokia extension interfaces before it
// will start. The virtual fixed-focus sensor has no lens motor or events.
class TMojaveSettings
    {
public:
    TInt iUid;
    TInt iInfo[16];
    virtual TInt Capabilities()
        {
        if (iUid==0x101f87c5 || iUid==0x101f87c8) return reinterpret_cast<TInt>(iInfo);
        if (iUid==0x101f87ce) return 0x100;
        return KErrNone;
        }
    virtual TInt Configure(TAny*) { return KErrNone; }
    virtual TInt Modes() { return iUid==0x101f87cf ? 0x0e : 0; }
    virtual TInt Reserved3() { return KErrNotSupported; }
    virtual TInt Reserved4() { return KErrNotSupported; }
    virtual TInt Reserved5() { return KErrNotSupported; }
    virtual TInt Reserved6() { return KErrNotSupported; }
    virtual TInt Reserved7() { return KErrNotSupported; }
    virtual TInt Reserved8() { return KErrNotSupported; }
    virtual TInt Reserved9() { return KErrNotSupported; }
    virtual TInt Reserved10() { return KErrNotSupported; }
    virtual void Cancel() {}
    virtual TInt Reserved12() { return KErrNotSupported; }
    virtual void Release() {}
    };

class TImageBuffer : public MCameraBuffer
    {
public:
    TImageBuffer() : iBitmap(NULL), iJpeg(NULL), iPreview(NULL) {}
    ~TImageBuffer() { Release(); }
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
    // Both FP2 and the inward CamMojave lens expect an RGB preview
    // of the same exposure alongside the compressed still.
    static TInt MakePreview(CFbsBitmap*& bitmap,const TUint8* pixels)
        {
        bitmap=new CFbsBitmap;
        if (!bitmap) return KErrNoMemory;
        TInt error=bitmap->Create(TSize(320,240),EColor64K);
        if (error) { delete bitmap; bitmap=NULL; return error; }
        bitmap->LockHeap();
        Mem::Copy(bitmap->DataAddress(),pixels,KFrameBytes);
        bitmap->UnlockHeap();
        return KErrNone;
        }
    void Release()
        {
        delete iJpeg; iJpeg=NULL;
        delete iPreview; iPreview=NULL;
        iBitmap=NULL;
        }

    CFbsBitmap* iBitmap;
    HBufC8* iJpeg;
    CFbsBitmap* iPreview;
    RChunk iUnused;
    };

class CPhoneCamera : public CPhoneCameraBase, public MDirectScreenAccess
    {
public:
    static CCamera* OpenL(MCameraObserver* first, MCameraObserver2* second, TInt index, TBool mojave=EFalse)
        {
        CAMLOG("open lens=%d observer=%d", index, first ? 1 : 2);
        if (index<0 || index>1) User::Leave(KErrArgument);
        CPhoneCamera* self = new(ELeave) CPhoneCamera;
        CleanupStack::PushL(self);
        self->iFirst=first;
        self->iSecond=second;
        self->iIndex=index;
        self->iMojave=mojave && index==0;
        self->iStillPreview=(mojave && index==1) || second;
        self->iQuality=86;
        self->iEvents=new(ELeave) CAsyncCallBack(TCallBack(Dispatch,self),CActive::EPriorityStandard);
        self->iTimer=CPeriodic::NewL(second ? CActive::EPriorityHigh : CActive::EPriorityLow);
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
        if (iMojave || iSecond)
            {
            info.iMaxDigitalZoomFactor=4.0f;
            info.iMaxDigitalZoom=10;
            info.iNumImageSizesSupported=KMojaveSizes;
            info.iWhiteBalanceModesSupported=0xff;
            info.iFlashModesSupported=0x0f;
            info.iExposureModesSupported=0xff;
            info.iOptionsSupported|=TCameraInfo::EBrightnessSupported | TCameraInfo::EContrastSupported;
            }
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
#ifdef IFZ_CAMERA_GCE
        TRAPD(err,iSurface=CCameraSurface::NewL(win));
        CAMLOG("surface %d",err);
        if (iSurface)
            {
            iWaiting=ETrue;
            iTimer->Start(1,100000,TCallBack(Tick,this));
            return;
            }
#endif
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
#ifdef IFZ_CAMERA_PDK
        iFixed.iPaused=EFalse;
#endif
        if (iBitmap) CAMLOG("stopped");
        if (iTimer) iTimer->Cancel();
#ifdef IFZ_CAMERA_GCE
        delete iSurface; iSurface=NULL;
#endif
        delete iDirect; iDirect=NULL;
        iViewBuffer.Release();
        delete iBitmap; iBitmap=NULL;
        }
    TBool ViewFinderActive() const
        {
#ifdef IFZ_CAMERA_GCE
        if (iSurface) return ETrue;
#endif
        return iBitmap!=NULL;
        }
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
#ifdef IFZ_CAMERA_PDK
        if (iFixed.iPaused) return;
#endif
        TPtr8 bytes=iPixels->Des();
#ifdef IFZ_CAMERA_RM55
        TBool live=CVideo93::Read(iSensor,bytes) && bytes.Length()==KFrameBytes;
#else
        TBool live=iSensor.Read(bytes) && bytes.Length()==KFrameBytes;
#endif
        if (live!=iLive)
            {
            CAMLOG("sensor live=%d",live);
            iLive=live;
            }
        if (iWaiting)
            {
            CAMLOG("first viewfinder frame");
            iWaiting=EFalse;
            if (iMojave && iFinder.iObserver)
                iFinder.iObserver->ViewFinderReady(iFinder.iKey,iFinder.iBounds);
            }
#ifdef IFZ_CAMERA_GCE
        if (iSurface) { iSurface->Submit(live ? bytes.Ptr() : NULL); return; }
#endif
        CopyFrame(*iBitmap,live ? bytes.Ptr() : NULL,iMirror);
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
        if ((iMojave || iSecond) && (fmt==EFormatExif || fmt==EFormatJpeg))
            {
            // These are firmware mode identifiers. Delivered JPEGs retain
            // the actual sensor resolution and are never upscaled to 5 MP.
            const TInt widths[KMojaveSizes]={2592,2048,1600,1024,640};
            TInt width=n>=0 && n<KMojaveSizes ? widths[n] : 0;
            size=TSize(width,width*3/4);
            return;
            }
        size=n || !(fmt & KImageFormats) ? TSize(0,0) :
            (fmt==EFormatFbsBitmapColor64K ? TSize(320,240) : TSize(640,480));
        }
    void PrepareImageCaptureL(TFormat fmt,TInt index)
        {
        CAMLOG("prepare format=%x size=%d",fmt,index);
        const TInt sizes=(iMojave || iSecond) && (fmt==EFormatExif || fmt==EFormatJpeg) ? KMojaveSizes : 1;
        if (!(fmt & KImageFormats) || index<0 || index>=sizes) User::Leave(KErrNotSupported);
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
            }
        CFbsBitmap* preview=NULL;
        if (!err && iStillPreview) err=TImageBuffer::MakePreview(preview,iPixels->Ptr());
        if (err) { delete jpeg; jpeg=NULL; }
        if (iSecond)
            {
            iPhotoBuffer.Release();
            iPhotoBuffer.iJpeg=jpeg;
            iPhotoBuffer.iPreview=iPhotoBuffer.iBitmap=preview;
            }
        CAMLOG("capture err=%d",err);
        if (iFirst) iFirst->ImageReady(preview,jpeg,err);
        else iSecond->ImageBufferReady(iPhotoBuffer,err);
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
    TAny* CustomInterface(TUid uid)
        {
        CAMLOG("extension %x",uid.iUid);
#ifdef IFZ_CAMERA_PDK
        if (iSecond)
            {
            iFixed.iIndex=iIndex;
            iFixed.iCamera=this;
            switch (uid.iUid)
                {
                case 0x1020e76d: return static_cast<MCameraAdvancedSettings*>(&iFixed);
                case 0x102825fa: return static_cast<MCameraAdvancedSettings3*>(&iFixed);
                case 0x1020e76e: return static_cast<MCameraImageProcessing*>(&iFixed);
                case 0x102825ee: return static_cast<MCameraDirectViewFinder*>(&iFixed);
                case 0x101f87cd: return static_cast<MCameraOrientation*>(&iFixed);
                case 0x2001e2ae: return static_cast<MCameraUIOrientationOverride*>(&iFixed);
                case 0x2002ea1a: return static_cast<MCameraUseCaseHint*>(&iFixed);
                }
            }
#endif
        if (!iMojave) return NULL;
        switch (uid.iUid)
            {
            case 0x101f87cb:
                iFinder.iCamera=this;
                return &iFinder;
            case 0x101f87c0: case 0x101f87c5: case 0x101f87c7: case 0x101f87c8:
            case 0x101f87ca: case 0x101f87cd: case 0x101f87ce: case 0x101f87cf:
                iSettings[uid.iUid&15].iUid=uid.iUid;
                return &iSettings[uid.iUid&15];
            default:
                return NULL;
            }
        }

private:
    MCameraObserver* iFirst;
    MCameraObserver2* iSecond;
    CAsyncCallBack* iEvents;
    CPeriodic* iTimer;
    CDirectScreenAccess* iDirect;
#ifdef IFZ_CAMERA_GCE
    CCameraSurface* iSurface;
#endif
    TRect iArea;
    TInt iIndex,iQuality,iPending,iContrast,iBrightness;
    TBool iMirror,iLive,iWaiting;
    TFormat iFormat;
    CFbsBitmap* iBitmap;
    HBufC8* iPixels;
    TImageBuffer iViewBuffer,iPhotoBuffer;
    RCamera93Sensor iSensor;
    TBool iMojave,iStillPreview;
#ifdef IFZ_CAMERA_PDK
    TFixedSettings iFixed;
#endif
    TMojaveFinder iFinder;
    TMojaveSettings iSettings[16];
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

// CamMojave and the N95 device-mode handler use the older RRSensorApi.
// SysAp requests the orientation channel by ID before subscribing to it.
namespace {
struct TSensorInfo
    {
    TInt iType,iId;
    TBuf<128> iName;
    };
class CFixedSensor : public CBase
    {
public:
    virtual TInt Command() { return KErrNone; }
    virtual void Listen(TAny*) {}
    virtual void Stop() {}
    };
}
extern "C" EXPORT_C void IFZListL(RArray<TSensorInfo>& list)
    {
    TSensorInfo entry;
    const TBool modeHandler=RProcess().SecureId().iId==0x100058f3;
    entry.iType=modeHandler ? 0x10010fff : 1;
    entry.iId=modeHandler ? 0x303e : 1;
    entry.iName.Copy(_L("Orientation"));
    User::LeaveIfError(list.Append(entry));
    }
extern "C" EXPORT_C CBase* IFZNewL() { return new(ELeave) CFixedSensor; }
extern "C" EXPORT_C TInt IFZSet(TAny*, TInt) { return KErrNone; }
extern "C" EXPORT_C CBase* IFZGetL() { return new(ELeave) CFixedSensor; }
extern "C" EXPORT_C CCamera* IFZMojaveL(MCameraObserver& obs,TInt lens)
    { return CPhoneCamera::OpenL(&obs,NULL,lens,ETrue); }
