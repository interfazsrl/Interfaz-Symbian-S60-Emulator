// RM-55 CamMojave recorder. The native app owns the viewfinder, file name
// and recording controls. Only an explicit Record command accepts frames.
// No microphone is opened. The video track uses the same exposure as the LCD.
#ifndef IFZ_VIDEO93_H
#define IFZ_VIDEO93_H
#include <videorecorder.h>
#include "video93_clip.h"

// The original 9.1 TLS API identifies the DLL by its entry point.
extern "C" void _E32Dll();

TAny* Dll::Tls()
{
    return UserSvr::DllTls(TInt(&_E32Dll));
}

TInt Dll::SetTls(TAny* threadData)
{
    return UserSvr::DllSetTls(TInt(&_E32Dll), threadData);
}

void Dll::FreeTls()
{
    UserSvr::DllFreeTls(TInt(&_E32Dll));
}

class CVideo93 : public CBase
{
public:
    enum TEvent
    {
        EOpen,
        EPrepared,
        EFinished
    };

    static CVideo93* NewL(MVideoRecorderUtilityObserver& observer)
    {
        CVideo93* recorder = new (ELeave) CVideo93;
        CleanupStack::PushL(recorder);
        recorder->iObserver = &observer;
        recorder->iEventCallback = new (ELeave)
            CAsyncCallBack(TCallBack(dispatchEvent, recorder), CActive::EPriorityStandard);
        recorder->iFramesPerSecond = 10;
        CleanupStack::Pop(recorder);
        LOG_CAMERA("recorder ready");
        return recorder;
    }

    ~CVideo93()
    {
        closeRecorder();
        delete iEventCallback;
    }

    static TInt dispatchEvent(TAny* context)
    {
        CVideo93* recorder = static_cast<CVideo93*>(context);
        MVideoRecorderUtilityObserver* observer = recorder->iObserver;
        switch (recorder->iPendingEvent)
        {
            case EOpen:
                observer->MvruoOpenComplete(recorder->iEventError);
                break;
            case EPrepared:
                observer->MvruoPrepareComplete(recorder->iEventError);
                break;
            case EFinished:
                observer->MvruoRecordComplete(recorder->iEventError);
                break;
        }
        return KErrNone;
    }

    void notifyObserver(TEvent event, TInt error = KErrNone)
    {
        iPendingEvent = event;
        iEventError = error;
        LOG_CAMERA("recorder event %d err=%d", event, error);
        iEventCallback->CallBack();
    }

    void openRecordingL(const TDesC& path)
    {
        closeRecorder();
        if (path.Length() > iPath.MaxLength())
        {
            User::Leave(KErrBadName);
        }
        iPath.Copy(path);
        iLastFrameMilliseconds = 0;
        iElapsedMilliseconds = 0;
        notifyObserver(EOpen);
    }

    TUint32 elapsedMilliseconds() const
    {
        if (!iRecording)
        {
            return iElapsedMilliseconds;
        }
        const TUint32 currentSegmentMilliseconds = User::NTickCount() - iStartTick;
        return iElapsedMilliseconds + currentSegmentMilliseconds;
    }

    void startRecordingL()
    {
        if (iRecording)
        {
            return;
        }
        if (!iPath.Length())
        {
            User::Leave(KErrNotReady);
        }
        if (Dll::Tls() && Dll::Tls() != this)
        {
            User::Leave(KErrInUse);
        }
        if (!iJpegBuffer)
        {
            iJpegBuffer = HBufC8::NewL(RCamera93Sensor::KMaxJpegBytes);
        }
        if (!iClip)
        {
            iClip = CVideo93Clip::NewL(iPath, iMaximumClipBytes);
        }
        User::LeaveIfError(Dll::SetTls(this));
        iStartTick = User::NTickCount();
        iRecording = ETrue;
        LOG_CAMERA("recording started");
    }

    void pauseRecording()
    {
        if (iRecording)
        {
            iElapsedMilliseconds = elapsedMilliseconds();
            iRecording = EFalse;
            if (Dll::Tls() == this)
            {
                Dll::FreeTls();
            }
        }
    }

    TInt stopRecording()
    {
        pauseRecording();
        TInt error = KErrNone;
        if (iClip)
        {
            TRAP(error, iClip->FinishL(iElapsedMilliseconds));
            delete iClip;
            iClip = NULL;
            LOG_CAMERA("recording stopped frames=%d ms=%d err=%d", iFrameCount,
                       iElapsedMilliseconds, error);
        }
        delete iJpegBuffer;
        iJpegBuffer = NULL;
        iFrameCount = 0;
        return error;
    }

    void closeRecorder()
    {
        if (iEventCallback)
        {
            iEventCallback->Cancel();
        }
        stopRecording();
        iPath.Zero();
    }

    // The MMS profile has a small maximum clip size. Space its JPEG
    // samples according to the requested video bitrate where possible.
    TInt sampleIntervalMilliseconds(TInt jpegBytes) const
    {
        const TInt minimumInterval = 100;
        const TInt maximumInterval = 1000;
        const TInt mmsLimitBytes = 1024 * 1024;
        if (iMaximumClipBytes <= 0 || iMaximumClipBytes >= mmsLimitBytes || iVideoBitrate <= 0)
        {
            return minimumInterval;
        }
        const TInt requestedInterval = jpegBytes * 8000 / iVideoBitrate;
        return Min(maximumInterval, Max(minimumInterval, requestedInterval));
    }

    static TBool readSensorFrame(RCamera93Sensor& sensor, TDes8& pixels)
    {
        CVideo93* recorder = static_cast<CVideo93*>(Dll::Tls());
        if (!recorder || !recorder->iRecording)
        {
            return sensor.readFrame(pixels);
        }
        TPtr8 jpeg = recorder->iJpegBuffer->Des();
        const TBool frameAvailable = sensor.readFrame(pixels, &jpeg);
        const TUint32 elapsedTime = recorder->elapsedMilliseconds();
        const TUint32 timeSinceLastFrame = elapsedTime - recorder->iLastFrameMilliseconds;
        const TUint32 frameTimeoutMilliseconds = 2500;
        TInt error = KErrNone;
        const TInt intervalMilliseconds = recorder->sampleIntervalMilliseconds(jpeg.Length());
        if (frameAvailable &&
            (!recorder->iFrameCount || timeSinceLastFrame >= TUint32(intervalMilliseconds)))
        {
            TRAP(error, recorder->iClip->AppendL(jpeg, elapsedTime));
            if (!error)
            {
                recorder->iFrameCount = recorder->iFrameCount + 1;
                recorder->iLastFrameMilliseconds = elapsedTime;
            }
        }
        else if (!frameAvailable && timeSinceLastFrame > frameTimeoutMilliseconds)
        {
            error = KErrNotReady;
        }
        if (error)
        {
            const TInt finalizationError = recorder->stopRecording();
            if (error == KErrOverflow)
            {
                error = finalizationError;
            }
            recorder->notifyObserver(EFinished, error);
        }
        return frameAvailable;
    }

    MVideoRecorderUtilityObserver* iObserver;
    CAsyncCallBack* iEventCallback;
    TEvent iPendingEvent;
    TInt iEventError;
    TInt iMaximumClipBytes;
    TInt iAudioBitrate;
    TInt iVideoBitrate;
    TInt iFrameCount;
    TBool iAudioEnabled;
    TBool iRecording;
    TReal32 iFramesPerSecond;
    TSize iFrameSize;
    TFileName iPath;
    TUint32 iStartTick;
    TUint32 iElapsedMilliseconds;
    TUint32 iLastFrameMilliseconds;
    HBufC8* iJpegBuffer;
    CVideo93Clip* iClip;
};

// EABI entry points used by the RM-55 camera engine. The implicit first
// argument of a member function is its recorder instance.
extern "C"
{
    EXPORT_C void IFZVideoLimit(CVideo93* recorder, TInt maximumBytes)
    {
        recorder->iMaximumClipBytes = maximumBytes;
    }

    EXPORT_C void IFZVideoAudioRate(CVideo93* recorder, TInt bitrate)
    {
        recorder->iAudioBitrate = bitrate;
    }

    EXPORT_C void IFZVideoAudio(CVideo93* recorder, TBool enabled)
    {
        recorder->iAudioEnabled = enabled;
    }

    EXPORT_C void IFZVideoVideoRate(CVideo93* recorder, TInt bitrate)
    {
        recorder->iVideoBitrate = bitrate;
    }

    EXPORT_C TInt IFZVideoCommand(CVideo93*, const TMMFMessageDestinationPckg&, TInt command,
                                  const TDesC8&, const TDesC8&)
    {
        LOG_CAMERA("video command %d", command);
        return KErrNotSupported;
    }

    EXPORT_C void IFZVideoFps(CVideo93* recorder, TReal32 framesPerSecond)
    {
        recorder->iFramesPerSecond = framesPerSecond;
    }

    EXPORT_C void IFZVideoSize(CVideo93* recorder, const TSize& frameSize)
    {
        recorder->iFrameSize = frameSize;
        LOG_CAMERA("video size %dx%d", frameSize.iWidth, frameSize.iHeight);
    }

    EXPORT_C CVideo93* IFZVideoNewL(MVideoRecorderUtilityObserver& observer, TInt, TInt)
    {
        return CVideo93::NewL(observer);
    }

    EXPORT_C TInt IFZVideoStop(CVideo93* recorder)
    {
        return recorder->stopRecording();
    }

    EXPORT_C void IFZVideoClose(CVideo93* recorder)
    {
        recorder->closeRecorder();
    }

    EXPORT_C void IFZVideoPause(CVideo93* recorder)
    {
        recorder->pauseRecording();
    }

    EXPORT_C void IFZVideoRecord(CVideo93* recorder)
    {
        TRAPD(error, recorder->startRecordingL());
        if (error)
        {
            recorder->stopRecording();
            recorder->notifyObserver(CVideo93::EFinished, error);
        }
    }

    EXPORT_C void IFZVideoPrepare(CVideo93* recorder)
    {
        LOG_CAMERA("video limit=%d bitrate=%d", recorder->iMaximumClipBytes,
                   recorder->iVideoBitrate);
        recorder->notifyObserver(CVideo93::EPrepared);
    }

    EXPORT_C void IFZVideoOpenL(CVideo93* recorder, const TDesC& filePath, TInt, TUid, TUid,
                                const TDesC8&, TFourCC)
    {
        recorder->openRecordingL(filePath);
    }

    EXPORT_C TInt IFZVideoGetRate(CVideo93* recorder)
    {
        return recorder->iAudioBitrate;
    }

    EXPORT_C TBool IFZVideoGetAudio(CVideo93*)
    {
        return EFalse;
    }

    EXPORT_C TTimeIntervalMicroSeconds IFZVideoAvailable(CVideo93* recorder)
    {
        TInt bytesPerSecond = 64 * 1024;
        if (recorder->iVideoBitrate > 0)
        {
            bytesPerSecond = Max(1, recorder->iVideoBitrate / 8);
        }
        TInt64 availableSeconds = 3600;
        if (recorder->iMaximumClipBytes > 0)
        {
            availableSeconds = Max(1, recorder->iMaximumClipBytes / bytesPerSecond);
        }
        return TTimeIntervalMicroSeconds(availableSeconds * 1000000);
    }

    EXPORT_C TTimeIntervalMicroSeconds IFZVideoDuration(CVideo93* recorder)
    {
        return TTimeIntervalMicroSeconds(TInt64(recorder->elapsedMilliseconds()) * 1000);
    }
}
#endif
