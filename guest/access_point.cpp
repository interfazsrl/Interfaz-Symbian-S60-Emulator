// Configure only the emulator's own packet-data access point through Symbian.
// The modem and network schemas follow Qembian's src/n95apps/netap.
#include <e32base.h>
#include <e32debug.h>
#include <commdb.h>
#include <cdbcols.h>
#include <commdbconnpref.h>
#include <es_sock.h>
#include <in_sock.h>
#ifdef IFZ_SNAP
#include <cmmanagerext.h>
#include <cmdestinationext.h>
#endif
#include "entry.inc"

_LIT(KName, "Interfaz Internet");
_LIT(KApn, "internet");

static TUint32 PacketModemL(CCommsDatabase& db)
    {
    CCommsDbTableView* v=db.OpenTableLC(TPtrC(MODEM_BEARER));
    TUint32 id=0;
    for (TInt r=v->GotoFirstRecord(); r==KErrNone; r=v->GotoNextRecord())
        {
        TBuf<128> nif, name;
        TRAP_IGNORE(v->ReadTextL(TPtrC(MODEM_NIF_NAME), nif));
        v->ReadTextL(TPtrC(COMMDB_NAME), name);
        if (nif.FindF(_L("rawip"))>=0 || name.CompareF(_L("GPRS Modem"))==0)
            {
            v->ReadUintL(TPtrC(COMMDB_ID), id);
            break;
            }
        }
    CleanupStack::PopAndDestroy(v);
    if (!id) User::Leave(KErrNotSupported);
    return id;
    }

static TUint32 InsertL(CCommsDbTableView& table)
    {
    TUint32 id;
    User::LeaveIfError(table.InsertRecord(id));
    table.WriteTextL(TPtrC(COMMDB_NAME), KName);
    return id;
    }

static TUint32 CreateL(CCommsDatabase& db, TUint32 bearer)
    {
    CCommsDbTableView* v=db.OpenTableLC(TPtrC(NETWORK));
    TUint32 network=InsertL(*v);
    User::LeaveIfError(v->PutRecordChanges());
    CleanupStack::PopAndDestroy(v);

    v=db.OpenTableLC(TPtrC(OUTGOING_GPRS));
    TUint32 service=InsertL(*v);
    v->WriteLongTextL(TPtrC(GPRS_APN), KApn);
    v->WriteUintL(TPtrC(GPRS_PDP_TYPE), 0);
    v->WriteTextL(TPtrC(GPRS_IF_NETWORKS), _L("ip"));
    v->WriteBoolL(TPtrC(GPRS_IF_PROMPT_FOR_AUTH), EFalse);
    v->WriteBoolL(TPtrC(GPRS_IP_ADDR_FROM_SERVER), ETrue);
    v->WriteBoolL(TPtrC(GPRS_IP_DNS_ADDR_FROM_SERVER), ETrue);
    v->WriteBoolL(TPtrC(GPRS_DISABLE_PLAIN_TEXT_AUTH), EFalse);
    v->WriteUintL(TPtrC(GPRS_AP_TYPE), 2);
    User::LeaveIfError(v->PutRecordChanges());
    CleanupStack::PopAndDestroy(v);

    v=db.OpenTableLC(TPtrC(IAP));
    TUint32 id=InsertL(*v);
    v->WriteTextL(TPtrC(IAP_SERVICE_TYPE), TPtrC(OUTGOING_GPRS));
    v->WriteUintL(TPtrC(IAP_SERVICE), service);
    v->WriteTextL(TPtrC(IAP_BEARER_TYPE), TPtrC(MODEM_BEARER));
    v->WriteUintL(TPtrC(IAP_BEARER), bearer);
    v->WriteUintL(TPtrC(IAP_NETWORK), network);
    v->WriteUintL(TPtrC(IAP_NETWORK_WEIGHTING), 0);
    v->WriteUintL(TPtrC(IAP_LOCATION), 2);
    User::LeaveIfError(v->PutRecordChanges());
    CleanupStack::PopAndDestroy(v);
    return id;
    }

static TUint32 EnsureL()
    {
    CCommsDatabase* db=CCommsDatabase::NewL(EDatabaseTypeIAP);
    CleanupStack::PushL(db);
    TUint32 id=0;
    CCommsDbTableView* v=db->OpenViewMatchingTextLC(TPtrC(IAP), TPtrC(COMMDB_NAME), KName);
    TInt result=v->GotoFirstRecord();
    if (result==KErrNone)
        {
        TBuf<128> type;
        v->ReadTextL(TPtrC(IAP_SERVICE_TYPE), type);
        if (type.CompareF(TPtrC(OUTGOING_GPRS))) User::Leave(KErrAlreadyExists);
        v->ReadUintL(TPtrC(COMMDB_ID), id);
        }
    else if (result!=KErrNotFound) User::Leave(result);
    CleanupStack::PopAndDestroy(v);
    if (!id)
        {
        TUint32 bearer=PacketModemL(*db);
        User::LeaveIfError(db->BeginTransaction());
        TRAPD(err, id=CreateL(*db, bearer));
        if (err==KErrNone) err=db->CommitTransaction();
        if (err!=KErrNone)
            {
            db->RollbackTransaction();
            User::Leave(err);
            }
        }
    CleanupStack::PopAndDestroy(db);
    return id;
    }

#ifdef IFZ_SNAP
static void AddToInternetL(TUint32 id)
    {
    RCmManagerExt cm;
    cm.OpenL();
    CleanupClosePushL(cm);
    RArray<TUint32> ids;
    CleanupClosePushL(ids);
    cm.AllDestinationsL(ids);
    for (TInt i=0; i<ids.Count(); ++i)
        {
        RCmDestinationExt dest=cm.DestinationL(ids[i]);
        CleanupClosePushL(dest);
        TBool internet=dest.MetadataL(CMManager::ESnapMetadataInternet);
        if (!internet)
            {
            TRAP_IGNORE(internet=dest.MetadataL(CMManager::ESnapMetadataPurpose)==CMManager::ESnapPurposeInternet);
            }
        if (internet)
            {
            RCmConnectionMethodExt method=cm.ConnectionMethodL(id);
            CleanupClosePushL(method);
            TRAPD(err, dest.AddConnectionMethodL(method));
            if (err==KErrNone) dest.UpdateL();
            else if (err!=KErrAlreadyExists) User::Leave(err);
            CleanupStack::PopAndDestroy(&method);
            }
        CleanupStack::PopAndDestroy(&dest);
        if (internet) break;
        }
    CleanupStack::PopAndDestroy(&ids);
    CleanupStack::PopAndDestroy(&cm);
    }
#endif

// Explicit diagnostic only. Normal access-point provisioning never contacts a site.
static void ProbeL(TUint32 id)
    {
    RSocketServ service;
    User::LeaveIfError(service.Connect());
    CleanupClosePushL(service);
    RConnection connection;
    User::LeaveIfError(connection.Open(service));
    CleanupClosePushL(connection);
    TCommDbConnPref prefs;
    prefs.SetIapId(id);
    prefs.SetDialogPreference(ECommDbDialogPrefDoNotPrompt);
    TRequestStatus status;
    connection.Start(prefs, status);
    User::WaitForRequest(status);
    User::LeaveIfError(status.Int());
    RDebug::Printf("IFZAP: packet data connected");
    RHostResolver resolver;
    User::LeaveIfError(resolver.Open(service, KAfInet, KProtocolInetUdp, connection));
    CleanupClosePushL(resolver);
    TNameEntry entry;
    User::LeaveIfError(resolver.GetByName(_L("example.com"), entry));
    RDebug::Printf("IFZAP: DNS resolved");
    TInetAddr address=TInetAddr::Cast(entry().iAddr);
    address.SetPort(80);
    RSocket socket;
    User::LeaveIfError(socket.Open(service, KAfInet, KSockStream, KProtocolInetTcp, connection));
    CleanupClosePushL(socket);
    socket.Connect(address, status);
    User::WaitForRequest(status);
    User::LeaveIfError(status.Int());
    socket.Write(_L8("GET / HTTP/1.0\r\nHost: example.com\r\nConnection: close\r\n\r\n"), status);
    User::WaitForRequest(status);
    User::LeaveIfError(status.Int());
    TBuf8<12> reply;
    socket.Read(reply, status);
    User::WaitForRequest(status);
    User::LeaveIfError(status.Int());
    if (reply.Length()!=12 || reply.Left(5)!=_L8("HTTP/")) User::Leave(KErrCorrupt);
    RDebug::Printf("IFZAP: HTTP %c%c%c",reply[9],reply[10],reply[11]);
    if (reply.Mid(9)!=_L8("200")) User::Leave(KErrGeneral);
    CleanupStack::PopAndDestroy(4, &service);
    }

GLDEF_C TInt Main()
    {
    CTrapCleanup* tc=CTrapCleanup::New();
    if (!tc) return KErrNoMemory;
    TUint32 id=0;
    TRAPD(err, id=EnsureL());
    RDebug::Printf("IFZAP: IAP %d result %d",id,err);
#ifdef IFZ_SNAP
    if (!err)
        {
        TRAPD(status, AddToInternetL(id));
        RDebug::Printf("IFZAP: destination %d",status);
        }
#endif
    if (!err && User::CommandLineLength()==6)
        {
        TBuf<6> args;
        User::CommandLine(args);
        if (args==_L("--test"))
            {
            TRAP(err, ProbeL(id));
            RDebug::Printf("IFZAP: diagnostic result %d",err);
            }
        }
    delete tc;
    return err;
    }
