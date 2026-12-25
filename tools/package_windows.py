"""Build the portable Windows frontend from tracked files and pinned dependencies."""
from hashlib import file_digest
from pathlib import Path
import argparse
import os
import runpy
import shutil
import subprocess
import sys
import tempfile
from urllib.request import urlopen
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
NAME = "Interfaz Symbian S60 Emulator"
VERSION = runpy.run_path(str(ROOT / "studio/__init__.py"))["__version__"]
PYTHON = "3.13.11"
PY_SHA256 = "1ec066fb61ba5e8c73e29e048cd07c26850f74585e3a116005135b31b8004890"
EXTRAS = {"studio.ico", "Setup Engine.cmd", "START HERE.txt", "THIRD_PARTY.md", "docs/engine.md",
          "requirements-windows.txt", "vendor/qembian/LICENSE", "vendor/qembian/tools/fiasco.py"}


def digest(path):
    with path.open("rb") as src:
        return file_digest(src, "sha256").hexdigest()


def include(file):
    if file.as_posix() in EXTRAS:
        return True
    if len(file.parts) == 1:
        return file.name in {"app.py", "bridge.py", "machine.py", "setup_engine.py"} or (
            file.name.startswith("studio_") and file.suffix == ".py")
    if file.parts[0] == "guest":
        return file.suffix.lower() in {".py", ".sh", ".mmp", ".cpp", ".c", ".h", ".def", ".txt", ".toml"}
    if file.parts[0] == "studio":
        return file.suffix == ".py"
    if file.parts[0] == "assets":
        return file.suffix in {".xpm", ".png"}
    if file.parts[:2] == ("docs", "licenses"):
        return file.suffix == ".txt"
    return file.parts[:3] == ("vendor", "qembian", "models") and file.suffix == ".toml"


def frontend(out):
    if f'AssemblyVersion("{VERSION}.0")' not in (ROOT / 'Launcher.cs').read_text(encoding="utf-8"):
        raise ValueError("Update the launcher version before packaging.")
    files = subprocess.check_output(["git", "ls-files", "-z"], cwd=ROOT).decode().split("\0")
    for item in filter(None, files):
        path = Path(item)
        if include(path):
            src = ROOT / path
            if src.is_symlink() or not src.resolve().is_relative_to(ROOT):
                raise ValueError(f"Unexpected link: {path}")
            (out / path.parent).mkdir(exist_ok=True, parents=True)
            shutil.copyfile(src, out / path)
    for name in EXTRAS:
        if not (out / name).is_file():
            raise FileNotFoundError(name)
    if len(list((out / "assets/skins").glob("*.png"))) < 25:
        raise ValueError("Missing default artwork.")
    compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    subprocess.run([compiler, "/nologo", "/target:winexe", "/reference:System.Windows.Forms.dll",
                    "/win32icon:studio.ico", f"/out:{out / NAME}.exe", "Launcher.cs"], cwd=ROOT, check=True)


def runtime(out, cache):
    runtime_dir = out / "runtime"
    archive = cache / f"python-{PYTHON}-embed-amd64.zip"
    if not archive.exists():
        url = f"https://www.python.org/ftp/python/{PYTHON}/{archive.name}"
        with urlopen(url, timeout=120) as src, archive.open("wb") as target:
            shutil.copyfileobj(src, target)
    if digest(archive) != PY_SHA256:
        raise ValueError("Check the embedded Python download.")
    with ZipFile(archive) as source:
        source.extractall(runtime_dir)
    (runtime_dir / "python313._pth").write_text("python313.zip\n.\nLib/site-packages\n..\n", encoding="ascii")
    wheels = cache / "wheels"
    subprocess.run([sys.executable, "-m", "pip", "download", "--disable-pip-version-check",
                    "--only-binary=:all:", "--no-cache-dir", "--require-hashes", "--dest", wheels,
                    "-r", ROOT / "requirements-windows.txt"], check=True, cwd=ROOT)
    packages = runtime_dir / "Lib/site-packages"
    # Iterate the lock file so unrelated wheels in a shared cache are never bundled.
    for line in (ROOT / "requirements-windows.txt").read_text().splitlines():
        if not line or line.startswith("#"):
            continue
        spec, expected = line.split(" --hash=sha256:")
        name, version = spec.split("==")
        wheel = next(p for p in wheels.glob(f"{name}-{version}-*.whl") if digest(p) == expected)
        with ZipFile(wheel) as source:
            for entry in source.namelist():
                if entry.endswith("/") or ".data/" in entry:
                    continue
                if entry.startswith("PySide6/") and not qt_file(entry[8:]):
                    continue
                if entry.endswith((".pyc", ".pdb", ".pdf")):
                    continue
                source.extract(entry, packages)


def qt_file(name):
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
    with tempfile.TemporaryDirectory(dir=dest) as tmp:
        folder = Path(tmp) / NAME
        folder.mkdir()
        frontend(folder)
        runtime(folder, cache)
        sys.path.insert(0, str(ROOT))
        from setup_engine import graphics_packages
        destination = folder / 'guest/mesa'
        destination.mkdir()
        for package in graphics_packages(cache / 'mesa'):
            shutil.copyfile(package, destination / package.name)
        env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
        test = ("import app, pycdlib, paramiko, setup_engine, studio.camera, studio.help_dialog;"
                "import studio.developer, studio.phone_files, studio.package_dialog, studio.recorder, studio.updates;"
                "import studio.ringtones;"
                "from vendor.qembian.tools import fiasco;"
                "assert studio.camera.QCamera is not None;"
                "a=app.QApplication([]);w=app.Studio();"
                "assert w.phone==app.PHONES[0];"
                "assert [a.text() for a in w.menuBar().actions()]==['File','Edit','View','Help'];"
                "assert w.list.count()>=16 and all(m.files for m in app.PHONES);"
                "assert w.windowTitle().endswith('v'+app.__version__);"
                "w.list.setCurrentRow(next(i for i,p in enumerate(app.PHONES) if p.code=='RM-320'));"
                "w.view.setCurrentText('Media');"
                "assert {'next','play','stop','prev'} <= w.face.zones.keys();"
                "w.close();print('Clean launch verified')\n")
        # Exercise the actual upload lists against the packaged files. A clean
        # launch alone cannot detect missing phone or setup helpers.
        test += """
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock
from studio.runner import Runner

ssh = MagicMock()
sftp = ssh.open_sftp.return_value.__enter__.return_value
def read_helper(source, remote):
    if not Path(source).stat().st_size:
        raise ValueError(f'Empty engine helper {source}')
sftp.put.side_effect = read_helper
for filename in setup_engine.SCRIPTS:
    setup_engine.send_script(sftp, filename)
assert all(p.parent == setup_engine.GUEST / 'mesa' for p in setup_engine.graphics_packages(setup_engine.INPUTS))
assert (setup_engine.GUEST / 'ringtone_library.py').is_file()
for phone in app.PHONES:
    for action in ('build', 'run'):
        task = SimpleNamespace(model=phone, action=action, pairs=[], variant=True,
                               online=True, bluetooth=True)
        Runner.upload(task, ssh)
print('Setup and phone helpers verified for', len(app.PHONES), 'profiles')
"""
        subprocess.run([folder / "runtime/python.exe", "-B", "-X", "utf8", "-c", test],
                       cwd=folder, env=env, check=True, timeout=90)
        with ZipFile(artifact, "w", ZIP_DEFLATED, compresslevel=6) as archive:
            for path in sorted(folder.rglob("*")):
                if path.is_file() and not {".local", "__pycache__"}.intersection(path.relative_to(folder).parts):
                    archive.write(path, path.relative_to(tmp))
    checksum = f"{digest(artifact)}  {artifact.name}\n"
    artifact.with_suffix(".zip.sha256").write_text(checksum, encoding="ascii")
    print(checksum.strip())


if __name__ == "__main__":
    main()
