"""Build private camera, MMC, modem, sound and Bluetooth variants of the EKA1 engine."""

import hashlib
import os
import re
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory


def _inject(source):
    """Replace only the simulated RGB source, including the JPEG encoder's pixels."""
    pixel = "static void cam_pixel(unsigned x, unsigned y, unsigned w, unsigned h, uint32_t frame, uint8_t rgb[3])\n{"
    fill = "uint32_t ngage_cam_fill(NgageCam *c, uint8_t *dst, uint32_t bytes)\n{"
    if source.count(pixel) != 1 or source.count(fill) != 1:
        raise RuntimeError("The installed EKA1 camera core is not supported.")
    source = source.replace(fill, fill + "\n    cameraFrameAvailable = readCameraFrame();")
    source = source.replace(
        pixel,
        pixel
        + """
    if (cameraFrameAvailable) {
        sampleCameraPixel(x, y, w, h, rgb);
        return;
    }""",
    )
    return '#include "camera_frame.h"\n' + source


def _patchMmc(source):
    """EPBUSM starts writes with GO 0x15, also used to continue a transfer."""
    edits = {
        "    uint32_t rca;": "    uint32_t rca;\n    bool commandPending;",
        "case 0x1c: s->cmd = v & 0x3f;": """case 0x1c:
        s->commandPending = true;
        s->cmd = v & 0x3f;""",
        "if (v == 2) {": "if (v == 2) {\n            s->commandPending = false;",
        "    if (!data) {": """    /* A fresh command register write distinguishes a new block address
     * from GO-only continuations of a multi-block write, including retries. */
    if (v == 0x15 && s->commandPending && (s->cmd == 24 || s->cmd == 25)) {
        phase = 0;
    }
    s->commandPending = false;
    if (!data) {""",
    }
    for marker, replacement in edits.items():
        if source.count(marker) != 1:
            raise RuntimeError("The installed MMC controller is not supported.")
        source = source.replace(marker, replacement)
    return source


def _block(plan, start):
    block = re.search(r"^" + start + r"[^\n]*\n(?:[ \t]+[^\n]*\n)*", plan + "\n", re.MULTILINE)
    if not block:
        raise RuntimeError("Missing EKA1 camera build rule: " + start)
    # Meson may assign a shared link pool. This private build has a single linker.
    return re.sub(r"^[ \t]+pool = .*\n", "", block.group(), flags=re.MULTILINE)


def _plan(
    plan,
    target,
    scratch,
    *,
    camera=True,
    tones=False,
    network=False,
    bluetooth=False,
    bc02=False,
    mmc=False,
):
    """Only copy the selected compile edges and the link edge from Meson."""
    linkEdge = _block(plan, "build " + re.escape(target) + ": c_LINKER_RSP ")
    if target == "qemu-studio-n70" and "studio-soc.o" not in linkEdge:
        raise RuntimeError("Unexpected EKA1 link inputs.")

    # The base engine is already built. Only explicit inputs go in the response
    # file. The implicit and order-only prerequisites may be phony Meson targets.
    def stage(edge):
        line, variables = edge.split("\n", 1)
        return line.split(" |", 1)[0] + "\n" + variables

    link = stage(linkEdge).replace("build " + target + ":", "build " + scratch + "/engine:")
    sources = {}
    rules = [
        "builddir = " + scratch,
        _block(plan, r"rule c_COMPILER$"),
        _block(plan, r"rule c_LINKER_RSP$"),
    ]
    for enabled, part, name in (
        (camera, "_cam", "camera"),
        (tones or network, "_isi", "tones"),
        (network or tones, "", "board"),
        (bluetooth, "_lprf", "bluetooth"),
        (bc02, "", "uart"),
        (mmc, "_mmc", "mmc"),
    ):
        if not enabled:
            continue
        pattern = rf"^build (\S*hw_arm_ngage{part}\.c\.o): c_COMPILER (\S+/ngage{part}\.c)(?:\s|$)"
        if name == "uart":
            pattern = r"^build (\S*hw_char_omap_uart\.c\.o): c_COMPILER (\S+/omap_uart\.c)(?:\s|$)"
        match = re.search(pattern, plan, re.MULTILINE)
        if not match or match[1] not in link:
            raise RuntimeError(f"Missing EKA1 {name} source in the installed engine.")
        obj, source = match.groups()
        sources[name] = source
        prefix = scratch + "/" + name
        edge = _block(plan, "build " + re.escape(obj) + ": c_COMPILER ")
        if name in ("board", "uart"):
            edge = edge.replace(" ARGS = ", " ARGS = -I" + Path(source).parent.as_posix() + " ")
        rules.append(stage(edge).replace(obj, prefix + ".o").replace(source, prefix + ".c"))
        link = link.replace(obj, prefix + ".o")
    return sources, "\n".join([*rules, link])


def cameraEngine(baseExecutable, *, camera=True, tones=False, network=False):
    """Return a separate executable. Set IFZ_CAMERA_FRAME before starting QEMU."""
    base = Path(baseExecutable).resolve(strict=True)
    folder = base.parent
    if base.name not in ("qemu-system-arm", "qemu-studio-n70"):
        raise ValueError("Expected an EKA1 QEMU executable.")
    n70 = base.name == "qemu-studio-n70"
    bluetooth = bool(os.environ.get("IFZ_LPRF_PORT"))
    bc02 = bool(os.environ.get("IFZ_OMAP_BC02"))
    mmc = bool(os.environ.get("IFZ_MMC"))
    if not camera and not tones and not network and not bluetooth and not bc02 and not mmc:
        return str(base)
    executableParts = ["qemu-studio"]
    if camera:
        executableParts.append("-camera")
    if tones:
        executableParts.append("-tones")
    if network:
        executableParts.append("-net")
    if bluetooth:
        executableParts.append("-bt")
    if bc02:
        executableParts.append("-bc02")
    if n70:
        executableParts.append("-n70")
    if mmc:
        executableParts.append("-mmc")
    target = folder / "".join(executableParts)
    stamp = target.with_suffix(".sha256")
    if n70:
        buildPlanName = "studio.ninja"
    else:
        buildPlanName = "build.ninja"
    plan = folder / buildPlanName
    helper = Path(__file__)
    header = helper.with_name("camera_frame.h")
    digest = hashlib.sha256(helper.read_bytes())
    if camera:
        digest.update(header.read_bytes())
    if bluetooth or bc02:
        if __package__:
            from .legacy_bluetooth import patchLprf, patchUart
        else:
            from legacy_bluetooth import patchLprf, patchUart
        digest.update(helper.with_name("legacy_bluetooth.py").read_bytes())
    if tones:
        if __package__:
            from .legacy_sound import DIGITAL_HEADER, injectAudioClock, injectTones
        else:
            from legacy_sound import DIGITAL_HEADER, injectAudioClock, injectTones
        digest.update(helper.with_name("legacy_sound.py").read_bytes())
        digest.update(DIGITAL_HEADER.read_bytes())
    if network:
        if __package__:
            from .legacy_network import patchBoard, patchModem
        else:
            from legacy_network import patchBoard, patchModem
        digest.update(helper.with_name("legacy_network.py").read_bytes())
    for item in (base, plan):
        info = item.stat()
        digest.update(f"{item.name}:{info.st_size}:{info.st_mtime_ns}".encode())
    version = digest.hexdigest()
    if (
        target.is_file()
        and os.access(target, os.X_OK)
        and stamp.is_file()
        and stamp.read_text() == version
    ):
        return str(target)

    with TemporaryDirectory(prefix=".ifz-camera-", dir=folder) as temp:
        stage = Path(temp)
        sources, rules = _plan(
            plan.read_text(encoding="utf-8"),
            base.name,
            stage.name,
            camera=camera,
            tones=tones,
            network=network,
            bluetooth=bluetooth,
            bc02=bc02,
            mmc=mmc,
        )
        for name, sourceFile in sources.items():
            source = folder / sourceFile
            text = source.read_text(encoding="utf-8")
            if name == "camera":
                text = _inject(text)
            if name == "mmc":
                text = _patchMmc(text)
            if name == "bluetooth":
                text = patchLprf(text)
            if name == "uart":
                text = patchUart(text)
            if name == "board":
                if network:
                    text = patchBoard(text)
                if tones:
                    text = injectAudioClock(text)
            if name == "tones":
                if network:
                    text = patchModem(text)
                if tones:
                    text = injectTones(text)
            (stage / (name + ".c")).write_text(text, encoding="utf-8")
            if name not in ("board", "uart"):
                (stage / (source.stem + ".h")).write_bytes(source.with_suffix(".h").read_bytes())
        if camera:
            (stage / header.name).write_bytes(header.read_bytes())
        (stage / "camera.ninja").write_text(rules, encoding="utf-8")
        result = subprocess.run(
            ["ninja", "-f", stage.name + "/camera.ninja", stage.name + "/engine"],
            cwd=folder,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
        )
        if result.returncode:
            raise RuntimeError("Could not build the EKA1 engine variant.\n" + result.stdout[-2000:])
        (stage / "stamp").write_text(version)
        (stage / "engine").replace(target)
        (stage / "stamp").replace(stamp)
    return str(target)
