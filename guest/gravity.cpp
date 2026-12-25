// Publish one sample for the N95 device-mode handler. Only this process
// writes the virtual sensor property. There is no background polling.
#include <e32std.h>
#include <e32base.h>
#include <e32property.h>
#include <centralrepository.h>
#include "entry.inc"

static const TUid propertyOwner = {0xe0a70224};

static void readRotationSettingL(TInt& rotationMode)
{
    CRepository* settings = CRepository::NewL(TUid::Uid(0x1000a82b));
    TInt result = settings->Get(8, rotationMode); // N95 Display > Rotate screen
    delete settings;
    User::LeaveIfError(result);
}

static TInt publishRotationSetting()
{
    CTrapCleanup* trapCleanup = CTrapCleanup::New();
    if (!trapCleanup)
    {
        return KErrNoMemory;
    }
    TInt rotationMode = -1;
    TRAPD(settingError, readRotationSettingL(rotationMode));
    delete trapCleanup;

    _LIT_SECURITY_POLICY_S0(agentReadPolicy, 0xe0001db7);
    _LIT_SECURITY_POLICY_S0(ownerWritePolicy, 0xe0a70224);
    TInt defineResult =
        RProperty::Define(1, RProperty::EByteArray, agentReadPolicy, ownerWritePolicy, 5);
    if (defineResult != KErrNone && defineResult != KErrAlreadyExists)
    {
        return defineResult;
    }

    TUint32 processId = (TUint)RProcess().Id();
    TBuf8<5> response;
    response.Append((const TUint8*)&processId, sizeof(processId));
    TUint8 rotationEnabled = 0;
    if (settingError == KErrNone && rotationMode == 0)
    {
        rotationEnabled = 1;
    }
    response.Append(rotationEnabled);
    return RProperty::Set(propertyOwner, 1, response);
}

GLDEF_C TInt Main()
{
    TBuf<8> command;
    if (User::CommandLineLength() > command.MaxLength())
    {
        return KErrArgument;
    }
    User::CommandLine(command);
    if (command == _L("mode"))
    {
        return publishRotationSetting();
    }
    if (command.Length() != 6)
    {
        return KErrArgument;
    }

    TLex parser(command);
    TUint32 packedSample;
    if (parser.Val(packedSample, EHex) != KErrNone || !parser.Eos())
    {
        return KErrArgument;
    }

    TBuf8<3> sample;
    for (TInt bitOffset = 0; bitOffset < 24; bitOffset = bitOffset + 8)
    {
        TInt axisValue = (TInt8)(packedSample >> bitOffset);
        if (axisValue < -54 || axisValue > 54)
        {
            return KErrArgument;
        }
        sample.Append((TUint8)axisValue);
    }

    _LIT_SECURITY_POLICY_PASS(readPolicy);
    _LIT_SECURITY_POLICY_S0(writePolicy, 0xe0a70224);
    TInt defineResult = RProperty::Define(0, RProperty::EByteArray, readPolicy, writePolicy, 3);
    if (defineResult != KErrNone && defineResult != KErrAlreadyExists)
    {
        return defineResult;
    }
    return RProperty::Set(propertyOwner, 0, sample);
}
