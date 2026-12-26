"""Build the portable Windows frontend from tracked files, patcher assets and pinned dependencies."""

import argparse
import os
import runpy
import shutil
import subprocess
import sys
import tempfile
from hashlib import file_digest
from pathlib import Path
from urllib.request import urlopen
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
NAME = "Interfaz Symbian S60 Emulator"
VERSION = runpy.run_path(str(ROOT / "studio/__init__.py"))["__version__"]
PYTHON = "3.13.11"
PY_SHA256 = "1ec066fb61ba5e8c73e29e048cd07c26850f74585e3a116005135b31b8004890"
# Existing updaters allow support tools under docs, but reject new top-level files.
SUPPORT_FILES = {"startup_report.py", "tools/Startup report.cmd"}
EXTRAS = {
    "studio.ico",
    "Setup Engine.cmd",
    "START HERE.txt",
    "THIRD_PARTY.md",
    "docs/engine.md",
    "requirements-windows.txt",
    "vendor/qembian/LICENSE",
    "vendor/qembian/tools/fiasco.py",
}


def digest(path):
    with path.open("rb") as sourceFile:
        return file_digest(sourceFile, "sha256").hexdigest()


def include(file):
    if file.as_posix() in EXTRAS or file.as_posix() in SUPPORT_FILES:
        return True
    if len(file.parts) == 1:
        return file.name in {"app.py", "bridge.py", "machine.py", "setup_engine.py"} or (
            file.name.startswith("studio_") and file.suffix == ".py"
        )
    if file.parts[0] == "guest":
        return file.suffix.lower() in {
            ".py",
            ".sh",
            ".mmp",
            ".cpp",
            ".c",
            ".h",
            ".def",
            ".txt",
            ".toml",
        }
    if file.parts[0] == "studio":
        return file.suffix == ".py"
    if file.parts[0] == "assets":
        return file.suffix in {".xpm", ".png"}
    if file.parts[:2] == ("docs", "licenses"):
        return file.suffix == ".txt"
    return file.parts[:3] == ("vendor", "qembian", "models") and file.suffix == ".toml"


def packageDestination(path):
    if path.as_posix() in SUPPORT_FILES:
        return Path("docs/support") / path.name
    return path


def frontend(out):
    if f'AssemblyVersion("{VERSION}.0")' not in (ROOT / "Launcher.cs").read_text(encoding="utf-8"):
        raise ValueError("Update the launcher version before packaging.")
    files = subprocess.check_output(["git", "ls-files", "-z"], cwd=ROOT).decode().split("\0")
    for item in filter(None, files):
        path = Path(item)
        if include(path):
            sourceFile = ROOT / path
            if sourceFile.is_symlink() or not sourceFile.resolve().is_relative_to(ROOT):
                raise ValueError(f"Unexpected link: {path}")
            destination = out / packageDestination(path)
            destination.parent.mkdir(exist_ok=True, parents=True)
            shutil.copyfile(sourceFile, destination)
    for name in EXTRAS | SUPPORT_FILES:
        if not (out / packageDestination(Path(name))).is_file():
            raise FileNotFoundError(name)
    if len(list((out / "assets/skins").glob("*.png"))) < 25:
        raise ValueError("Missing default artwork.")
    compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    subprocess.run(
        [
            compiler,
            "/nologo",
            "/target:winexe",
            "/reference:System.Windows.Forms.dll",
            "/win32icon:studio.ico",
            f"/out:{out / NAME}.exe",
            "Launcher.cs",
        ],
        cwd=ROOT,
        check=True,
    )


def patcherAssets(out):
    """Include the owner-supplied InstallServer payloads in the release, never in git."""
    catalog = runpy.run_path(str(ROOT / "studio_rom_patches.py"))["INSTALLSERVER_ASSETS"]
    sourceFolder = ROOT / ".local" / "rompatcher"
    destination = out / "assets" / "rompatcher"
    destination.mkdir(parents=True, exist_ok=True)
    for asset in catalog.values():
        source = sourceFolder / asset["file"]
        if source.is_symlink() or not source.is_file():
            raise FileNotFoundError(source)
        if source.stat().st_size != asset["size"] or digest(source) != asset["sha256"]:
            raise ValueError("Invalid private InstallServer asset: " + asset["file"])
        shutil.copyfile(source, destination / asset["file"])


def runtime(out, cache):
    runtimeDir = out / "runtime"
    archive = cache / f"python-{PYTHON}-embed-amd64.zip"
    if not archive.exists():
        url = f"https://www.python.org/ftp/python/{PYTHON}/{archive.name}"
        with urlopen(url, timeout=120) as sourceFile, archive.open("wb") as target:
            shutil.copyfileobj(sourceFile, target)
    if digest(archive) != PY_SHA256:
        raise ValueError("Check the embedded Python download.")
    with ZipFile(archive) as source:
        source.extractall(runtimeDir)
    (runtimeDir / "python313._pth").write_text(
        "python313.zip\n.\nLib/site-packages\n..\n", encoding="ascii"
    )
    wheels = cache / "wheels"
    subprocess.run(
        [
            sys.executable,
            "-m",
            "pip",
            "download",
            "--disable-pip-version-check",
            "--only-binary=:all:",
            "--no-cache-dir",
            "--require-hashes",
            "--dest",
            wheels,
            "-r",
            ROOT / "requirements-windows.txt",
        ],
        check=True,
        cwd=ROOT,
    )
    packages = runtimeDir / "Lib/site-packages"
    # Iterate the lock file so unrelated wheels in a shared cache are never bundled.
    for line in (ROOT / "requirements-windows.txt").read_text().splitlines():
        if not line or line.startswith("#"):
            continue
        spec, expected = line.split(" --hash=sha256:")
        name, version = spec.split("==")
        wheel = next(
            wheelPath
            for wheelPath in wheels.glob(f"{name}-{version}-*.whl")
            if digest(wheelPath) == expected
        )
        with ZipFile(wheel) as source:
            for entry in source.namelist():
                if entry.endswith("/") or ".data/" in entry:
                    continue
                if entry.startswith("PySide6/") and not qtFile(entry[8:]):
                    continue
                if entry.endswith((".pyc", ".pdb", ".pdf")):
                    continue
                source.extract(entry, packages)


def qtFile(name):
    """Use the Windows camera backend and just the Qt modules used by this app."""
    if name.startswith(("plugins/imageformats/", "plugins/platforms/", "plugins/styles/")):
        return name.endswith(".dll")
    if name == "plugins/multimedia/windowsmediaplugin.dll":
        return True
    if "/" in name:
        return name.startswith("support/") and name.endswith(".py")
    if name.endswith(".py") or name.startswith(("msvcp", "vcruntime", "concrt", "pyside6.")):
        return True
    modules = ("Core", "Gui", "Widgets", "Network", "Multimedia", "Svg", "OpenGL")
    return any(name in (f"Qt{mod}.pyd", f"Qt6{mod}.dll") for mod in modules)


def stageImportTools(folder):
    """Ship verified offline recovery inputs even from a clean frontend checkout."""
    from studio import engine_contract
    from tools import run_tests

    if engine_contract.REVISION != run_tests.REVISION:
        raise ValueError("The engine revisions for tests and packaging must match.")
    sourceRoot = ROOT / "vendor/qembian"
    with tempfile.TemporaryDirectory() as temporary:
        if not all((sourceRoot / name).is_file() for name in engine_contract.TOOL_HASHES):
            sourceRoot = Path(temporary) / "qembian"
            run_tests.checkoutEngine(sourceRoot)
        for name, expected in engine_contract.TOOL_HASHES.items():
            source = sourceRoot / name
            destination = folder / "vendor/qembian" / name
            if source.is_symlink() or digest(source) != expected:
                raise ValueError(f"Unexpected Qembian tool: {name}")
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, destination)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=ROOT / "dist")
    parser.add_argument("--cache", type=Path, default=ROOT / "build")
    opts = parser.parse_args()
    if sys.platform != "win32" or sys.version_info[:2] != (3, 13) or sys.maxsize < 2**32:
        parser.error("Use 64-bit Python 3.13 on Windows.")
    dest, cache = opts.out.resolve(), opts.cache.resolve()
    for path in (dest, cache):
        path.mkdir(exist_ok=True, parents=True)
    artifact = dest / f"Interfaz-Symbian-S60-Emulator-{VERSION}-win-x64.zip"
    with tempfile.TemporaryDirectory(dir=dest) as temporaryPath:
        folder = Path(temporaryPath) / NAME
        folder.mkdir()
        frontend(folder)
        patcherAssets(folder)
        runtime(folder, cache)
        sys.path.insert(0, str(ROOT))
        from setup_engine import graphicsPackages
        from studio import installation

        stageImportTools(folder)
        destination = folder / "guest/mesa"
        destination.mkdir()
        for package in graphicsPackages(cache / "mesa"):
            shutil.copyfile(package, destination / package.name)
        installation.writeManifest(folder, {VERSION: installation.inventory(folder)})
        environment = dict(os.environ, QT_QPA_PLATFORM="offscreen")
        test = """
from pathlib import Path

import app
import pycdlib
import paramiko
import runpy
import setup_engine
import studio.camera
import studio.help_dialog
import studio.developer
import studio.phone_files
import studio.package_dialog
import studio.phone_removal
import studio.recorder
import studio.rom_patches
from studio.phone_menu import DrawerItem
import studio.updates
from studio.installation import verifyPackage
from studio.host_check import verifyRuntime
verifyPackage(Path.cwd())
verifyRuntime(Path.cwd())
import studio.ringtones
from vendor.qembian.tools import fiasco

assert studio.camera.QCamera is not None
report = runpy.run_path("docs/support/startup_report.py")
assert report["root"] == Path.cwd()
assert report["local"] == Path.cwd() / ".local"

application = app.QApplication([])
window = app.Studio()
assert window.phone == app.PHONES[0]
assert [action.text() for action in window.menuBar().actions()] == ["File", "Edit", "View", "Help"]
assert window.list.count() >= 16 and all(phone.files for phone in app.PHONES)
assert window.windowTitle().endswith("v" + app.__version__)
assert window.workspace.fullScreen.text() == "Full screen"
assert window.deletePhone.text() == "Delete virtual phone"
assert studio.phone_removal.helperBundle()
developerSection, developerGroup = window.menu.sections["Developer Options"]
developerButtons = developerGroup.findChildren(DrawerItem)
assert window.romPatches.text() == "Offline ROM patches"
developerActions = []
for button in developerButtons:
    developerActions.append(button.defaultAction())
assert window.romPatches in developerActions

from io import BytesIO
from zipfile import ZipFile

bundle = studio.rom_patches._bundle()
with ZipFile(BytesIO(bundle)) as archive:
    for fileName in ("installserver-sym91.exe", "installserver-sym92.exe", "installserver-sym93-94.exe", "installserver-3250.exe"):
        assert "data/" + fileName in archive.namelist(), fileName

mediaPhoneIndex = next(index for index, phone in enumerate(app.PHONES) if phone.code == "RM-320")
window.list.setCurrentRow(mediaPhoneIndex)
window.view.setCurrentText("Media")
assert {"next", "play", "stop", "prev"} <= window.face.zones.keys()

window.close()
print("Clean launch verified")
"""
        # Exercise the actual upload lists against the packaged files. A clean
        # launch alone cannot detect missing phone or setup helpers.
        test = (
            test
            + """
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

from studio.runner import Runner


def checkHelper(source, remote):
    if not Path(source).stat().st_size:
        raise ValueError(f"Empty engine helper {source}")


sshClient = MagicMock()
fileTransfer = sshClient.open_sftp.return_value.__enter__.return_value
fileTransfer.put.side_effect = checkHelper
for fileName in setup_engine.SCRIPTS:
    setup_engine.sendScript(fileTransfer, fileName)

assert all(
    package.parent == setup_engine.GUEST / "mesa"
    for package in setup_engine.graphicsPackages(setup_engine.INPUTS)
)
assert (setup_engine.GUEST / "ringtone_library.py").is_file()

for phone in app.PHONES:
    for action in ("build", "run"):
        task = SimpleNamespace(
            model=phone,
            action=action,
            pairs=[],
            variant=True,
            online=True,
            bluetooth=True,
        )
        Runner.upload(task, sshClient)

print("Setup and phone helpers verified for", len(app.PHONES), "profiles")
"""
        )
        subprocess.run(
            [folder / "runtime/python.exe", "-B", "-X", "utf8", "-c", test],
            cwd=folder,
            env=environment,
            check=True,
            timeout=90,
        )
        with ZipFile(artifact, "w", ZIP_DEFLATED, compresslevel=6) as archive:
            for path in sorted(folder.rglob("*")):
                if path.is_file() and not {".local", "__pycache__"}.intersection(
                    path.relative_to(folder).parts
                ):
                    archive.write(path, path.relative_to(temporaryPath))
    checksum = f"{digest(artifact)}  {artifact.name}\n"
    artifact.with_suffix(".zip.sha256").write_text(checksum, encoding="ascii")
    print(checksum.strip())


if __name__ == "__main__":
    main()
