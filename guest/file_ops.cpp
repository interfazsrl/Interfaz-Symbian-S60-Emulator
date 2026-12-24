// Same-volume operations missing from the live file agent. Never unlink the
// destination first: an interrupted upload must leave the original intact.
#include <e32std.h>
#include <e32base.h>
#include <f32file.h>
#include "entry.inc"

static TBool Valid(const TDesC& path)
    {
    if (path.Length() < 4 || path.Length() > KMaxFileName ||
        (path[0] != 'C' && path[0] != 'D' && path[0] != 'E') || path[1] != ':' || path[2] != '\\') return EFalse;
    if (path.Mid(3).Locate(':') >= 0 || path.Locate('/') >= 0 || path.Locate('|') >= 0 ||
        path.Locate('?') >= 0 || path.Locate('*') >= 0 || path.Find(_L("\\..\\")) >= 0 ||
        path.Right(3).Compare(_L("\\..")) == 0) return EFalse;
    return ETrue;
    }

GLDEF_C TInt Main()
    {
    TBuf<512> cmd;
    if (User::CommandLineLength() > cmd.MaxLength()) return KErrArgument;
    User::CommandLine(cmd);
    if (cmd.Length() < 6) return KErrArgument;
    const TInt split = cmd.Locate('|');
    if (split < 5) return KErrArgument;
    TPtrC from = cmd.Mid(1, split-1);
    TPtrC to = cmd.Mid(split+1);
    if (!Valid(from)) return KErrArgument;
    if (cmd[0] == 'D')
        {
        if (to.Length() || from[from.Length()-1] != '\\') return KErrArgument;
        }
    else if (!Valid(to) || to[0] != from[0]) return KErrArgument;
    RFs fs;
    TInt result = fs.Connect();
    if (result != KErrNone) return result;
    switch (cmd[0])
        {
        case 'N': result = fs.Rename(from, to); break;
        case 'R': result = fs.Replace(from, to); break;
        case 'D': result = fs.RmDir(from); break;
        default: result = KErrArgument;
        }
    fs.RSessionBase::Close();
    return result;
    }
