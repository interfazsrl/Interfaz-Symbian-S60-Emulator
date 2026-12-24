// One read-only sample for the Resources window. Return data to the existing
// phone agent through boot-local properties, without writing a report to disk.
#include <e32std.h>
#include <e32base.h>
#include <e32property.h>
#include <f32file.h>
#include "entry.inc"

static const TUid KOwner = {0xe0a70223};
static const TInt KRows = 20;
static const TInt KMaxProcesses = 320;

struct TUsage
    {
    TUint32 iPid;
    TInt64 iTime;
    };

static void Word(TDes8& aOut, TUint32 aValue)
    {
    aOut.Append((const TUint8*)&aValue, sizeof(aValue));
    }

static TInt Publish(TUint aKey, const TDesC8& aData)
    {
    _LIT_SECURITY_POLICY_S0(KAgent, 0xe0001db7);
    _LIT_SECURITY_POLICY_S0(KSelf, 0xe0a70223);
    TInt r = RProperty::Define(aKey, RProperty::EByteArray, KAgent, KSelf, 256);
    if (r != KErrNone && r != KErrAlreadyExists) return r;
    return RProperty::Set(KOwner, aKey, aData);
    }

static void Volume(TDes8& aOut, RFs& aFs, TInt aDrive)
    {
    TVolumeInfo v;
    if (aFs.Handle() && aFs.Volume(v, aDrive) == KErrNone && v.iSize > 0 &&
        v.iFree >= 0 && v.iFree <= v.iSize && (v.iSize >> 10) <= 0xffffffffu)
        {
        Word(aOut, (TUint32)(v.iSize >> 10));
        Word(aOut, (TUint32)(v.iFree >> 10));
        }
    else
        {
        Word(aOut, 0);
        Word(aOut, 0);
        }
    }

static TInt Sample(TUsage* aUsage, TUint32 aSelf)
    {
    TFindThread find(_L("*"));
    TFullName name;
    TInt count = 0;
    while (find.Next(name) == KErrNone)
        {
        RThread thread;
        if (thread.Open(find) != KErrNone) continue;
        TTimeIntervalMicroSeconds cpu;
        TInt error = thread.GetCpuTime(cpu);
        if (error == KErrNotSupported)
            {
            thread.Close();
            return 0;
            }
        RProcess owner;
        if (error == KErrNone && cpu.Int64() >= 0 && thread.Process(owner) == KErrNone)
            {
            TUint32 pid = (TUint)owner.Id();
            owner.Close();
            if (pid != aSelf)
                {
                TInt i = 0;
                while (i < count && aUsage[i].iPid != pid) ++i;
                if (i < KMaxProcesses)
                    {
                    if (i == count)
                        {
                        aUsage[i].iPid = pid;
                        aUsage[i].iTime = 0;
                        ++count;
                        }
                    aUsage[i].iTime += cpu.Int64();
                    }
                }
            }
        thread.Close();
        }
    return count;
    }

GLDEF_C TInt Main()
    {
    TUint32 self = (TUint)RProcess().Id();
    TUsage rows[KMaxProcesses];
    TInt count = Sample(rows, self);
    TBuf8<256> page;
    TInt key = 0;
    for (TInt start = 0; start < count; start += KRows)
        {
        page.Copy(_L8("IFZ1"));
        Word(page, self);
        for (TInt i = start; i < count && i < start + KRows; ++i)
            {
            Word(page, rows[i].iPid);
            Word(page, (TUint32)rows[i].iTime);
            Word(page, (TUint32)(rows[i].iTime >> 32));
            }
        TInt error = Publish(++key, page);
        if (error != KErrNone) return error;
        }

    // Key zero commits the snapshot last. Each page includes the sampler
    // process ID so an interrupted run cannot produce mixed results.
    page.Copy(_L8("IFZ1"));
    Word(page, self);
    Word(page, count);
    RFs fs;
    fs.Connect();
    Volume(page, fs, EDriveC);
    Volume(page, fs, EDriveE);
    fs.RSessionBase::Close();
    return Publish(0, page);
    }
