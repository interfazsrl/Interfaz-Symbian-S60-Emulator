// Publish one sample for the N95 device-mode handler. Only this process
// writes the virtual sensor property. There is no background polling.
#include <e32std.h>
#include <e32base.h>
#include <e32property.h>
#include <centralrepository.h>
#include "entry.inc"

static const TUid KOwner={0xe0a70224};

static void ReadRotationL(TInt& aMode)
    {
    CRepository* repo=CRepository::NewL(TUid::Uid(0x1000a82b));
    TInt result=repo->Get(8,aMode); // N95 Display > Rotate screen
    delete repo;
    User::LeaveIfError(result);
    }

static TInt ReportRotation()
    {
    CTrapCleanup* cleanup=CTrapCleanup::New();
    if (!cleanup) return KErrNoMemory;
    TInt mode=-1;
    TRAPD(err,ReadRotationL(mode));
    delete cleanup;
    _LIT_SECURITY_POLICY_S0(KAgent,0xe0001db7);
    _LIT_SECURITY_POLICY_S0(KSelf,0xe0a70224);
    TInt r=RProperty::Define(1,RProperty::EByteArray,KAgent,KSelf,5);
    if (r!=KErrNone && r!=KErrAlreadyExists) return r;
    TUint32 pid=(TUint)RProcess().Id();
    TBuf8<5> reply;
    reply.Append((const TUint8*)&pid,sizeof(pid));
    reply.Append(err==KErrNone && mode==0 ? 1 : 0);
    return RProperty::Set(KOwner,1,reply);
    }

GLDEF_C TInt Main()
    {
    TBuf<8> command;
    if (User::CommandLineLength()>command.MaxLength()) return KErrArgument;
    User::CommandLine(command);
    if (command==_L("mode")) return ReportRotation();
    if (command.Length()!=6) return KErrArgument;
    TLex lex(command);
    TUint32 packed;
    if (lex.Val(packed,EHex)!=KErrNone || !lex.Eos()) return KErrArgument;
    TBuf8<3> sample;
    for (TInt shift=0; shift<24; shift+=8)
        {
        TInt value=(TInt8)(packed>>shift);
        if (value < -54 || value > 54) return KErrArgument;
        sample.Append((TUint8)value);
        }
    _LIT_SECURITY_POLICY_PASS(KRead);
    _LIT_SECURITY_POLICY_S0(KWrite,0xe0a70224);
    TInt r=RProperty::Define(0,RProperty::EByteArray,KRead,KWrite,3);
    if (r!=KErrNone && r!=KErrAlreadyExists) return r;
    return RProperty::Set(KOwner,0,sample);
    }
