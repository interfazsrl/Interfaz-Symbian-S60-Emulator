"""Build a private N93 Syborg image from the selected Phoenix components."""

import hashlib
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

MODEL = "nokia-n93-rm55"


def _displaySource(source):
    """Keep the cover rotation independent of the primary Syborg framebuffer."""
    hook = "case 10:\t\t// the screen this channel serves"
    rotation = "static TUint Rotation = 0;"
    read = "return Kern::ThreadRawWrite(client, a1, &Rotation, sizeof(TInt));"
    if "static TUint coverRotation" in source:
        raise ValueError("The N93 cover driver is already installed.")
    if any(source.count(marker) != 1 for marker in (hook, rotation, read)):
        raise ValueError("Unexpected Qembian display driver version.")
    source = source.replace(rotation, "static TUint Rotation = 0;\nstatic TUint coverRotation = 0;")
    source = source.replace(
        read,
        """if (iScreen == 1)
            {
                return Kern::ThreadRawWrite(client, a1, &coverRotation, sizeof(TInt));
            }
            return Kern::ThreadRawWrite(client, a1, &Rotation, sizeof(TInt));""",
    )
    return source.replace(
        hook,
        """case ~0x8003:
            if (iScreen == 1) {
                TUint32 orientation = 0;
                TInt readResult = KErrArgument;
                if (a2) {
                    readResult = Kern::ThreadRawRead(client, a2, &orientation, sizeof(orientation));
                }
                if (readResult == KErrNone && orientation != 0 && orientation != 2) {
                    readResult = KErrNotSupported;
                }
                if (readResult == KErrNone) {
                    coverRotation = orientation;
                }
                TRequestStatus* status = (TRequestStatus*)a1;
                Kern::RequestComplete(status, readResult);
                return KErrNone;
            }
            break;
        """
        + hook,
    )


def _displayDriver():
    # Separate build target. Other devices keep Qembian's original driver.
    folder = Path("src/standins/d_display")
    source = _displaySource((folder / "d_display.cpp").read_text())
    mmp = (folder / "d_display.mmp").read_text()
    for token in ("VariantTarget(d_display,ldd)", "d_display.cpp"):
        if mmp.count(token) != 1:
            raise ValueError("Unexpected Qembian display build target.")
        mmp = mmp.replace(token, token.replace("d_display", "d_display93"))
    for suffix, data in (("cpp", source), ("mmp", mmp)):
        dest = folder / ("d_display93." + suffix)
        if not dest.is_file() or dest.read_text() != data:
            dest.write_text(data)


def _inputs(inbox, files, profile, product=None):
    match = re.fullmatch(r"(\d{1,10}(?:\.\d{1,10}){1,6})-ifz-([0-9a-f]{12})", profile, re.ASCII)
    if (
        not match
        or len(match[1]) > 42
        or not isinstance(files, dict)
        or set(files) not in ({"core", "rofs2"}, {"core", "rofs2", "uda"})
    ):
        raise ValueError("Select the RM-55 core and matching language pack.")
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
        if not isinstance(name, str) or not re.fullmatch(r"[\w][\w .()+-]{0,229}", name):
            raise ValueError("Invalid RM-55 firmware filename.")
        path = inbox / name
        if (
            path in paths.values()
            or path.is_symlink()
            or not path.is_file()
            or not 1 <= path.stat().st_size <= 256 << 20
        ):
            raise ValueError("Invalid RM-55 firmware image.")
        digest.update(name.encode() + b"\0")
        with path.open("rb") as stream:
            digest.update(hashlib.file_digest(stream, "sha256").digest())
        paths[key] = path
    if digest.hexdigest()[:12] != match[2]:
        raise ValueError("The selected files changed during import.")
    return paths, match[1]


def _metadata(paths, version, images, product="RM-55"):
    lines = ["[device]", f'type_code = "{product}"', "[firmware]", f'version = "{version}"']
    for role, sourceFile in paths.items():
        lines.extend(["[[firmware.files]]", f'role = "{role}"', f'glob = "{sourceFile.name}"'])
        if role == "uda":
            lines.extend(['drive = "C"', "optional = true"])
    lines.extend(
        [
            "[firmware.identity.sw]",
            f'type_code = "{product}"',
            f'version = "{version}"',
            "[firmware.identity.sha256]",
        ]
    )
    for image in ("core-flat.img", "rofs1.img", "rofs2.img"):
        with (images / image).open("rb") as sourceFile:
            lines.append(f'"{image}" = "{hashlib.file_digest(sourceFile, "sha256").hexdigest()}"')
    return "\n".join(lines) + "\n"


def build(profile, inbox, files, product=None):
    sys.path.insert(0, str(Path("tools").absolute()))
    import device
    from xip93 import extract

    paths, version = _inputs(inbox, files, profile, product)
    product = product or "RM-55"
    _displayDriver()
    target = MODEL + "@" + profile
    firmwareDirectory = Path(device.MODELS) / MODEL / "firmware" / profile
    firmwareDirectory.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir="build", prefix="rm55-") as temporaryPath:
        stage = Path(temporaryPath)
        extract(paths, stage, version, product)
        with (stage / "core-files.txt").open("wb") as out:
            subprocess.run(
                [
                    sys.executable,
                    "tools/romimg.py",
                    stage / "core-flat.img",
                    "--json",
                    stage / "core.json",
                ],
                stdout=out,
                check=True,
            )
        meta = stage / "firmware.toml"
        meta.write_text(_metadata(paths, version, stage, product), encoding="utf-8")
        meta.replace(firmwareDirectory / meta.name)
        prof = device.load(target)
        output = Path(device.build_dir(prof))
        output.mkdir(exist_ok=True, parents=True)
        for item in stage.iterdir():
            item.replace(output / item.name)
    with tempfile.TemporaryDirectory(dir=output, prefix="compose-") as temporaryPath:
        image = Path(temporaryPath) / "hybrid.img"
        device.build(prof, kernel=True, out=str(image))
        # Qembian maps the read-only filesystem from a companion file.
        romFileSystem = image.with_suffix(".img.rofs")
        if (
            not image.is_file()
            or not romFileSystem.is_file()
            or not image.stat().st_size
            or not romFileSystem.stat().st_size
        ):
            raise RuntimeError("The N93 system image or file system is missing.")
        romFileSystem.replace(output / romFileSystem.name)
        image.replace(output / image.name)


if __name__ == "__main__":
    build(sys.argv[1], Path(sys.argv[2]), json.loads(sys.argv[3]), *sys.argv[4:])
