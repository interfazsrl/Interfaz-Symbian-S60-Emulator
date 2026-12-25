"""Build and select EKA1 images from the Qembian working directory."""

import filecmp
import json
import re
import tempfile
from hashlib import file_digest
from pathlib import Path

_STOCK = {
    "ngage": ("nem4", "nem440.3c1", "nem440.326"),
    "ngageqd": ("rh29", "RH2941.0C1", "RH2941.026"),
    "nokia6600": ("nhl10", "NHL105530.C1", "NHL105530.26"),
    "nokia3650": ("nhl8", "NHL83041.7C1", "NHL83041.726"),
    "nokia7650": ("nhl2", "NHL23250.6C1", "NHL23250.677"),
    "nokian70": ("rm84", "RM84_51003301.C0", "RM84_51003301.V05"),
    "nokia6630": ("rm1", "RM1_6.050340_B4.C0R", "RM1_6.050340.v27"),
}
_NAND_SIZE = 4096 * 32 * 528
_NAND_MODELS = {"nokian70": "N70", "nokia6630": "6630"}


def _profile(model, name):
    if model not in _STOCK:
        raise ValueError("Unknown EKA1 model.")
    code = _STOCK[model][0]
    # Qembian calls the 7650 extraction folder nhl2. Our profile uses
    # the complete Phoenix product identifier NHL-2NA.
    if model == "nokia7650":
        prefix = "snhl2na"
    else:
        prefix = "s" + code
    if name == prefix:
        return Path.cwd() / "eka1" / code, True
    if not re.fullmatch(prefix + "v[0-9a-f]{12}", name):
        raise ValueError("Invalid EKA1 firmware profile.")
    return Path.cwd() / "build/legacy-variants" / name, False


def _pair(files):
    if not isinstance(files, (list, tuple)) or len(files) != 2:
        raise ValueError("Choose a core and a language pack.")
    for item in files:
        if (
            not isinstance(item, str)
            or not item
            or not item.isprintable()
            or item in (".", "..")
            or any(character in item for character in "/\\:")
            or Path(item).suffix.lower() in (".rpl", ".pm")
        ):
            raise ValueError("Invalid EKA1 firmware filename.")
    if files[0].casefold() == files[1].casefold():
        raise ValueError("The two firmware files must be different.")
    return tuple(files)


def _bb5(folder, model, paths, run, stock):
    core = folder / "fiasco/core"
    if stock:
        variantName = paths[1].suffix[1:].lower()
    else:
        variantName = "variant"
    pack = folder / "fiasco" / variantName
    for path, output in zip(paths, (core, pack)):
        run("python3", "tools/fiasco.py", path, "--out", output)
    # FIASCO writes the address into each filename. Alternate versions may
    # put the core header, payload or ROFx at different flash offsets.
    headers = list(core.glob("SOS*CORE@????????.hdr"))
    if len(headers) != 1:
        raise ValueError(f"Expected one {_NAND_MODELS[model]} SOS core partition.")
    header = headers[0]
    partition, address = header.stem.rsplit("@", 1)
    body = core / f"{partition}@{int(address, 16) + 0x400:08x}.bin"
    variants = []
    for image in pack.glob("*@????????.bin"):
        with image.open("rb") as stream:
            if stream.read(4) == b"ROFx":
                variants.append(image)
    if not body.is_file() or len(variants) != 1:
        raise ValueError("This firmware needs a matching core and one ROFx language image.")
    target = folder / "core"
    rofs = folder / "output/rom/rofs.img"
    target.mkdir(exist_ok=True)
    rofs.parent.mkdir(parents=True, exist_ok=True)
    run("python3", "eka1/tools/xzip_core.py", header, body, target / "ROM.bin", "--rofs", rofs)
    run("python3", "studio_nand.py", target / "nand.img", rofs, variants[0], model)


def _images(folder, model, files):
    if model in _NAND_MODELS:
        ppm = folder / "core"
        rom = ppm / "ROM.bin"
        nand = ppm / "nand.img"
        if not nand.is_file() or nand.stat().st_size != _NAND_SIZE:
            raise ValueError(f"Missing or incomplete {_NAND_MODELS[model]} NAND image.")
    else:
        rom = folder / "output/rom/ROM.bin"
        ppm = folder / "extracted" / files[1]
        if not any(
            sourcePath.is_file() and sourcePath.stat().st_size
            for sourcePath in ppm.glob("segment_*_????????.bin")
        ):
            raise ValueError("No PPM segments found for this firmware.")
    if not rom.is_file() or not rom.stat().st_size:
        raise ValueError("Missing EKA1 ROM image.")
    return rom, ppm


def _extract(folder, model, paths, run, stock):
    if model in _NAND_MODELS:
        _bb5(folder, model, paths, run, stock)
    else:
        run(
            "python3",
            "eka1/tools/eka1_extract.py",
            *paths,
            "-o",
            folder / "output",
            "--report",
            "--rom-source=" + paths[0].name,
        )
        run("python3", "eka1/dct4_extract.py", *paths, "-o", folder / "extracted")
    _images(folder, model, [sourcePath.name for sourcePath in paths])


def _publishStock(stage, folder, model, files):
    """Keep installed images intact. Resume incomplete imports by adding missing files."""
    root = folder.resolve()
    if folder.is_symlink() or root != folder.absolute():
        raise ValueError("Invalid firmware output directory.")
    if not folder.exists():
        stage.rename(folder)
        return
    # Older installs have no manifest. Compare the actual boot inputs before
    # adding anything. A second language pack must never change existing flash.
    rom, ppm = _images(stage, model, files)
    if model in _NAND_MODELS:
        inputs = [rom, ppm / "nand.img"]
    else:
        segments = "segment_*_????????.bin"
        inputs = [rom, *ppm.glob(segments)]
        installed = folder / ppm.relative_to(stage)
        if any(not (ppm / path.name).is_file() for path in installed.glob(segments)):
            raise ValueError("Existing PPM belongs to different firmware.")
    for path in inputs:
        dest = folder / path.relative_to(stage)
        if dest.resolve() != dest or (
            dest.exists() and (not dest.is_file() or not filecmp.cmp(path, dest, shallow=False))
        ):
            raise ValueError("This profile already belongs to different firmware.")

    def install(source, dest):
        if dest.is_symlink():
            raise ValueError("Invalid firmware output path.")
        if not dest.exists():
            source.rename(dest)
        elif source.is_dir() and dest.is_dir():
            for entry in source.iterdir():
                install(entry, dest / entry.name)
        elif source.is_dir() or not dest.is_file():
            raise ValueError("Unexpected firmware output path.")

    install(stage, folder)
    _images(folder, model, files)


def buildLegacy(model, name, inbox, files, run):
    """Use the assigned core and language roles, independent of filename conventions."""
    folder, stock = _profile(model, name)
    files = _pair(files)
    if stock and files != _STOCK[model][1:]:
        raise ValueError("Use a separate profile for alternate firmware.")
    paths = [Path(inbox).absolute() / sourceFile for sourceFile in files]
    for path in paths:
        if path.is_symlink() or not path.is_file() or not 0 < path.stat().st_size <= 1 << 30:
            raise ValueError("Missing or invalid EKA1 firmware file.")
    if stock:
        # dct4_extract requires brand new output directories. Never run it
        # with --force over a working phone, even after an interrupted import.
        folder.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=folder.parent) as temporaryPath:
            stage = Path(temporaryPath) / "images"
            stage.mkdir(mode=0o700)
            _extract(stage, model, paths, run, True)
            _publishStock(stage, folder, model, files)
        return

    # The profile's writable flash persists independently. Never associate it
    # with a different pair of images, even if a profile ID is reused.
    hashes = []
    for path in paths:
        with path.open("rb") as stream:
            hashes.append(file_digest(stream, "sha256").hexdigest())
    if folder.exists():
        previous = json.loads((folder / "variant.json").read_text(encoding="utf-8"))
        if previous.get("model") != model or previous.get("hashes") != hashes:
            raise ValueError("This profile already belongs to different firmware.")
        _images(folder, model, _pair(previous["files"]))
        return

    folder.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder.parent) as temporaryPath:
        stage = Path(temporaryPath) / "images"
        stage.mkdir(mode=0o700)
        _extract(stage, model, paths, run, False)
        manifest = dict(model=model, files=files, hashes=hashes)
        (stage / "variant.json").write_text(json.dumps(manifest), encoding="utf-8")
        stage.rename(folder)


def _checkFlash(model, name):
    if model in _NAND_MODELS:
        # rm1_nand_init automatically seeds a new --flash from --ppm/nand.img.
        # Don't allow a truncated user flash to be overwritten by that process.
        flash = Path.cwd() / "build/ngage/phones" / (name + ".flash")
        if flash.exists() and flash.stat().st_size != _NAND_SIZE:
            raise ValueError(
                f"Incomplete saved {_NAND_MODELS[model]} flash. The existing file was left untouched."
            )


def legacyOptions(model, name):
    """Override ngage_sess paths for variants only. The caller supplies --flash."""
    folder, stock = _profile(model, name)
    if stock:
        _checkFlash(model, name)
        return []
    info = folder / "variant.json"
    if not info.is_file():
        raise ValueError("This EKA1 firmware has not been imported.")
    manifest = json.loads(info.read_text(encoding="utf-8"))
    if manifest.get("model") != model:
        raise ValueError("This EKA1 firmware belongs to another model.")
    rom, ppm = _images(folder, model, _pair(manifest.get("files")))
    _checkFlash(model, name)
    # ngage_sess interpolates the PPM directory in QEMU's comma-separated -M.
    options = ["--rom", str(rom), "--ppm", str(ppm).replace(",", ",,")]
    if model == "nokian70":
        # ngage_run.py's fatal breakpoint is a fixed address in stock N70
        # firmware. In another ROM that same address can be normal code.
        options.extend(["--catch", "pabt,dabt"])
    return options
