"""Import an alternate EKA2 pack into the guest's Qembian project.

Each selection gets its own labeled ROM store entry and firmware overlay.
The existing model, original firmware profiles and their build caches stay
in place. The normal Qembian identity and composition checks still apply.
"""

import hashlib
import json
import re
import tomllib
from pathlib import Path

from studio_product import productCode


def _read(path):
    with path.open("rb") as sourceFile:
        return tomllib.load(sourceFile)


def _digest(path):
    with path.open("rb") as sourceFile:
        return hashlib.file_digest(sourceFile, "sha256").hexdigest()


def _checkInputs(inbox, files, board, version, product=None):
    from fw import identify

    roles = {}
    for fileRecord in board["firmware"]["files"]:
        if fileRecord["role"] == "rofx":
            firmwareRole = "rofs2"
        else:
            firmwareRole = fileRecord["role"]
        roles[firmwareRole] = fileRecord.get("optional", False)
    if (
        not isinstance(files, dict)
        or set(files) - roles.keys()
        or any(not optional and fileRole not in files for fileRole, optional in roles.items())
    ):
        raise ValueError("Select the firmware components required by this model.")
    code = product or board["device"]["type_code"]
    seen = set()
    for role, name in files.items():
        if (
            not isinstance(name, str)
            or not re.fullmatch(r"[\w][\w .()+-]{0,229}", name)
            or name.lower().endswith(identify.ARCHIVES)
            or name.casefold() in seen
        ):
            raise ValueError("Use distinct firmware filenames without paths or wildcards.")
        seen.add(name.casefold())
        path = inbox / name
        if (
            path.is_symlink()
            or not path.is_file()
            or not 1 <= path.stat().st_size <= 1024**3
            or not identify.is_fiasco(str(path))
        ):
            raise ValueError(f"{name} is missing or is not a Nokia firmware image.")
        info = identify.read_flash(str(path))
        if info.get("role") != role:
            raise ValueError(f"{name} is not a recognized {role.upper()} image.")
        versions = info.get("versions") or {}
        if role == "core":
            softwareVersion = versions.get("sw") or {}
            if (
                softwareVersion.get("type_code") != code
                or identify.norm_version(softwareVersion.get("version")) != version
            ):
                raise ValueError(f"The core must identify itself as {code} {version}.")
        # Some N95 packs use independent "SPP ..." IDs, and Phoenix often
        # pairs a newer system with an older UDA. Check numeric SW IDs only.
        # E72 customer packs have two numeric release fields, e.g. 091.003.C00.01.
        if board["device"]["type_code"] == "RM-530":
            release = r"^\d+\.\d+"
        else:
            release = r"^\d+\.\d+\.\d+"
        for key in ("langsw", "customersw"):
            pack = identify.norm_version((versions.get(key) or {}).get("version"))
            if re.match(release, pack) and not re.match(re.escape(version) + r"([. _-]|$)", pack):
                raise ValueError(f"{name} reports {pack}, which does not match {version}.")


def _verifyStore(manifest, code, version, label, files, inbox):
    data = _read(manifest)
    records = {fileRecord["role"]: fileRecord for fileRecord in data["files"]}
    if (
        data.get("type_code") != code
        or data.get("sw_version") != version
        or data.get("label") != label
        or len(data["files"]) != len(files)
        or {fileRole: record["name"] for fileRole, record in records.items()} != files
    ):
        raise ValueError("The ROM store does not match the selected firmware components.")
    for role, name in files.items():
        expected = records[role].get("sha256")
        if _digest(inbox / name) != expected or _digest(manifest.parent / name) != expected:
            raise ValueError(f"{name} does not match the ROM store checksum.")


def _verifyOverlay(overlay, storeId, files):
    code, version = storeId.split("/")
    version = version.split("~")[0]
    firmwareMetadata = _read(overlay)["firmware"]
    softwareVersion = firmwareMetadata["identity"]["sw"]
    # firmware-add can silently pick the first available pack if a requested
    # name is missing. Require the exact set for newly generated and reused IDs.
    if (
        firmwareMetadata.get("store") != storeId
        or firmwareMetadata.get("version") != version
        or softwareVersion.get("type_code") != code
        or softwareVersion.get("version") != version
        or len(firmwareMetadata["files"]) != len(files)
        or {fileRecord["role"]: fileRecord["glob"] for fileRecord in firmwareMetadata["files"]}
        != files
    ):
        raise ValueError("The selected files do not match this firmware profile.")


def _desktopGraphics(board, target, overlay, run):
    """Build the compositor in this import's private directory, with appliance LLVM."""
    composition = board.get("composition", {})
    if composition.get("impl") != "gcebe":
        return
    if board["device"]["type_code"] == "RM-807":
        # Use the emulated modem and desktop peripherals. The upstream board
        # defaults also include Android host services and a Pixel identity.
        # Leave the selected product identity and installer policy intact.
        if "rom" not in _read(overlay):
            omitted = set(board["rom"].get("omit_patches", ()))
            omitted.update(
                (
                    "H-power-hostbridge",
                    "H-hwrm-hostbridge",
                    "H-clock-hostbridge",
                    "H-location-hostbridge",
                    "H-808-pixel-id",
                    "H-808-allow-unsigned",
                )
            )
            config = overlay.read_text(encoding="utf-8")
            temp = overlay.with_suffix(".tmp")
            temp.write_text(
                config + "\n[rom]\nomit_patches = " + json.dumps(sorted(omitted)) + "\n",
                encoding="utf-8",
            )
            temp.replace(overlay)

    # build-clang.sh resolves its output using device_file, which picks the
    # first existing file. Reserve it here so it never writes the shared map.
    output = overlay.parent / composition["patches"]
    output.parent.mkdir(exist_ok=True, parents=True)
    output.touch(exist_ok=True)
    run("env", "BLOB_NM=llvm-nm", "bash", "src/gcebe/build-clang.sh", "--device", target)
    if any(
        item.get("built", "").startswith("khr/") for item in board["rom"].get("rofs_replace", ())
    ):
        run("bash", "studio-khr.sh", "--device", target)


def buildModern(model, profile, inbox, files, run, product=None):
    """Build model@profile in the guest, using only the selected inputs."""
    import device

    match = re.fullmatch(r"(\d{1,10}(?:\.\d{1,10}){0,6})-(ifz-[0-9a-f]{12})", profile, re.ASCII)
    if not match or len(match[1]) > 42 or not re.fullmatch(r"nokia-[a-z0-9-]+-rm\d+", model):
        raise ValueError("Invalid phone model or firmware profile.")
    version, label = match.groups()
    board = device.load(model)
    if product is not None and productCode(product) != product:
        raise ValueError("Invalid phone product code.")
    code = product or board["device"]["type_code"]
    _checkInputs(inbox, files, board, version, product)
    target = f"{model}@{profile}"
    storeId = f"{code}/{version}~{label}"
    manifest = Path(device.STORE) / storeId / "rom.toml"
    overlay = Path(device.MODELS) / model / "firmware" / profile / "firmware.toml"
    if overlay.exists():
        _verifyOverlay(overlay, storeId, files)
    if not manifest.exists():
        run(
            "python3",
            "tools/fw/store.py",
            "import",
            "--label",
            label,
            *(inbox / name for name in files.values()),
        )
    _verifyStore(manifest, code, version, label, files, inbox)
    if not overlay.exists():
        args = ["--name", profile]
        for role in ("rofs2", "rofs3", "uda"):
            if role in files:
                args.extend(["--" + role, files[role]])
        run("python3", "tools/device.py", "firmware-add", model, storeId, *args)
        _verifyOverlay(overlay, storeId, files)
    # Override the product identity in this private firmware overlay only.
    # Keep the template model ID so keyboard and board helpers remain valid.
    if product and _read(overlay).get("device", {}).get("type_code") != product:
        temp = overlay.with_suffix(".tmp")
        temp.write_text(
            overlay.read_text(encoding="utf-8") + f'\n[device]\ntype_code = "{product}"\n',
            encoding="utf-8",
        )
        temp.replace(overlay)
    run("python3", "tools/fw/inventory.py", "--device", target, "--no-abi")
    _desktopGraphics(board, target, overlay, run)
    run("python3", "tools/device.py", "build", target, "--kernel")
