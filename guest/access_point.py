"""Provision a virtual packet access point on an isolated Symbian phone."""

import hashlib
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

if __package__:
    from . import modern_operator
else:
    import modern_operator

_DESTINATIONS = {"nokia-5800-rm356", "nokia-e72-rm530", "nokia-808-rm807"}


def _instance(side, model):
    import instance

    inst = instance.read(instance.valid_name(side.name))
    if (
        side.is_symlink()
        or Path(inst["_dir"]).resolve() != side.resolve()
        or inst.get("name") != side.name
        or instance.device_id(inst) != model
    ):
        raise ValueError("The selected phone does not match this ROM.")
    if instance.running(inst):
        raise ValueError("Stop the virtual phone before preparing Internet access.")
    return inst


def prepareVolume(side, model, *, fresh=False):
    """Provide a writable C: before boot. Build the optional agent separately."""
    import device
    import instance

    import studio_storage

    inst = _instance(side, model)
    image = side / "drives/nvmemory.img"
    if image.is_symlink() or image.parent.is_symlink():
        raise ValueError("Invalid drive path.")
    if not image.exists():
        profile = instance.profile(inst)
        image.parent.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=image.parent) as temporaryPath:
            stage = Path(temporaryPath) / image.name
            uda = device.uda_image(profile, "C")
            if uda and Path(uda).is_file():
                device.drive_image(profile, "nvmem", str(stage), uda=True)
            else:
                size = device.size_bytes(device.drive_sizes(profile)["nvmem"])
                studio_storage._format(stage, size // 1048576)
            os.link(stage, image)
        fresh = True
    return fresh


def iscDriver(source):
    """Reuse the engine's ISA packet queue for earlier BB5 control numbers."""
    hook = "\tcase 17:\t// send {const TDesC8* msg}"
    send = "\t\tHandleSend(m.Ptr(), m.Length());\n\t\treturn KErrNone;"
    if source.count(hook) != 1 or source.count(send) != 1:
        raise ValueError("This engine has an incompatible modem interface.")
    source = source.replace(
        hook,
        """\tcase 6: // RIscApi::DataReceive
        if (ReadArgs(a1, w, 3) != KErrNone || !w[0] || !w[1])
        {
            return KErrArgument;
        }
        if (iDataRxStatus)
        {
            TRequestStatus* status = (TRequestStatus*)w[0];
            Kern::RequestComplete(iClient, status, KErrInUse);
            return KErrNone;
        }
        iDataRxStatus = (TRequestStatus*)w[0];
        iDataRxBuf = (TAny*)w[1];
        iDataRxNeeded = (TAny*)w[2];
        TryDeliverData();
        return KErrNone;
    case 18: // RIscApi::DataSend
        if (ReadArgs(a1, w, 1) != KErrNone || !w[0])
        {
            return KErrArgument;
        }
        SendData((TAny*)w[0]);
        return KErrNone;
    case 34: // RIscApi::DataReceiveCancel
        if (iDataRxStatus)
        {
            Kern::RequestComplete(iClient, iDataRxStatus, KErrCancel);
            iDataRxStatus = NULL;
        }
        return KErrNone;
    case 36: // RIscApi::NotifyFlowControlStatusCancel
        // DATAPORT waits for this completion before it can reopen the pipe.
        if (iFlowStatus)
        {
            Kern::RequestComplete(iClient, iFlowStatus, KErrCancel);
            iFlowStatus = NULL;
        }
        return KErrNone;
"""
        + hook,
    )
    return source.replace(
        send,
        """        // Older BB5 firmware uses the local object number with device 0.
        // Identify the local PEP on PIPE_CREATE so the modem binds incoming IP.
        if (m.Length() >= 20 && m[3] == 0xd9 && m[9] == 0 && m[12] == 0 && m[18] == 4)
        {
            m[12] = 0x6c;
        }
"""
        + send,
    )


def _sym91Sim(source):
    """S60 3.0 reads fixed-size fields even when a SIM record is empty."""
    head = "SMsg& q = iQ[iQHead];"
    if source.count(head) != 1:
        raise ValueError("Unexpected ISC receive queue.")
    return source.replace(
        head,
        head
        + """
        // The Symbian 9.1 TSY reads past the two-byte SMSP status (USER 21).
        if (iChannel == 7 && q.iLen == 12 && q.iData[3] == 9 &&
            q.iData[9] == 0xbd && q.iData[11] == 0x24)
        {
            memset(q.iData + 12, 0, 40);
            q.iLen = 52;
            q.iData[4] = q.iLen - 6;
        }
        // The 9.1 TSY cannot parse an empty successful display list (USER 21).
        // The virtual SIM has an SPN but no optional SPDI record.
        if (iChannel == 7 && q.iLen == 100 && q.iData[3] == 9 &&
            q.iData[9] == 0x22 && q.iData[10] == 1 && q.iData[11] == 1)
        {
            q.iData[11] = 0x24; // SIM data not available
        }
""",
    )


def _buildModem(stage, original, profile, root, run):
    """Overlay only the emulator's ISC source inside the offline build container."""
    baseport = profile["kernel"]["baseport"]
    if baseport not in ("syborg", "syborgmv", "syborg6k", "syborgfx"):
        raise ValueError("Unknown baseport for the virtual modem.")
    driver = Path("src/standins/_shared/iscpeer.inl")
    copy = stage / driver.name
    modem = modern_operator.modem(profile)
    source = (root / driver).read_text()
    if modem != "isaaccessldd":
        source = iscDriver(source)
    if profile["platform"]["os_version"] == "9.1":
        source = _sym91Sim(source)
    copy.write_text(modern_operator.patchDriver(source, modem))
    shutil.copytree(original / "gen", stage / "gen")
    target = "/work/" + stage.relative_to(root).as_posix()

    def build(script):
        # Installed engine wrappers can already supply --network=none. Podman
        # rejects two network modes, even when both specify "none". Supply the
        # complete argument list here so old disks need no wrapper update.
        command = [
            "podman",
            "run",
            "--rm",
            "--pull=never",
            "--network=none",
            "--userns=keep-id",
            "--arch",
            "386",
            "--ulimit",
            "nofile=4096:4096",
            "-v",
            f"{root}:/work:z",
            "-w",
            "/work",
            "-v",
            f"{copy}:/work/{driver.as_posix()}:ro",
            "-e",
            "HOME=/work/build/home",
            "-e",
            "SYBORG_IN_CONTAINER=1",
            "-e",
            f"SYBORG_BASEPORT={baseport}",
            "-e",
            f"SYBORG_DEVDIR={target}",
            "localhost/qembian-legacy:squeeze-i386",
            "/work/" + Path(script).as_posix(),
            profile["kernel"].get("variant", "udeb"),
        ]
        try:
            run(*command)
        except subprocess.CalledProcessError as error:
            if error.returncode != 125:
                raise
            raise RuntimeError(
                "Podman could not start the virtual modem build (125). "
                "Check the first Error: line in .local/last-error.txt. "
                "To start offline, turn off Hardware > Internet (virtual SIM)."
            ) from error

    if profile["_model"] == "nokia-3250-rm38":
        from build3250 import standinScript

        with standinScript() as staged:
            build(staged.resolve().relative_to(root))
    else:
        build("scripts/build-standins.sh")


def _compose(stage, model, icons):
    """Child process. Keep compiler output and device settings out of bridge IPC."""
    sys.path.insert(0, str(Path.cwd() / "tools"))
    import device
    import studio_startup

    profile = device.load(model)
    stage = Path(stage)
    kernel = stage / "kernel-side.img"
    if icons:
        import studio_icons

        studio_icons._compose(
            Path(device.ROOT), Path(device.build_dir(profile)), stage, model, kernel
        )
        return
    if model.partition("@")[0] in studio_startup._MODELS:
        key = studio_startup._MAP
        raw = Path(device.device_file(profile, key)).read_bytes()
        (stage / key).write_bytes(raw.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
        profile = dict(profile, _dirs=[str(stage), *profile["_dirs"]])
    os.environ["SYGL"] = "0"
    device.build(
        profile, standins=False, hosted_kernel=str(kernel), out=str(stage / "result/modem.img")
    )


@contextmanager
def _buildLock(path):
    """Serialize cache misses across bridge processes in the Linux appliance."""
    import fcntl

    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def accessRom(name, model, run):
    """Cache the virtual modem runtime independently of the current SIM name."""
    import device
    import instance
    import studio_icons

    profile = device.load(model)
    if not modern_operator.modem(profile):
        return None
    root = Path(device.ROOT)
    side = Path(instance.read(instance.valid_name(name))["_dir"])
    _instance(side, model)
    original = Path(device.build_dir(profile))
    digest = hashlib.sha256(Path(__file__).read_bytes())
    digest.update(Path(modern_operator.__file__).read_bytes())
    digest.update(model.encode())
    digest.update((root / "src/standins/_shared/iscpeer.inl").read_bytes())
    if model.partition("@")[0] == "nokia-3250-rm38":
        # The display and playback fixes are part of the local kernel, even offline.
        digest.update((root / "models/nokia-3250-rm38/lcd3250.cpp").read_bytes())
        digest.update((root / "build3250.py").read_bytes())
    for path in (
        original / "hybrid.img",
        original / "kernel-side.img",
        *sorted(original.glob("rofs*.img")),
    ):
        info = path.stat()
        digest.update(f"{path.name}:{info.st_size}:{info.st_mtime_ns}\n".encode())
    icons = model.partition("@")[0] == studio_icons.MODEL
    if icons:
        digest.update(studio_icons._paths(name, model)[2].name.encode())
    folder = side / "access" / digest.hexdigest()[:16]
    if folder.is_symlink() or folder.parent.is_symlink():
        raise ValueError("Invalid modem image path.")
    if icons:
        filename = "icons.img"
    else:
        filename = "modem.img"
    outputs = [filename]
    if (original / "hybrid.img.rofs").is_file():
        outputs.append(filename + ".rofs")

    def complete(path):
        return all(
            not (path / outputFile).is_symlink()
            and (path / outputFile).is_file()
            and (path / outputFile).stat().st_size
            for outputFile in outputs
        )

    if complete(folder):
        return folder / filename
    # build-standins.sh replaces shared SDK directories. The build, composition
    # and publication must finish before another phone starts its own build.
    with _buildLock(root / "build/.studio-modem.lock"):
        if complete(folder):
            return folder / filename
        folder.parent.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=folder.parent) as temporaryPath:
            stage = Path(temporaryPath)
            result = stage / "result"
            result.mkdir()
            _buildModem(stage, original, profile, root, run)
            run("python3", "-B", Path(__file__).resolve(), stage, model, str(int(icons)))
            if not complete(result):
                raise RuntimeError("The virtual modem runtime is incomplete.")
            folder.mkdir(exist_ok=True)
            for outputFile in reversed(outputs):
                (result / outputFile).replace(folder / outputFile)
    return folder / filename


def _tools(run):
    sourceDirectory = Path("studio-guest")
    digest = hashlib.sha256(
        (sourceDirectory / "access_point.cpp").read_bytes()
        + (sourceDirectory / "build_ap.sh").read_bytes()
    )
    folder = Path("build/n95apps") / ("access-" + digest.hexdigest()[:16])

    def complete():
        return all(
            (folder / outputFile).is_file() and (folder / outputFile).stat().st_size
            for outputFile in ("ifzap.exe", "ifzsnap.exe")
        )

    if not complete():
        with _buildLock(folder.parent / ".studio-access-tools.lock"):
            if not complete():
                run("bash", sourceDirectory / "build_ap.sh", folder)
    return folder


def _runGuest(client, exe, done):
    from studio_live import agent, request

    remote = "C:\\sys\\bin\\" + exe.stem + "_" + secrets.token_hex(8) + ".exe"
    try:
        request(client, "put", 30, local=str(exe.resolve()), remote=remote)
        since = request(client, "events", since=0)["last"]
        process = agent(client, "run", [remote])
        deadline = time.monotonic() + 40
        while not done.is_set() and time.monotonic() < deadline:
            reply = request(client, "events", since=since, wait=0.5, kinds=["agent.exit"])
            since = reply["last"]
            for event in reply["events"]:
                if event.get("pid") == process["pid"]:
                    if event.get("reason") != 0:
                        raise RuntimeError(f"{exe.stem} returned {event.get('reason')}.")
                    return
        raise RuntimeError(f"{exe.stem} timed out.")
    finally:
        if not done.is_set():
            try:
                agent(client, "rm", [remote])
            except (OSError, RuntimeError, KeyError):
                pass


def service(client, side, model, done, log, run):
    """Provision packet data after Symbian mounts C:."""
    from studio_live import agent, notify, request

    errors = (OSError, RuntimeError, ValueError, KeyError, subprocess.SubprocessError)
    try:
        if done.is_set():
            return
        folder = _tools(run)
        snap = model.partition("@")[0] in _DESTINATIONS
        attempts = 0
        deadline = time.monotonic() + 300
        while not done.is_set() and time.monotonic() < deadline:
            try:
                state = request(client, "status", 3)
                if (
                    state.get("agent")
                    and state.get("power") == "on"
                    and state.get("state") in ("booting", "idle")
                    and agent(client, "wg")["items"]
                ):
                    attempts = attempts + 1
                    if snap:
                        program = "ifzsnap.exe"
                    else:
                        program = "ifzap.exe"
                    _runGuest(client, folder / program, done)
                    notify(
                        "message",
                        "Choose Interfaz Internet in Symbian. For Offline mode, press F4 and select General.",
                    )
                    return
            except errors as errorDetails:
                if attempts:
                    print("Access point:", errorDetails, file=log, flush=True)
                    if attempts >= 4:
                        break
                    if attempts >= 2:
                        snap = False
            if attempts:
                done.wait(3)
            else:
                done.wait(1)
    except errors as errorDetails:
        print("Access point:", errorDetails, file=log, flush=True)
    if not done.is_set():
        notify(
            "message",
            "Automatic setup unavailable. Add a packet data access point with APN internet.",
        )


if __name__ == "__main__":
    _compose(sys.argv[1], sys.argv[2], bool(int(sys.argv[3])))
