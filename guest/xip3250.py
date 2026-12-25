"""Reconstruct the Nokia 3250 split XIP in memory for Qembian's ROM composer."""

import mmap
import struct
from pathlib import Path

import romimg
from fiasco import blocks

_BASE = 0xF8000000
_CORE = _BASE + 0x1000
_EXT = 0xFC000000
_BOOT = (
    "ekern.exe",
    "euser.dll",
    "efile.exe",
    "estart.exe",
    "ewsrv.exe",
    "eiksrvs.exe",
    "starter.exe",
    "startup.exe",
    "sysap.exe",
    "menu.exe",
)


def _read(path, names, limit):
    """Concatenate XIP payloads in virtual order, independent of flash order."""
    chunks = {key: [] for key in names}
    with (
        Path(path).open("rb") as sourceFile,
        mmap.mmap(sourceFile.fileno(), 0, access=mmap.ACCESS_READ) as data,
    ):
        if len(data) < 5 or data[0] != 0xB2:
            raise ValueError("Expected an RM-38 B2 firmware container")
        current = None
        for _, tag, _, name, size, loc, offset in blocks(data):
            if offset + size > len(data):
                raise ValueError("Truncated RM-38 firmware block")
            if tag in (0x27, 0x28):
                current = name
            elif tag == 0x17 and current in chunks:
                # The flash TOC is detached from the second core segment.
                if current == "SOS+CORE1" and loc == 0x400 and size == 0x280:
                    continue
                chunks[current].append((loc, size, offset))

        payload = bytearray()
        for name, records in chunks.items():
            if not records:
                raise ValueError(f"Missing RM-38 partition {name}")
            records.sort()
            cursor = records[0][0]
            skip = 0xC00  # partition metadata preceding each page-aligned XIP segment
            start = len(payload)
            for loc, size, offset in records:
                if loc != cursor or not size:
                    raise ValueError(f"Noncontiguous RM-38 partition {name}")
                cursor = cursor + size
                if skip >= size:
                    skip = skip - size
                    continue
                if len(payload) + size - skip > limit:
                    raise ValueError(f"Oversized RM-38 partition {name}")
                payload.extend(data[offset + skip : offset + size])
                skip = 0
            if len(payload) == start or (len(payload) - start) % 0x1000:
                raise ValueError(f"Incomplete RM-38 XIP segment in {name}")
    return payload


def _exceptions(data, base, address):
    offset = address - base
    if not 0 <= offset <= len(data) - 8:
        raise ValueError("Invalid RM-38 exception table address")
    (count,) = struct.unpack_from("<I", data, offset)
    if count > 65535 or offset + 8 + count * 4 > len(data):
        raise ValueError("Invalid RM-38 exception table size")
    entries = struct.unpack_from(f"<{count + 1}I", data, offset + 4)
    if (
        entries[0] < base
        or entries[-1] > base + len(data)
        or any(previousEntry >= nextEntry for previousEntry, nextEntry in zip(entries, entries[1:]))
    ):
        raise ValueError("Invalid RM-38 exception table entries")
    return entries


def _checkBoot(flat, coreEnd, product):
    rom = romimg.Rom(flat)

    def mapped(address, size):
        return (
            _CORE <= address
            and address + size <= coreEnd
            or _EXT <= address
            and address + size <= _BASE + len(flat)
        )

    files = {}
    for entry in rom.walk():
        if not mapped(entry["addr"], entry["size"]):
            raise ValueError("RM-38 ROM directory references unmapped data")
        files[entry["path"].casefold()] = entry

    for name in ("sw.txt", "langsw.txt"):
        entry = files.get("resource/versions/" + name)
        if not entry or entry["size"] > 4096:
            raise ValueError(f"Missing RM-38 version information in {name}")
        version = rom.bytes(entry["addr"], entry["size"]).decode("utf-16le")
        if product not in version.replace("\\n", "\n").splitlines():
            if product == "RM-38":
                label = "Nokia 3250 (RM-38)"
            else:
                label = product
            raise ValueError(f"Expected {label} firmware in {name}")

    for name in _BOOT:
        entry = files.get("sys/bin/" + name)
        if not entry or not romimg.is_image(rom, entry):
            raise ValueError(f"Missing RM-38 boot image {name}")
        image = rom.image(entry["addr"])
        if name.endswith(".dll"):
            uid = romimg.E32_UIDS_DLL
        else:
            uid = romimg.E32_UIDS_EXE
        if (
            image["uid1"] != uid
            or not image["codesize"]
            or not mapped(image["code"], image["codesize"])
        ):
            raise ValueError(f"Invalid RM-38 boot image {name}")


def _reconstruct(core, language, product):
    body = _read(core, ("MCUSW", "SOS+CORE1"), _EXT - _CORE)
    rom = romimg.Rom(body)
    if (
        rom.base != _CORE
        or rom.hdrsize != 0x200
        or rom.comptype
        or rom.compsize != len(body)
        or rom.uncompsize != len(body)
        or not len(body) <= rom.size <= _EXT - _BASE
    ):
        raise ValueError("Invalid RM-38 core XIP header or length")
    rom.roots()
    overlay = _read(language, ("SOS+EXT0",), 32 << 20)
    base, size, roots = struct.unpack_from("<III", overlay, 4)
    compressed, actual, search = struct.unpack_from("<III", overlay, 0x30)
    if (
        base != _EXT
        or roots != _EXT + 0x80
        or not len(overlay) <= size <= 32 << 20
        or compressed != len(overlay)
        or actual != len(overlay)
    ):
        raise ValueError("Invalid RM-38 extension XIP header or length")
    if struct.unpack_from("<QI", overlay, 0x20) != (rom.time, rom.checksum):
        raise ValueError("RM-38 language pack does not match the core build")

    # romcompose consumes one search table. Keep the final fencepost only.
    mainTable = _exceptions(body, _CORE, rom.excsearch)
    extTable = _exceptions(overlay, _EXT, search)
    table = mainTable[:-1] + extTable
    tableAt = _CORE + len(body)
    if tableAt + 4 + 4 * len(table) > _EXT:
        raise ValueError("Insufficient space for the RM-38 exception table")

    # Preserve all original pointers, including the native header at F8001000.
    # Only the composer's copy on the prefix page describes the combined view.
    flat = bytearray(_EXT - _BASE + len(overlay))
    flat[_CORE - _BASE : tableAt - _BASE] = body
    flat[_EXT - _BASE :] = overlay
    flat[: rom.hdrsize] = body[: rom.hdrsize]
    struct.pack_into("<III", flat, 140, _BASE, len(flat), roots)
    struct.pack_into("<I", flat, 188, tableAt)
    struct.pack_into("<II", flat, 240, len(flat), len(flat))
    struct.pack_into(f"<I{len(table)}I", flat, tableAt - _BASE, len(table) - 1, *table)
    _checkBoot(flat, tableAt, product)
    return flat


def reconstruct(core, language, product="RM-38"):
    """Return a flat, validated XIP bytearray without writing the source files."""
    try:
        return _reconstruct(core, language, product)
    except (struct.error, IndexError, romimg.RomError, RecursionError) as errorDetails:
        raise ValueError("Malformed RM-38 firmware structure") from errorDetails
