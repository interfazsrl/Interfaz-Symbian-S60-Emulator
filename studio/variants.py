"""Identify Nokia components by role. The bundled profile is one possible set."""

import json
import re
import tomllib
from functools import lru_cache
from pathlib import Path

from . import classic_import, early_import
from .devices import modelFolder

VERSION = re.compile(r"[0-9]{1,10}(?:\.[0-9]{1,10}){0,6}")
E51_PRODUCTS = {"RM-244", "RM-426"}
_PREFIX = re.compile(r"^(rm|rh|ra|rx|nem|nhl)[-_ ]?(\d+[a-z]{0,3})(?=[_\-. ])", re.I)
_RESERVED = {
    ".pm",
    ".rpl",
    ".exe",
    ".com",
    ".bat",
    ".cmd",
    ".ps1",
    ".sis",
    ".sisx",
    ".vpl",
    ".dcp",
    ".xml",
    ".zip",
    ".rar",
    ".7z",
}


@lru_cache(maxsize=32)
def roles(phone):
    if early_import.handles(phone):
        return early_import.roles(phone)
    if phone.legacy:
        return [("core", False), ("ppm", False)]
    if not phone.engine:
        return []
    path = modelFolder(phone.engine) / "firmware" / phone.version / "firmware.toml"
    with path.open("rb") as sourceFile:
        items = tomllib.load(sourceFile)["firmware"]["files"]
    firmwareRoles = []
    for firmwareFile in items:
        if firmwareFile["role"] == "rofx":
            normalizedRole = "rofs2"
        else:
            normalizedRole = firmwareFile["role"]
        firmwareRoles.append(
            (
                normalizedRole,
                firmwareFile["role"] != "rofx" and bool(firmwareFile.get("optional")),
            )
        )
    return firmwareRoles


def _prefix(phone, path):
    filename = Path(path).name.lower()
    if not phone.template:
        classic = classic_import.belongs(phone, filename)
    else:
        classic = None
    if classic is not None:
        return classic
    code = phone.code.lower().replace("-", "")
    compact = filename.replace("-", "").replace("_", "").replace(" ", "")
    if phone.template and re.match(phone.codePattern + r"(?=[_. -])", filename):
        return True
    if (
        phone.legacy
        and phone.engine != "nokia6630"
        and compact.startswith(code)
        and (not phone.template or re.match(r"^[a-z]+\d+", filename))
    ):
        return True
    mark = _PREFIX.match(filename)
    if mark:
        return "".join(mark.groups()).lower() == code
    product = re.match(r"^([ne]\d{2,3})(?:[-_ ]|$)", filename)
    if product:
        return product[1] == phone.title.lower().split()[0]
    return None


def identify(phone, path):
    if early_import.handles(phone):
        return early_import.identify(phone, path)
    name = Path(path).name.lower()
    if not phone.engine or _prefix(phone, path) is False:
        return None
    if phone.legacy:
        if phone.engine == "nokia6630" and name.endswith(".c0r"):
            return "core"
        if re.search(r"(?:\.c\d+|\.\d+c\d+|\.mcu)$", name):
            return "core"
        if re.search(r"\.(?:v\d+|\d{2,3}|ppm)$", name):
            return "ppm"
        return None
    if re.search(r"(?:[._-]uda(?:[._-]|$)|\.\d+u$)", name):
        if ("uda", True) in roles(phone):
            return "uda"
        else:
            return None
    if re.search(r"rofs3(?:[._-]|$)", name):
        if ("rofs3", False) in roles(phone):
            return "rofs3"
        else:
            return None
    if re.search(r"rofs2|rofx|\.v[0-9a-z]{2,3}$|\.ppm$", name):
        return "rofs2"
    if re.search(r"(?:[._-]core[._-]|_c\d\d_prd_cc\.fpsx$|\.c[0-9a-z]{1,3}$|\.mcu$)", name):
        return "core"
    return None


def importVersion(phone, text):
    """Use the E51 software version for both the profile ID and the ROM store."""
    version = text.strip()
    if phone.code not in E51_PRODUCTS or phone.legacy or early_import.handles(phone):
        return version
    version = re.sub(r"^[vV]\s*", "", version)
    # Phoenix omits the dots in rm244_2003436_prd.c00. Keep any leading zeros.
    compact = re.fullmatch(r"([0-9]{3})([0-9]{2})([0-9]{2,3})", version)
    if compact:
        return ".".join(compact.groups())
    return version


def _version(phone, path):
    name = Path(path).name.lower()
    if phone.code in E51_PRODUCTS and not phone.legacy:
        release = re.match(
            rf"^(?:{phone.codePattern}|e51)[-_ ]v?"
            r"([0-9]{7,8}|[0-9]{3}\.[0-9]{2}\.[0-9]{2,3})(?=[_ -]|\.\D|\.\d+u$)",
            name,
        )
        if release:
            return importVersion(phone, release[1])
    if phone.template:
        # A two-field version may have a trailing pack ID. Match it using
        # the template's rules, but never interpret a donor code as the new phone.
        dotted = re.match(
            rf"^(?:{phone.codePattern}|[a-z]+[-_ ]?\d+[a-z]*|\d+)(?:_rofx)?[-_ ]v?"
            r"(\d+\.\d+(?:\.\d+){0,4})(?=[_ -]|\.\D|\.\d+u$)",
            name,
        )
        if dotted and (not phone.legacy or phone.engine in classic_import.CLASSIC):
            if phone.boardCode == "RM-530":
                return ".".join(dotted[1].split(".")[:2])
            else:
                return dotted[1]
    if phone.engine in classic_import.CLASSIC:
        if phone.template:
            compact = re.sub(r"[-_ ]", "", name)
            tail = compact.removeprefix(phone.code.lower().replace("-", ""))
            if tail != compact:
                versionMatch = re.fullmatch(r"\d\d(\d)(\d)\.(\d)(?:c1|\d{2})", tail)
                if versionMatch:
                    return f"{versionMatch[1]}.{versionMatch[2]}{versionMatch[3]}"
            return ""
        return classic_import.version(phone, name)
    if phone.legacy:
        for index, default in enumerate(phone.legacy):
            if not phone.template and name == default.lower():
                return phone.version
        code = phone.code.lower().replace("-", "")
        compact = name.replace("-", "").replace("_", "").replace(" ", "")
        raw = compact.removeprefix(code)
        if raw == compact:
            return ""
        if phone.engine == "nokia6630":
            # RM1_6.050340_B4.C0R and RM1_6.050340.v27 both report V 6.03.40.
            number = re.match(r"(\d+)\.\d{2}(\d{2})(\d{2})(?=[.a-z])", raw)
            if number:
                return ".".join(number.groups())
            number = re.match(r"(\d+\.\d+\.\d+)(?=[.a-z])", raw)
            if number:
                return number[1]
        if phone.engine == "nokian70":
            number = re.match(r"(\d)(\d{4})(\d)(\d)(\d)\.", raw)
            if number:
                return ".".join(number.groups())
        if phone.engine == "nokia6600":
            number = re.match(r"(\d)(\d\d)(\d)\.", raw)
            if number:
                return ".".join(number.groups())
        if phone.engine in ("ngage", "ngageqd"):
            number = re.match(r"(\d)(\d)\.(\d)", raw)
            if number:
                return number[1] + "." + number[2] + number[3]
        return ""
    if phone.code == "RM-530":
        # E72 releases have two fields. The next number is a language or customer pack ID.
        release = re.match(r"^(?:rm[-_ ]?530|e72)[-_ ](\d+\.\d+)(?=[_ -]|\.\D)", name)
        if release:
            return release[1]
    match = re.match(
        r"^(?:rm[-_ ]?\d+|[ne]\d+)(?:_rofx)?[-_ ](\d+(?:\.\d+){2,5})(?=[_ -]|\.\D|\.\d+u$)", name
    )
    if match:
        return match[1]
    else:
        return ""


def firmwareVersion(phone, chosen):
    if early_import.handles(phone):
        return early_import.firmwareVersion(phone, chosen)
    for role, _ in roles(phone):
        if role in chosen and role != "uda":
            result = _version(phone, chosen[role])
            if result:
                return result
    return ""


def prepare(phone, chosen, version=""):
    """Validate assigned roles without substituting a bundled firmware or language."""
    if early_import.handles(phone):
        return early_import.prepare(phone, chosen, version)
    layout = roles(phone)
    if not layout:
        raise ValueError("This phone has no emulation profile.")
    if set(chosen) - dict(layout).keys():
        raise ValueError("Unexpected firmware component.")
    pairs = []
    used = set()
    detected = firmwareVersion(phone, chosen)
    version = importVersion(phone, version) or detected
    if phone.code in E51_PRODUCTS and not phone.legacy:
        if not re.fullmatch(r"[0-9]{3}\.[0-9]{2}\.[0-9]{2,3}", version):
            raise ValueError("Enter the full E51 firmware version, for example 200.34.36.")
    for role, optional in layout:
        if role not in chosen:
            if optional:
                continue
            raise ValueError(f"Select a file for {role.upper()}.")
        path = Path(chosen[role])
        name = path.name
        if _prefix(phone, path) is False:
            raise ValueError(f"{name} belongs to another model. Choose files for {phone.code}.")
        if (
            not path.is_file()
            or not 1 <= path.stat().st_size <= 1073741824
            or path.suffix.lower() in _RESERVED
            or not re.fullmatch(r"[\w][\w .()+-]{0,229}", name)
        ):
            raise ValueError(
                f"Choose a nonempty firmware image up to 1 GB with a simple filename. Check {name}."
            )
        if name.casefold() in used:
            raise ValueError(f"Choose a different file for {role.upper()}.")
        used.add(name.casefold())
        if phone.engine in classic_import.CLASSIC:
            classic_import.validateComponent(path, role)
        recognized = identify(phone, path)
        if recognized and recognized != role:
            raise ValueError(f"{name} looks like {recognized.upper()}, not {role.upper()}.")
        # UDA is often carried over from an earlier release in Phoenix sets.
        if role != "uda":
            versionMatch = _version(phone, path)
            if versionMatch and versionMatch != version:
                raise ValueError(
                    f"{name} is for {versionMatch}. Select matching system files for {version}."
                )
        pairs.append((path, name))
    if not VERSION.fullmatch(version) or len(version) > 42:
        raise ValueError("Enter the firmware version using numbers and dots.")
    if version == phone.version:
        try:
            return phone.stockMatch([sourcePath for sourcePath, _ in pairs])
        except ValueError:
            pass
    return pairs


def match(phone, paths):
    if early_import.handles(phone):
        return early_import.match(phone, paths)
    chosen = {}
    for path in paths:
        role = identify(phone, path)
        if not role or role in chosen:
            raise ValueError(f"Select one file for each role. Check {Path(path).name}.")
        chosen[role] = Path(path)
    return prepare(phone, chosen)


def variantId(model, version, pairs, componentHashes=None):
    import hashlib

    digest = hashlib.sha256()
    for part in (model.engine, version):
        digest.update(part.encode() + b"\0")
    if model.template:
        digest.update(model.code.encode() + b"\0")
    for path, name in pairs:
        digest.update(name.encode() + b"\0")
        with path.open("rb") as sourceFile:
            component = hashlib.file_digest(sourceFile, "sha256")
            digest.update(component.digest())
            if componentHashes is not None:
                componentHashes.append(component.hexdigest())
    return digest.hexdigest()[:12]


def active(phone):
    """Read only the version and locally generated identifier. Never trust paths in JSON."""
    try:
        state = json.loads(phone.state.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return phone.version, ""
    if isinstance(state, dict) and state.get("model") == phone.engine:
        version = state.get("firmware")
        tag = state.get("variant", "")
        if (
            isinstance(version, str)
            and len(version) <= 42
            and VERSION.fullmatch(version)
            and isinstance(tag, str)
            and re.fullmatch("[a-f0-9]{12}", tag)
        ):
            return version, tag
    return phone.version, ""


def route(phone, version, tag):
    engine = phone.engine
    if tag and not phone.legacy:
        engine = engine + ("@" + version + "-ifz-" + tag)
    if tag and phone.template and phone.legacy:
        # EKA1 accepts the base model's namespace only. The digest includes
        # the custom product code so even identical inputs get separate drives.
        return engine, phone.template.profileId + "v" + tag
    if tag:
        profileSuffix = "v" + tag
    else:
        profileSuffix = ""
    return engine, phone.profileId + profileSuffix
