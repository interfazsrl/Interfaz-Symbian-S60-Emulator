// The N93 system adaptation service reads the thermal manager's nine-byte
// status record before it can serve the backlight and other hardware.
#include <kernel/kernel.h>
#include <kernel/sproperty.h>

DECLARE_STANDARD_EXTENSION()
    {
    _LIT_SECURITY_POLICY_PASS(KRead);
    _LIT_SECURITY_POLICY_FAIL(KWrite);
    const TUint8 normal[9] = {0};
    RPropertyRef prop;
    TInt result = prop.Attach(TUid::Uid(0x20000583), 0);
    if (result == KErrNone)
        {
        result = prop.Define(RProperty::EByteArray, KRead, KWrite, sizeof(normal));
        if (result == KErrNone)
            result = prop.Set(TPtrC8(normal, sizeof(normal)));
        else if (result == KErrAlreadyExists)
            result = KErrNone;
        prop.Close();
        }
    Kern::Printf("N93 thermal status init %d", result);
    return result;
    }
