// Nokia HCI v1 on S60 3rd/5th Edition uses the BC02 UART channel.
// This adapter implements only that driver's EUSER imports in Hci.dll.
// The native Bluetooth stack continues to own protocols, pairing and UI.
#include <e32base.h>
#include <e32svr.h>

extern "C" void _E32Dll();
static inline void Barrier() { __asm__ volatile("":::"memory"); }

class CBtPort : public CBase
    {
public:
    enum { KPage=4096, KFrame=1984 };
    struct TWire
        {
        char iTag[16];
        TUint32 iToken,iOwner;
        volatile TUint32 iOpen,iBusy,iTx,iRx;
        TUint8 iUp[KFrame],iDown[KFrame];
        };
    static CBtPort* Get() { return static_cast<CBtPort*>(UserSvr::DllTls(TInt(&_E32Dll))); }
    static TInt Tick(TAny* p)
        {
        static_cast<CBtPort*>(p)->Pump();
        return 1;
        }
    TInt Open(RHandleBase* channel)
        {
        TInt err=iChunk.CreateLocal(KPage,KPage);
        if (err) return err;
        iWire=reinterpret_cast<TWire*>(iChunk.Base());
        Mem::FillZ(iWire,KPage);
        iPoll=CPeriodic::New(CActive::EPriorityStandard);
        if (!iPoll) return KErrNoMemory;
        err=UserSvr::DllSetTls(TInt(&_E32Dll),this);
        if (err) return err;
        iChannel=channel;
        Mem::Copy(iWire->iTag,"IFZ.NOKIA.BT.001",16);
        iWire->iToken=User::FastCounter()|1u;
        iWire->iOwner=RThread().Id().Id()^(TUint32)this;
        Barrier();
        iWire->iOpen=iWire->iToken;
        RDebug::Printf("IFZBT: open");
        return KErrNone;
        }
    ~CBtPort()
        {
        if (Get()==this) UserSvr::DllFreeTls(TInt(&_E32Dll));
        if (iPoll) iPoll->Cancel();
        delete iPoll;
        if (iRead) User::RequestComplete(iRead,KErrCancel);
        if (iWrite) User::RequestComplete(iWrite,KErrCancel);
        if (iWire)
            {
            iWire->iOpen=0;
            Barrier();
            for (TInt i=0;i<80 && iWire->iBusy;++i) User::After(1000);
            iWire->iToken=0;
            }
        iChunk.Close();
        }
    void Cancel(TInt mask)
        {
        if ((mask&1) && iRead) User::RequestComplete(iRead,KErrCancel);
        if ((mask&2) && iWrite) User::RequestComplete(iWrite,KErrCancel);
        }
    void Pump()
        {
        if (iWrite && !iWire->iTx)
            {
            Mem::Copy(iWire->iUp,iOutgoing.Ptr(),iOutgoing.Length());
            Barrier();
            iWire->iTx=iOutgoing.Length();
            User::RequestComplete(iWrite,KErrNone);
            }
        const TInt size=iWire->iRx;
        if (iRead && size)
            {
            Barrier();
            TInt err=KErrOverflow;
            // Older phones read the H4+ type, header and payload separately,
            // with a pad byte on odd-sized UART frames. Newer clients ask
            // BC02 for an entire packet in a single descriptor.
            if (!iCursor)
                {
                iPadded=size;
                if (size>0 && size<KFrame && (size&1) && iExpected==1)
                    iWire->iDown[iPadded++]=0;
                }
            const TInt length=Min(iPadded-iCursor,iExpected);
            if (size>0 && size<=KFrame && length>0 && length<=iIncoming->MaxLength())
                {
                iIncoming->Copy(iWire->iDown+iCursor,length);
                iCursor+=length;
                err=KErrNone;
                }
            if (err || iCursor==iPadded)
                {
                iCursor=0;
                Barrier();
                iWire->iRx=0;
                }
            User::RequestComplete(iRead,err);
            }
        }
    void Request(TInt op,TRequestStatus* status,TAny* des,TInt* length)
        {
        *status=KRequestPending;
        if (op==2) { User::RequestComplete(status,KErrNone); return; }
        if (!des || (op!=0 && op!=1)) { User::RequestComplete(status,KErrNotSupported); return; }
        if (op==0 && !iRead)
            {
            iRead=status;
            iIncoming=static_cast<TDes8*>(des);
            iExpected=length && *length>0 ? *length : iIncoming->MaxLength();
            }
        else if (op==1 && !iWrite)
            {
            // Only the bytes remain stable while BC02 is busy. Hci.dll can
            // pass a temporary stack descriptor when issuing consecutive writes.
            const TDesC8& data=*static_cast<TDesC8*>(des);
            if (data.Length()<=0 || data.Length()>KFrame)
                { User::RequestComplete(status,KErrOverflow); return; }
            iOutgoing.Copy(data);
            iWrite=status;
            }
        else { User::RequestComplete(status,KErrInUse); return; }
        Pump();
        if (!iPoll->IsActive()) iPoll->Start(3000,3000,TCallBack(Tick,this));
        }
    RHandleBase* iChannel;
    RChunk iChunk;
    TWire* iWire;
    CPeriodic* iPoll;
    TRequestStatus* iRead;
    TRequestStatus* iWrite;
    TInt iExpected,iCursor,iPadded;
    TDes8* iIncoming;
    TBuf8<KFrame> iOutgoing;
    TBuf8<52> iConfig;
    };

extern "C" {
EXPORT_C TInt IFZBtLoadLogical(const TDesC& name)
    { return name.CompareF(_L("BC02"))==0 ? KErrNone : User::LoadLogicalDevice(name); }
EXPORT_C TInt IFZBtLoadPhysical(const TDesC& name)
    { return name.CompareF(_L("BC02_UART1"))==0 ? KErrNone : User::LoadPhysicalDevice(name); }
EXPORT_C TInt IFZBtOpen(RHandleBase* channel,const TDesC& name,const TVersion&,TInt,const TDesC*,const TDesC8*,TInt)
    {
    if (name.CompareF(_L("BC02"))) return KErrNotSupported;
    if (CBtPort::Get()) return KErrInUse;
    CBtPort* port=new CBtPort;
    if (!port) return KErrNoMemory;
    TInt err=port->Open(channel);
    if (err) delete port;
    return err;
    }
EXPORT_C void IFZBtClose(RHandleBase* h)
    {
    CBtPort* p=CBtPort::Get();
    if (p && p->iChannel==h) delete p;
    else h->Close();
    }
EXPORT_C void IFZBtCancel(RHandleBase*,TUint mask)
    {
    CBtPort* p=CBtPort::Get();
    if (p) p->Cancel(mask);
    }
EXPORT_C TInt IFZBtControlTwo(RHandleBase*,TInt op,TAny* a,TAny*)
    {
    CBtPort* p=CBtPort::Get();
    if (!p) return KErrNotReady;
    if (op==3) return 1; // CTS
    if (op==0 && a && p->iConfig.Length()) static_cast<TDes8*>(a)->Copy(p->iConfig);
    if (op==1 && a) p->iConfig.Copy(static_cast<TDesC8*>(a)->Left(52));
    if (op==11 && !a) p->Cancel(1);
    return KErrNone;
    }
EXPORT_C TInt IFZBtControlOne(RHandleBase* h,TInt op,TAny* a) { return IFZBtControlTwo(h,op,a,NULL); }
EXPORT_C TInt IFZBtControl(RHandleBase* h,TInt op) { return IFZBtControlTwo(h,op,NULL,NULL); }
EXPORT_C void IFZBtRequestTwo(RHandleBase*,TInt op,TRequestStatus* status,TAny* des,TInt* length)
    {
    CBtPort* p=CBtPort::Get();
    if (p) p->Request(op,status,des,length);
    else { *status=KRequestPending; User::RequestComplete(status,KErrNotReady); }
    }
EXPORT_C void IFZBtRequest(RHandleBase* h,TInt op,TRequestStatus* status)
    { IFZBtRequestTwo(h,op,status,NULL,NULL); }
}
