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

#define LOG_CAMERA(...) RDebug::Printf("IFZCAM: " __VA_ARGS__)
#ifdef IFZ_CAMERA_RM55
#include "video93.h"
#endif

EXPORT_C TECAMEvent::TECAMEvent(TUid type, TInt error) : iEventType(type), iErrorCode(error)
{
}

EXPORT_C TECAMEvent::TECAMEvent() : iEventType(KNullUid), iErrorCode(KErrNone)
{
}

namespace
{
const TInt KImageFormats =
    CCamera::EFormatJpeg | CCamera::EFormatExif | CCamera::EFormatFbsBitmapColor64K;
const TInt KFrameWidth = RCamera93Sensor::KFrameWidth;
const TInt KFrameHeight = RCamera93Sensor::KFrameHeight;
const TInt KFrameBytes = RCamera93Sensor::KFrameBytes;
const TInt KViewFinderIntervalMicroseconds = 100000;
const TInt KMaxJpegBytes = RCamera93Sensor::KMaxJpegBytes;
const TInt KMojaveSizeCount = 5;

#ifdef IFZ_CAMERA_GCE
// Belle composes an application's window and the finder in separate
// layers. Publish the camera as the native window's background surface.
class CCameraSurface : public CBase
{
public:
    static CCameraSurface* NewL(RWindowBase& window)
    {
        CCameraSurface* surface = new (ELeave) CCameraSurface;
        CleanupStack::PushL(surface);
        surface->openSurfaceL(window);
        CleanupStack::Pop(surface);
        return surface;
    }

    ~CCameraSurface()
    {
        if (iWindow)
        {
            iWindow->RemoveBackgroundSurface(ETrue);
        }
        if (iUpdateConnected)
        {
            iUpdateSession.Close();
        }
        iSurfaceChunk.Close();
        if (iSurfaceCreated)
        {
            iSurfaceManager.CloseSurface(iSurface);
        }
        if (iManagerOpened)
        {
            iSurfaceManager.Close();
        }
    }

    void submitFrame(const TUint8* pixels)
    {
        TUint8* destination = iSurfaceChunk.Base() + iBufferOffset;
        if (pixels)
        {
            Mem::Copy(destination, pixels, KFrameBytes);
        }
        else
        {
            Mem::FillZ(destination, KFrameBytes);
        }
        const TInt error = iUpdateSession.SubmitUpdate(KAllScreens, iSurface, 0);
        if (error != iLastUpdateError)
        {
            LOG_CAMERA("surface update %d", error);
            iLastUpdateError = error;
        }
    }

private:
    void openSurfaceL(RWindowBase& window)
    {
        User::LeaveIfError(iSurfaceManager.Open());
        iManagerOpened = ETrue;
        RSurfaceManager::TSurfaceCreationAttributesBuf attributes;
        attributes().iSize = TSize(KFrameWidth, KFrameHeight);
        attributes().iPixelFormat = EUidPixelFormatRGB_565;
        attributes().iBuffers = 1;
        attributes().iAlignment = 4;
        attributes().iStride = KFrameWidth * 2;
        attributes().iMappable = ETrue;
        attributes().iContiguous = EFalse;
        attributes().iCacheAttrib = RSurfaceManager::ECached;
        User::LeaveIfError(iSurfaceManager.CreateSurface(attributes, iSurface));
        iSurfaceCreated = ETrue;
        User::LeaveIfError(iSurfaceManager.MapSurface(iSurface, iSurfaceChunk));
        User::LeaveIfError(iSurfaceManager.GetBufferOffset(iSurface, 0, iBufferOffset));
        if (iBufferOffset < 0 || iBufferOffset > iSurfaceChunk.Size() - KFrameBytes)
        {
            User::Leave(KErrCorrupt);
        }
        User::LeaveIfError(iUpdateSession.Connect());
        iUpdateConnected = ETrue;
        User::LeaveIfError(window.SetBackgroundSurface(iSurface));
        iWindow = &window;
        window.Session()->Flush();
    }

    RWindowBase* iWindow;
    RSurfaceManager iSurfaceManager;
    RSurfaceUpdateSession iUpdateSession;
    TSurfaceId iSurface;
    RChunk iSurfaceChunk;
    TInt iBufferOffset;
    TInt iLastUpdateError;
    TBool iUpdateConnected;
    TBool iManagerOpened;
    TBool iSurfaceCreated;
};
#endif

// CamMojave on the N95 opens a private viewfinder extension instead of
// invoking StartViewFinderBitmapsL itself. Keep both paths on the same
// timer, buffers, and native MCameraObserver callbacks.
class MMojaveFinderObserver
{
public:
    virtual void ViewFinderReady(TInt observerKey, const TRect& area) = 0;
};

class TMojaveFinder
{
public:
    CCamera* iCamera;
    MMojaveFinderObserver* iObserver;
    TInt iObserverKey;
    TRect iBounds;

    virtual void StartL(MMojaveFinderObserver* observer, const TRect* area, TInt observerKey)
    {
        if (observer && area)
        {
            iObserver = observer;
            iObserverKey = observerKey;
            iBounds = *area;
        }
        TSize size(KFrameWidth, KFrameHeight);
        iCamera->StartViewFinderBitmapsL(size);
    }

    virtual TInt Pause()
    {
        iCamera->StopViewFinder();
        return KErrNone;
    }

    virtual TInt ResumeL()
    {
        StartL(NULL, NULL, 0);
        return KErrNone;
    }

    virtual void Stop()
    {
        iCamera->StopViewFinder();
        iObserver = NULL;
    }
};

// The rear camera requires several Nokia extension interfaces before it
// will start. The virtual fixed-focus sensor has no lens motor or events.
class TMojaveSettings
{
public:
    TInt iInterfaceId;
    TInt iCapabilities[16];

    virtual TInt Capabilities()
    {
        if (iInterfaceId == 0x101f87c5 || iInterfaceId == 0x101f87c8)
        {
            return reinterpret_cast<TInt>(iCapabilities);
        }
        if (iInterfaceId == 0x101f87ce)
        {
            return 0x100;
        }
        return KErrNone;
    }

    virtual TInt Configure(TAny*)
    {
        return KErrNone;
    }

    virtual TInt Modes()
    {
        if (iInterfaceId == 0x101f87cf)
        {
            return 0x0e;
        }
        return 0;
    }

    // The remaining entry points keep the Nokia extension vtable slots in order.
    virtual TInt Reserved3()
    {
        return KErrNotSupported;
    }

    virtual TInt Reserved4()
    {
        return KErrNotSupported;
    }

    virtual TInt Reserved5()
    {
        return KErrNotSupported;
    }

    virtual TInt Reserved6()
    {
        return KErrNotSupported;
    }

    virtual TInt Reserved7()
    {
        return KErrNotSupported;
    }

    virtual TInt Reserved8()
    {
        return KErrNotSupported;
    }

    virtual TInt Reserved9()
    {
        return KErrNotSupported;
    }

    virtual TInt Reserved10()
    {
        return KErrNotSupported;
    }

    virtual void Cancel()
    {
    }

    virtual TInt Reserved12()
    {
        return KErrNotSupported;
    }

    virtual void Release()
    {
    }
};

class TImageBuffer : public MCameraBuffer
{
public:
    TImageBuffer() : iBitmap(NULL), iJpeg(NULL), iPreview(NULL)
    {
    }

    ~TImageBuffer()
    {
        Release();
    }

    TInt NumFrames()
    {
        return 1;
    }

    TDesC8* DataL(TInt frameIndex)
    {
        if (frameIndex || !iJpeg)
        {
            User::Leave(KErrNotSupported);
        }
        return iJpeg;
    }

    CFbsBitmap& BitmapL(TInt frameIndex)
    {
        if (frameIndex || !iBitmap)
        {
            User::Leave(KErrNotSupported);
        }
        return *iBitmap;
    }

    RChunk& ChunkL()
    {
        User::Leave(KErrNotSupported);
        return iUnusedChunk;
    }

    TInt ChunkOffsetL(TInt)
    {
        User::Leave(KErrNotSupported);
        return 0;
    }

    TInt FrameSize(TInt)
    {
        if (iJpeg)
        {
            return iJpeg->Length();
        }
        return KFrameBytes;
    }

    // Both FP2 and the inward CamMojave lens expect an RGB preview
    // of the same exposure alongside the compressed still.
    static TInt createPreview(CFbsBitmap*& bitmap, const TUint8* pixels)
    {
        bitmap = new CFbsBitmap;
        if (!bitmap)
        {
            return KErrNoMemory;
        }
        const TInt error = bitmap->Create(TSize(KFrameWidth, KFrameHeight), EColor64K);
        if (error)
        {
            delete bitmap;
            bitmap = NULL;
            return error;
        }
        bitmap->LockHeap();
        Mem::Copy(bitmap->DataAddress(), pixels, KFrameBytes);
        bitmap->UnlockHeap();
        return KErrNone;
    }

    void Release()
    {
        delete iJpeg;
        iJpeg = NULL;
        delete iPreview;
        iPreview = NULL;
        iBitmap = NULL;
    }

    CFbsBitmap* iBitmap;
    HBufC8* iJpeg;
    CFbsBitmap* iPreview;
    RChunk iUnusedChunk;
};

class CPhoneCamera : public CPhoneCameraBase, public MDirectScreenAccess
{
public:
    static CCamera* openCameraL(MCameraObserver* legacyObserver, MCameraObserver2* bufferObserver,
                                TInt cameraIndex, TBool useMojave = EFalse)
    {
        TInt observerVersion = 2;
        if (legacyObserver)
        {
            observerVersion = 1;
        }
        LOG_CAMERA("open lens=%d observer=%d", cameraIndex, observerVersion);
        if (cameraIndex < 0 || cameraIndex > 1)
        {
            User::Leave(KErrArgument);
        }
        CPhoneCamera* camera = new (ELeave) CPhoneCamera;
        CleanupStack::PushL(camera);
        camera->iLegacyObserver = legacyObserver;
        camera->iBufferObserver = bufferObserver;
        camera->iCameraIndex = cameraIndex;
        camera->iMojaveRearCamera = useMojave && cameraIndex == 0;
        camera->iIncludeStillPreview = (useMojave && cameraIndex == 1) || bufferObserver;
        camera->iJpegQuality = 86;
        camera->iEventCallback = new (ELeave)
            CAsyncCallBack(TCallBack(dispatchEvent, camera), CActive::EPriorityStandard);
        TInt timerPriority = CActive::EPriorityLow;
        if (bufferObserver)
        {
            timerPriority = CActive::EPriorityHigh;
        }
        camera->iViewFinderTimer = CPeriodic::NewL(timerPriority);
        camera->iSensorPixels = HBufC8::NewL(KFrameBytes);
        User::LeaveIfError(camera->iSensor.open());
        CleanupStack::Pop(camera);
        return camera;
    }

    ~CPhoneCamera()
    {
        LOG_CAMERA("close");
        StopViewFinder();
        delete iViewFinderTimer;
        delete iEventCallback;
        delete iSensorPixels;
        iSensor.close();
    }

    void CameraInfo(TCameraInfo& info) const
    {
        LOG_CAMERA("camera info");
        Mem::FillZ(&info, sizeof(info));
        info.iHardwareVersion = TVersion(1, 0, 0);
        info.iSoftwareVersion = TVersion(1, 0, 0);
        if (iCameraIndex)
        {
            info.iOrientation = TCameraInfo::EOrientationInwards;
        }
        else
        {
            info.iOrientation = TCameraInfo::EOrientationOutwards;
        }

        // The native front viewfinder requests mirroring as soon as it starts.
        info.iOptionsSupported =
            TCameraInfo::EViewFinderMirrorSupported | TCameraInfo::EViewFinderDirectSupported |
            TCameraInfo::EViewFinderBitmapsSupported | TCameraInfo::EImageCaptureSupported;
        info.iMaxDigitalZoomFactor = 1.0f;
        info.iMaxZoomFactor = 1.0f;
        info.iMinZoomFactor = 1.0f;
        info.iImageFormatsSupported = KImageFormats;
        info.iNumImageSizesSupported = 1;
        if (iMojaveRearCamera || iBufferObserver)
        {
            info.iMaxDigitalZoomFactor = 4.0f;
            info.iMaxDigitalZoom = 10;
            info.iNumImageSizesSupported = KMojaveSizeCount;
            info.iWhiteBalanceModesSupported = 0xff;
            info.iFlashModesSupported = 0x0f;
            info.iExposureModesSupported = 0xff;
            info.iOptionsSupported = info.iOptionsSupported | TCameraInfo::EBrightnessSupported |
                                     TCameraInfo::EContrastSupported;
        }
        info.iMaxBuffersSupported = 1;
        info.iMaxFramesPerBufferSupported = 1;
    }

    enum TCameraEvent
    {
        EReserve = 1,
        EPowerOn = 2,
        ECaptureStill = 4
    };

    void enqueueEvent(TInt eventFlag)
    {
        iPendingEvents = iPendingEvents | eventFlag;
        iEventCallback->CallBack();
    }

    void Reserve()
    {
        LOG_CAMERA("reserve");
        enqueueEvent(EReserve);
    }

    void Release()
    {
        PowerOff();
        iPendingEvents = 0;
    }

    void PowerOn()
    {
        LOG_CAMERA("power");
        enqueueEvent(EPowerOn);
    }

    void PowerOff()
    {
        StopViewFinder();
        iPendingEvents = iPendingEvents & ~(EPowerOn | ECaptureStill);
    }

    TInt Handle()
    {
        return iCameraIndex + 1;
    }

    static TInt dispatchEvent(TAny* context)
    {
        CPhoneCamera& camera = *static_cast<CPhoneCamera*>(context);
        // Deliver one pending event per callback, starting with the lowest set bit.
        const TInt eventFlag = camera.iPendingEvents & -camera.iPendingEvents;
        camera.iPendingEvents = camera.iPendingEvents & ~eventFlag;
        if (camera.iPendingEvents)
        {
            camera.iEventCallback->CallBack();
        }

        if (eventFlag == ECaptureStill)
        {
            camera.deliverStillImage();
        }
        else if (eventFlag == EReserve || eventFlag == EPowerOn)
        {
            if (camera.iLegacyObserver)
            {
                if (eventFlag == EReserve)
                {
                    camera.iLegacyObserver->ReserveComplete(KErrNone);
                }
                else
                {
                    camera.iLegacyObserver->PowerOnComplete(KErrNone);
                }
            }
            else
            {
                TUid eventType = KUidECamEventPowerOnComplete;
                if (eventFlag == EReserve)
                {
                    eventType = KUidECamEventReserveComplete;
                }
                TECAMEvent event(eventType, KErrNone);
                camera.iBufferObserver->HandleEvent(event);
            }
        }
        return KErrNone;
    }

    void StartViewFinderDirectL(RWsSession& windowSession, CWsScreenDevice& screenDevice,
                                RWindowBase& window, TRect& area)
    {
        LOG_CAMERA("direct %d %d %d %d", area.iTl.iX, area.iTl.iY, area.Width(), area.Height());
        StopViewFinder();
        iViewFinderArea = area;
#ifdef IFZ_CAMERA_GCE
        TRAPD(error, iSurface = CCameraSurface::NewL(window));
        LOG_CAMERA("surface %d", error);
        if (iSurface)
        {
            iWaitingForFirstFrame = ETrue;
            startViewFinderTimer();
            return;
        }
#endif
        iDirectScreen = CDirectScreenAccess::NewL(windowSession, screenDevice, window, *this);
        iDirectScreen->StartL();
        startBitmapViewFinderL(TSize(KFrameWidth, KFrameHeight));
    }

    void StartViewFinderDirectL(RWsSession& windowSession, CWsScreenDevice& screenDevice,
                                RWindowBase& window, TRect& area, TRect&)
    {
        StartViewFinderDirectL(windowSession, screenDevice, window, area);
    }

    void StartViewFinderBitmapsL(TSize& size)
    {
        LOG_CAMERA("bitmaps %d %d", size.iWidth, size.iHeight);
        StopViewFinder();
        if (size.iWidth < 1 || size.iHeight < 1 || size.iWidth > 640 || size.iHeight > 480)
        {
            size = TSize(KFrameWidth, KFrameHeight);
        }
        startBitmapViewFinderL(size);
    }

    void StartViewFinderBitmapsL(TSize& size, TRect&)
    {
        StartViewFinderBitmapsL(size);
    }

    void StartViewFinderL(TFormat, TSize& size)
    {
        StartViewFinderBitmapsL(size);
    }

    void StartViewFinderL(TFormat, TSize& size, TRect&)
    {
        StartViewFinderBitmapsL(size);
    }

    void startBitmapViewFinderL(TSize size)
    {
        iBitmap = new (ELeave) CFbsBitmap;
        const TInt error = iBitmap->Create(size, EColor64K);
        LOG_CAMERA("bitmap err=%d", error);
        User::LeaveIfError(error);
        iWaitingForFirstFrame = ETrue;
        startViewFinderTimer();
    }

    void startViewFinderTimer()
    {
        iViewFinderTimer->Start(1, KViewFinderIntervalMicroseconds,
                                TCallBack(onViewFinderTimer, this));
    }

    void AbortNow(RDirectScreenAccess::TTerminationReasons)
    {
        iViewFinderTimer->Cancel();
        if (iDirectScreen)
        {
            iDirectScreen->Cancel();
        }
    }

    void Restart(RDirectScreenAccess::TTerminationReasons)
    {
        if (!iDirectScreen || !iBitmap)
        {
            return;
        }
        TRAPD(error, iDirectScreen->StartL());
        if (!error && !iViewFinderTimer->IsActive())
        {
            startViewFinderTimer();
        }
    }

    void StopViewFinder()
    {
#ifdef IFZ_CAMERA_PDK
        iFixedSettings.iViewFinderPaused = EFalse;
#endif
        if (iBitmap)
        {
            LOG_CAMERA("stopped");
        }
        if (iViewFinderTimer)
        {
            iViewFinderTimer->Cancel();
        }
#ifdef IFZ_CAMERA_GCE
        delete iSurface;
        iSurface = NULL;
#endif
        delete iDirectScreen;
        iDirectScreen = NULL;
        iViewBuffer.Release();
        delete iBitmap;
        iBitmap = NULL;
    }

    TBool ViewFinderActive() const
    {
#ifdef IFZ_CAMERA_GCE
        if (iSurface)
        {
            return ETrue;
        }
#endif
        return iBitmap != NULL;
    }

    void SetViewFinderMirrorL(TBool mirror)
    {
        iMirrorViewFinder = mirror;
    }

    TBool ViewFinderMirror() const
    {
        return iMirrorViewFinder;
    }

    static TInt onViewFinderTimer(TAny* context)
    {
        CPhoneCamera& camera = *static_cast<CPhoneCamera*>(context);
        camera.renderViewFinderFrame();
        return 1;
    }

    static void copyViewFinderFrame(CFbsBitmap& bitmap, const TUint8* pixels, TBool mirror)
    {
        const TSize size = bitmap.SizeInPixels();
        const TInt bytesPerRow = CFbsBitmap::ScanLineLength(size.iWidth, EColor64K);
        bitmap.LockHeap();
        TUint8* destination = reinterpret_cast<TUint8*>(bitmap.DataAddress());
        if (!pixels)
        {
            Mem::FillZ(destination, bytesPerRow * size.iHeight);
        }
        else if (size == TSize(KFrameWidth, KFrameHeight) && !mirror)
        {
            Mem::Copy(destination, pixels, KFrameBytes);
        }
        else
        {
            // Use 16.16 fixed-point steps to sample the same source columns at each size.
            const TInt columnStep = (KFrameWidth << 16) / size.iWidth;
            for (TInt outputRow = 0; outputRow < size.iHeight; outputRow = outputRow + 1)
            {
                const TInt sensorRow = outputRow * KFrameHeight / size.iHeight;
                const TUint16* sourceRow =
                    reinterpret_cast<const TUint16*>(pixels) + sensorRow * KFrameWidth;
                TUint16* destinationRow =
                    reinterpret_cast<TUint16*>(destination + outputRow * bytesPerRow);
                for (TInt outputColumn = 0; outputColumn < size.iWidth;
                     outputColumn = outputColumn + 1)
                {
                    TInt sourceColumn = (outputColumn * columnStep) >> 16;
                    if (mirror)
                    {
                        sourceColumn = KFrameWidth - 1 - sourceColumn;
                    }
                    destinationRow[outputColumn] = sourceRow[sourceColumn];
                }
            }
        }
        bitmap.UnlockHeap();
    }

    void renderViewFinderFrame()
    {
#ifdef IFZ_CAMERA_PDK
        if (iFixedSettings.iViewFinderPaused)
        {
            return;
        }
#endif
        TPtr8 pixelBuffer = iSensorPixels->Des();
#ifdef IFZ_CAMERA_RM55
        const TBool frameAvailable =
            CVideo93::readSensorFrame(iSensor, pixelBuffer) && pixelBuffer.Length() == KFrameBytes;
#else
        const TBool frameAvailable =
            iSensor.readFrame(pixelBuffer) && pixelBuffer.Length() == KFrameBytes;
#endif

        if (frameAvailable != iFrameAvailable)
        {
            LOG_CAMERA("sensor live=%d", frameAvailable);
            iFrameAvailable = frameAvailable;
        }
        if (iWaitingForFirstFrame)
        {
            LOG_CAMERA("first viewfinder frame");
            iWaitingForFirstFrame = EFalse;
            if (iMojaveRearCamera && iMojaveFinder.iObserver)
            {
                iMojaveFinder.iObserver->ViewFinderReady(iMojaveFinder.iObserverKey,
                                                         iMojaveFinder.iBounds);
            }
        }

        const TUint8* framePixels = NULL;
        if (frameAvailable)
        {
            framePixels = pixelBuffer.Ptr();
        }
#ifdef IFZ_CAMERA_GCE
        if (iSurface)
        {
            iSurface->submitFrame(framePixels);
            return;
        }
#endif
        copyViewFinderFrame(*iBitmap, framePixels, iMirrorViewFinder);
        if (iDirectScreen)
        {
            iDirectScreen->Gc()->DrawBitmap(iViewFinderArea, iBitmap);
            iDirectScreen->ScreenDevice()->Update();
        }
        else if (iLegacyObserver)
        {
            iLegacyObserver->ViewFinderFrameReady(*iBitmap);
        }
        else
        {
            iViewBuffer.iBitmap = iBitmap;
            iBufferObserver->ViewFinderReady(iViewBuffer, KErrNone);
        }
    }

    TBool supportsMojaveSizes(TFormat format) const
    {
        return (iMojaveRearCamera || iBufferObserver) &&
               (format == EFormatExif || format == EFormatJpeg);
    }

    void EnumerateCaptureSizes(TSize& size, TInt sizeIndex, TFormat format) const
    {
        if (supportsMojaveSizes(format))
        {
            // These are firmware mode identifiers. Delivered JPEGs retain
            // the actual sensor resolution and are never upscaled to 5 MP.
            const TInt captureWidths[KMojaveSizeCount] = {2592, 2048, 1600, 1024, 640};
            TInt captureWidth = 0;
            if (sizeIndex >= 0 && sizeIndex < KMojaveSizeCount)
            {
                captureWidth = captureWidths[sizeIndex];
            }
            size = TSize(captureWidth, captureWidth * 3 / 4);
            return;
        }
        if (sizeIndex != 0 || !(format & KImageFormats))
        {
            size = TSize(0, 0);
            return;
        }
        if (format == EFormatFbsBitmapColor64K)
        {
            size = TSize(KFrameWidth, KFrameHeight);
        }
        else
        {
            size = TSize(640, 480);
        }
    }

    void PrepareImageCaptureL(TFormat format, TInt sizeIndex)
    {
        LOG_CAMERA("prepare format=%x size=%d", format, sizeIndex);
        TInt sizeCount = 1;
        if (supportsMojaveSizes(format))
        {
            sizeCount = KMojaveSizeCount;
        }
        if (!(format & KImageFormats) || sizeIndex < 0 || sizeIndex >= sizeCount)
        {
            User::Leave(KErrNotSupported);
        }
        iCaptureFormat = format;
    }

    void PrepareImageCaptureL(TFormat format, TInt sizeIndex, const TRect&)
    {
        PrepareImageCaptureL(format, sizeIndex);
    }

    void CaptureImage()
    {
        enqueueEvent(ECaptureStill);
    }

    void CancelCaptureImage()
    {
        iPendingEvents = iPendingEvents & ~ECaptureStill;
    }

    void deliverStillImage()
    {
        if (iCaptureFormat == EFormatFbsBitmapColor64K && iLegacyObserver)
        {
            deliverBitmap();
            return;
        }
        deliverJpeg();
    }

    void deliverBitmap()
    {
        TPtr8 pixelBuffer = iSensorPixels->Des();
        CFbsBitmap* bitmap = new CFbsBitmap;
        TInt error = KErrNoMemory;
        if (bitmap)
        {
            error = bitmap->Create(TSize(KFrameWidth, KFrameHeight), EColor64K);
        }
        if (!error && (!iSensor.readFrame(pixelBuffer) || pixelBuffer.Length() != KFrameBytes))
        {
            error = KErrNotReady;
        }
        if (!error)
        {
            copyViewFinderFrame(*bitmap, pixelBuffer.Ptr(), EFalse);
        }
        else
        {
            delete bitmap;
            bitmap = NULL;
        }
        LOG_CAMERA("capture bitmap err=%d", error);
        iLegacyObserver->ImageReady(bitmap, NULL, error);
    }

    void deliverJpeg()
    {
        HBufC8* jpeg = HBufC8::New(KMaxJpegBytes);
        TInt error = KErrNoMemory;
        if (jpeg)
        {
            TPtr8 pixels = iSensorPixels->Des();
            TPtr8 jpegData = jpeg->Des();
            const TBool hasJpeg = iSensor.readFrame(pixels, &jpegData) && jpegData.Length() > 0;
            if (hasJpeg)
            {
                error = KErrNone;
            }
            else
            {
                error = KErrNotReady;
            }
        }
        CFbsBitmap* preview = NULL;
        if (!error && iIncludeStillPreview)
        {
            error = TImageBuffer::createPreview(preview, iSensorPixels->Ptr());
        }
        if (error)
        {
            delete jpeg;
            jpeg = NULL;
        }
        if (iBufferObserver)
        {
            iPhotoBuffer.Release();
            iPhotoBuffer.iJpeg = jpeg;
            iPhotoBuffer.iBitmap = preview;
            iPhotoBuffer.iPreview = preview;
        }
        LOG_CAMERA("capture err=%d", error);
        if (iLegacyObserver)
        {
            iLegacyObserver->ImageReady(preview, jpeg, error);
        }
        else
        {
            iBufferObserver->ImageBufferReady(iPhotoBuffer, error);
        }
    }

    void SetZoomFactorL(TInt)
    {
    }

    TInt ZoomFactor() const
    {
        return 0;
    }

    void SetDigitalZoomFactorL(TInt)
    {
    }

    TInt DigitalZoomFactor() const
    {
        return 0;
    }

    void SetContrastL(TInt contrast)
    {
        iContrast = contrast;
    }

    TInt Contrast() const
    {
        return iContrast;
    }

    void SetBrightnessL(TInt brightness)
    {
        iBrightness = brightness;
    }

    TInt Brightness() const
    {
        return iBrightness;
    }

    void SetFlashL(TFlash)
    {
    }

    TFlash Flash() const
    {
        return EFlashNone;
    }

    void SetExposureL(TExposure)
    {
    }

    TExposure Exposure() const
    {
        return EExposureAuto;
    }

    void SetWhiteBalanceL(TWhiteBalance)
    {
    }

    TWhiteBalance WhiteBalance() const
    {
        return EWBAuto;
    }

    void PrepareVideoCaptureL(TFormat, TInt, TInt, TInt, TInt)
    {
        User::Leave(KErrNotSupported);
    }

    void PrepareVideoCaptureL(TFormat, TInt, TInt, TInt, TInt, const TRect&)
    {
        User::Leave(KErrNotSupported);
    }

    void StartVideoCapture()
    {
    }

    void StopVideoCapture()
    {
    }

    TBool VideoCaptureActive() const
    {
        return EFalse;
    }

    void EnumerateVideoFrameSizes(TSize& size, TInt, TFormat) const
    {
        size = TSize(0, 0);
    }

    void EnumerateVideoFrameRates(TReal32& frameRate, TInt, TFormat, TInt, TExposure) const
    {
        frameRate = 0;
    }

    void GetFrameSize(TSize& size) const
    {
        size = TSize(KFrameWidth, KFrameHeight);
    }

    TReal32 FrameRate() const
    {
        return 10;
    }

    TInt BuffersInUse() const
    {
        return 1;
    }

    TInt FramesPerBuffer() const
    {
        return 1;
    }

    void SetJpegQuality(TInt quality)
    {
        iJpegQuality = quality;
    }

    TInt JpegQuality() const
    {
        return iJpegQuality;
    }

    TAny* CustomInterface(TUid interfaceId)
    {
        LOG_CAMERA("extension %x", interfaceId.iUid);
#ifdef IFZ_CAMERA_PDK
        if (iBufferObserver)
        {
            iFixedSettings.iCameraIndex = iCameraIndex;
            iFixedSettings.iCamera = this;
            switch (interfaceId.iUid)
            {
                case 0x1020e76d:
                    return static_cast<MCameraAdvancedSettings*>(&iFixedSettings);
                case 0x102825fa:
                    return static_cast<MCameraAdvancedSettings3*>(&iFixedSettings);
                case 0x1020e76e:
                    return static_cast<MCameraImageProcessing*>(&iFixedSettings);
                case 0x102825ee:
                    return static_cast<MCameraDirectViewFinder*>(&iFixedSettings);
                case 0x101f87cd:
                    return static_cast<MCameraOrientation*>(&iFixedSettings);
                case 0x2001e2ae:
                    return static_cast<MCameraUIOrientationOverride*>(&iFixedSettings);
                case 0x2002ea1a:
                    return static_cast<MCameraUseCaseHint*>(&iFixedSettings);
            }
        }
#endif
        if (!iMojaveRearCamera)
        {
            return NULL;
        }
        switch (interfaceId.iUid)
        {
            case 0x101f87cb:
                iMojaveFinder.iCamera = this;
                return &iMojaveFinder;
            case 0x101f87c0:
            case 0x101f87c5:
            case 0x101f87c7:
            case 0x101f87c8:
            case 0x101f87ca:
            case 0x101f87cd:
            case 0x101f87ce:
            case 0x101f87cf:
            {
                TMojaveSettings& settings = iMojaveSettings[interfaceId.iUid & 15];
                settings.iInterfaceId = interfaceId.iUid;
                return &settings;
            }
            default:
                return NULL;
        }
    }

private:
    MCameraObserver* iLegacyObserver;
    MCameraObserver2* iBufferObserver;
    CAsyncCallBack* iEventCallback;
    CPeriodic* iViewFinderTimer;
    CDirectScreenAccess* iDirectScreen;
#ifdef IFZ_CAMERA_GCE
    CCameraSurface* iSurface;
#endif
    TRect iViewFinderArea;
    TInt iCameraIndex;
    TInt iJpegQuality;
    TInt iPendingEvents;
    TInt iContrast;
    TInt iBrightness;
    TBool iMirrorViewFinder;
    TBool iFrameAvailable;
    TBool iWaitingForFirstFrame;
    TFormat iCaptureFormat;
    CFbsBitmap* iBitmap;
    HBufC8* iSensorPixels;
    TImageBuffer iViewBuffer;
    TImageBuffer iPhotoBuffer;
    RCamera93Sensor iSensor;
    TBool iMojaveRearCamera;
    TBool iIncludeStillPreview;
#ifdef IFZ_CAMERA_PDK
    TFixedSettings iFixedSettings;
#endif
    TMojaveFinder iMojaveFinder;
    TMojaveSettings iMojaveSettings[16];
};
} // namespace

EXPORT_C TInt CCamera::CamerasAvailable()
{
    LOG_CAMERA("enumerate");
    return 2;
}

EXPORT_C CCamera* CCamera::NewL(MCameraObserver& observer, TInt cameraIndex)
{
    return CPhoneCamera::openCameraL(&observer, NULL, cameraIndex);
}

EXPORT_C CCamera* CCamera::NewL(MCameraObserver2& observer, TInt cameraIndex, TInt)
{
    return CPhoneCamera::openCameraL(NULL, &observer, cameraIndex);
}

EXPORT_C CCamera* CCamera::NewDuplicateL(MCameraObserver& observer, TInt handle)
{
    return NewL(observer, handle - 1);
}

EXPORT_C CCamera* CCamera::NewDuplicateL(MCameraObserver2& observer, TInt handle)
{
    return NewL(observer, handle - 1, 0);
}

// CamMojave and the N95 device-mode handler use the older RRSensorApi.
// SysAp requests the orientation channel by ID before subscribing to it.
namespace
{
struct TSensorInfo
{
    TInt iSensorType;
    TInt iSensorId;
    TBuf<128> iSensorName;
};

class CFixedSensor : public CBase
{
public:
    virtual TInt Command()
    {
        return KErrNone;
    }

    virtual void Listen(TAny*)
    {
    }

    virtual void Stop()
    {
    }
};
} // namespace

extern "C" EXPORT_C void IFZListL(RArray<TSensorInfo>& sensors)
{
    TSensorInfo sensorInfo;
    const TBool isModeHandler = RProcess().SecureId().iId == 0x100058f3;
    if (isModeHandler)
    {
        sensorInfo.iSensorType = 0x10010fff;
        sensorInfo.iSensorId = 0x303e;
    }
    else
    {
        sensorInfo.iSensorType = 1;
        sensorInfo.iSensorId = 1;
    }
    sensorInfo.iSensorName.Copy(_L("Orientation"));
    User::LeaveIfError(sensors.Append(sensorInfo));
}

extern "C" EXPORT_C CBase* IFZNewL()
{
    return new (ELeave) CFixedSensor;
}

extern "C" EXPORT_C TInt IFZSet(TAny*, TInt)
{
    return KErrNone;
}

extern "C" EXPORT_C CBase* IFZGetL()
{
    return new (ELeave) CFixedSensor;
}

extern "C" EXPORT_C CCamera* IFZMojaveL(MCameraObserver& observer, TInt cameraIndex)
{
    return CPhoneCamera::openCameraL(&observer, NULL, cameraIndex, ETrue);
}
