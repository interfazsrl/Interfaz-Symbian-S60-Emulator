// RM-55 CamMojave recorder. The native app owns the viewfinder, file name
// and recording controls. Only an explicit Record command accepts frames.
// No microphone is opened. The video track uses the same exposure as the LCD.
#ifndef IFZ_VIDEO93_H
#define IFZ_VIDEO93_H
#include <videorecorder.h>
#include "video93_clip.h"

// The original 9.1 TLS API identifies the DLL by its entry point.
extern "C" void _E32Dll();
TAny* Dll::Tls() { return UserSvr::DllTls(TInt(&_E32Dll)); }
TInt Dll::SetTls(TAny* p) { return UserSvr::DllSetTls(TInt(&_E32Dll),p); }
void Dll::FreeTls() { UserSvr::DllFreeTls(TInt(&_E32Dll)); }

class CVideo93 : public CBase
    {
public:
    enum TEvent { EOpen, EPrepared, EFinished };
    static CVideo93* NewL(MVideoRecorderUtilityObserver& observer)
        {
        CVideo93* self=new(ELeave) CVideo93;
        CleanupStack::PushL(self);
        self->iObserver=&observer;
        self->iCallback=new(ELeave) CAsyncCallBack(TCallBack(Dispatch,self),CActive::EPriorityStandard);
        self->iFps=10;
        CleanupStack::Pop(self);
        CAMLOG("recorder ready");
        return self;
        }
    ~CVideo93()
        {
        Close();
        delete iCallback;
        }
    static TInt Dispatch(TAny* ptr)
        {
        CVideo93* self=static_cast<CVideo93*>(ptr);
        MVideoRecorderUtilityObserver* obs=self->iObserver;
        switch (self->iEvent)
            {
            case EOpen: obs->MvruoOpenComplete(self->iError); break;
            case EPrepared: obs->MvruoPrepareComplete(self->iError); break;
            case EFinished: obs->MvruoRecordComplete(self->iError); break;
            }
        return KErrNone;
        }
    void Notify(TEvent event, TInt error=KErrNone)
        {
        iEvent=event;
        iError=error;
        CAMLOG("recorder event %d err=%d",event,error);
        iCallback->CallBack();
        }
    void OpenL(const TDesC& path)
        {
        Close();
        if (path.Length()>iPath.MaxLength()) User::Leave(KErrBadName);
        iPath.Copy(path);
        iElapsed=iLast=0;
        Notify(EOpen);
        }
    TUint32 Elapsed() const
        {
        return iElapsed+(iRecording ? User::NTickCount()-iStarted : 0);
        }
    void StartL()
        {
        if (iRecording) return;
        if (!iPath.Length()) User::Leave(KErrNotReady);
        if (Dll::Tls() && Dll::Tls()!=this) User::Leave(KErrInUse);
        if (!iImage) iImage=HBufC8::NewL(RCamera93Sensor::KMaxJpeg);
        if (!iClip) iClip=CVideo93Clip::NewL(iPath,iLimit);
        User::LeaveIfError(Dll::SetTls(this));
        iStarted=User::NTickCount();
        iRecording=ETrue;
        CAMLOG("recording started");
        }
    void Pause()
        {
        if (iRecording)
            {
            iElapsed=Elapsed();
            iRecording=EFalse;
            if (Dll::Tls()==this) Dll::FreeTls();
            }
        }
    TInt Stop()
        {
        Pause();
        TInt error=KErrNone;
        if (iClip)
            {
            TRAP(error,iClip->FinishL(iElapsed));
            delete iClip;
            iClip=NULL;
            CAMLOG("recording stopped frames=%d ms=%d err=%d",iFrames,iElapsed,error);
            }
        delete iImage;
        iImage=NULL;
        iFrames=0;
        return error;
        }
    void Close()
        {
        if (iCallback) iCallback->Cancel();
        Stop();
        iPath.Zero();
        }
    static TBool Read(RCamera93Sensor& sensor,TDes8& pixels)
        {
        CVideo93* self=static_cast<CVideo93*>(Dll::Tls());
        if (!self || !self->iRecording) return sensor.Read(pixels);
        TPtr8 jpeg=self->iImage->Des();
        const TBool live=sensor.Read(pixels,&jpeg);
        const TUint32 now=self->Elapsed();
        TInt error=KErrNone;
        // The MMS profile has a small maximum clip size. Space its JPEG
        // samples according to the requested video bitrate where possible.
        const TInt interval=self->iLimit>0 && self->iLimit<1024*1024 && self->iVideoRate>0 ?
            Min(1000,Max(100,jpeg.Length()*8000/self->iVideoRate)) : 100;
        if (live && (!self->iFrames || now-self->iLast>=TUint32(interval)))
            {
            TRAP(error,self->iClip->AppendL(jpeg,now));
            if (!error)
                {
                ++self->iFrames;
                self->iLast=now;
                }
            }
        else if (!live && now-self->iLast>2500) error=KErrNotReady;
        if (error)
            {
            const TInt finish=self->Stop();
            self->Notify(EFinished,error==KErrOverflow ? finish : error);
            }
        return live;
        }
    MVideoRecorderUtilityObserver* iObserver;
    CAsyncCallBack* iCallback;
    TEvent iEvent;
    TInt iError,iLimit,iAudioRate,iVideoRate,iFrames;
    TBool iAudio,iRecording;
    TReal32 iFps;
    TSize iSize;
    TFileName iPath;
    TUint32 iStarted,iElapsed,iLast;
    HBufC8* iImage;
    CVideo93Clip* iClip;
    };

// EABI entry points used by the RM-55 camera engine. The implicit first
// argument of a member function is its recorder instance.
extern "C" {
EXPORT_C void IFZVideoLimit(CVideo93* v,TInt value) { v->iLimit=value; }
EXPORT_C void IFZVideoAudioRate(CVideo93* v,TInt value) { v->iAudioRate=value; }
EXPORT_C void IFZVideoAudio(CVideo93* v,TBool value) { v->iAudio=value; }
EXPORT_C void IFZVideoVideoRate(CVideo93* v,TInt value) { v->iVideoRate=value; }
EXPORT_C TInt IFZVideoCommand(CVideo93*,const TMMFMessageDestinationPckg&,TInt cmd,const TDesC8&,const TDesC8&)
    { CAMLOG("video command %d",cmd); return KErrNotSupported; }
EXPORT_C void IFZVideoFps(CVideo93* v,TReal32 value) { v->iFps=value; }
EXPORT_C void IFZVideoSize(CVideo93* v,const TSize& size)
    { v->iSize=size; CAMLOG("video size %dx%d",size.iWidth,size.iHeight); }
EXPORT_C CVideo93* IFZVideoNewL(MVideoRecorderUtilityObserver& obs,TInt,TInt) { return CVideo93::NewL(obs); }
EXPORT_C TInt IFZVideoStop(CVideo93* v) { return v->Stop(); }
EXPORT_C void IFZVideoClose(CVideo93* v) { v->Close(); }
EXPORT_C void IFZVideoPause(CVideo93* v) { v->Pause(); }
EXPORT_C void IFZVideoRecord(CVideo93* v)
    {
    TRAPD(error,v->StartL());
    if (error) { v->Stop(); v->Notify(CVideo93::EFinished,error); }
    }
EXPORT_C void IFZVideoPrepare(CVideo93* v)
    {
    CAMLOG("video limit=%d bitrate=%d",v->iLimit,v->iVideoRate);
    v->Notify(CVideo93::EPrepared);
    }
EXPORT_C void IFZVideoOpenL(CVideo93* v,const TDesC& file,TInt,TUid,TUid,const TDesC8&,TFourCC)
    { v->OpenL(file); }
EXPORT_C TInt IFZVideoGetRate(CVideo93* v) { return v->iAudioRate; }
EXPORT_C TBool IFZVideoGetAudio(CVideo93*) { return EFalse; }
EXPORT_C TTimeIntervalMicroSeconds IFZVideoAvailable(CVideo93* v)
    {
    const TInt perSecond=v->iVideoRate>0 ? Max(1,v->iVideoRate/8) : 64*1024;
    const TInt64 seconds=v->iLimit>0 ? Max(1,v->iLimit/perSecond) : 3600;
    return TTimeIntervalMicroSeconds(seconds*1000000);
    }
EXPORT_C TTimeIntervalMicroSeconds IFZVideoDuration(CVideo93* v)
    { return TTimeIntervalMicroSeconds(TInt64(v->Elapsed())*1000); }
}
#endif
