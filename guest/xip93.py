"""Extract Nokia N93 Phoenix images for Qembian without changing the source pack."""

import mmap
import re
import struct
import tempfile
import zlib
from pathlib import Path

import romimg
from fiasco import blocks
from fw import identity, layout, uda


def _plan(path):
    # Check chunk ranges before the FIASCO assembler allocates by address.
    with (
        path.open("rb") as sourceFile,
        mmap.mmap(sourceFile.fileno(), 0, access=mmap.ACCESS_READ) as data,
    ):
        if len(data) < 5 or data[0] != 0xB2:
            raise ValueError(f"{path.name} is not a Nokia B2 image.")
        for _, tag, _, _, size, location, start in blocks(data):
            if start + size > len(data):
                raise ValueError(f"Truncated firmware block in {path.name}.")
            if tag not in (0x27, 0x28) and location + size > 256 << 20:
                raise ValueError(f"Unexpected flash offset in {path.name}.")
    return layout.plan(path)


def _rofs(data, field, version, product):
    image = identity.rofs_slice(data)
    if not image or len(image) < 48:
        raise ValueError(f"Missing RM-55 file system for {field}.txt.")
    info = identity.rofs_versions(image).get(field, {})
    release = re.sub(r"^[Vv]\s*", "", info.get("version", "")).strip()
    if info.get("type_code") != product or not (
        release == version or (field == "langsw" and release.startswith(version + "."))
    ):
        raise ValueError(f"{field}.txt does not match {product} firmware {version}.")
    return image


def _images(core, language, version, product):
    plan = _plan(core)
    lang = _plan(language)
    if not plan.get("core") or not plan.get("rofs1") or "lang" not in lang or "core" in lang:
        raise ValueError("Select the RM-55 core and a matching language pack.")
    part, compressed = plan["core"]
    header, data = identity.assemble(core, part)
    # Early packs put ROFS1 directly after the deflate stream. Other BB5
    # releases can declare an independent partition and a named ROFx.
    if compressed:
        flat, rest = identity.inflate_sos(header, data)
    else:
        flat, rest = data, None
    del data
    rom = romimg.Rom(flat)
    if (
        rom.base != 0x80000000
        or rom.comptype
        or not 0 < rom.uncompsize <= len(flat)
        or layout.rom_is_paged(flat)
    ):
        raise ValueError("Unsupported RM-55 XIP format.")
    rom.roots()
    if plan["rofs1"] != "after-core":
        rest = identity.assemble(core, plan["rofs1"])[1]
    primary = _rofs(rest, "sw", version, product)
    del rest
    extension = _rofs(identity.assemble(language, lang["lang"])[1], "langsw", version, product)
    if extension[:4] == b"ROFx":
        base = struct.unpack_from("<I", extension, 8)[0] - extension[4]
        if base != struct.unpack_from("<I", primary, 44)[0]:
            raise ValueError("RM-55 language pack does not fit the selected core.")
    return flat, primary, extension


def extract(paths, dest, version, product="RM-55"):
    """Validate all inputs and stage the derived files in a private build directory."""
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest) as folder:
        stage = Path(folder)
        try:
            images = _images(paths["core"], paths["rofs2"], version, product)
            for name, image in zip(("core-flat.img", "rofs1.img", "rofs2.img"), images):
                (stage / name).write_bytes(image)
            if "uda" in paths:
                content = paths["uda"]
                if _plan(content):
                    raise ValueError("Expected an RM-55 Content image.")
                # Phoenix commonly calls this file by part number. Recognize
                # the volume by its FAT header, independent of the filename.
                _, chunks = uda.read(content)
                if uda.fat_facts(chunks[0][1])["bytes"] > 256 << 20:
                    raise ValueError("Oversized RM-55 Content image.")
                del chunks
                uda.write_image(content, str(stage / "uda-c.img"))
        except (
            IndexError,
            struct.error,
            zlib.error,
            romimg.RomError,
            uda.UdaError,
            RecursionError,
        ) as errorDetails:
            raise ValueError(f"Invalid RM-55 firmware structure. {errorDetails}") from errorDetails
        for item in stage.iterdir():
            item.replace(dest / item.name)
