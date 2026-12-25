"""Apply the validated InstallServer and Open4All changes offline.

This helper runs inside the Qembian engine. It places the model-specific
InstallServer replacement on the stopped phone's C: drive, turns the Open4All
SnR expression into Qembian build-time byte patches and builds a separate ROM
variant. The imported firmware and normal ROM stay untouched, so restoring
returns to the original state.
"""
from hashlib import sha256
from pathlib import Path, PurePosixPath
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile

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
    "sym91": {"file": "installserver-sym91.exe", "size": 37332,
              "sha256": "10b5255dfb439d9b5b254762cdecab01aefb4578364347fddde2e65129141e87",
              "label": "InstallServer for Symbian 9.1"},
    "sym92": {"file": "installserver-sym92.exe", "size": 37413,
              "sha256": "280b68c451c0c9c5c65e84fcaef78a6802f2c59b56fcbe95f00635c1ce807cf0",
              "label": "InstallServer for Symbian 9.2"},
    "sym93_94": {"file": "installserver-sym93-94.exe", "size": 76816,
                 "sha256": "09dfd642176926e6bea1b392614e143c8aa38f661dc91e8f13687d25efb49c73",
                 "label": "InstallServer for Symbian 9.3 and 9.4"},
    "nokia3250": {"file": "installserver-3250.exe", "size": 53780,
                  "sha256": "5dbb85bbfe48c544954b45c227463ede004513c22abe0532e5663fb472094a7f",
                  "label": "InstallServer for Nokia 3250"},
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


def _tokens(pattern):
    if not isinstance(pattern, str) or not pattern or len(pattern) % 2:
        raise ValueError("Invalid patch pattern.")
    result = []
    for index in range(0, len(pattern), 2):
        pair = pattern[index:index + 2]
        if pair == "??":
            result.append(None)
        elif re.fullmatch(r"[0-9a-fA-F]{2}", pair):
            result.append(int(pair, 16))
        else:
            raise ValueError("Invalid patch pattern.")
    return tuple(result)


def _regex(pattern):
    pieces = []
    for value in _tokens(pattern):
        pieces.append(b"." if value is None else re.escape(bytes([value])))
    return re.compile(b"".join(pieces), re.DOTALL)


def apply_lines(data, lines):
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
        original_tokens, replacement_tokens = _tokens(original), _tokens(replacement)
        if len(original_tokens) != len(replacement_tokens):
            raise ValueError("Patch expressions differ in length.")
        match = _regex(original).search(result)
        if match is None:
            unmatched.append(original)
            continue
        offset = match.start()
        before = bytes(result[offset:offset + len(original_tokens)])
        after = bytes(before[i] if token is None else token
                      for i, token in enumerate(replacement_tokens))
        if after == before:
            continue
        result[offset:offset + len(before)] = after
        edits.append((offset, before, after))
    return bytes(result), edits, unmatched


def _module(meta, flat, filename):
    base = int(meta["base"])
    matches = []
    for item in meta.get("files", []):
        path = str(item.get("path", "")).replace("\\", "/")
        if PurePosixPath(path).name.casefold() == filename.casefold():
            matches.append(item)
    if len(matches) != 1:
        raise UnsupportedFirmware("Expected one %s in the stock XIP ROM." % filename)
    item = matches[0]
    address, size = int(item["addr"]), int(item["size"])
    start = address - base
    if start < 0 or size <= 0 or start + size > len(flat):
        raise UnsupportedFirmware("%s is outside the extracted stock ROM." % filename)
    return address, start, size, bytes(flat[start:start + size])


def plan_patches(flat, meta, edition):
    """Resolve Open4All against a stock core image.

    InstallServer is installed as a verified binary on C: instead, so this
    function returns only the absolute Qembian build patches for efile.exe.
    Any missing target or unmatched expression is refused.
    """
    rule = EDITION_RULES.get(edition)
    if rule is None:
        raise UnsupportedFirmware("Offline ROM patches support S60 3rd Edition and S60 5th Edition only.")
    if not flat or not isinstance(meta.get("files"), list):
        raise UnsupportedFirmware("The stock firmware is not extracted or is incomplete.")
    efile_address, efile_start, _efile_size, efile_bytes = _module(
        meta, flat, "efile.exe")
    _efile_after, efile_edits, efile_unmatched = apply_lines(efile_bytes, OPEN4ALL["lines"])
    if len(efile_edits) != len(OPEN4ALL["lines"]):
        raise UnsupportedFirmware("Open4All does not match efile.exe in this firmware.")

    patches = [(efile_address + offset, before, after)
               for offset, before, after in efile_edits]
    return {
        "platform": rule["platform"],
        "edition": edition,
        "open4all": OPEN4ALL["name"],
        "open4all_matched": len(efile_edits),
        "open4all_unmatched": efile_unmatched,
        "patches": patches,
        "efile_range": (efile_address, _efile_size),
    }


def render_patch_file(patches):
    lines = ["# Generated by Interfaz offline RomPatcher support. Do not edit."]
    for address, before, after in patches:
        if len(before) != len(after):
            raise ValueError("Patch length mismatch.")
        lines.append("%08x %s %s" % (address, before.hex(), after.hex()))
    return "\n".join(lines) + "\n"


def _installserver_asset(prof):
    model = str(prof.get("_model") or "").split("@", 1)[0]
    key = INSTALLSERVER_MODELS.get(model)
    if key is None:
        raise UnsupportedFirmware("No verified InstallServer replacement is mapped to this model.")
    return key, INSTALLSERVER_ASSETS[key]


def _asset_bytes(key):
    """Read one pinned InstallServer payload shipped in the private host cache."""
    asset = INSTALLSERVER_ASSETS[key]
    source = Path(__file__).resolve()
    data = None
    archive_path = next((path for path in (source, *source.parents)
                         if path.is_file() and zipfile.is_zipfile(path)), None)
    if archive_path is not None:
        with zipfile.ZipFile(archive_path) as archive:
            try:
                data = archive.read("data/" + asset["file"])
            except KeyError:
                data = None
    else:
        path = source.parent / ".local" / "rompatcher" / asset["file"]
        if path.is_file():
            data = path.read_bytes()
    if data is None:
        raise FileNotFoundError("Private InstallServer asset is missing: " + asset["file"])
    if len(data) != asset["size"] or sha256(data).hexdigest() != asset["sha256"]:
        raise ValueError("InstallServer asset failed its pinned integrity check: " + asset["file"])
    return data


def _mtool(image, name, *arguments, required=True):
    env = dict(os.environ, MTOOLS_SKIP_CHECK="1")
    result = subprocess.run([name, "-i", str(image), *arguments], env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
    if required and result.returncode:
        message = result.stderr.decode(errors="replace").strip().splitlines()
        raise RuntimeError((message[-1] if message else name + " failed")[:200])
    return result.returncode


def _require_mtools():
    for name in ("mdir", "mmd", "mcopy", "mdel"):
        if shutil.which(name) is None:
            raise RuntimeError("The engine is missing mtools for offline C: updates.")


def _drive_c(side):
    image = Path(side) / "drives" / "nvmemory.img"
    if image.is_symlink() or not image.is_file():
        raise ValueError("Start the phone once to initialize its internal drive before applying patches.")
    return image


def _install_binary(side, payload):
    """Place the verified InstallServer on the stopped phone's C: drive."""
    _require_mtools()
    image = _drive_c(side)
    if _mtool(image, "mdir", "::/", required=False):
        raise ValueError("The internal drive is not a readable FAT image.")
    for directory in ("::/sys", "::/sys/bin"):
        if _mtool(image, "mdir", directory, required=False):
            _mtool(image, "mmd", directory)
    work = Path(side) / "rom-patches"
    if work.is_symlink():
        raise ValueError("Invalid patch work directory.")
    work.mkdir(parents=True, exist_ok=True)
    backup = work / "installserver-before.exe"
    backup.unlink(missing_ok=True)
    had_existing = _mtool(image, "mcopy", "-o", "::/sys/bin/installserver.exe",
                          str(backup), required=False) == 0
    if not had_existing:
        backup.unlink(missing_ok=True)
    pending = work / "installserver-new.exe"
    readback = work / "installserver-readback.exe"
    try:
        pending.write_bytes(payload)
        _mtool(image, "mcopy", "-o", str(pending), "::/sys/bin/installserver.exe")
        readback.unlink(missing_ok=True)
        _mtool(image, "mcopy", "-o", "::/sys/bin/installserver.exe", str(readback))
        if readback.read_bytes() != payload:
            raise RuntimeError("InstallServer readback from C: does not match the verified asset.")
    finally:
        pending.unlink(missing_ok=True)
        readback.unlink(missing_ok=True)
    return {"had_existing": had_existing,
            "backup": backup.name if had_existing else "",
            "path": "C:\\sys\\bin\\installserver.exe",
            "sha256": sha256(payload).hexdigest(), "bytes": len(payload)}


def _restore_binary(side, installed):
    """Undo _install_binary: restore the previous file or remove our addition."""
    _require_mtools()
    image = _drive_c(side)
    if installed.get("had_existing"):
        backup = Path(side) / "rom-patches" / installed.get("backup", "")
        if not backup.is_file():
            raise RuntimeError("The previous InstallServer backup is missing; it was not replaced.")
        _mtool(image, "mcopy", "-o", str(backup), "::/sys/bin/installserver.exe")
        verify = Path(side) / "rom-patches" / "installserver-restore-readback.exe"
        try:
            verify.unlink(missing_ok=True)
            _mtool(image, "mcopy", "-o", "::/sys/bin/installserver.exe", str(verify))
            if verify.read_bytes() != backup.read_bytes():
                raise RuntimeError("The restored InstallServer could not be verified on C:.")
        finally:
            verify.unlink(missing_ok=True)
    elif _mtool(image, "mdir", "::/sys/bin/installserver.exe", required=False) == 0:
        _mtool(image, "mdel", "::/sys/bin/installserver.exe")


def _digest(path):
    with Path(path).open("rb") as stream:
        return sha256(stream.read()).hexdigest()


def _atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent,
                                     prefix=path.name + ".", suffix=".tmp", delete=False) as stream:
        json.dump(value, stream, indent=2, sort_keys=True)
        stream.write("\n")
        temporary = stream.name
    os.replace(temporary, path)


def _read_state(side):
    try:
        value = json.loads((Path(side) / STATE_FILE).read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def _engine():
    root = Path.cwd()
    tools = str(root / "tools")
    if tools not in sys.path:
        sys.path.insert(0, tools)
    import device
    import instance
    return device, instance


def _edition_for(prof, requested):
    if requested is not None:
        if requested not in EDITION_RULES:
            raise UnsupportedFirmware("Select an S60 3rd Edition or S60 5th Edition profile.")
        return requested
    ui = prof.get("platform", {}).get("ui")
    if ui not in UI_EDITIONS:
        raise UnsupportedFirmware("Select an S60 3rd Edition or S60 5th Edition profile.")
    return UI_EDITIONS[ui]


def _check_request(data):
    action = data.get("op")
    model, name = data.get("engine"), data.get("instance")
    if action not in ("status", "apply", "restore"):
        raise ValueError("Unknown operation.")
    if not isinstance(model, str) or not re.fullmatch(r"[a-z0-9._@-]+", model):
        raise ValueError("Invalid phone model.")
    if not isinstance(name, str) or not re.fullmatch(r"s[a-z0-9]+", name):
        raise ValueError("Invalid profile.")
    return action, model, name


def _context(data):
    action, model, name = _check_request(data)
    device, instance = _engine()
    side = Path.cwd() / "build" / "instances" / name
    if side.is_symlink() or not (side / "instance.toml").is_file():
        raise ValueError("Start this phone once before using offline ROM patches.")
    inst = instance.read(name)
    if instance.device_id(inst) != model or Path(inst["_dir"]).resolve() != side.resolve():
        raise ValueError("This profile no longer matches the selected phone.")
    prof = instance.profile(inst)
    return action, device, instance, inst, prof, side


def _is_stopped(side, inst, instance):
    if instance.running(inst):
        raise ValueError("Stop the selected phone before applying or restoring ROM patches.")
    saved = sys.argv
    try:
        path = str(Path.cwd() / "tools" / "sydb")
        if path not in sys.path:
            sys.path.insert(0, path)
        sys.argv = ["studio", "--instance", str(inst["name"])]
        import sydb
        client = sydb.Client(str(side))
        if client.alive():
            raise ValueError("Stop the selected phone before applying or restoring ROM patches.")
    except ImportError:
        pass
    finally:
        sys.argv = saved


def _variant_definition(device, prof):
    variants = device.get(prof, "rom.variants", {})
    return isinstance(variants, dict) and isinstance(variants.get(VARIANT), dict)


def _ensure_variant_file(prof):
    """Add an optional ROM variant to this profile's most-specific overlay."""
    path = Path(prof["_dir"]) / "firmware.toml"
    text = path.read_text(encoding="utf-8")
    marker = "[rom.variants.%s]" % VARIANT
    if marker not in text:
        addition = (
            "\n# Added by Interfaz offline ROM patch support.\n"
            + marker + "\nimage = \"" + VARIANT_IMAGE + "\"\n"
        )
        candidate = text + ("" if text.endswith("\n") else "\n") + addition
        import tomllib
        tomllib.loads(candidate)
        temporary = path.with_name(path.name + ".ifz.tmp")
        temporary.write_text(candidate, encoding="utf-8")
        os.replace(temporary, path)
    return path


def _status(prof, inst, side, requested_edition=None):
    state = _read_state(side)
    applied = inst.get("rom_variant") == VARIANT and bool(state.get("applied"))
    result = {
        "eligible": False,
        "applied": applied,
        "needs_build": False,
        "platform": "",
        "edition": requested_edition or UI_EDITIONS.get(prof.get("platform", {}).get("ui"), ""),
        "patches": [],
    }
    try:
        edition = _edition_for(prof, requested_edition)
        asset_key, asset = _installserver_asset(prof)
        _asset_bytes(asset_key)
    except UnsupportedFirmware as error:
        result["reason"] = str(error)
        return result
    except (OSError, ValueError) as error:
        result["reason"] = str(error)
        return result
    rule = EDITION_RULES[edition]
    result.update({
        "eligible": True,
        "platform": rule["platform"],
        "edition": edition,
        "installserver": asset["label"],
        "installserver_asset": asset_key,
        "open4all": OPEN4ALL["name"],
    })
    paths = _engine()[0].paths(prof)
    image = Path(paths["dir"]) / VARIANT_IMAGE
    base = Path(paths["dir"]) / "hybrid.img"
    c_image = Path(side) / "drives" / "nvmemory.img"
    result["variant_built"] = image.is_file()
    if applied:
        result["patches"] = state.get("patch_details", [])
        result["image"] = state.get("image", {})
        result["reason"] = "Applied to a separate ROM variant. Start the phone to use it."
    elif not base.is_file() or not c_image.is_file():
        result["needs_build"] = True
        result["reason"] = "Start the phone once to build its original ROM and internal drive before applying patches."
    else:
        result["reason"] = "Not applied. The original ROM is active."
    return result


def _apply(data, device, instance, inst, prof, side):
    _is_stopped(side, inst, instance)
    if inst.get("rom_variant") not in ("", VARIANT):
        raise ValueError("Another ROM variant is active. Restore the original ROM before applying these patches.")
    requested = data.get("edition")
    edition = _edition_for(prof, requested)
    asset_key, asset = _installserver_asset(prof)
    payload = _asset_bytes(asset_key)
    _require_mtools()
    _drive_c(side)
    if inst.get("rom_variant") == VARIANT and _variant_definition(device, prof):
        status = _status(prof, inst, side, edition)
        if status.get("variant_built"):
            return status
    paths = device.paths(prof)
    core_flat = Path(paths["core_flat"])
    core_json = Path(paths["core_json"])
    base_rom = Path(paths["dir"]) / "hybrid.img"
    if not core_flat.is_file() or not core_json.is_file():
        raise ValueError("The extracted stock firmware is missing. Import the phone's firmware first.")
    if not base_rom.is_file():
        raise ValueError("Start the phone once to build the original ROM before applying patches.")
    meta = json.loads(core_json.read_text(encoding="utf-8"))
    flat = core_flat.read_bytes()
    plan = plan_patches(flat, meta, edition)
    work = side / "rom-patches"
    if work.is_symlink():
        raise ValueError("Invalid patch work directory.")
    work.mkdir(parents=True, exist_ok=True)
    patch_path = work / PATCH_FILE
    patch_path.write_text(render_patch_file(plan["patches"]), encoding="ascii")
    _ensure_variant_file(prof)
    # Reload from the on-disk overlay so Qembian sees its variant definition.
    prof2 = instance.profile(inst)
    if not _variant_definition(device, prof2):
        raise ValueError("The optional ROM variant could not be registered.")
    prof2["_dirs"] = [str(work)] + list(prof2["_dirs"])
    code_patches = list(device.get(prof2, "rom.code_patches", []))
    if PATCH_FILE not in code_patches:
        code_patches.append(PATCH_FILE)
    prof2.setdefault("rom", {})["code_patches"] = code_patches
    image = device.build(prof2, variant=VARIANT)
    image_path = Path(image)
    if not image_path.is_file() or image_path.stat().st_size <= 0:
        raise RuntimeError("The patched ROM image was not produced.")
    install_info = _install_binary(side, payload)
    details = [
        {"name": asset["label"], "state": "Applied",
         "detail": "Verified replacement on C:\\sys\\bin\\installserver.exe"},
        {"name": plan["open4all"], "state": "Applied",
         "detail": "%d byte edits verified against the stock module" % plan["open4all_matched"]},
    ]
    state = {
        "schema": 1,
        "applied": True,
        "edition": edition,
        "platform": plan["platform"],
        "installserver": asset["label"],
        "installserver_asset": asset_key,
        "installserver_install": install_info,
        "open4all": plan["open4all"],
        "open4all_matched": plan["open4all_matched"],
        "patch_details": details,
        "image": {"path": str(image_path), "bytes": image_path.stat().st_size,
                  "sha256": _digest(image_path)},
        "stock_core_sha256": _digest(core_flat),
    }
    _atomic_json(side / STATE_FILE, state)
    inst["rom_variant"] = VARIANT
    try:
        instance.write(inst)
    except Exception:
        _restore_binary(side, install_info)
        state["applied"] = False
        _atomic_json(side / STATE_FILE, state)
        raise
    return _status(prof2, inst, side, edition)


def _restore(instance, inst, side):
    _is_stopped(side, inst, instance)
    state = _read_state(side)
    if inst.get("rom_variant") != VARIANT:
        state["applied"] = False
        _atomic_json(side / STATE_FILE, state)
        return _status(instance.profile(inst), inst, side, state.get("edition"))
    installed = state.get("installserver_install")
    if not isinstance(installed, dict):
        raise RuntimeError("InstallServer backup metadata is missing; C: was left unchanged.")
    _restore_binary(side, installed)
    inst["rom_variant"] = ""
    instance.write(inst)
    state["applied"] = False
    _atomic_json(side / STATE_FILE, state)
    return _status(instance.profile(inst), inst, side, state.get("edition"))


def dispatch(data):
    action, device, instance, inst, prof, side = _context(data)
    if action == "status":
        return _status(prof, inst, side, data.get("edition"))
    if action == "restore":
        return _restore(instance, inst, side)
    return _apply(data, device, instance, inst, prof, side)


if __name__ == "__main__":
    try:
        request = json.loads(sys.stdin.buffer.readline())
        response = {"ok": True, "result": dispatch(request)}
    except Exception as error:
        response = {"ok": False, "error": str(error)[:500] or "ROM patch operation failed."}
    print(json.dumps(response, ensure_ascii=True, sort_keys=True))
