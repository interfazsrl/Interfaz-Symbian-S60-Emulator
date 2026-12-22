"""Exercise an isolated source tree without bringing along a local VM or firmware."""
from pathlib import Path
import os
import shutil
import subprocess as sp
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
REVISION = "debcf0e8758983bef07d370a21ce4217b33b131b"


def main():
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp) / "app"
        vendor = work / "vendor/qembian"
        vendor.mkdir(parents=True)
        for args in (["init", "-q"], ["fetch", "--quiet", "--depth=1", "--no-tags",
                     "https://github.com/emgfc/qembian.git", REVISION],
                     ["checkout", "--quiet", "--detach", REVISION]):
            sp.run(["git", "-c", "core.autocrlf=false", *args], cwd=vendor, check=True)
        files = sp.check_output(["git", "ls-files", "-z"], cwd=ROOT).decode().split("\0")
        for item in filter(None, files):
            dst = work / item
            dst.parent.mkdir(exist_ok=True, parents=True)
            shutil.copyfile(ROOT / item, dst)
        env = dict(os.environ, QT_QPA_PLATFORM="offscreen", PYTHONUTF8="1")
        sp.run([sys.executable, "-m", "unittest", "discover", "-s", "tests"], cwd=work, env=env, check=True)


if __name__ == "__main__":
    main()
