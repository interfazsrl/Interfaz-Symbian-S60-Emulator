// Open the document with the phone's registered installer. Leave every
// installation prompt, permission and signature check to Symbian.
#include <e32std.h>
#include <e32base.h>
#include <f32file.h>
#include <apgcli.h>
#include "entry.inc"

GLDEF_C TInt Main()
{
    TFileName packagePath;
    if (User::CommandLineLength() > packagePath.MaxLength())
    {
        return KErrArgument;
    }
    User::CommandLine(packagePath);
    _LIT(installDirectory, "E:\\Install\\");
    if (packagePath.FindF(installDirectory) != 0 ||
        packagePath.LocateReverse('\\') != installDirectory().Length() - 1 ||
        (packagePath.Right(4).CompareF(_L(".sis")) && packagePath.Right(5).CompareF(_L(".sisx"))))
    {
        return KErrArgument;
    }

    CTrapCleanup* trapCleanup = CTrapCleanup::New();
    if (!trapCleanup)
    {
        return KErrNoMemory;
    }
    RApaLsSession applicationSession;
    TInt error = applicationSession.Connect();
    if (error == KErrNone)
    {
        TThreadId installerThread;
        error = applicationSession.StartDocument(packagePath, installerThread);
        applicationSession.Close();
    }
    delete trapCleanup;
    return error;
}
