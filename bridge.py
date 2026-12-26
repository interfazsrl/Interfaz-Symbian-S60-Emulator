"""Runs inside the dedicated Debian build machine from the Qembian tree.
Frame stream and key events travel over an authenticated local SSH channel.
"""

import hashlib
import json
import os
import queue
import re
import struct
import subprocess
import sys
import tempfile
import threading
import time
import zlib
from pathlib import Path

HERE = Path.cwd()
sys.path[:0] = [str(HERE / "tools/sydb"), str(HERE / "tools"), str(HERE / "eka1/tools")]
args = sys.argv[1:]
sys.argv = ["studio"]
mode, model, name = args[:3]
if not re.fullmatch("[a-z0-9._@-]+", model) or not re.fullmatch("s[a-z0-9]+", name):
    raise ValueError("profile")
old = {
    "ngage": ("nem4", "nem440.3c1", "nem440.326"),
    "ngageqd": ("rh29", "RH2941.0C1", "RH2941.026"),
    "nokia6600": ("nhl10", "NHL105530.C1", "NHL105530.26"),
    "nokian70": ("rm84", "RM84_51003301.C0", "RM84_51003301.V05"),
}
old["nokia6630"] = ("rm1", "RM1_6.050340_B4.C0R", "RM1_6.050340.v27")
old.update(
    {
        "nokia3650": ("nhl8", "NHL83041.7C1", "NHL83041.726"),
        "nokia7650": ("nhl2", "NHL23250.6C1", "NHL23250.677"),
    }
)
side = HERE / "build/instances" / name
inbox = Path.home() / "incoming" / name
log = (Path.home() / (name + ".log")).open("a")
debugToolArguments = ["python3", "tools/sydb/sydb.py", "--instance", name]
sess = ["python3", "eka1/tools/ngage_sess.py", "-s", "phone-" + name]


def run(*arguments, check=True):
    print(time.asctime(), *arguments, file=log, flush=True)
    if mode == "build" and check and arguments[:3] == ("python3", "tools/device.py", "build"):
        from studio_modern import runFirmwareBuild

        return runFirmwareBuild(arguments, log, HERE)
    return subprocess.run(
        arguments, stdout=log, stderr=subprocess.STDOUT, check=check, stdin=subprocess.DEVNULL
    )


def build():
    from studio_product import productCode

    files = json.loads(args[3])
    if len(args) > 4:
        product = args[4]
    else:
        product = None
    if product is not None and productCode(product) != product:
        raise ValueError("Invalid phone product code.")
    if model in old:
        from studio_variants_legacy import buildLegacy

        buildLegacy(model, name, inbox, [files["core"], files["ppm"]], run)
        return
    if model.partition("@")[0] == "nokia-n73-rm132":
        run("python3", "arm926.py")
    if "@" in model:
        base, profile = model.split("@", 1)
        if base == "nokia-3250-rm38":
            run("python3", "build3250.py", profile, inbox, *args[3:])
            return
        if base == "nokia-n93-rm55":
            run("python3", "build93.py", profile, inbox, *args[3:])
            return
        from studio_modern import buildModern

        buildModern(base, profile, inbox, files, run, product)
        return
    run("python3", "tools/fw/store.py", "import", inbox)
    run("python3", "tools/fw/inventory.py", "--device", model, "--fw-dir", inbox, "--no-abi")
    run("python3", "tools/device.py", "build", model, "--kernel")


def new():
    if not (side / "instance.toml").exists():
        run("python3", "tools/instance.py", "create", name, model)


def phoneClient():
    # sydb selects a primary phone at import time unless given an instance.
    # Keep the choice local to sydb. instance.profile separately applies
    # overrides (including a staged change from Custom back to Default).
    saved = sys.argv
    sys.argv = ["studio", "--instance", name]
    try:
        import sydb
    finally:
        sys.argv = saved
        os.environ.pop("SYBORG_INSTANCE", None)
        os.environ.pop("SYBORG_DEVICE", None)
    return sydb.Client(str(side))


def packages():
    if model in old:
        import ngage_sess as phoneSession

        from studio_card import cardSpec

        try:
            status = phoneSession.call("phone-" + name, {"op": "status"}, 2)
        except (ConnectionRefusedError, FileNotFoundError):
            status = {}
        if status.get("state") not in (None, "exited"):
            raise ValueError("Stop the virtual phone before copying files.")
        drive = cardSpec(model, name, external)
    else:
        from studio_storage import selectVolumes

        if not (side / "instance.toml").exists():
            raise ValueError("Start this phone once to initialize drive E.")
        if phoneClient().alive():
            raise ValueError("Stop the virtual phone before copying files.")
        selectVolumes(side, model, internal, external, externalOnly=True)
        drive = side / "drives/nvmemory2.img"
        if not drive.is_file():
            raise ValueError("Start this phone once to initialize drive E.")
    if mode == "list":
        from studio_files import execute

        result = {}
        result["entries"] = execute(
            drive, "list", json.loads(sys.stdin.readline()), [], HERE, stats=result
        )
        print(json.dumps(result, ensure_ascii=True))
        return
    if mode == "files":
        from studio_card_ops import manage

        token = args[6]
        if not re.fullmatch("[a-f0-9]{32}", token):
            raise ValueError("Invalid transfer ID.")
        staging = Path.home() / ("card-" + token)
        if staging.is_symlink():
            raise ValueError("Invalid transfer directory.")
        try:
            request = json.loads((staging / "request.json").read_text(encoding="utf-8"))
            result = manage(drive, request, staging)
            print(json.dumps(result, ensure_ascii=True))
        except (ValueError, OSError, subprocess.SubprocessError) as errorDetail:
            print(json.dumps({"error": str(errorDetail)}))
        return
    folder = Path.home() / "packages" / name
    run("mdir", "-i", drive, "::/")
    target, allowed = {
        "photo": ("::/Images", (".jpg", ".jpeg")),
        "package": ("::/Install", (".sis", ".sisx", ".jar", ".jad")),
    }[mode]
    run("mmd", "-i", drive, target, check=False)
    for packageFile in folder.iterdir():
        if not (packageFile.is_file() and packageFile.suffix.lower() in allowed):
            raise ValueError("Unexpected file type.")
        dest = target + "/" + packageFile.name
        if run("mdir", "-i", drive, dest, check=False).returncode == 0:
            raise FileExistsError("This file is already on the card. Choose a different name.")
        run("mcopy", "-i", drive, packageFile, dest)
        run("mdir", "-i", drive, dest)
        packageFile.unlink()


def stop():
    if model in old:
        run(*sess, "stop", check=False)
    elif (side / "instance.toml").is_file():
        run(*debugToolArguments, "stop", check=False)


if mode == "build":
    import fcntl

    # Modem and import builds share the SDK, staging directories and composer log.
    with (HERE / "build/.studio-modem.lock").open("a") as buildLock:
        fcntl.flock(buildLock, fcntl.LOCK_EX)
        build()
    sys.exit()
if len(args) >= 6:
    internal, external = (int(args[4]), int(args[5]))
else:
    internal, external = (0, 0)
if mode in ("photo", "package", "files", "list"):
    packages()
    sys.exit()
if mode == "stop":
    stop()
    sys.exit()
if mode != "run":
    raise SystemExit(2)
# Only an interactive session needs Qt and the guest audio stack. Importing
# these earlier would make offline file transfers depend on a working display.
from PyQt6 import QtCore, QtGui
from PyQt6.QtCore import QTimer

app = QtCore.QCoreApplication([])
from studio_audio import PhoneSound

import studio_graphics
import studio_gravity

done = threading.Event()
installs = queue.SimpleQueue()
installer = None
prev = None
scratch = None
sensor = None
camera93 = None
hinge = None
resourceOptions = studio_graphics.settings(os.environ.pop("IFZ_RESOURCES", "{}"))
monitor = liveGraphics = gravity = None
n95Landscape = None
sound = PhoneSound()


def cameraRequest():
    """Report a live native viewfinder, independently of any PC frames."""
    if done.is_set():
        return
    if camera93:
        if not camera93.requesting():
            return
    elif sensor:
        try:
            (Path(sensor.name) / "request").unlink()
        except FileNotFoundError:
            return
    else:
        return
    print('STUDIO ["viewfinder",true]', file=sys.stderr, flush=True)


def publishSensor(data):
    """Decode only 640x480 JPEGs and atomically replace the single RAM frame."""
    if camera93:
        written = camera93.publish(data)
        return bool(data and written)
    import base64

    target = Path(sensor.name) / "sensor.rgb"
    receipt = target.with_name("received")
    if not data:
        target.unlink(missing_ok=True)
        receipt.unlink(missing_ok=True)
        return
    if not isinstance(data, str) or len(data) > 1048576:
        return
    stream = QtCore.QBuffer()
    stream.setData(base64.b64decode(data, validate=True))
    stream.open(QtCore.QIODevice.OpenModeFlag.ReadOnly)
    reader = QtGui.QImageReader(stream, b"jpeg")
    if reader.size() != QtCore.QSize(640, 480):
        return
    image = reader.read().convertToFormat(QtGui.QImage.Format.Format_RGB888)
    if image.isNull() or image.sizeInBytes() != 640 * 480 * 3:
        return
    temp = target.with_suffix(".next")
    temp.write_bytes(memoryview(image.constBits().asarray(image.sizeInBytes())))
    temp.replace(target)
    if receipt.exists():
        receipt.unlink(missing_ok=True)
        return True


class Refresh(QtCore.QObject):
    # Input arrives on another thread. Only the Qt thread may retime a QTimer.
    wake = QtCore.pyqtSignal()
    limit = QtCore.pyqtSignal(int)

    def __init__(self, timer):
        super().__init__()
        self.timer = timer
        self.wake.connect(self.active)
        self.limit.connect(self.setLimit)
        timer.setTimerType(QtCore.Qt.TimerType.PreciseTimer)
        timer.timeout.connect(self.check)
        self.setLimit(0)

    @QtCore.pyqtSlot(int)
    def setLimit(self, fps):
        self.activeMs, self.idleMs = studio_graphics.intervals(model in old, fps)
        self.active()

    @QtCore.pyqtSlot()
    def active(self):
        self.until = time.monotonic() + 1.2
        if self.timer.interval() != self.activeMs or not self.timer.isActive():
            self.timer.start(self.activeMs)

    def check(self):
        if self.timer.interval() != self.idleMs and time.monotonic() > self.until:
            self.timer.start(self.idleMs)


def frame(imageData):
    global prev, n95Landscape
    if imageData.isNull() or done.is_set():
        return
    if gravity and gravity.n95 and framebuffer.regs and len(framebuffer.regs) > 4:
        turned = (framebuffer.regs[4] & 3) == 3
        if turned != n95Landscape:
            n95Landscape = turned
            gravity.landscape = turned
            notify("n95-landscape", turned)
    imageData = imageData.convertToFormat(QtGui.QImage.Format.Format_RGB32)
    raw = memoryview(imageData.constBits().asarray(imageData.sizeInBytes()))
    stamp = (imageData.width(), imageData.height(), zlib.crc32(raw))
    if stamp == prev:
        return
    prev = stamp
    refresh.active()
    data = zlib.compress(raw, 1)
    sys.stdout.buffer.write(
        struct.pack("!HHI", imageData.width(), imageData.height(), len(data)) + data
    )
    sys.stdout.buffer.flush()


def resourceCommand(operation, value):
    if operation == "resources-config":
        if not isinstance(value, dict):
            return
        if "fps" in value:
            refresh.limit.emit(studio_graphics.frameLimit(value["fps"]))
        if liveGraphics:
            liveGraphics.configure(value)
        if gravity:
            gravity.configure(value)
    if monitor:
        try:
            monitor.handle(operation, value)
        except Exception as errorDetails:
            print("Resource command failed:", errorDetails, file=log, flush=True)
            notify("resource-message", "Could not update phone resources.")


def inputLoop():
    nextAck = 0
    if model not in old:
        from studio_touch import Digitiser

        digitiser = Digitiser(model)
    try:
        for line in sys.stdin:
            arguments = json.loads(line)
            if arguments[0] == "quit":
                break
            if arguments[0] == "debug" and len(arguments) == 2:
                debug.handle(arguments[1])
                continue
            if debug.paused and arguments[0] in ("key", "ptr"):
                continue
            if arguments[0] == "gravity-view" and len(arguments) == 2:
                if gravity:
                    gravity.turn(arguments[1])
                continue
            if (
                arguments[0] == "gravity-preview"
                and len(arguments) == 2
                and isinstance(arguments[1], dict)
            ):
                if gravity:
                    gravity.configure(arguments[1])
                continue
            if (
                arguments[0]
                in ("resources-config", "resources-watch", "resources-processes", "resources-kill")
                and len(arguments) == 2
            ):
                resourceCommand(*arguments)
                continue
            if arguments[0] == "bt-results" and controller and len(arguments) == 4:
                controller.loop.call_soon_threadsafe(
                    controller.radio.windowsResults, *arguments[1:]
                )
                continue
            if arguments[0] == "bt-send" and controller:
                controller.stage(arguments[1], arguments[2])
                continue
            if arguments[0] == "camera" and (sensor or camera93):
                try:
                    if publishSensor(arguments[1]) and time.monotonic() >= nextAck:
                        print('STUDIO ["sensor",true]', file=sys.stderr, flush=True)
                        nextAck = time.monotonic() + 0.5
                except (ValueError, OSError) as errorDetails:
                    print("Camera frame failed:", errorDetails, file=log, flush=True)
                    print('STUDIO ["camera",false]', file=sys.stderr, flush=True)
                continue
            if arguments[0] in ("key", "ptr", "install"):
                refresh.wake.emit()
            if arguments[0] == "install" and installer:
                installs.put(arguments[1])
            if arguments[0] == "key":
                code, down = arguments[1:]
                if model in old:
                    with qmpLock:
                        qmp.cmd(
                            "input-send-event",
                            events=[
                                {
                                    "type": "key",
                                    "data": {"down": down, "key": {"type": "qcode", "data": code}},
                                }
                            ],
                        )
                elif hinge:
                    hinge.key(code, down)
                else:
                    phoneClientConnection.call({"op": "keyev", "keys": [code], "down": down}, 4)
                if gravity and not down:
                    gravity.keyReleased(code)
            if arguments[0] == "ptr" and model not in old:
                positionX, positionY, down = arguments[1:]
                touchEvents = digitiser.events(positionX, positionY, down, framebuffer.regs)
                phoneClientConnection.call(
                    {"op": "qmp", "cmd": "input-send-event", "args": {"events": touchEvents}}, 5
                )
    finally:
        debug.handle("close")
        done.set()


started = False
network = None
online = "--internet" in args[6:]
controller = btDevice = None


def notify(event, value):
    # Keep each asynchronous notification and its newline in a single write.
    sys.stderr.write("STUDIO " + json.dumps([event, value]) + "\n")
    sys.stderr.flush()


def startMonitor():
    # Resource queries use a separate client and must never prevent startup.
    try:
        from studio_resources import ResourceMonitor

        if model in old:
            client = None

            def status():
                return phoneSession.call("phone-" + name, {"op": "status"}, 2)
        else:
            client = phoneClient()

            def status():
                return client.call({"op": "status"}, 2)

        worker = ResourceMonitor(name, done, notify, status, client=client)
        worker.start()
        return worker
    except Exception as errorDetails:
        print("Resource monitor unavailable:", errorDetails, file=log, flush=True)
        notify("resource-message", "Could not start the resource monitor.")
        return None


try:
    if "--bluetooth" in args[6:]:
        from studio_bluetooth import create

        controller = create(name, notify, log)
    if model in old:
        from studio_card import cardOptions

        card = cardOptions(model, name, external)
        if card:
            os.environ["IFZ_MMC"] = "1"
        if controller:
            from legacy_bluetooth import attachBluetooth

            attachBluetooth(model, controller.port)
        if model == "nokian70" or (online and model == "nokia6630"):
            # Both OMAP boards need deferred modem retries during packet data.
            target = HERE / "build/qemu-ngage/build/qemu-studio-n70"
            version = target.with_suffix(".version")
            builder = HERE / "studio-guest/build_n70.py"
            stamp = hashlib.sha256(builder.read_bytes()).hexdigest()
            if not target.is_file() or not version.is_file() or version.read_text() != stamp:
                run("python3", builder)
                if not target.is_file():
                    raise RuntimeError("Missing N70 engine")
                version.write_text(stamp)
            os.environ["NGAGE_QEMU"] = str(target)
        if model in ("nokia3650", "nokia7650", "nokia6600", "nokia6630", "nokian70"):
            try:
                from camera_engine import cameraEngine

                base = os.environ.get("NGAGE_QEMU", HERE / "build/qemu-ngage/build/qemu-system-arm")
                # The online engine combines modem, camera and supported tones in one build.
                if online:
                    binary = str(base)
                else:
                    binary = cameraEngine(base, tones=model not in ("nokia6630", "nokian70"))
                sensor = tempfile.TemporaryDirectory(prefix="studio-camera-", dir="/dev/shm")
                os.environ["IFZ_CAMERA_FRAME"] = str(Path(sensor.name) / "sensor.rgb")
                os.environ["IFZ_CAMERA_REQUEST"] = str(Path(sensor.name) / "request")
                os.environ["IFZ_CAMERA_RECEIPT"] = str(Path(sensor.name) / "received")
                os.environ["NGAGE_QEMU"] = binary
            except (OSError, ValueError, RuntimeError, ImportError) as errorDetails:
                print("Live camera unavailable:", errorDetails, file=log, flush=True)
        if model not in ("nokia6630", "nokian70"):
            try:
                from legacy_sound import connectTones

                connectTones(sound, HERE, model, online)
            except (OSError, ValueError, RuntimeError, ImportError) as errorDetails:
                print("Phone tones unavailable:", errorDetails, file=log, flush=True)
        if online:
            from legacy_network import LegacyNetwork

            network = LegacyNetwork(HERE, model)
        if controller and model in ("nokian70", "nokia6630"):
            from legacy_bluetooth import omapTransport

            btDevice = omapTransport(HERE, controller.port, controller.address)
        import ngage_sess as phoneSession

        flash = HERE / "build/ngage/phones" / (name + ".flash")
        flash.parent.mkdir(parents=True, exist_ok=True)
        if model == "nokian70":
            options = []
        else:
            options = ["--debug", "guest_errors", "--catch", ""]
        if network:
            options.extend(network.options)
        if sound.temp is not None:
            from legacy_sound import audioOptions

            options = audioOptions(HERE, model, sound, options)
        from studio_variants_legacy import legacyOptions

        if card and "NGAGE_QEMU" not in os.environ:
            # A failed optional audio/camera build must not leave the original
            # controller handling writes to a persistent card.
            from camera_engine import cameraEngine

            base = HERE / "build/qemu-ngage/build/qemu-system-arm"
            os.environ["NGAGE_QEMU"] = cameraEngine(base, camera=False)
        run(
            *sess,
            "start",
            "--model",
            model,
            "--flash",
            flash,
            *options,
            *legacyOptions(model, name),
            *card,
        )
        started = True
        if network:
            print("STUDIO " + json.dumps(["network", network.port]), file=sys.stderr, flush=True)
        # A legacy QEMU session accepts just one QMP client at a time.
        # Serialize input and video, including each command's matching reply.
        qmp = phoneSession.Qmp("phone-" + name)
        qmp.s.settimeout(8)
        qmpLock = threading.Lock()
        # QMP writes a whole PPM per capture. Keep it on tmpfs, off the virtual disk.
        scratch = tempfile.TemporaryDirectory(prefix="studio-lcd-", dir="/dev/shm")
        ppm = str(Path(scratch.name) / "lcd.ppm")

        def read():
            try:
                if not qmpLock.acquire(blocking=False):
                    return
                try:
                    result = qmp.cmd("screendump", filename=ppm)
                finally:
                    qmpLock.release()
                if "error" not in result:
                    frame(QtGui.QImage(ppm))
            except (OSError, ValueError):
                done.set()

        timer = QTimer()
        timer.timeout.connect(read)
        refresh = Refresh(timer)

        def live():
            try:
                status = phoneSession.call("phone-" + name, {"op": "status"}, 2)
                return status.get("state") in ("running", "starting")
            except (OSError, ValueError):
                return False
    else:
        new()
        phoneClientConnection = phoneClient()
        from phone import ShmFb
        from studio_icons import iconRom

        import studio_live

        if phoneClientConnection.alive():
            raise RuntimeError("This phone is already open.")
        import studio_net

        import studio_memory

        studio_net.restoreProfile(side)
        if len(args) > 3:
            requestedMemory = int(args[3])
        else:
            requestedMemory = 0
        allocated = studio_memory.configure(name, model, requestedMemory)
        if model.partition("@")[0] in ("nokia-e71-rm346", "nokia-e72-rm530"):
            import keyboard_e72

            keyboard_e72.configure(model)
        import studio_storage

        fresh = studio_storage.selectVolumes(side, model, internal, external)
        sdk = Path(os.environ.get("S60SDK", Path.home() / "work/S60_3rd_FP1/Epoc32"))
        rom = None
        if online:
            import access_point

            studio_live.notify("message", "Preparing virtual SIM and Internet access point...")
            rom = access_point.accessRom(name, model, run)
        elif model.partition("@")[0] == "nokia-3250-rm38":
            # Existing imports also need the corrected rotated LCD stride.
            import access_point

            try:
                rom = access_point.accessRom(name, model, run)
            except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as errorDetails:
                print("Display update unavailable:", errorDetails, file=log, flush=True)
                studio_live.notify("message", "Could not update the 3250 landscape display driver.")
        if not rom:
            rom = iconRom(name, model, run)
        if not rom:
            from studio_startup import startupRom

            rom = startupRom(name, model)
        cameraType = None
        from rom_camera93 import CAMERA_BOARDS

        if model.partition("@")[0] in CAMERA_BOARDS:
            try:
                from camera93_sensor import Camera93Sensor
                from rom_camera93 import buildProvider, cameraRom

                provider = buildProvider(sdk, run, model)
                rom = cameraRom(name, model, dll=provider, baseRom=rom)
                cameraType = Camera93Sensor
            except (
                OSError,
                ValueError,
                RuntimeError,
                ImportError,
                subprocess.SubprocessError,
                struct.error,
            ) as errorDetails:
                print("Camera unavailable:", errorDetails, file=log, flush=True)
                studio_live.notify(
                    "message",
                    "Live camera unavailable. Check the engine installation and firmware.",
                )
        startCommand = debugToolArguments
        if controller:
            studio_live.notify("message", "Preparing the Bluetooth controller...")
            if model.partition("@")[0] == "nokia-808-rm807":
                from bluetooth_808 import bluetoothRom, startArgs

                rom = bluetoothRom(name, model, run, baseRom=rom)
                startCommand = startArgs(debugToolArguments, controller.port, controller.address)
            else:
                from bluetooth_eka2 import BluetoothTransport, bluetoothRom

                rom = bluetoothRom(name, model, rom, run)
        if rom:
            graphicsRom = ["--rom", str(rom)]
        else:
            graphicsRom = []
        agentFlags, opener = studio_live.prepare(side, model, run, log, fresh=fresh)
        bluetooth808 = controller is not None and model.partition("@")[0] == "nokia-808-rm807"
        if agentFlags is not None and (opener or bluetooth808):
            installer = threading.Thread(
                target=studio_live.service,
                args=(phoneClientConnection, side, installs, done, log),
                kwargs={"bluetooth_808": bluetooth808, "opener": opener},
                daemon=True,
            )
        graphics = studio_graphics.renderer(model, resourceOptions.get("graphics"))
        if model.partition("@")[0] == "nokia-808-rm807":
            import mesa_runtime

            startCommand = mesa_runtime.startCommand(startCommand)
        from contextlib import nullcontext

        if online:
            networkContext = studio_net.virtualSim(name, model)
        else:
            networkContext = nullcontext()
        with networkContext as port:
            run(
                *startCommand,
                "start",
                "--no-wait",
                "--audio",
                sound.driver,
                "--gl",
                graphics,
                *graphicsRom,
                *(agentFlags or []),
            )
            started = True
        if online:
            studio_live.notify("network", port)
            if agentFlags is not None:
                threading.Thread(
                    target=access_point.service,
                    args=(phoneClientConnection, side, model, done, log, run),
                    daemon=True,
                ).start()
            else:
                studio_live.notify("message", "Add a packet data access point with APN internet.")
        ram = phoneClientConnection.call({"op": "status"}, 10).get("ram")
        if not ram:
            raise ValueError("No framebuffer")
        deadline = time.monotonic() + 5
        while not Path(ram).is_file() or os.stat(ram).st_size != allocated * 1024 * 1024:
            if time.monotonic() > deadline:
                raise RuntimeError(
                    "The engine could not allocate the selected phone RAM. Try Default."
                )
            time.sleep(0.025)
        studio_live.notify("storage", studio_storage.defaults(side, internal, external))
        if controller and model.partition("@")[0] != "nokia-808-rm807":
            btDevice = BluetoothTransport(ram, controller.packet)
            controller.receive = btDevice.receive
        framebuffer = ShmFb(phoneClientConnection, ram)
        framebuffer.frame.connect(frame)
        refresh = Refresh(framebuffer.timer)
        if cameraType:
            try:
                camera93 = cameraType(ram)
            except (OSError, ValueError, RuntimeError, AttributeError) as errorDetails:
                print("Camera connection failed:", errorDetails, file=log, flush=True)
        if model.partition("@")[0] == "nokia-n93-rm55":
            from hinge93 import Hinge

            hinge = Hinge(phoneClientConnection)
            threading.Thread(
                target=hinge.monitor, args=(side / "serial.log", done), daemon=True
            ).start()

        def live():
            return phoneClientConnection.alive()

    sound.start()
    if sensor or camera93:
        print('STUDIO ["camera",true]', file=sys.stderr, flush=True)
        requests = QTimer()
        requests.timeout.connect(cameraRequest)
        requests.start(350)
    if installer:
        installer.start()
    if model.partition("@")[0] == studio_graphics.PUREVIEW:
        try:
            liveGraphics = studio_graphics.LiveGraphics(phoneClientConnection, done, notify)
            liveGraphics.start()
        except (OSError, RuntimeError) as errorDetails:
            liveGraphics = None
            print("Live graphics unavailable:", errorDetails, file=log, flush=True)
            notify("resource-message", "Could not start live graphics controls.")
    if model.partition("@")[0] in studio_gravity.MODELS:
        gravity = studio_gravity.Gravity(phoneClientConnection, model, done, notify)
        gravity.start()
    from studio_debug import DebugPort

    def debugCommand(commandArguments, params):
        if model in old:
            with qmpLock:
                reply = qmp.cmd(commandArguments, **params)
            if isinstance(reply, dict) and "error" in reply:
                raise RuntimeError("QMP error")
            if isinstance(reply, dict):
                return reply.get("return", reply)
            else:
                return reply
        reply = phoneClientConnection.call(
            {"op": "qmp", "cmd": commandArguments, "args": params}, 4
        )
        if not reply.get("ok"):
            raise RuntimeError("QMP error")
        return reply.get("return")

    if model in old:
        debugDirectory = HERE / "build/ngage" / ("sess-phone-" + name)
    else:
        debugDirectory = side
    debug = DebugPort(
        debugDirectory,
        done,
        notify,
        debugCommand,
    )
    monitor = startMonitor()
    resourceCommand("resources-config", resourceOptions)
    inputThread = threading.Thread(target=inputLoop, daemon=True)
    inputThread.start()
    guard = QTimer()

    def quitWhenFinished():
        if done.is_set():
            return app.quit()
        else:
            return None

    guard.timeout.connect(quitWhenFinished)
    guard.start(100)
    watch = QTimer()

    def quitWhenDisconnected():
        if not live():
            return app.quit()
        else:
            return None

    watch.timeout.connect(quitWhenDisconnected)
    watch.start(3000)
    app.exec()
finally:
    done.set()
    if liveGraphics:
        liveGraphics.changed.set()
    if gravity:
        gravity.changed.set()
    if scratch:
        scratch.cleanup()
    if sensor:
        sensor.cleanup()
    if camera93:
        camera93.cleanup()
    if network:
        network.close()
    try:
        if btDevice:
            if model in old:
                btDevice.close()
            else:
                btDevice.cleanup()
    finally:
        try:
            if controller:
                controller.close()
        finally:
            if started:
                stop()
    sound.close()
    if installer and installer.is_alive():
        installer.join(2)
    if installer:
        for path in side.glob("ifz_*.sis*"):
            if studio_live.TOKEN.fullmatch(path.name):
                path.unlink(missing_ok=True)
