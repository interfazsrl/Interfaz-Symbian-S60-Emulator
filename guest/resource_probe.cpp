// One read-only sample for the Resources window. Return data to the existing
// phone agent through boot-local properties, without writing a report to disk.
#include <e32std.h>
#include <e32base.h>
#include <e32property.h>
#include <f32file.h>
#include "entry.inc"

static const TUid propertyOwner = {0xe0a70223};
static const TInt rowsPerPage = 20;
static const TInt maximumProcesses = 320;

struct TProcessUsage
{
    TUint32 processId;
    TInt64 cpuMicroseconds;
};

static void appendUint32(TDes8& output, TUint32 value)
{
    output.Append((const TUint8*)&value, sizeof(value));
}

static TInt publishPage(TUint propertyKey, const TDesC8& page)
{
    _LIT_SECURITY_POLICY_S0(agentReadPolicy, 0xe0001db7);
    _LIT_SECURITY_POLICY_S0(ownerWritePolicy, 0xe0a70223);
    TInt defineResult = RProperty::Define(propertyKey, RProperty::EByteArray, agentReadPolicy,
                                          ownerWritePolicy, 256);
    if (defineResult != KErrNone && defineResult != KErrAlreadyExists)
    {
        return defineResult;
    }
    return RProperty::Set(propertyOwner, propertyKey, page);
}

static void appendVolumeUsage(TDes8& output, RFs& fileServer, TInt drive)
{
    TVolumeInfo volumeInfo;
    if (fileServer.Handle() && fileServer.Volume(volumeInfo, drive) == KErrNone &&
        volumeInfo.iSize > 0 && volumeInfo.iFree >= 0 && volumeInfo.iFree <= volumeInfo.iSize &&
        (volumeInfo.iSize >> 10) <= 0xffffffffu)
    {
        appendUint32(output, (TUint32)(volumeInfo.iSize >> 10));
        appendUint32(output, (TUint32)(volumeInfo.iFree >> 10));
    }
    else
    {
        appendUint32(output, 0);
        appendUint32(output, 0);
    }
}

static void accumulateThreadTime(TProcessUsage* processes, TInt& processCount, TUint32 processId,
                                 const TTimeIntervalMicroSeconds& cpuTime)
{
    TInt processIndex = 0;
    while (processIndex < processCount && processes[processIndex].processId != processId)
    {
        processIndex = processIndex + 1;
    }
    if (processIndex >= maximumProcesses)
    {
        return;
    }
    if (processIndex == processCount)
    {
        processes[processIndex].processId = processId;
        processes[processIndex].cpuMicroseconds = 0;
        processCount = processCount + 1;
    }
    TProcessUsage& usage = processes[processIndex];
    usage.cpuMicroseconds = usage.cpuMicroseconds + cpuTime.Int64();
}

static TInt sampleProcessUsage(TProcessUsage* processes, TUint32 samplerId)
{
    TFindThread threadSearch(_L("*"));
    TFullName threadName;
    TInt processCount = 0;
    while (threadSearch.Next(threadName) == KErrNone)
    {
        RThread thread;
        if (thread.Open(threadSearch) != KErrNone)
        {
            continue;
        }

        TTimeIntervalMicroSeconds cpuTime;
        TInt error = thread.GetCpuTime(cpuTime);
        if (error == KErrNotSupported)
        {
            thread.Close();
            return 0;
        }

        RProcess owner;
        if (error == KErrNone && cpuTime.Int64() >= 0 && thread.Process(owner) == KErrNone)
        {
            TUint32 processId = (TUint)owner.Id();
            owner.Close();
            if (processId != samplerId)
            {
                accumulateThreadTime(processes, processCount, processId, cpuTime);
            }
        }
        thread.Close();
    }
    return processCount;
}

GLDEF_C TInt Main()
{
    TUint32 samplerId = (TUint)RProcess().Id();
    TProcessUsage processes[maximumProcesses];
    TInt processCount = sampleProcessUsage(processes, samplerId);

    TBuf8<256> page;
    TInt propertyKey = 0;
    for (TInt firstProcess = 0; firstProcess < processCount;
         firstProcess = firstProcess + rowsPerPage)
    {
        page.Copy(_L8("IFZ1"));
        appendUint32(page, samplerId);
        for (TInt processIndex = firstProcess;
             processIndex < processCount && processIndex < firstProcess + rowsPerPage;
             processIndex = processIndex + 1)
        {
            appendUint32(page, processes[processIndex].processId);
            appendUint32(page, (TUint32)processes[processIndex].cpuMicroseconds);
            appendUint32(page, (TUint32)(processes[processIndex].cpuMicroseconds >> 32));
        }
        propertyKey = propertyKey + 1;
        TInt error = publishPage(propertyKey, page);
        if (error != KErrNone)
        {
            return error;
        }
    }

    // Key zero commits the snapshot last. Each page includes the sampler
    // process ID so an interrupted run cannot produce mixed results.
    page.Copy(_L8("IFZ1"));
    appendUint32(page, samplerId);
    appendUint32(page, processCount);

    RFs fileServer;
    fileServer.Connect();
    appendVolumeUsage(page, fileServer, EDriveC);
    appendVolumeUsage(page, fileServer, EDriveE);
    fileServer.RSessionBase::Close();
    return publishPage(0, page);
}
