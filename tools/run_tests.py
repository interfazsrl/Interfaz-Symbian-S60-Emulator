"""Exercise an isolated source tree without bringing along a local VM or firmware."""

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REVISION = "debcf0e8758983bef07d370a21ce4217b33b131b"


def checkoutEngine(vendor):
    """Fetch the same clean input for tests and release builds."""
    vendor.mkdir(parents=True)
    for args in (
        ["init", "-q"],
        [
            "fetch",
            "--quiet",
            "--depth=1",
            "--no-tags",
            "https://github.com/emgfc/qembian.git",
            REVISION,
        ],
        ["checkout", "--quiet", "--detach", REVISION],
    ):
        subprocess.run(["git", "-c", "core.autocrlf=false", *args], cwd=vendor, check=True)


def main():
    with tempfile.TemporaryDirectory() as temporaryPath:
        work = Path(temporaryPath) / "app"
        vendor = work / "vendor/qembian"
        checkoutEngine(vendor)
        files = subprocess.check_output(["git", "ls-files", "-z"], cwd=ROOT).decode().split("\0")
        for item in filter(None, files):
            destinationPath = work / item
            destinationPath.parent.mkdir(exist_ok=True, parents=True)
            shutil.copyfile(ROOT / item, destinationPath)
        environment = dict(os.environ, QT_QPA_PLATFORM="offscreen", PYTHONUTF8="1")
        subprocess.run(
            [sys.executable, "-m", "unittest", "discover", "-s", "tests"],
            cwd=work,
            env=environment,
            check=True,
        )


if __name__ == "__main__":
    main()
