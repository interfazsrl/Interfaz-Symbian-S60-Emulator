// The N93 system adaptation service reads the thermal manager's nine-byte
// status record before it can serve the backlight and other hardware.
#include <kernel/kernel.h>
#include <kernel/sproperty.h>

DECLARE_STANDARD_EXTENSION()
{
    _LIT_SECURITY_POLICY_PASS(readPolicy);
    _LIT_SECURITY_POLICY_FAIL(writePolicy);
    const TUint8 normalStatus[9] = {0};
    RPropertyRef thermalStatus;
    TInt result = thermalStatus.Attach(TUid::Uid(0x20000583), 0);
    if (result == KErrNone)
    {
        result = thermalStatus.Define(RProperty::EByteArray, readPolicy, writePolicy,
                                      sizeof(normalStatus));
        if (result == KErrNone)
        {
            result = thermalStatus.Set(TPtrC8(normalStatus, sizeof(normalStatus)));
        }
        else if (result == KErrAlreadyExists)
        {
            result = KErrNone;
        }
        thermalStatus.Close();
    }
    Kern::Printf("N93 thermal status init %d", result);
    return result;
}
