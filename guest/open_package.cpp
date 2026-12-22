// Open the document with the phone's registered installer. Leave every
// installation prompt, permission and signature check to Symbian.
#include <e32std.h>
#include <e32base.h>
#include <f32file.h>
#include <apgcli.h>
#include "entry.inc"

GLDEF_C TInt Main()
    {
    TFileName path;
    if (User::CommandLineLength() > path.MaxLength()) return KErrArgument;
    User::CommandLine(path);
    _LIT(KPrefix, "E:\\Install\\");
    if (path.FindF(KPrefix) != 0 || path.LocateReverse('\\') != KPrefix().Length()-1 ||
        (path.Right(4).CompareF(_L(".sis")) && path.Right(5).CompareF(_L(".sisx"))))
        return KErrArgument;
    CTrapCleanup* cleanup = CTrapCleanup::New();
    if (!cleanup) return KErrNoMemory;
    RApaLsSession apps;
    TInt error = apps.Connect();
    if (error == KErrNone)
        {
        TThreadId thread;
        error = apps.StartDocument(path, thread);
        apps.Close();
        }
    delete cleanup;
    return error;
    }
