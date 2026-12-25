"""Phoenix naming and preflight for the Nokia 3650 and 7650 EKA1 boards."""

import re
from pathlib import Path

CLASSIC = {
    "nokia3650": ("nhl830", "nhl8"),
    "nokia7650": ("nhl232", "nhl2na"),
}


def _compact(name):
    value = re.sub(r"[-_ ]", "", Path(name).name.lower())
    return re.sub(r"^nhl0([28])", r"nhl\1", value)


def _phoenix(name):
    # The final release digit is in the extension. The other two characters
    # are either the MCU marker or a language pack number.
    value = _compact(name).replace("nhl2na32", "nhl232", 1)
    match = re.fullmatch(r"(nhl830|nhl232)([0-9])([0-9])\.([0-9])(?:c1|[0-9]{2})", value)
    if match:
        release = f"{match[2]}.{match[3]}{match[4]}"
        return match[1], release
    return "", ""


def belongs(phone, name):
    """Distinguish compact Phoenix names from other DCT4 and BB5 models."""
    prefix, release = _phoenix(name)
    if prefix:
        # NHL-8X (3660) V5.08 uses exactly the NHL830 prefix. Qembian
        # assigns its files to a different machine (ngage_run.py).
        if (prefix, release) == ("nhl830", "5.08"):
            return phone.engine == "nokia3660"
        return phone.engine in CLASSIC and CLASSIC[phone.engine][0] == prefix
    if phone.engine not in CLASSIC:
        return None
    filename = Path(name).name.lower()
    compact = _compact(filename)
    if compact.startswith("nhl"):
        if compact.startswith("nhl8x"):
            return False
        return compact.startswith(CLASSIC[phone.engine]) or (
            phone.engine == "nokia7650" and re.match(r"^nhl[-_ ]?0?2[ ._-]", filename) is not None
        )
    if re.match(r"^(?:rm|rh|nem)\d", compact):
        return False
    match = re.match(r"^(?:nokia[-_ ]?)?(\d{4})(?=[_ .-])", filename)
    if match:
        return match[1] == phone.title
    return None


def version(phone, name):
    prefix, release = _phoenix(name)
    if prefix:
        if belongs(phone, name):
            return release
        else:
            return ""
    # Explicit labels sometimes replace the original names after unpacking.
    if phone.engine == "nokia3650":
        code = r"nhl[-_ ]?0?8"
    else:
        code = r"nhl[-_ ]?0?2(?:na)?"
    pattern = rf"^(?:{code}|(?:nokia[-_ ]?)?{phone.title})[-_ ]+v?0?(\d\.\d\d)(?=[ ._-])"
    match = re.match(pattern, Path(name).name, re.I | re.ASCII)
    if match:
        return match[1]
    else:
        return ""


def validateComponent(path, role):
    """Reject Phoenix setup files and truncated A2 headers before transfer.

    The guest's DCT4 and EKA1 extractors validate the full record list and ROM.
    """
    if path.suffix.lower() in (".ini", ".pp", ".txt", ".val", ".pdf"):
        raise ValueError(f"{path.name} is not a firmware image. Select the MCU and one PPM.")
    with path.open("rb") as source:
        header = source.read(9)
    if header[:1] == b"\xa2":
        length = int.from_bytes(header[1:5], "big")
        if len(header) < 9 or length < 4 or 5 + length >= path.stat().st_size:
            raise ValueError(f"Incomplete Phoenix {role.upper()} image: {path.name}.")
    elif header[:1] in (b"\xb2", b"\xb3") or header.startswith((b"MZ", b"PK\x03\x04")):
        raise ValueError(f"{path.name} is not a DCT4 flash image.")
