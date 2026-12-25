"""Recognize early S60 Phoenix packages, including the 3250 and N93."""

import re
import xml.etree.ElementTree as elementTree
from pathlib import Path

_EXAMPLES = {
    "RM-38": (
        "rm38_04.60_prod_core.fpsx",
        "rm38_04.60_prod_variant_01_euro1.fpsx",
        "rm38_04.60_LFFS_Image_EMEA.fpsx",
    ),
    "RM-55": ("RM55PE110034.C0", "RM55PE110034.V01", "rm55_8495417_V2.00.fpsx"),
}
_LAYOUT = (("core", False), ("rofs2", False), ("uda", True))
_VERSION = re.compile(r"[0-9]{1,10}(?:\.[0-9]{1,10}){1,6}")
_BLOCKED = {
    ".pm",
    ".rpl",
    ".exe",
    ".com",
    ".bat",
    ".cmd",
    ".ps1",
    ".sis",
    ".sisx",
    ".ini",
    ".vpl",
    ".dcp",
    ".xml",
    ".zip",
    ".rar",
    ".7z",
    ".dll",
    ".txt",
    ".log",
}
_PHONE = re.compile(
    r"^(?:nokia[ _-]*)?((?:rm|rh|ra|rx|nem|nhl)[ _-]?\d+[a-z]{0,3}?|[ne]\d+i?|3250)(?=$|[-_. ]|pe\d)",
    re.I,
)


def handles(phone):
    return phone.boardCode in _EXAMPLES


def roles(phone):
    if handles(phone):
        return list(_LAYOUT)
    else:
        return []


def files(phone):
    return [(name, optional) for name, (_, optional) in zip(_EXAMPLES.get(phone.code, ()), _LAYOUT)]


def _belongs(phone, name):
    if phone.template and re.match(phone.codePattern + r"(?=[_. -]|pe\d)", name, re.I):
        return True
    mark = _PHONE.match(name)
    if not mark:
        return True  # manually assigned, unnamed images are allowed
    identity = re.sub("[-_ ]", "", mark[1]).casefold()
    return identity in (phone.code.replace("-", "").casefold(), phone.title.casefold())


def _permitted(name):
    return (
        re.fullmatch(r"[\w][\w .()+-]{0,229}", name)
        and not name.endswith((" ", "."))
        and Path(name).suffix.lower() not in _BLOCKED
        and not re.search(r"(?:^|[_. -])(?:signature|erase|cert|checksum)(?:$|[_. -])", name, re.I)
    )


def identify(phone, path):
    """Classify a basename without reading a large flash image in the file picker."""
    name = Path(path).name.casefold()
    if not handles(phone) or not _belongs(phone, name) or not _permitted(name):
        return None
    # N93 Phoenix packs name Content by part number and its own revision.
    if phone.boardCode == "RM-55" and re.fullmatch(
        phone.codePattern + r"_\d{7}_v\d+\.\d+\.fpsx", name
    ):
        return "uda"
    if re.search(r"(?:^|[._ -])(?:lffs|content|uda|u\d{1,2})(?:[._ -]|$)|\.\d{2}u$", name):
        return "uda"
    if re.search(r"(?:^|[._ -])(?:variant|rofx|rofs2|ppm)(?:[._ -]|$)|\.v[0-9a-z]{2,3}$", name):
        return "rofs2"
    if re.search(r"(?:^|[._ -])(?:core|mcu|c00)(?:[._ -]|$)|\.c\d{1,2}r?$", name):
        return "core"
    return None


def _version(phone, path):
    name = Path(path).name
    if phone.template:
        prefix = re.match(phone.codePattern, name, re.I)
    else:
        prefix = None
    prefix = prefix or _PHONE.match(name)
    if not prefix:
        return ""
    # RM55PE110034.C0 and .V01 are the MCU and PPM for 11.0.034.
    suffix = name[prefix.end() :]
    compact = re.match(r"pe(\d{1,3})(\d)(\d{3})(?=[_. -]|$)", suffix, re.I)
    if compact:
        return ".".join(compact.groups())
    release = re.match(
        r"[._ -]+(?:(?:rofx|rofs2|core|variant)[._ -]+)?v?"
        r"(\d+(?:\.\d+){1,6})(?=[_. -]|$)",
        suffix,
        re.I,
    )
    if release:
        return release[1]
    else:
        return ""


def firmwareVersion(phone, chosen):
    for role, _ in roles(phone):
        if role in chosen:
            release = _version(phone, chosen[role])
            if release:
                return release
    return ""


def _checkRegion(phone, chosen, release):
    # Confirmed by the 04.60 VPLs. Other versions may number packs differently.
    if phone.code != "RM-38" or release not in ("04.60", "4.60"):
        return
    language = Path(chosen["rofs2"]).name.lower()
    pack = re.search(r"_prod_variant_(\d{2})[_.]", language)
    if not pack:
        return
    number = int(pack[1])
    core = Path(chosen["core"]).name.lower()
    if "_prod_core" in core and ("_apac2." in core) != (number == 14):
        raise ValueError("The APAC2 core and language variant 14 must be selected together.")
    content = Path(chosen.get("uda", "")).name.lower()
    if "_lffs_image_" not in content:
        return
    region = {11: "china", 14: "apac2", 12: "apac", 13: "apac", 15: "apac", 16: "apac", 17: "apac"}
    if number in (1, 2, 3, 4, 5, 6, 7, 9, 18, 19):
        defaultRegion = "emea"
    else:
        defaultRegion = ""
    expected = region.get(number, defaultRegion)
    if expected and not content.endswith("_" + expected + ".fpsx"):
        raise ValueError(
            f"Select the {expected.upper()} LFFS content image for this language pack."
        )


def _validateImage(path, role):
    """Reject setup files and truncated B2 containers before accepting an import."""
    with path.open("rb") as image:
        header = image.read(5)
        if header.startswith((b"\xa2", b"MZ", b"PK\x03\x04", b"\x7fELF")):
            raise ValueError(f"{path.name} is not a BB5 firmware image.")
        if header[:1] == b"\xb2":
            # tools/fiasco.py starts the block chain after this big-endian size.
            start = 5 + int.from_bytes(header[1:], "big")
            if len(header) < 5 or start + 5 > path.stat().st_size:
                raise ValueError(f"Incomplete {role.upper()} image. Check {path.name}.")
            image.seek(start)
            block = image.read(4)
            if block[:3] in (b"\x5d\x01\x27", b"\x5d\x01\x28"):
                partition = image.read(block[3])[20:32].rstrip(b"\0").replace(b"*", b"+")
                if (partition.startswith(b"SOS+EXT") and role != "rofs2") or (
                    partition.startswith(b"SOS+CORE") and role != "core"
                ):
                    raise ValueError(f"Wrong partition in {path.name} for {role.upper()}.")


def prepare(phone, chosen, version=""):
    """Return original names in component order. No translation to another model."""
    if not handles(phone) or set(chosen) - dict(_LAYOUT).keys():
        raise ValueError("Unexpected firmware profile or component.")
    version = version.strip() or firmwareVersion(phone, chosen)
    result, names = [], set()
    for role, optional in _LAYOUT:
        if role not in chosen:
            if optional:
                continue
            raise ValueError(f"Select a {role.upper()} image for {phone.code}.")
        path = Path(chosen[role])
        name = path.name
        if not _belongs(phone, name):
            raise ValueError(f"{name} belongs to another model. Choose files for {phone.code}.")
        if not _permitted(name) or not path.is_file() or not 1 <= path.stat().st_size <= 1 << 30:
            raise ValueError(f"Choose a nonempty firmware image up to 1 GiB. Check {name}.")
        if name.casefold() in names:
            raise ValueError("Choose a different image for each component.")
        names.add(name.casefold())
        detected = identify(phone, path)
        if detected and detected != role:
            raise ValueError(f"{name} belongs in the {detected.upper()} field.")
        _validateImage(path, role)
        release = _version(phone, path)
        if release and release != version:
            raise ValueError(f"{name} is for {release}. Select matching files for {version}.")
        result.append((path, name))
    if not _VERSION.fullmatch(version) or len(version) > 42:
        raise ValueError("Enter the firmware version using numbers and dots.")
    _checkRegion(phone, chosen, version)
    return result


def fromVpl(phone, path):
    """Resolve one Phoenix packing list, restricting references to sibling files."""
    path = Path(path)
    if (
        not handles(phone)
        or path.suffix.casefold() != ".vpl"
        or not path.is_file()
        or not 1 <= path.stat().st_size <= 1 << 20
    ):
        raise ValueError("Choose a Phoenix VPL for this phone.")
    try:
        root = elementTree.parse(path).getroot()
    except elementTree.ParseError as errorDetails:
        raise ValueError("Invalid Phoenix packing list.") from errorDetails
    for node in root.iter():
        node.tag = node.tag.split("}")[-1]
    variant = root.find("Variant")
    if (
        variant is None
        or variant.findtext("VariantIdentification/TypeDesignator", "").strip().upper()
        != phone.code
    ):
        raise ValueError(f"Choose a packing list for {phone.code}.")
    version = variant.findtext("SwVersion", "").strip()
    targets = {"mcu": "core", "ppm": "rofs2", "content": "uda", "uda": "uda"}
    chosen = {}
    siblings = {sourcePath.name.casefold(): sourcePath for sourcePath in path.parent.iterdir()}
    for item in variant.findall("FileList/File"):
        role = targets.get(item.findtext("FileSubType", "").strip().casefold())
        if not role:
            continue
        filename = item.findtext("Name", "").strip()
        if role == "uda" and filename.lower().endswith("_prod_content_erase.fpsx"):
            continue  # no data payload, only a flasher erase instruction
        if not _permitted(filename) or role in chosen:
            raise ValueError("Invalid or duplicate component in the Phoenix packing list.")
        selected = siblings.get(filename.casefold())
        if not selected or selected.is_symlink() or not selected.is_file():
            if role == "uda" and item.findtext("Optional", "").strip().lower() == "true":
                continue
            raise ValueError(f"Missing firmware image beside the packing list. Check {filename}.")
        chosen[role] = selected
    prepare(phone, chosen, version)
    return chosen, version or firmwareVersion(phone, chosen)


def match(phone, paths):
    paths = list(map(Path, paths))
    if len(paths) == 1 and paths[0].suffix.casefold() == ".vpl":
        chosen, release = fromVpl(phone, paths[0])
        return prepare(phone, chosen, release)
    chosen = {}
    for path in paths:
        role = identify(phone, path)
        if not role or role in chosen:
            raise ValueError(f"Choose one image per component. Check {path.name}.")
        chosen[role] = path
    return prepare(phone, chosen)
