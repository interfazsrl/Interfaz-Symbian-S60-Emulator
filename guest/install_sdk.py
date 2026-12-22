"""Stage an optional local S60 SDK inside the offline build appliance."""
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import tarfile
import tempfile

INCLUDES = re.compile(rb'^\s*#\s*include\s*[<"]([^>"]+)[>"]', re.M)


def case_aliases(include, sources):
    """Match the case-insensitive SDK lookup expected by Windows header files."""
    headers = [p for p in include.rglob('*') if p.is_file()]
    for source in [*headers, *sources]:
        for raw in INCLUDES.findall(source.read_bytes()):
            name = PurePosixPath(raw.decode('ascii', 'ignore').replace('\\', '/'))
            if not name.parts or name.is_absolute() or '..' in name.parts:
                continue
            bases = [include, include / 'variant']
            if source.is_relative_to(include):
                bases.append(source.parent)
            for base in bases:
                if not (base / name.as_posix().lower()).is_file():
                    continue
                for part in name.parts:
                    alias = base / part
                    if not alias.exists():
                        alias.symlink_to(part.lower())
                    base = base / part.lower()


def unpack(archive, sdk):
    with tarfile.open(archive, 'r:gz') as package:
        for member in package:
            path = PurePosixPath(member.name)
            valid = ((path.is_relative_to('include') and path.suffix in ('.h', '.hrh', '.rh', '.inl')) or
                     (path.is_relative_to('release/armv5/lib') and path.suffix == '.dso'))
            if not member.isfile() or not valid or '..' in path.parts or path.is_absolute():
                raise ValueError('Unexpected SDK archive entry.')
            package.extract(member, path=sdk, filter='data')
    for item in ('include/e32base.h', 'include/variant/symbian_os_v9.2.hrh', 'release/armv5/lib/euser.dso'):
        if not (sdk / item).is_file():
            raise ValueError(f'Incomplete FP1 SDK. Missing {item}.')


def main():
    home = Path.home()
    archive = home / 'fp1-input.tar.gz'
    root = home / 'engine'
    target = home / 'work/S60_3rd_FP1/Epoc32'
    if target.exists():
        raise ValueError('An SDK already exists. The existing installation was left untouched.')
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as temp:
        sdk = Path(temp) / 'Epoc32'
        unpack(archive, sdk)
        sources = [p for directory in ('src/n95apps/devagent', 'src/sygl', 'tools/clang')
                   for p in (root / directory).rglob('*') if p.suffix in ('.h', '.cpp', '.c')]
        case_aliases(sdk / 'include', sources)
        subprocess.run(['bash', 'src/n95apps/devagent/build-clang.sh'], cwd=root,
                       env=dict(os.environ, S60SDK=str(sdk)), check=True)
        sdk.rename(target)
    archive.unlink()
    print('S60 FP1 SDK installed.')


if __name__ == '__main__':
    main()
