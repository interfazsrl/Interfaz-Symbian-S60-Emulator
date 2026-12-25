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

_LIT(accessPointName, "Interfaz Internet");
_LIT(packetNetworkName, "internet");

static TUint32 findPacketModemL(CCommsDatabase& database)
{
    CCommsDbTableView* tableView = database.OpenTableLC(TPtrC(MODEM_BEARER));
    TUint32 modemId = 0;
    for (TInt recordResult = tableView->GotoFirstRecord(); recordResult == KErrNone;
         recordResult = tableView->GotoNextRecord())
    {
        TBuf<128> networkInterface;
        TBuf<128> modemName;
        TRAP_IGNORE(tableView->ReadTextL(TPtrC(MODEM_NIF_NAME), networkInterface));
        tableView->ReadTextL(TPtrC(COMMDB_NAME), modemName);
        if (networkInterface.FindF(_L("rawip")) >= 0 || modemName.CompareF(_L("GPRS Modem")) == 0)
        {
            tableView->ReadUintL(TPtrC(COMMDB_ID), modemId);
            break;
        }
    }
    CleanupStack::PopAndDestroy(tableView);
    if (!modemId)
    {
        User::Leave(KErrNotSupported);
    }
    return modemId;
}

static TUint32 insertNamedRecordL(CCommsDbTableView& table)
{
    TUint32 recordId;
    User::LeaveIfError(table.InsertRecord(recordId));
    table.WriteTextL(TPtrC(COMMDB_NAME), accessPointName);
    return recordId;
}

static TUint32 createAccessPointL(CCommsDatabase& database, TUint32 modemId)
{
    CCommsDbTableView* tableView = database.OpenTableLC(TPtrC(NETWORK));
    TUint32 networkId = insertNamedRecordL(*tableView);
    User::LeaveIfError(tableView->PutRecordChanges());
    CleanupStack::PopAndDestroy(tableView);

    tableView = database.OpenTableLC(TPtrC(OUTGOING_GPRS));
    TUint32 serviceId = insertNamedRecordL(*tableView);
    tableView->WriteLongTextL(TPtrC(GPRS_APN), packetNetworkName);
    tableView->WriteUintL(TPtrC(GPRS_PDP_TYPE), 0);
    tableView->WriteTextL(TPtrC(GPRS_IF_NETWORKS), _L("ip"));
    tableView->WriteBoolL(TPtrC(GPRS_IF_PROMPT_FOR_AUTH), EFalse);
    tableView->WriteBoolL(TPtrC(GPRS_IP_ADDR_FROM_SERVER), ETrue);
    tableView->WriteBoolL(TPtrC(GPRS_IP_DNS_ADDR_FROM_SERVER), ETrue);
    tableView->WriteBoolL(TPtrC(GPRS_DISABLE_PLAIN_TEXT_AUTH), EFalse);
    tableView->WriteUintL(TPtrC(GPRS_AP_TYPE), 2);
    User::LeaveIfError(tableView->PutRecordChanges());
    CleanupStack::PopAndDestroy(tableView);

    tableView = database.OpenTableLC(TPtrC(IAP));
    TUint32 accessPointId = insertNamedRecordL(*tableView);
    tableView->WriteTextL(TPtrC(IAP_SERVICE_TYPE), TPtrC(OUTGOING_GPRS));
    tableView->WriteUintL(TPtrC(IAP_SERVICE), serviceId);
    tableView->WriteTextL(TPtrC(IAP_BEARER_TYPE), TPtrC(MODEM_BEARER));
    tableView->WriteUintL(TPtrC(IAP_BEARER), modemId);
    tableView->WriteUintL(TPtrC(IAP_NETWORK), networkId);
    tableView->WriteUintL(TPtrC(IAP_NETWORK_WEIGHTING), 0);
    tableView->WriteUintL(TPtrC(IAP_LOCATION), 2);
    User::LeaveIfError(tableView->PutRecordChanges());
    CleanupStack::PopAndDestroy(tableView);
    return accessPointId;
}

static TUint32 findAccessPointL(CCommsDatabase& database)
{
    TUint32 accessPointId = 0;
    CCommsDbTableView* tableView =
        database.OpenViewMatchingTextLC(TPtrC(IAP), TPtrC(COMMDB_NAME), accessPointName);
    TInt result = tableView->GotoFirstRecord();
    if (result == KErrNone)
    {
        TBuf<128> serviceType;
        tableView->ReadTextL(TPtrC(IAP_SERVICE_TYPE), serviceType);
        if (serviceType.CompareF(TPtrC(OUTGOING_GPRS)))
        {
            User::Leave(KErrAlreadyExists);
        }
        tableView->ReadUintL(TPtrC(COMMDB_ID), accessPointId);
    }
    else if (result != KErrNotFound)
    {
        User::Leave(result);
    }
    CleanupStack::PopAndDestroy(tableView);
    return accessPointId;
}

static TUint32 ensureAccessPointL()
{
    CCommsDatabase* database = CCommsDatabase::NewL(EDatabaseTypeIAP);
    CleanupStack::PushL(database);
    TUint32 accessPointId = findAccessPointL(*database);
    if (!accessPointId)
    {
        TUint32 modemId = findPacketModemL(*database);
        User::LeaveIfError(database->BeginTransaction());
        TRAPD(error, accessPointId = createAccessPointL(*database, modemId));
        if (error == KErrNone)
        {
            error = database->CommitTransaction();
        }
        if (error != KErrNone)
        {
            database->RollbackTransaction();
            User::Leave(error);
        }
    }
    CleanupStack::PopAndDestroy(database);
    return accessPointId;
}

#ifdef IFZ_SNAP
static void addConnectionMethodL(RCmManagerExt& manager, RCmDestinationExt& destination,
                                 TUint32 accessPointId)
{
    RCmConnectionMethodExt connectionMethod = manager.ConnectionMethodL(accessPointId);
    CleanupClosePushL(connectionMethod);
    TRAPD(error, destination.AddConnectionMethodL(connectionMethod));
    if (error == KErrNone)
    {
        destination.UpdateL();
    }
    else if (error != KErrAlreadyExists)
    {
        User::Leave(error);
    }
    CleanupStack::PopAndDestroy(&connectionMethod);
}

static void addToInternetDestinationL(TUint32 accessPointId)
{
    RCmManagerExt manager;
    manager.OpenL();
    CleanupClosePushL(manager);

    RArray<TUint32> destinationIds;
    CleanupClosePushL(destinationIds);
    manager.AllDestinationsL(destinationIds);

    for (TInt destinationIndex = 0; destinationIndex < destinationIds.Count();
         destinationIndex = destinationIndex + 1)
    {
        RCmDestinationExt destination = manager.DestinationL(destinationIds[destinationIndex]);
        CleanupClosePushL(destination);
        TBool isInternetDestination = destination.MetadataL(CMManager::ESnapMetadataInternet);
        if (!isInternetDestination)
        {
            TRAP_IGNORE(isInternetDestination =
                            destination.MetadataL(CMManager::ESnapMetadataPurpose) ==
                            CMManager::ESnapPurposeInternet);
        }
        if (isInternetDestination)
        {
            addConnectionMethodL(manager, destination, accessPointId);
        }
        CleanupStack::PopAndDestroy(&destination);
        if (isInternetDestination)
        {
            break;
        }
    }
    CleanupStack::PopAndDestroy(&destinationIds);
    CleanupStack::PopAndDestroy(&manager);
}
#endif

static void waitForRequestL(TRequestStatus& requestStatus)
{
    User::WaitForRequest(requestStatus);
    User::LeaveIfError(requestStatus.Int());
}

// Explicit diagnostic only. Normal access-point provisioning never contacts a site.
static void testConnectionL(TUint32 accessPointId)
{
    RSocketServ socketServer;
    User::LeaveIfError(socketServer.Connect());
    CleanupClosePushL(socketServer);

    RConnection connection;
    User::LeaveIfError(connection.Open(socketServer));
    CleanupClosePushL(connection);
    TCommDbConnPref connectionPreferences;
    connectionPreferences.SetIapId(accessPointId);
    connectionPreferences.SetDialogPreference(ECommDbDialogPrefDoNotPrompt);
    TRequestStatus requestStatus;
    connection.Start(connectionPreferences, requestStatus);
    waitForRequestL(requestStatus);
    RDebug::Printf("IFZAP: packet data connected");

    RHostResolver resolver;
    User::LeaveIfError(resolver.Open(socketServer, KAfInet, KProtocolInetUdp, connection));
    CleanupClosePushL(resolver);
    TNameEntry hostEntry;
    User::LeaveIfError(resolver.GetByName(_L("example.com"), hostEntry));
    RDebug::Printf("IFZAP: DNS resolved");
    TInetAddr address = TInetAddr::Cast(hostEntry().iAddr);
    address.SetPort(80);

    RSocket socket;
    User::LeaveIfError(
        socket.Open(socketServer, KAfInet, KSockStream, KProtocolInetTcp, connection));
    CleanupClosePushL(socket);
    socket.Connect(address, requestStatus);
    waitForRequestL(requestStatus);
    socket.Write(_L8("GET / HTTP/1.0\r\nHost: example.com\r\nConnection: close\r\n\r\n"),
                 requestStatus);
    waitForRequestL(requestStatus);

    TBuf8<12> response;
    socket.Read(response, requestStatus);
    waitForRequestL(requestStatus);
    if (response.Length() != 12 || response.Left(5) != _L8("HTTP/"))
    {
        User::Leave(KErrCorrupt);
    }
    RDebug::Printf("IFZAP: HTTP %c%c%c", response[9], response[10], response[11]);
    if (response.Mid(9) != _L8("200"))
    {
        User::Leave(KErrGeneral);
    }
    CleanupStack::PopAndDestroy(4, &socketServer);
}

GLDEF_C TInt Main()
{
    CTrapCleanup* trapCleanup = CTrapCleanup::New();
    if (!trapCleanup)
    {
        return KErrNoMemory;
    }

    TUint32 accessPointId = 0;
    TRAPD(error, accessPointId = ensureAccessPointL());
    RDebug::Printf("IFZAP: IAP %d result %d", accessPointId, error);
#ifdef IFZ_SNAP
    if (!error)
    {
        TRAPD(destinationError, addToInternetDestinationL(accessPointId));
        RDebug::Printf("IFZAP: destination %d", destinationError);
    }
#endif
    if (!error && User::CommandLineLength() == 6)
    {
        TBuf<6> commandLine;
        User::CommandLine(commandLine);
        if (commandLine == _L("--test"))
        {
            TRAP(error, testConnectionL(accessPointId));
            RDebug::Printf("IFZAP: diagnostic result %d", error);
        }
    }
    delete trapCleanup;
    return error;
}
