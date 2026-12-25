"""Local Qembian integration for opening packages in the running phone."""

import hashlib
import json
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from queue import Empty

OPENER = r"C:\sys\bin\ifzopen.exe"
TOKEN = re.compile(r"ifz_[a-f0-9]{20}\.sisx?")


def notify(event, message=""):
    print("STUDIO " + json.dumps([event, message]), file=sys.stderr, flush=True)


def prepare(side, model, run, log, *, fresh=False):
    """Optional tools must not block phone startup, including with a virtual SIM."""
    # sydb skips --install if C: has neither a UDA nor a format declared.
    # Provide a new volume on the first offline boot as well as online.
    if not fresh and not (side / "drives/nvmemory.img").exists():
        import access_point

        try:
            fresh = access_point.prepareVolume(side, model)
        except (FileNotFoundError, subprocess.SubprocessError) as errorDetails:
            # Leave normal drive creation to sydb if the formatter is absent.
            # Invalid instance, path or concurrent creation must still abort.
            print("Cannot preformat C: for the phone agent:", errorDetails, file=log, flush=True)
            return None, False
    errors = (OSError, ValueError, RuntimeError, subprocess.SubprocessError)
    try:
        flags = prepareAgent(side, run, fresh=fresh)
    except errors as errorDetails:
        print("Phone agent unavailable:", errorDetails, file=log, flush=True)
        notify("message", "Phone agent unavailable. Stop the phone to copy packages.")
        return None, False
    try:
        prepareOpener(run)
    except errors as errorDetails:
        # Keep the agent for access point setup and the 808 inactivity timer.
        print("Package opener unavailable:", errorDetails, file=log, flush=True)
        notify("message", "Live installation unavailable. Stop the phone to copy packages.")
        return flags, False
    return flags, True


def prepareOpener(run):
    source = Path("studio-guest")
    out = Path("build/n95apps")
    version = hashlib.sha256(
        (source / "open_package.cpp").read_bytes() + (source / "build.sh").read_bytes()
    ).hexdigest()
    stamp = out / "ifzopen.version"
    if not validExe(out / "ifzopen.exe") or not stamp.exists() or stamp.read_text() != version:
        run("bash", "studio-guest/build.sh")
        if not validExe(out / "ifzopen.exe"):
            raise RuntimeError("The package opener was not built.")
        stamp.write_text(version)


def validExe(path):
    return path.is_file() and path.stat().st_size > 0


def prepareAgent(side, run, *, fresh=False):
    """Provision the shared device agent without depending on the package opener."""
    image = side / "drives/nvmemory.img"
    existing = not fresh and image.exists()
    if existing:
        # Reuse an installed agent even when the host-side build cache is empty.
        def readable(path):
            return (
                subprocess.run(
                    ["mdir", "-i", image, path],
                    capture_output=True,
                    stdin=subprocess.DEVNULL,
                    timeout=6,
                ).returncode
                == 0
            )

        # mdir also returns nonzero for an unreadable or unformatted drive.
        # In that case leave it to the firmware and retry on the next boot.
        if not readable("::/"):
            raise RuntimeError("Cannot read the existing C: drive.")
        files = [
            readable("::/sys/bin/" + serviceName + ".exe")
            for serviceName in ("devagent", "dafs", "HALSettings", "LanguageSelection")
        ]
        if files[0] and files[1] and any(files[2:]):
            return []
        if any(files) or readable("::/sys/bin/ifzopen.exe"):
            raise RuntimeError("Conflicting phone components on drive C.")
    out = Path("build/n95apps")
    tools = [out / (name + ".exe") for name in ("devagent", "boothook", "dafs")]
    if not all(map(validExe, tools)):
        run("bash", "studio-guest/build.sh", "agent")
        if not all(map(validExe, tools)):
            raise RuntimeError("The phone agent build is incomplete.")
    if not existing:
        return ["--install"]
    # Preserve a re-usable copy before integrating with a pre-existing drive.
    recovery = side / "recovery"
    recovery.mkdir(exist_ok=True)
    backup = recovery / "before-installer.img"
    if not backup.exists():
        staged = backup.with_suffix(".partial")
        shutil.copyfile(image, staged)
        if staged.stat().st_size != image.stat().st_size:
            raise OSError("Incomplete drive backup")
        staged.replace(backup)
    return ["--install"]


def request(client, operation, timeout=10, **payload):
    response = client.call(dict(op=operation, **payload), timeout)
    if not response.get("ok"):
        raise RuntimeError(response.get("error", "Phone did not respond"))
    return response


def agent(client, commandName, args=(), **options):
    return request(client, "agent", cmd=commandName, args=list(args), **options)


def installerActive(client):
    return any(
        "|101f875a|" in item.get("name", "").lower() for item in agent(client, "wg")["items"]
    )


def install(client, path, done):
    """Run the interactive document handler, never the unattended installer."""
    remote = "E:\\Install\\" + path.name
    if not TOKEN.fullmatch(path.name) or path.is_symlink() or not path.is_file():
        raise ValueError("Invalid staging file")
    try:
        if installerActive(client):
            raise RuntimeError("Finish the open installer on the phone first.")
        request(client, "put", 90 + path.stat().st_size / 20000, local=str(path), remote=remote)
        if done.is_set():
            return
        since = request(client, "events", since=0)["last"]
        process = agent(client, "run", [OPENER], raw=remote)
        end = time.monotonic() + 15
        while not done.is_set():
            events = request(client, "events", since=since, wait=0.5, kinds=["agent.exit"])
            since = events["last"]
            exitEvent = next(
                (
                    processEvent
                    for processEvent in events["events"]
                    if processEvent.get("pid") == process["pid"]
                ),
                None,
            )
            if exitEvent:
                if exitEvent.get("reason") != 0:
                    raise RuntimeError(
                        "Symbian could not open this package (error %s)." % exitEvent.get("reason")
                    )
                break
            if time.monotonic() >= end:
                raise RuntimeError("The phone did not confirm opening the file.")
        if done.is_set():
            return
        notify("message", "Package sent. Review the installer prompts on the phone.")
        # Keep the file available until the installer has actually closed.
        for _ in range(24):
            if done.wait(0.35):
                return
            if installerActive(client):
                while not done.wait(1):
                    if not installerActive(client):
                        agent(client, "rm", [remote])
                        notify("message", "Installer closed.")
                        return
                return
        notify("message", "Sent to E:\\Install. Check the phone for a prompt or an error.")
    finally:
        path.unlink(missing_ok=True)


def service(client, side, queue, done, log, *, bluetooth808=False, opener=True):
    prepared = False
    previous = False
    awake = False
    retry = 0
    while not done.is_set():
        try:
            state = request(client, "status", 3)
            connected = bool(state.get("agent") and state.get("power") == "on")
            # Belle can stay in "booting" during setup even with an active
            # screen. Its Bluetooth confirmation temporarily overrides keyguard
            # but the Received dialog does not. Reset inactivity only, so the
            # physical lock switch still works. This expires with the session.
            if not connected:
                awake = False
                retry = 0
            elif bluetooth808 and not awake and time.monotonic() >= retry:
                try:
                    agent(client, "keepawake", ["on"], timeout=4)
                    awake = True
                except (OSError, RuntimeError, ValueError, KeyError) as errorDetails:
                    print("808 inactivity timer:", errorDetails, file=log, flush=True)
                    retry = time.monotonic() + 5
            ready = opener and connected and state.get("state") == "idle"
            if ready and not previous:
                # The agent starts before the GUI and application services.
                groups = agent(client, "wg")["items"]
                ready = bool(groups)
                if ready and not prepared:
                    request(
                        client,
                        "put",
                        30,
                        local=str(Path("build/n95apps/ifzopen.exe").resolve()),
                        remote=OPENER,
                    )
                    prepared = True
            if previous != ready:
                notify("ready", ready)
                previous = ready
            if not ready:
                done.wait(1)
                continue
            try:
                token = queue.get(timeout=1)
            except TimeoutError:
                continue
            except Empty:
                continue
            if not TOKEN.fullmatch(token):
                continue
            notify("ready", False)
            previous = False
            try:
                install(client, side / token, done)
            except (OSError, RuntimeError, ValueError, KeyError) as errorDetails:
                print("Package error:", errorDetails, file=log, flush=True)
                if not done.is_set():
                    notify("error", str(errorDetails)[:280])
        except (OSError, RuntimeError, ValueError, KeyError) as errorDetails:
            if previous:
                notify("ready", False)
                previous = False
            if done.wait(2):
                break
            print("Installer connection:", errorDetails, file=log, flush=True)
