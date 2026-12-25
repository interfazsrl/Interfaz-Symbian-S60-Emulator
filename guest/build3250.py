"""Compose the 3250 split XIP with the Qembian moving-model Symbian 9.1 kernel."""

import hashlib
import json
import re
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

MODEL = "nokia-3250-rm38"


def _virtualStartup(resource):
    """Keep the phone's applications. This board lacks both fax transports."""
    # This optional worker dies during cleanup with neither Bluetooth nor
    # a USB serial modem. The same record occurs in three 04.60 boot modes.
    # Command 18 is the empty starter action. Preserve all resource offsets.
    fax = b"\x01\x00\x17\x17z:\\sys\\bin\\FaxModem.exe"
    if resource.count(fax) != 3:
        return resource
    return resource.replace(fax, b"\x12" + fax[1:])


def _playbackWindows(source):
    # This firmware gets buffer addresses via ISI and maps each ring with
    # control 2. Later phones use control 8 to make the same bindings.
    hook = "p = WritableBuffer(aClient);"
    if source.count(hook) != 1:
        raise RuntimeError("Unexpected Mdaif driver version.")
    return source.replace(
        hook,
        """const TUint32 offset = w[0] - 0x10000000u;
            if (offset >= KWritableSize || w[1] > KWritableSize - offset)
            {
                return KErrArgument;
            }
            p = WritableBuffer(aClient);
            if (p)
            {
                p = (const TUint8*)p + offset;
                if ((offset % 0x20000) == 0 && w[1] && w[1] <= 0x20000)
                {
                    BindSlot(offset / 0x20000, offset, w[1]);
                }
            }""",
    )


def _write(path, data):
    if path.is_file() and path.read_bytes() == data:
        return
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
        out.write(data)
    Path(out.name).replace(path)


def _inputs(inbox, files, profile, product=None):
    match = re.fullmatch(r"(\d{1,10}(?:\.\d{1,10}){1,6})-ifz-([0-9a-f]{12})", profile, re.ASCII)
    if (
        not match
        or len(match[1]) > 42
        or set(files) not in ({"core", "rofs2"}, {"core", "rofs2", "uda"})
    ):
        raise ValueError("Select the RM-38 core and matching variant.")
    digest = hashlib.sha256()
    for part in (MODEL, match[1]):
        digest.update(part.encode() + b"\0")
    if product:
        digest.update(product.encode() + b"\0")
    paths = {}
    for key in ("core", "rofs2", "uda"):
        if key not in files:
            continue
        name = files[key]
        if not re.fullmatch(r"[\w][\w .()+-]{0,229}", name):
            raise ValueError("Invalid RM-38 firmware filename.")
        path = inbox / name
        if not path.is_file() or path.is_symlink() or not 1 <= path.stat().st_size <= 256 << 20:
            raise ValueError("Invalid RM-38 firmware image.")
        digest.update(name.encode() + b"\0")
        with path.open("rb") as stream:
            digest.update(hashlib.file_digest(stream, "sha256").digest())
        paths[key] = path
    if digest.hexdigest()[:12] != match[2]:
        raise ValueError("The selected files changed during import.")
    return paths, match[1]


@contextmanager
def standinScript():
    """Keep the original display, startup and playback fixes on every kernel build."""
    # The language extension is linked at FC000000. A stock 64 MiB staging
    # limit would put the kernel inside the extension. Keep the larger limit
    # private to this build, including the second invocation in the container.
    base = Path("scripts/build-standins.sh").read_text()
    if base.count("romsize=0x4000000") != 1 or base.count("/work/scripts/build-standins.sh") != 1:
        raise RuntimeError("Unexpected stand-in builder version.")
    with tempfile.TemporaryDirectory(dir="build", prefix="rm38-") as temporaryPath:
        staged = Path(temporaryPath) / "standins.sh"
        text = base.replace("romsize=0x4000000", "romsize=0x6000000")
        if staged.is_absolute():
            stagedPath = staged.relative_to(Path.cwd())
        else:
            stagedPath = staged
        text = text.replace(
            "/work/scripts/build-standins.sh",
            "/work/" + str(stagedPath),
        )
        text = text.replace('dirname "$0")/..', 'dirname "$0")/../..')
        # Substitute the 3250 driver in the disposable stand-in tree only.
        hook = 'cp "$GEN/bld.inf" "$DST/bld.inf"'
        if text.count(hook) != 1:
            raise RuntimeError("Missing stand-in staging directory.")
        # EStart 1.0.1063 requests one byte of startup mode using request 2.
        custom = Path("src/standins/custom/custom.cpp").read_text()
        if custom.count("if (aReq == 0)") != 1 or custom.count("if (aFn != KFlashTypeEntry") != 1:
            raise RuntimeError("Unexpected Custom driver version.")
        custom = custom.replace(
            "if (aReq == 0)",
            """if (aReq == 2)
    {
        const TUint8 mode = 1; // MTC_NORMAL
        return Kern::ThreadRawWrite(aClient, (TAny*)aArgs[0], &mode, sizeof(mode));
    }
    if (aReq == 0)""",
        )
        custom = custom.replace("TInt aFn, TAny*, TAny* a2", "TInt aFn, TAny* a1, TAny* a2")
        custom = custom.replace(
            "if (aFn != KFlashTypeEntry",
            """if (aFn == 4) {
        return KErrNone;
    }
    if (aFn == 5)
    {
        const TInt reset = 0;
        return Kern::ThreadRawWrite(aClient, a1, &reset, sizeof(reset));
    }
    if (aFn != KFlashTypeEntry""",
        )
        (staged.parent / "custom.cpp").write_text(custom)
        mdaif = Path("src/standins/aamdaifdriver/aamdaifdriver.cpp")
        (staged.parent / mdaif.name).write_text(_playbackWindows(mdaif.read_text()))
        text = text.replace(
            hook,
            hook
            + """
cp "$(dirname "$0")/custom.cpp" "$DST/custom/custom.cpp"
cp "$(dirname "$0")/aamdaifdriver.cpp" "$DST/aamdaifdriver/aamdaifdriver.cpp"
cp /work/models/nokia-3250-rm38/lcd3250.cpp "$DST/d_display/d_display.cpp"
sed -i 's/d_display\\.ldd/lcd.ldd/' "$DST/d_display/d_display.mmp"
""",
        )
        staged.write_text(text)
        staged.chmod(0o755)
        yield staged


def _compose(device, prof):
    from arm926 import configure

    configure()
    original = device._run
    with standinScript() as staged:

        def run(commandArguments, *args, **kwargs):
            if commandArguments[0] == "scripts/build-standins.sh":
                commandArguments = [str(staged), *commandArguments[1:]]
            return original(commandArguments, *args, **kwargs)

        try:
            device._run = run
            device.build(prof, kernel=True)
        finally:
            device._run = original


def build(profile, inbox, files, product=None):
    sys.path.insert(0, str(Path("tools").absolute()))
    import device
    import romimg
    from xip3250 import reconstruct

    paths, version = _inputs(inbox, files, profile, product)
    product = product or "RM-38"
    data = reconstruct(paths["core"], paths["rofs2"], product)
    rom = romimg.Rom(data)
    softwareVersionFile = next(
        (romFile for romFile in rom.walk() if romFile["path"].lower().endswith("/versions/sw.txt")),
        None,
    )
    if not softwareVersionFile:
        raise ValueError("RM-38 system version file missing.")
    info = (
        rom.bytes(softwareVersionFile["addr"], softwareVersionFile["size"])
        .decode("utf-16le", errors="replace")
        .lstrip("\ufeff")
    )
    if product not in info or not re.match(
        r"\s*[Vv]?\s*" + re.escape(version) + r"(?![0-9.])", info
    ):
        raise ValueError(f"The selected version does not match the {product} core.")
    sha = hashlib.sha256(data).hexdigest()
    firmwareDirectory = Path(device.MODELS) / MODEL / "firmware" / profile
    firmwareDirectory.mkdir(exist_ok=True, parents=True)
    metadata = f'[device]\ntype_code = "{product}"\n[firmware]\nversion = "{version}"\n[firmware.identity.sha256]\n"core-flat.img" = "{sha}"\n'
    _write(firmwareDirectory / "firmware.toml", metadata.encode())
    prof = device.load(MODEL + "@" + profile)
    if product == "RM-38" and version == "04.60":
        starter = next(
            (
                romFile
                for romFile in rom.walk()
                if romFile["path"].lower() == "resource/starter_arm.rsc"
            ),
            None,
        )
        if starter:
            dataIn = bytes(rom.bytes(starter["addr"], starter["size"]))
            adjusted = _virtualStartup(dataIn)
            if adjusted != dataIn:
                _write(firmwareDirectory / "Starter_Arm.rsc", adjusted)
                prof["rom"]["files"].append(dict(rom=starter["path"], local="Starter_Arm.rsc"))
    devicePaths = device.paths(prof)
    output = Path(devicePaths["dir"])
    output.mkdir(parents=True, exist_ok=True)
    _write(Path(devicePaths["core_flat"]), data)
    del data, rom
    with (output / "core-files.txt").open("wb") as out:
        subprocess.run(
            [
                "python3",
                "tools/romimg.py",
                devicePaths["core_flat"],
                "--json",
                devicePaths["core_json"],
            ],
            stdout=out,
            check=True,
        )
    _compose(device, prof)


if __name__ == "__main__":
    build(sys.argv[1], Path(sys.argv[2]), json.loads(sys.argv[3]), *sys.argv[4:])
