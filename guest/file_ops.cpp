// Same-volume operations missing from the live file agent. Never unlink the
// destination first: an interrupted upload must leave the original intact.
#include <e32std.h>
#include <e32base.h>
#include <f32file.h>
#include "entry.inc"

static TBool isValidPath(const TDesC& path)
{
    if (path.Length() < 4 || path.Length() > KMaxFileName ||
        (path[0] != 'C' && path[0] != 'D' && path[0] != 'E') || path[1] != ':' || path[2] != '\\')
    {
        return EFalse;
    }
    if (path.Mid(3).Locate(':') >= 0 || path.Locate('/') >= 0 || path.Locate('|') >= 0 ||
        path.Locate('?') >= 0 || path.Locate('*') >= 0 || path.Find(_L("\\..\\")) >= 0 ||
        path.Right(3).Compare(_L("\\..")) == 0)
    {
        return EFalse;
    }
    return ETrue;
}

GLDEF_C TInt Main()
{
    TBuf<512> commandLine;
    if (User::CommandLineLength() > commandLine.MaxLength())
    {
        return KErrArgument;
    }
    User::CommandLine(commandLine);
    if (commandLine.Length() < 6)
    {
        return KErrArgument;
    }

    // The command contains an operation code followed by source|destination.
    const TInt separatorIndex = commandLine.Locate('|');
    if (separatorIndex < 5)
    {
        return KErrArgument;
    }
    TPtrC sourcePath = commandLine.Mid(1, separatorIndex - 1);
    TPtrC destinationPath = commandLine.Mid(separatorIndex + 1);
    if (!isValidPath(sourcePath))
    {
        return KErrArgument;
    }

    const TUint operation = commandLine[0];
    if (operation == 'D')
    {
        if (destinationPath.Length() || sourcePath[sourcePath.Length() - 1] != '\\')
        {
            return KErrArgument;
        }
    }
    else if (!isValidPath(destinationPath) || destinationPath[0] != sourcePath[0])
    {
        return KErrArgument;
    }

    RFs fileServer;
    TInt result = fileServer.Connect();
    if (result != KErrNone)
    {
        return result;
    }
    switch (operation)
    {
        case 'N':
            result = fileServer.Rename(sourcePath, destinationPath);
            break;
        case 'R':
            result = fileServer.Replace(sourcePath, destinationPath);
            break;
        case 'D':
            result = fileServer.RmDir(sourcePath);
            break;
        default:
            result = KErrArgument;
    }
    fileServer.RSessionBase::Close();
    return result;
}
