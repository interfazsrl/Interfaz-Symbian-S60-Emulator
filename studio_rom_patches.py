"""Apply the validated InstallServer and Open4All changes offline.

This helper runs inside the Qembian engine. It places the model-specific
InstallServer replacement on the stopped phone's C: drive, turns the Open4All
SnR expression into Qembian build-time byte patches and builds a separate ROM
variant. The imported firmware and normal ROM stay untouched, so restoring
returns to the original state.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from hashlib import sha256
from pathlib import Path, PurePosixPath

VARIANT = "ifz-rompatcher"
VARIANT_IMAGE = "hybrid-ifz-rompatcher.img"
PATCH_FILE = "rompatcher-patches.txt"
STATE_FILE = "rom-patches.json"

# Open4All SnR expression from RomPatcher+ 2.6 (data/Open4All RP+.rmp and the
# supplied For N95 and E71 set). The generic branch applies to every audited
# S60 3rd Edition and S60 5th Edition stock efile.exe.
OPEN4ALL = {
    "name": "Open4All",
    "lines": (
        (
            "5C005200DFFFDFFF450053004F0055005200430045005C00DFFF00005C00500052004900",
            "2000520020FF20FF200053004F0055005200430045005C00DFFF00005C00200022002900",
        ),
    ),
}

# The host edition comes from the selected profile. Qembian model metadata is
# not used to choose a patch variant because some upstream model declarations
# are scaffolded or contain an inaccurate Symbian feature-pack label.
EDITION_RULES = {
    "S60 3rd": {"platform": "s60v3", "installserver": "universal"},
    "S60 3rd FP1": {"platform": "s60v3", "installserver": "universal"},
    "S60 3rd FP2": {"platform": "s60v3", "installserver": "fp2"},
    "S60 5th": {"platform": "s60v5", "installserver": "fp2"},
}

# InstallServer is a different method: on S60 3rd/5th part of the models keep
# installserver.exe inside a ROFS image, where the public SnR expressions do
# not match. Use the known-good replacement binaries supplied in the S60 hack
# archive by model instead. The host supplies the private assets; their sizes
# and SHA-256 digests are pinned here, so a wrong or modified file is refused.
INSTALLSERVER_ASSETS = {
    "sym91": {
        "file": "installserver-sym91.exe",
        "size": 37332,
        "sha256": "10b5255dfb439d9b5b254762cdecab01aefb4578364347fddde2e65129141e87",
        "label": "InstallServer for Symbian 9.1",
    },
    "sym92": {
        "file": "installserver-sym92.exe",
        "size": 37413,
        "sha256": "280b68c451c0c9c5c65e84fcaef78a6802f2c59b56fcbe95f00635c1ce807cf0",
        "label": "InstallServer for Symbian 9.2",
    },
    "sym93_94": {
        "file": "installserver-sym93-94.exe",
        "size": 76816,
        "sha256": "09dfd642176926e6bea1b392614e143c8aa38f661dc91e8f13687d25efb49c73",
        "label": "InstallServer for Symbian 9.3 and 9.4",
    },
    "nokia3250": {
        "file": "installserver-3250.exe",
        "size": 53780,
        "sha256": "5dbb85bbfe48c544954b45c227463ede004513c22abe0532e5663fb472094a7f",
        "label": "InstallServer for Nokia 3250",
    },
}

# Selection follows the supplied S60 hack documentation and, where it differs
# from a generic Symbian label, the model-specific tested binary.
INSTALLSERVER_MODELS = {
    "nokia-3250-rm38": "nokia3250",
    "nokia-n73-rm132": "sym91",
    "nokia-n93-rm55": "sym92",
    "nokia-n95-rm159": "sym92",
    "nokia-n95-8gb-rm320": "sym92",
    "nokia-e71-rm346": "sym92",
    "nokia-e72-rm530": "sym93_94",
    "nokia-5800-rm356": "sym93_94",
}

UI_EDITIONS = {
    "s60-3.0": "S60 3rd",
    "s60-3.1": "S60 3rd FP1",
    "s60-3.2": "S60 3rd FP2",
    "s60-5.0": "S60 5th",
}


class UnsupportedFirmware(ValueError):
    """The stock firmware does not exhibit the expected patch signatures."""


def _parseTokens(pattern):
    if not isinstance(pattern, str) or not pattern or len(pattern) % 2:
        raise ValueError("Invalid patch pattern.")
    result = []
    for index in range(0, len(pattern), 2):
        pair = pattern[index : index + 2]
        if pair == "??":
            result.append(None)
        elif re.fullmatch(r"[0-9a-fA-F]{2}", pair):
            result.append(int(pair, 16))
        else:
            raise ValueError("Invalid patch pattern.")
    return tuple(result)


def _compilePattern(pattern):
    pieces = []
    for value in _parseTokens(pattern):
        if value is None:
            pieces.append(b".")
        else:
            pieces.append(re.escape(bytes([value])))
    return re.compile(b"".join(pieces), re.DOTALL)


def applyLines(data, lines):
    """Apply the supported SnR subset to a byte string.

    RomPatcher+ finds the first occurrence of each original pattern. A pattern
    which is not present is a warning, not a fatal error. A ?? in the new
    pattern keeps the corresponding byte of the matched original. Returns the
    candidate bytes, effective edits and unmatched expressions.
    """
    result = bytearray(data)
    edits = []
    unmatched = []
    for original, replacement in lines:
        originalTokens = _parseTokens(original)
        replacementTokens = _parseTokens(replacement)
        if len(originalTokens) != len(replacementTokens):
            raise ValueError("Patch expressions differ in length.")
        match = _compilePattern(original).search(result)
        if match is None:
            unmatched.append(original)
            continue
        offset = match.start()
        before = bytes(result[offset : offset + len(originalTokens)])
        outputBytes = bytearray()
        for byteIndex, token in enumerate(replacementTokens):
            if token is None:
                outputBytes.append(before[byteIndex])
            else:
                outputBytes.append(token)
        after = bytes(outputBytes)
        if after == before:
            continue
        result[offset : offset + len(before)] = after
        edits.append((offset, before, after))
    return bytes(result), edits, unmatched


def _findModule(metadata, flatImage, filename):
    base = int(metadata["base"])
    matches = []
    for item in metadata.get("files", []):
        path = str(item.get("path", "")).replace("\\", "/")
        if PurePosixPath(path).name.casefold() == filename.casefold():
            matches.append(item)
    if len(matches) != 1:
        raise UnsupportedFirmware("Expected one %s in the stock XIP ROM." % filename)
    item = matches[0]
    address = int(item["addr"])
    size = int(item["size"])
    start = address - base
    if start < 0 or size <= 0 or start + size > len(flatImage):
        raise UnsupportedFirmware("%s is outside the extracted stock ROM." % filename)
    return address, start, size, bytes(flatImage[start : start + size])


def planPatches(flatImage, metadata, edition):
    """Resolve Open4All against a stock core image.

    InstallServer is installed as a verified binary on C: instead, so this
    function returns only the absolute Qembian build patches for efile.exe.
    Any missing target or unmatched expression is refused.
    """
    rule = EDITION_RULES.get(edition)
    if rule is None:
        raise UnsupportedFirmware(
            "Offline ROM patches support S60 3rd Edition and S60 5th Edition only."
        )
    if not flatImage or not isinstance(metadata.get("files"), list):
        raise UnsupportedFirmware("The stock firmware is not extracted or is incomplete.")
    efileAddress, efileStart, _efileSize, efileBytes = _findModule(metadata, flatImage, "efile.exe")
    _efileAfter, efileEdits, efileUnmatched = applyLines(efileBytes, OPEN4ALL["lines"])
    if len(efileEdits) != len(OPEN4ALL["lines"]):
        raise UnsupportedFirmware("Open4All does not match efile.exe in this firmware.")

    patches = []
    for offset, before, after in efileEdits:
        patches.append((efileAddress + offset, before, after))
    return {
        "platform": rule["platform"],
        "edition": edition,
        "open4all": OPEN4ALL["name"],
        "open4all_matched": len(efileEdits),
        "open4all_unmatched": efileUnmatched,
        "patches": patches,
        "efile_range": (efileAddress, _efileSize),
    }


def renderPatchFile(patches):
    lines = ["# Generated by Interfaz offline RomPatcher support. Do not edit."]
    for address, before, after in patches:
        if len(before) != len(after):
            raise ValueError("Patch length mismatch.")
        lines.append("%08x %s %s" % (address, before.hex(), after.hex()))
    return "\n".join(lines) + "\n"


def _installServerAsset(deviceProfile):
    modelIdentifier = deviceProfile.get("_model")
    if not modelIdentifier:
        modelIdentifier = ""
    model = str(modelIdentifier).split("@", 1)[0]
    key = INSTALLSERVER_MODELS.get(model)
    if key is None:
        raise UnsupportedFirmware("No verified InstallServer replacement is mapped to this model.")
    return key, INSTALLSERVER_ASSETS[key]


def _readAssetBytes(key):
    """Read one pinned InstallServer payload shipped in the private host cache."""
    asset = INSTALLSERVER_ASSETS[key]
    source = Path(__file__).resolve()
    data = None
    archivePath = None
    for candidatePath in (source, *source.parents):
        if candidatePath.is_file() and zipfile.is_zipfile(candidatePath):
            archivePath = candidatePath
            break
    if archivePath is not None:
        with zipfile.ZipFile(archivePath) as archive:
            try:
                data = archive.read("data/" + asset["file"])
            except KeyError:
                data = None
    else:
        path = source.parent / ".local" / "rompatcher" / asset["file"]
        if path.is_file():
            data = path.read_bytes()
    if data is None:
        raise FileNotFoundError("InstallServer asset is not included in this copy: " + asset["file"])
    if len(data) != asset["size"] or sha256(data).hexdigest() != asset["sha256"]:
        raise ValueError("InstallServer asset failed its pinned integrity check: " + asset["file"])
    return data


def _runImageTool(image, name, *arguments, required=True):
    environment = dict(os.environ, MTOOLS_SKIP_CHECK="1")
    result = subprocess.run(
        [name, "-i", str(image), *arguments],
        env=environment,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if required and result.returncode:
        message = result.stderr.decode(errors="replace").strip().splitlines()
        if message:
            description = message[-1]
        else:
            description = name + " failed"
        raise RuntimeError(description[:200])
    return result.returncode


def _requireMtools():
    for name in ("mdir", "mmd", "mcopy", "mdel"):
        if shutil.which(name) is None:
            raise RuntimeError("The engine is missing mtools for offline C: updates.")


def _systemDriveImage(instanceDirectory):
    image = Path(instanceDirectory) / "drives" / "nvmemory.img"
    if image.is_symlink() or not image.is_file():
        raise ValueError(
            "Start the phone once to initialize its internal drive before applying patches."
        )
    return image


def _installBinary(instanceDirectory, payload):
    """Place the verified InstallServer on the stopped phone's C: drive."""
    _requireMtools()
    image = _systemDriveImage(instanceDirectory)
    if _runImageTool(image, "mdir", "::/", required=False):
        raise ValueError("The internal drive is not a readable FAT image.")
    for directory in ("::/sys", "::/sys/bin"):
        if _runImageTool(image, "mdir", directory, required=False):
            _runImageTool(image, "mmd", directory)
    work = Path(instanceDirectory) / "rom-patches"
    if work.is_symlink():
        raise ValueError("Invalid patch work directory.")
    work.mkdir(parents=True, exist_ok=True)
    backup = work / "installserver-before.exe"
    backup.unlink(missing_ok=True)
    hadExisting = (
        _runImageTool(
            image, "mcopy", "-o", "::/sys/bin/installserver.exe", str(backup), required=False
        )
        == 0
    )
    if not hadExisting:
        backup.unlink(missing_ok=True)
    pending = work / "installserver-new.exe"
    readback = work / "installserver-readback.exe"
    try:
        pending.write_bytes(payload)
        _runImageTool(image, "mcopy", "-o", str(pending), "::/sys/bin/installserver.exe")
        readback.unlink(missing_ok=True)
        _runImageTool(image, "mcopy", "-o", "::/sys/bin/installserver.exe", str(readback))
        if readback.read_bytes() != payload:
            raise RuntimeError("InstallServer readback from C: does not match the verified asset.")
    finally:
        pending.unlink(missing_ok=True)
        readback.unlink(missing_ok=True)
    backupName = ""
    if hadExisting:
        backupName = backup.name
    return {
        "had_existing": hadExisting,
        "backup": backupName,
        "path": "C:\\sys\\bin\\installserver.exe",
        "sha256": sha256(payload).hexdigest(),
        "bytes": len(payload),
    }


def _restoreBinary(instanceDirectory, installed):
    """Restore the previous file or remove the file added by this tool."""
    _requireMtools()
    image = _systemDriveImage(instanceDirectory)
    if installed.get("had_existing"):
        backup = Path(instanceDirectory) / "rom-patches" / installed.get("backup", "")
        if not backup.is_file():
            raise RuntimeError("The previous InstallServer backup is missing; it was not replaced.")
        _runImageTool(image, "mcopy", "-o", str(backup), "::/sys/bin/installserver.exe")
        verify = Path(instanceDirectory) / "rom-patches" / "installserver-restore-readback.exe"
        try:
            verify.unlink(missing_ok=True)
            _runImageTool(image, "mcopy", "-o", "::/sys/bin/installserver.exe", str(verify))
            if verify.read_bytes() != backup.read_bytes():
                raise RuntimeError("The restored InstallServer could not be verified on C:.")
        finally:
            verify.unlink(missing_ok=True)
    elif _runImageTool(image, "mdir", "::/sys/bin/installserver.exe", required=False) == 0:
        _runImageTool(image, "mdel", "::/sys/bin/installserver.exe")


def _fileDigest(path):
    with Path(path).open("rb") as stream:
        return sha256(stream.read()).hexdigest()


def _writeJsonAtomically(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", dir=path.parent, prefix=path.name + ".", suffix=".tmp", delete=False
    ) as stream:
        json.dump(value, stream, indent=2, sort_keys=True)
        stream.write("\n")
        temporary = stream.name
    os.replace(temporary, path)


def _readState(instanceDirectory):
    try:
        value = json.loads((Path(instanceDirectory) / STATE_FILE).read_text(encoding="utf-8"))
        if isinstance(value, dict):
            return value
        return {}
    except (OSError, ValueError):
        return {}


def _loadEngineModules():
    root = Path.cwd()
    tools = str(root / "tools")
    if tools not in sys.path:
        sys.path.insert(0, tools)
    import device
    import instance

    return device, instance


def _editionFor(deviceProfile, requested):
    if requested is not None:
        if requested not in EDITION_RULES:
            raise UnsupportedFirmware("Select an S60 3rd Edition or S60 5th Edition profile.")
        return requested
    platformName = deviceProfile.get("platform", {}).get("ui")
    if platformName not in UI_EDITIONS:
        raise UnsupportedFirmware("Select an S60 3rd Edition or S60 5th Edition profile.")
    return UI_EDITIONS[platformName]


def _checkRequest(data):
    action = data.get("op")
    model = data.get("engine")
    name = data.get("instance")
    if action not in ("status", "apply", "restore"):
        raise ValueError("Unknown operation.")
    if not isinstance(model, str) or not re.fullmatch(r"[a-z0-9._@-]+", model):
        raise ValueError("Invalid phone model.")
    if not isinstance(name, str) or not re.fullmatch(r"s[a-z0-9]+", name):
        raise ValueError("Invalid profile.")
    return action, model, name


def _requestContext(data):
    action, model, name = _checkRequest(data)
    device, instance = _loadEngineModules()
    instanceDirectory = Path.cwd() / "build" / "instances" / name
    if instanceDirectory.is_symlink() or not (instanceDirectory / "instance.toml").is_file():
        raise ValueError("Start this phone once before using offline ROM patches.")
    instanceState = instance.read(name)
    if (
        instance.device_id(instanceState) != model
        or Path(instanceState["_dir"]).resolve() != instanceDirectory.resolve()
    ):
        raise ValueError("This profile no longer matches the selected phone.")
    deviceProfile = instance.profile(instanceState)
    return action, device, instance, instanceState, deviceProfile, instanceDirectory


def _isStopped(instanceDirectory, instanceState, instance):
    if instance.running(instanceState):
        raise ValueError("Stop the selected phone before applying or restoring ROM patches.")
    saved = sys.argv
    try:
        path = str(Path.cwd() / "tools" / "sydb")
        if path not in sys.path:
            sys.path.insert(0, path)
        sys.argv = ["studio", "--instance", str(instanceState["name"])]
        import sydb

        client = sydb.Client(str(instanceDirectory))
        if client.alive():
            raise ValueError("Stop the selected phone before applying or restoring ROM patches.")
    except ImportError:
        pass
    finally:
        sys.argv = saved


def _variantDefinition(device, deviceProfile):
    variants = device.get(deviceProfile, "rom.variants", {})
    return isinstance(variants, dict) and isinstance(variants.get(VARIANT), dict)


def _ensureVariantFile(deviceProfile):
    """Add an optional ROM variant to this profile's most-specific overlay."""
    path = Path(deviceProfile["_dir"]) / "firmware.toml"
    text = path.read_text(encoding="utf-8")
    marker = "[rom.variants.%s]" % VARIANT
    if marker not in text:
        addition = (
            "\n# Added by Interfaz offline ROM patch support.\n"
            + marker
            + '\nimage = "'
            + VARIANT_IMAGE
            + '"\n'
        )
        candidate = text
        if not text.endswith("\n"):
            candidate = candidate + "\n"
        candidate = candidate + addition
        import tomllib

        tomllib.loads(candidate)
        temporary = path.with_name(path.name + ".ifz.tmp")
        temporary.write_text(candidate, encoding="utf-8")
        os.replace(temporary, path)
    return path


def _readStatus(deviceProfile, instanceState, instanceDirectory, requestedEdition=None):
    state = _readState(instanceDirectory)
    applied = instanceState.get("rom_variant") == VARIANT and bool(state.get("applied"))
    displayEdition = requestedEdition
    if not displayEdition:
        platformName = deviceProfile.get("platform", {}).get("ui")
        displayEdition = UI_EDITIONS.get(platformName, "")
    result = {
        "eligible": False,
        "applied": applied,
        "needs_build": False,
        "platform": "",
        "edition": displayEdition,
        "patches": [],
    }
    try:
        edition = _editionFor(deviceProfile, requestedEdition)
    except UnsupportedFirmware as error:
        result["reason"] = str(error)
        return result
    assetKey = None
    asset = {"label": "InstallServer"}
    installServerAvailable = False
    installServerReason = ""
    try:
        assetKey, asset = _installServerAsset(deviceProfile)
    except UnsupportedFirmware as error:
        installServerReason = str(error)
    if assetKey is not None:
        try:
            _readAssetBytes(assetKey)
            installServerAvailable = True
        except (OSError, ValueError) as error:
            installServerReason = str(error)
    rule = EDITION_RULES[edition]
    result.update(
        {
            "eligible": True,
            "platform": rule["platform"],
            "edition": edition,
            "installserver": asset["label"],
            "installserver_asset": assetKey,
            "installserver_available": installServerAvailable,
            "installserver_reason": installServerReason,
            "open4all": OPEN4ALL["name"],
        }
    )
    paths = _loadEngineModules()[0].paths(deviceProfile)
    image = Path(paths["dir"]) / VARIANT_IMAGE
    base = Path(paths["dir"]) / "hybrid.img"
    systemDriveImage = Path(instanceDirectory) / "drives" / "nvmemory.img"
    result["variant_built"] = image.is_file()
    if applied:
        result["patches"] = state.get("patch_details", [])
        result["image"] = state.get("image", {})
        result["reason"] = "Applied to a separate ROM variant. Start the phone to use it."
    elif not base.is_file() or (installServerAvailable and not systemDriveImage.is_file()):
        result["needs_build"] = True
        result["reason"] = (
            "Start the phone once to build its original ROM and internal drive "
            "before applying patches."
        )
    else:
        result["reason"] = "Not applied. The original ROM is active."
    return result


def _patchDetails(asset, installInfo, open4allName, open4allMatched, assetReason):
    if isinstance(installInfo, dict):
        installServerRow = {
            "name": asset["label"],
            "state": "Applied",
            "detail": "Verified replacement on C:\\sys\\bin\\installserver.exe",
        }
    else:
        detail = assetReason
        if not detail:
            detail = "Not included in this copy."
        installServerRow = {
            "name": asset["label"],
            "state": "Unavailable",
            "detail": detail,
        }
    return [
        installServerRow,
        {
            "name": open4allName,
            "state": "Applied",
            "detail": "%d byte edits verified against the stock module" % open4allMatched,
        },
    ]


def _apply(data, device, instance, instanceState, deviceProfile, instanceDirectory):
    _isStopped(instanceDirectory, instanceState, instance)
    if instanceState.get("rom_variant") not in ("", VARIANT):
        raise ValueError(
            "Another ROM variant is active. Restore the original ROM before applying these patches."
        )
    requested = data.get("edition")
    edition = _editionFor(deviceProfile, requested)
    assetKey = None
    asset = {"label": "InstallServer"}
    payload = None
    assetReason = ""
    try:
        assetKey, asset = _installServerAsset(deviceProfile)
    except UnsupportedFirmware as error:
        assetReason = str(error)
    if assetKey is not None:
        try:
            payload = _readAssetBytes(assetKey)
        except FileNotFoundError as error:
            assetReason = str(error)
    if payload is not None:
        _requireMtools()
        _systemDriveImage(instanceDirectory)
    if instanceState.get("rom_variant") == VARIANT and _variantDefinition(device, deviceProfile):
        status = _readStatus(deviceProfile, instanceState, instanceDirectory, edition)
        if status.get("variant_built"):
            state = _readState(instanceDirectory)
            if payload is not None and not isinstance(state.get("installserver_install"), dict):
                installInfo = _installBinary(instanceDirectory, payload)
                state.update(
                    {
                        "schema": 2,
                        "installserver": asset["label"],
                        "installserver_asset": assetKey,
                        "installserver_install": installInfo,
                        "installserver_available": True,
                        "installserver_reason": "",
                        "patch_details": _patchDetails(
                            asset,
                            installInfo,
                            state.get("open4all", OPEN4ALL["name"]),
                            int(state.get("open4all_matched", 0)),
                            "",
                        ),
                    }
                )
                try:
                    _writeJsonAtomically(instanceDirectory / STATE_FILE, state)
                except Exception:
                    _restoreBinary(instanceDirectory, installInfo)
                    raise
            return _readStatus(deviceProfile, instanceState, instanceDirectory, edition)
    paths = device.paths(deviceProfile)
    coreFlat = Path(paths["core_flat"])
    coreJson = Path(paths["core_json"])
    baseRom = Path(paths["dir"]) / "hybrid.img"
    if not coreFlat.is_file() or not coreJson.is_file():
        raise ValueError(
            "The extracted stock firmware is missing. Import the phone's firmware first."
        )
    if not baseRom.is_file():
        raise ValueError("Start the phone once to build the original ROM before applying patches.")
    metadata = json.loads(coreJson.read_text(encoding="utf-8"))
    flatImage = coreFlat.read_bytes()
    plan = planPatches(flatImage, metadata, edition)
    work = instanceDirectory / "rom-patches"
    if work.is_symlink():
        raise ValueError("Invalid patch work directory.")
    work.mkdir(parents=True, exist_ok=True)
    patchPath = work / PATCH_FILE
    patchPath.write_text(renderPatchFile(plan["patches"]), encoding="ascii")
    _ensureVariantFile(deviceProfile)
    # Reload from the on-disk overlay so Qembian sees its variant definition.
    buildProfile = instance.profile(instanceState)
    if not _variantDefinition(device, buildProfile):
        raise ValueError("The optional ROM variant could not be registered.")
    buildProfile["_dirs"] = [str(work)] + list(buildProfile["_dirs"])
    codePatches = list(device.get(buildProfile, "rom.code_patches", []))
    if PATCH_FILE not in codePatches:
        codePatches.append(PATCH_FILE)
    buildProfile.setdefault("rom", {})["code_patches"] = codePatches
    image = device.build(buildProfile, variant=VARIANT)
    imagePath = Path(image)
    if not imagePath.is_file() or imagePath.stat().st_size <= 0:
        raise RuntimeError("The patched ROM image was not produced.")
    installInfo = None
    if payload is not None:
        installInfo = _installBinary(instanceDirectory, payload)
    details = _patchDetails(
        asset, installInfo, plan["open4all"], plan["open4all_matched"], assetReason
    )
    state = {
        "schema": 2,
        "applied": True,
        "edition": edition,
        "platform": plan["platform"],
        "installserver": asset["label"],
        "installserver_asset": assetKey,
        "installserver_available": payload is not None,
        "installserver_reason": assetReason,
        "installserver_install": installInfo,
        "open4all": plan["open4all"],
        "open4all_matched": plan["open4all_matched"],
        "patch_details": details,
        "image": {
            "path": str(imagePath),
            "bytes": imagePath.stat().st_size,
            "sha256": _fileDigest(imagePath),
        },
        "stock_core_sha256": _fileDigest(coreFlat),
    }
    _writeJsonAtomically(instanceDirectory / STATE_FILE, state)
    instanceState["rom_variant"] = VARIANT
    try:
        instance.write(instanceState)
    except Exception:
        if installInfo is not None:
            _restoreBinary(instanceDirectory, installInfo)
        state["applied"] = False
        _writeJsonAtomically(instanceDirectory / STATE_FILE, state)
        raise
    return _readStatus(buildProfile, instanceState, instanceDirectory, edition)


def _restore(instance, instanceState, instanceDirectory):
    _isStopped(instanceDirectory, instanceState, instance)
    state = _readState(instanceDirectory)
    if instanceState.get("rom_variant") != VARIANT:
        state["applied"] = False
        _writeJsonAtomically(instanceDirectory / STATE_FILE, state)
        return _readStatus(
            instance.profile(instanceState), instanceState, instanceDirectory, state.get("edition")
        )
    installed = state.get("installserver_install")
    if isinstance(installed, dict):
        _restoreBinary(instanceDirectory, installed)
    elif "installserver_install" not in state or state.get("schema", 1) < 2:
        raise RuntimeError("InstallServer backup metadata is missing; C: was left unchanged.")
    instanceState["rom_variant"] = ""
    instance.write(instanceState)
    state["applied"] = False
    _writeJsonAtomically(instanceDirectory / STATE_FILE, state)
    return _readStatus(
        instance.profile(instanceState), instanceState, instanceDirectory, state.get("edition")
    )


def dispatch(data):
    action, device, instance, instanceState, deviceProfile, instanceDirectory = _requestContext(
        data
    )
    if action == "status":
        return _readStatus(deviceProfile, instanceState, instanceDirectory, data.get("edition"))
    if action == "restore":
        return _restore(instance, instanceState, instanceDirectory)
    return _apply(data, device, instance, instanceState, deviceProfile, instanceDirectory)


if __name__ == "__main__":
    try:
        request = json.loads(sys.stdin.buffer.readline())
        response = {"ok": True, "result": dispatch(request)}
    except Exception as error:
        errorMessage = str(error)[:500]
        if not errorMessage:
            errorMessage = "ROM patch operation failed."
        response = {"ok": False, "error": errorMessage}
    print(json.dumps(response, ensure_ascii=True, sort_keys=True))
