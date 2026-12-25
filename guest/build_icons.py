"""Build a private N95 8GB ROM with frame-safe Symbian GLES diagnostics.

Run from the Qembian tree inside the offline guest. Only the per-phone cache
is written. Reuse the phone's compiled ARM kernel and firmware inventory.
"""

import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

MODEL = "nokia-n95-8gb-rm320"
_IMPORTS = ("euser", "hal", "ws32", "dfpaeabi", "scppnwdl", "cone", "fbscli")
_FP1 = 'sc_cxxflags "$SDK" symbian_os_v9.2.hrh -D__DLL__'
_PDK = (
    'sc_cxxflags "$SDK" Symbian_OS.hrh -D__DLL__ '
    '-I"$SDK/include/platform" -I"$SDK/include/mw" '
    '-I"$SDK/include/platform/mw" -I"$SDK/include/app" '
    "-fms-extensions -Wno-microsoft-extra-qualification -Wno-comment"
)


def _libraryCache(root):
    archive = root / "cache/pdk4.0a/binaries_armv5_lib.7z.zip"
    key = hashlib.sha256(archive.read_bytes()).hexdigest()[:16]
    return root / "build/studio-sygl" / key


def _graphicsSdk(root, stage):
    """Provide the staged SyGL compiler with headers and ROM export names."""
    sdk = root / "build/epocroot/epoc32"
    archive = root / "cache/pdk4.0a/binaries_armv5_lib.7z.zip"
    if not (sdk / "include/variant/Symbian_OS.hrh").is_file() or not archive.is_file():
        # Older appliances can still use their installed S60 3rd Edition SDK.
        sdk = Path(os.environ.get("S60SDK", Path.home() / "work/S60_3rd_FP1/Epoc32"))
        if not (sdk / "include/variant/symbian_os_v9.2.hrh").is_file():
            raise RuntimeError("Missing graphics development files in the local engine.")
        return sdk, sdk / "release/armv5/lib", _FP1

    cached = _libraryCache(root)
    if all(
        (cached / (name + ".dso")).is_file() and (cached / (name + ".dso")).stat().st_size
        for name in _IMPORTS
    ):
        return sdk, cached, _PDK
    lib = stage / "sygl-imports"
    lib.mkdir()
    files = ["epoc32/release/armv5/lib/" + name + ".dso" for name in _IMPORTS]
    if shutil.which("7z"):
        commandArguments = ["7z", "e", "-y", "-bd", "-o" + str(lib), str(archive)]
    else:
        commandArguments = [
            "podman",
            "run",
            "--rm",
            "--pull=never",
            "--network=none",
            "--userns=keep-id",
            "--arch",
            "386",
            "--ulimit",
            "nofile=4096:4096",
            "-v",
            f"{archive}:/lib.7z:ro",
            "-v",
            f"{lib}:/out",
            "localhost/qembian-legacy:squeeze-i386",
            "7z",
            "e",
            "-y",
            "-bd",
            "-o/out",
            "/lib.7z",
        ]
    subprocess.run([*commandArguments, *files], check=True, stdout=subprocess.DEVNULL)
    for name in _IMPORTS:
        path = lib / (name + ".dso")
        if not path.is_file() or not path.stat().st_size:
            raise RuntimeError(f"Missing graphics import library {name}.dso.")

    return sdk, lib, _PDK


def check(root):
    """Validate the graphics toolchain before any firmware has been imported."""
    sys.path.insert(0, str(root / "tools"))
    import dso_ordinals

    with tempfile.TemporaryDirectory(dir=root / "build") as temporaryPath:
        stage = Path(temporaryPath)
        sdk, lib, flags = _graphicsSdk(root, stage)
        libraries = {libraryPath.name.lower(): libraryPath for libraryPath in lib.iterdir()}
        symbols = {}
        for name in _IMPORTS:
            path = libraries[name + ".dso"]
            symbols[name] = {
                symbol for symbol, absent in dso_ordinals.from_dso(path).values() if not absent
            }
        imports = root / "models" / MODEL / "gl/n95imports.txt"
        for line in imports.read_text(encoding="utf-8").splitlines():
            fields = line.partition("#")[0].split()
            if fields:
                _, module, symbol = fields
                if symbol not in symbols[Path(module).stem.lower()]:
                    raise RuntimeError(f"Missing SyGL import {module} {symbol}.")
        # Only the final link needs real addresses. Leave the logger external.
        (stage / "identity.h").touch()
        (stage / "n95imports.h").write_text("int N95_RDebug_Printf(const char*, ...);\n")
        commandArguments = (
            "set -euo pipefail\n. tools/clang/symbian-clang.sh\n" + flags + "\n"
            'sc_cc "$1/plat.o" src/sygl/plat.cpp "${SC_CXXFLAGS[@]}" -I"$1" '
            "-mfloat-abi=softfp -mfpu=vfpv2 -march=armv5te -O2"
        )
        subprocess.run(
            ["bash", "-c", commandArguments, "check", stage],
            cwd=root,
            check=True,
            env=dict(os.environ, SDK=str(sdk), GIT_ALLOW_PROTOCOL="file"),
        )
        if lib.parent == stage:
            # Setup has no firmware. Keep the imports for the first ROM-specific link.
            dest = _libraryCache(root)
            dest.mkdir(parents=True, exist_ok=True)
            for name in _IMPORTS:
                libraries[name + ".dso"].replace(dest / (name + ".dso"))


def fixFrameLogging(source):
    """Callers built without a frame pointer cannot be walked from ARM C."""
    marker = "__builtin_return_address(1)"
    if source.count(marker) != 1:
        raise ValueError("Unexpected GLES logging source. Check this Qembian build.")
    return source.replace(marker, "__builtin_return_address(0)")


def _paths(name, model):
    import device
    import instance

    inst = instance.read(instance.valid_name(name))
    if inst.get("name") != name or instance.device_id(inst) != model:
        raise ValueError("The selected phone does not match this ROM.")
    root = Path(device.ROOT)
    original = Path(device.build_dir(device.load(model)))
    fingerprint = hashlib.sha256(Path(__file__).read_bytes())
    for helper in ("icon_color.py", "icon_pixmap.py", "icon_raster.py"):
        fingerprint.update(Path(__file__).with_name(helper).read_bytes())
    fingerprint.update(model.encode())
    for path in (
        original / "hybrid.img",
        original / "kernel-side.img",
        root / "src/sygl/egl.c",
        root / "src/sygl/gl.c",
    ):
        stat = path.stat()
        fingerprint.update(f"{stat.st_size}/{stat.st_mtime_ns}\n".encode())
    cache = Path(inst["_dir"]) / "icons" / fingerprint.hexdigest()[:16]
    return root, original, cache, inst


def _complete(path):
    return all(
        (path / name).is_file() and (path / name).stat().st_size
        for name in ("icons.img", "icons.img.rofs")
    )


def iconRom(name, model, run):
    """Return a separate --rom path for sydb, or None for other boards."""
    if model.partition("@")[0] != MODEL:
        return None
    _, _, cache, _ = _paths(name, model)
    if not _complete(cache):
        run("python3", "-B", Path(__file__).resolve(), name, model)
        if not _complete(cache):
            raise RuntimeError("The N95 graphics image was not generated.")
    return cache / "icons.img"


def _compose(root, original, stage, model, kernel=None):
    # A minimal, isolated build tree keeps generated GL data, composition
    # manifests, symbols and logs out of the original profile directories.
    for relativePath in ("tools", "src/sygl", "models/" + MODEL):
        shutil.copytree(
            root / relativePath, stage / relativePath, ignore=shutil.ignore_patterns("__pycache__")
        )
    for relativePath in (
        "platform",
        "personalities",
        "models/registry.toml",
        "src/qemu-syborg/hw/arm/syborg_gl_proto.h",
    ):
        (stage / relativePath).parent.mkdir(parents=True, exist_ok=True)
        (stage / relativePath).symlink_to(root / relativePath)
    tool = Path("build/tools/elf2e32/elf2e32_next")
    (stage / tool).parent.mkdir(parents=True)
    (stage / tool).symlink_to(root / tool)
    profile = stage / original.relative_to(root)
    profile.mkdir(parents=True)
    for path in (original / "core-flat.img", original / "core.json", *original.glob("rofs*.img")):
        (profile / path.name).symlink_to(path)
    # A previous import without development files may have left an index
    # containing only ordinal numbers. Reindex this firmware in the stage.
    sdk, libraries, flags = _graphicsSdk(root, stage)
    source = stage / "src/sygl"
    script = source / "build-clang.sh"
    text = script.read_text(encoding="utf-8")
    if text.count(_FP1) != 1:
        raise ValueError("Unexpected SyGL build script.")
    script.write_text(text.replace(_FP1, flags), encoding="utf-8")
    for name in ("egl.c", "gl.c"):
        path = source / name
        path.write_text(fixFrameLogging(path.read_text(encoding="utf-8")), encoding="utf-8")
    from icon_color import apply

    apply(source)
    import icon_pixmap
    import icon_raster

    icon_pixmap.apply(source)
    icon_raster.apply(source)
    environment = dict(
        os.environ,
        SYBORG_DEVICE=model,
        SYBORG_INSTANCE="",
        SYGL="1",
        GIT_ALLOW_PROTOCOL="file",
        S60SDK=str(sdk),
        S60_SDK_LIB=str(libraries),
        QEMBIAN_ROMS=os.environ.get("QEMBIAN_ROMS") or str(root / "roms"),
    )
    subprocess.run(
        ["bash", "src/sygl/build-clang.sh", "--device", model],
        cwd=stage,
        env=environment,
        check=True,
    )
    # The hosted_kernel argument lets device.build reuse a compiled kernel
    # image. Here that is the existing ARM kernel-side.img, not a host ABI.
    command = """
import sys

sys.path.insert(0, "tools")
import device

device.build(
    device.load(sys.argv[1]),
    standins=False,
    hosted_kernel=sys.argv[2],
    out=sys.argv[3],
)
"""
    subprocess.run(
        [
            "python3",
            "-I",
            "-c",
            command,
            model,
            kernel or original / "kernel-side.img",
            stage / "result/icons.img",
        ],
        cwd=stage,
        env=environment,
        check=True,
    )


def build(name, model):
    if model.partition("@")[0] != MODEL:
        raise ValueError("This graphics build requires an N95 8GB.")
    sys.path.insert(0, str(Path.cwd() / "tools"))
    import instance

    root, original, cache, inst = _paths(name, model)
    if _complete(cache):
        return
    if instance.running(inst):
        raise ValueError("Stop the virtual phone before building graphics support.")
    cache.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=cache.parent) as temporaryPath:
        stage = Path(temporaryPath)
        result = stage / "result"
        result.mkdir()
        _compose(root, original, stage, model)
        if not _complete(result):
            raise RuntimeError("The N95 graphics build is incomplete.")
        result.rename(cache)


if __name__ == "__main__":
    if sys.argv[1:] == ["--prepare"]:
        check(Path.cwd())
    else:
        build(*sys.argv[1:])
