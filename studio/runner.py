import json
import logging
import queue
import re
import secrets
import shlex
import socket
import stat
import struct
import threading
import time
import zlib
from base64 import b64encode
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path

import paramiko
from PySide6.QtCore import QBuffer, QIODevice, Qt, QThread, Signal
from PySide6.QtGui import QImage

import machine
from guest.rom_camera93 import CAMERA_BOARDS

from . import __version__, environment, installation, resources
from .audio import PhoneAudio
from .devices import DATA, ROOT
from .memory import phoneMb, storageMb
from .skins import saveJson
from .variants import active, roles, route, variantId

CAMERA_MODELS = (
    frozenset(("nokia3650", "nokia7650", "nokia6600", "nokia6630", "nokian70")) | CAMERA_BOARDS
)


def _sensorJpeg(image):
    """Center crop to the 4:3 sensor. Run outside the GUI thread."""
    scaled = image.scaled(640, 480, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
    frame = scaled.copy((scaled.width() - 640) // 2, (scaled.height() - 480) // 2, 640, 480)
    # Sensor memory is shared with the native still-image capture buffer.
    for quality in (86, 74, 60):
        buffer = QBuffer()
        buffer.open(QIODevice.WriteOnly)
        if frame.save(buffer, "JPEG", quality) and buffer.size() <= 256 * 1024:
            return b64encode(buffer.data()).decode("ascii")
    return ""


_startupLock = threading.Lock()
_warmup = None


def warmEngine(phones, report=None, *, force=False):
    """Run local checks off the GUI thread, sharing the normal startup lock."""
    global _warmup
    if _warmup and _warmup.is_alive():
        return None
    start = machine.ready() and (
        force or any(phone.engine and phone.state.is_file() for phone in phones)
    )
    if not start and report is None:
        return False

    def prepare():
        facts = {}
        errors = {}
        stage = "local"
        try:
            installation.verifyLocal(ROOT, machine.QEMU_DIRECTORY)
            facts.update(environment.hostFacts(ROOT, machine.QEMU_DIRECTORY))
            facts["local"] = "Passed"
            if not start:
                return
            stage = "space"
            with connect() as client:
                facts["space"] = "Passed"
                if report is not None:
                    facts.update(
                        environment.hostFacts(ROOT, machine.QEMU_DIRECTORY, connected=True)
                    )
                    errors = environment.checkAll(client, facts)
        except Exception as error:
            facts[stage] = "Failed"
            errors[stage] = str(error)
            logging.exception("Background engine startup")
        finally:
            if report is not None:
                report(facts, errors)

    _warmup = threading.Thread(target=prepare, name="Engine startup")
    _warmup.start()
    return start


def connect(cancelled=None, *, required=0):
    ssh = _connect(cancelled)
    try:
        machine.engine_disk.verifySpace(ssh, machine.ENGINE_DIRECTORY, required)
    except Exception:
        ssh.close()
        raise
    return ssh


def _connect(cancelled):
    if _warmup and _warmup is not threading.current_thread():
        while _warmup.is_alive():
            if cancelled and cancelled():
                raise InterruptedError()
            _warmup.join(0.1)
    # Most requests are folder changes on an already running device. Open
    # one authenticated connection instead of probing the SSH banner twice.
    try:
        return machine.connect()
    except (socket.error, EOFError, paramiko.SSHException):
        with _startupLock:
            machine.startEngine()
    last = None
    for _ in range(22):
        if cancelled and cancelled():
            raise InterruptedError()
        try:
            return machine.connect()
        except (socket.error, EOFError, paramiko.SSHException) as errorDetails:
            last = errorDetails
            time.sleep(1)
    raise RuntimeError("Cannot connect to the local engine. " + str(last))


def publishHelper(sftp, source, remote):
    # An open card browser and a starting virtual phone can share helpers.
    # Commit the whole script atomically so concurrent readers never see an
    # empty or partly uploaded module.
    temp = remote + "." + secrets.token_hex(10) + ".tmp"
    try:
        if source.name == "ESTARTCOMP.TXT":
            # Source archives can contain LF. EStart expects CRLF and the
            # ROM composer embeds the uploaded drive map byte for byte.
            data = source.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
            sftp.putfo(BytesIO(data), temp, file_size=len(data))
        else:
            sftp.put(str(source), temp)
        sftp.posix_rename(temp, remote)
    except Exception:
        try:
            sftp.remove(temp)
        except OSError:
            pass
        raise


def poweroff():
    if _warmup and _warmup.is_alive():

        def afterStart():
            _warmup.join()
            poweroff()

        threading.Thread(target=afterStart, name="Engine shutdown").start()
        return
    try:
        with machine.connect() as sshClient:
            _, out, _ = sshClient.exec_command("sudo /usr/bin/systemctl poweroff", timeout=6)
            out.read()
    except Exception:
        logging.exception("Shutdown")


class Runner(QThread):
    engineChecked = Signal(dict, dict)
    debugLines = Signal(list)
    debugPaused = Signal(bool)
    debugPanic = Signal()
    recordInput = Signal(tuple)
    activity = Signal(str, str)
    resourceSample = Signal(dict)
    resourceMessage = Signal(str)
    n95Landscape = Signal(bool)
    btState = Signal(int)
    btFile = Signal(str, bytes)
    btMessage = Signal(str)
    cameraReady = Signal(bool)
    cameraReceipt = Signal()
    viewfinder = Signal()
    frame = Signal(QImage)
    message = Signal(str)
    failed = Signal(str)
    success = Signal(str)
    installReady = Signal(bool)
    installError = Signal(str)

    def __init__(self, model, action="run", pairs=None):
        super().__init__()
        self.model = model
        self.action = action
        self.pairs = pairs or []
        self.environmentChecks = []
        self.componentHashes = []
        if action == "build":
            self.version, self.variant = (model.version, "")
        else:
            self.version, self.variant = active(model)
        self.engine, self.instance = route(model, self.version, self.variant)
        self.storage = storageMb(model)
        if action == "run":
            self.memory = phoneMb(model)
        else:
            self.memory = 0
        self.pending = queue.SimpleQueue()
        self.watchers = {}
        self.wake = threading.Event()
        self.stopping = False
        self.cameraAvailable = False
        if action == "run":
            self.audio = PhoneAudio(self)
        else:
            self.audio = None
        if action == "run":
            self.controls = resources.load(model)
        else:
            self.controls = None
        self.pose = 0
        if self.audio:
            self.audio.configure(self.controls["volume"], self.controls["buffer_ms"])
        self.online = False
        self.operator = None
        self.bluetooth = False
        self.btScan = 0
        self._inquiryLock = threading.Lock()
        self._inquiryToken = None
        self.gateway = None
        self._cameraLock = threading.Lock()
        self._sensor = None
        self.available = False
        self.diagnostic = b""

    def setPose(self, angle):
        if (
            self.action == "run"
            and not self.stopping
            and resources.hasAccelerometer(self.model)
            and self.pose != angle
        ):
            self.pose = angle
            self.send("gravity-view", angle)

    def applyResources(self, settings):
        if self.stopping or self.action != "run":
            return
        current = resources.normalize(self.model, settings)
        self.audio.configure(current["volume"], current["buffer_ms"])
        if resources.runtime(current) != resources.runtime(self.controls):
            self.send("resources-config", resources.runtime(current))
        self.controls = current

    def cameraFrame(self, image):
        with self._cameraLock:
            if not self.cameraAvailable or self.stopping:
                return False
            if image is None:
                self._sensor = None
                self.send("camera", "")
            elif image.isNull():
                return False
            else:
                self._sensor = QImage(image)
                self.wake.set()
        return True

    def _cameraUpdate(self, channel):
        with self._cameraLock:
            image, self._sensor = self._sensor, None
        if image is not None and not self.stopping and self.cameraAvailable:
            payload = _sensorJpeg(image)
            channel.sendall((json.dumps(["camera", payload]) + "\n").encode())

    def install(self, path):
        if self.stopping or not self.available or self.action != "run" or self.model.legacy:
            return False
        path = Path(path)
        if path.suffix.lower() not in (".sis", ".sisx") or not path.is_file():
            raise ValueError("Choose an existing SIS or SISX file.")
        if not 0 < path.stat().st_size <= 268435456:
            raise ValueError("Choose a non-empty package up to 256 MB.")
        self.available = False
        self.installReady.emit(False)
        self.send("stage", path)
        return True

    def stage(self, ssh, path):
        name = "ifz_" + secrets.token_hex(10) + path.suffix.lower()
        remote = "engine/build/instances/" + self.instance + "/" + name
        with ssh.open_sftp() as fileTransfer:

            def progress(sent, total):
                if self.stopping:
                    raise InterruptedError("Phone stopped.")

            try:
                fileTransfer.get_channel().settimeout(30)
                fileTransfer.put(str(path), remote, callback=progress)
            except Exception:
                try:
                    fileTransfer.remove(remote)
                except OSError:
                    pass
                raise
        return name

    def btExchange(self, ssh, upload=None, download=None):
        root = "engine/build/studio-bt/" + self.instance + "-files/"
        try:
            with ssh.open_sftp() as fileTransfer:
                fileTransfer.get_channel().settimeout(30)
                if upload:
                    token = "tx-" + secrets.token_hex(12)
                    path = Path(upload)
                    if not path.is_file() or path.stat().st_size > 16 * 1024 * 1024:
                        raise ValueError("Choose a file up to 16 MB.")
                    fileTransfer.put(str(path), root + token)
                    if not self.stopping:
                        self.send("bt-send", token, path.name)
                else:
                    token, name, size = download
                    with fileTransfer.open(root + token, "rb") as sourceFile:
                        data = sourceFile.read(size + 1)
                    fileTransfer.remove(root + token)
                    if len(data) != size:
                        raise ValueError("Incomplete Bluetooth file.")
                    if not self.stopping:
                        self.btFile.emit(name, data)
        except (ValueError, OSError, EOFError, paramiko.SSHException) as errorDetails:
            if not self.stopping:
                self.btMessage.emit("Bluetooth transfer failed. " + str(errorDetails))

    def btInquiry(self, token):
        # A cancelled search can be restarted before Windows finishes. Reply
        # to the newest request only, without blocking video, sound or input.
        with self._inquiryLock:
            busy = self._inquiryToken is not None
            self._inquiryToken = token
        if not busy:
            threading.Thread(target=self._discover, daemon=True).start()

    def _discover(self):
        from .bt_windows import BluetoothUnavailableError, discoverDevices

        rows = []
        try:
            rows = [
                [address, name, cod, paired]
                for name, address, cod, paired in discoverDevices()[:32]
            ]
            reason = "ok"
        except BluetoothUnavailableError:
            reason = "unavailable"
        except TimeoutError:
            reason = "timeout"
        except Exception:
            reason = "error"
        with self._inquiryLock:
            token, self._inquiryToken = self._inquiryToken, None
        if self.bluetooth and not self.stopping:
            self.send("bt-results", token, rows, reason)
            if reason == "ok":
                if len(rows) != 1:
                    pluralSuffix = "s"
                else:
                    pluralSuffix = ""
                self.activity.emit(
                    "Bluetooth",
                    f"Host scan completed ({len(rows)} device{pluralSuffix})",
                )

    def readNotifications(self, data, ssh=None):
        lines = (self.diagnostic + data).split(b"\n")
        # A Symbian process list can span several SSH reads.
        self.diagnostic = lines.pop()[-65536:]
        for line in lines:
            if not line.startswith(b"STUDIO ") or self.stopping:
                continue
            try:
                event, value = json.loads(line[7:])
            except (TypeError, ValueError):
                continue
            if event == "debug-lines" and isinstance(value, list):
                self.debugLines.emit(
                    [
                        notificationText[:2048]
                        for notificationText in value[:256]
                        if isinstance(notificationText, str)
                    ]
                )
                continue
            if event == "debug-paused" and type(value) is bool:
                self.debugPaused.emit(value)
                continue
            if event == "debug-panic" and value is True:
                self.debugPanic.emit()
                continue
            if event == "resources" and isinstance(value, dict):
                self.resourceSample.emit(value)
                continue
            if (
                event == "n95-landscape"
                and type(value) is bool
                and self.model.boardCode in ("RM-159", "RM-320")
            ):
                self.n95Landscape.emit(value)
                continue
            if event == "resource-message" and isinstance(value, str):
                self.resourceMessage.emit(value[:240])
                self.activity.emit("Resources", value[:240])
                continue
            if (
                event == "storage"
                and isinstance(value, list)
                and len(value) == 2
                and all(type(dimension) is int and 0 <= dimension <= 65536 for dimension in value)
            ):
                try:
                    state = json.loads(self.model.state.read_text(encoding="utf-8"))
                    if (
                        isinstance(state, dict)
                        and active(self.model) == (self.version, self.variant)
                        and state.get("storage_defaults") != value
                    ):
                        saveJson(self.model.state, dict(state, storage_defaults=value))
                except (ValueError, OSError):
                    pass
            if event == "ready":
                self.available = bool(value)
                self.installReady.emit(self.available)
            if event == "camera" and self.model.engine in CAMERA_MODELS:
                self.cameraAvailable = value is True and not self.stopping
                if self.cameraAvailable:
                    self.activity.emit(
                        "Camera",
                        "Phone camera ready",
                    )
                else:
                    self.activity.emit(
                        "Camera",
                        "Phone camera offline",
                    )
                self.cameraReady.emit(self.cameraAvailable)
            if event == "sensor" and self.cameraAvailable and value is True:
                self.cameraReceipt.emit()
            if event == "viewfinder" and self.cameraAvailable and value is True:
                self.viewfinder.emit()
            if (
                event == "network"
                and self.online
                and ssh is not None
                and not self.gateway
                and type(value) is int
                and 32768 <= value <= 65535
            ):
                from .internet import Internet

                def reportNetworkActivity(message):
                    return self.activity.emit("Network", message)

                self.gateway = Internet(
                    ssh,
                    value,
                    reportNetworkActivity,
                    wap=self.model.edition == "S60 1st",
                )
            if event == "message":
                self.message.emit(str(value))
            if event == "error":
                self.installError.emit(str(value))
            if self.bluetooth:
                if event == "bt-inquiry" and type(value) is int and 0 < value < 1 << 63:
                    self.activity.emit("Bluetooth", "Device search started")
                    self.btInquiry(value)
                if event == "bt-state" and type(value) is int and value in range(4):
                    self.btScan = value
                    self.btState.emit(value)
                if event == "bt-message":
                    self.btMessage.emit(str(value))
                if (
                    event == "bt-file"
                    and isinstance(value, list)
                    and len(value) == 3
                    and isinstance(value[0], str)
                    and re.fullmatch("rx-[a-f0-9]{24}", value[0])
                    and isinstance(value[1], str)
                    and len(value[1]) <= 240
                    and type(value[2]) is int
                    and 0 <= value[2] <= 16 * 1024 * 1024
                ):
                    self.send("bt-receive", value)

    def send(self, *commandParts):
        # Resources, profiler and global stats can watch the same phone concurrently.
        if len(commandParts) == 2 and commandParts[0] in ("resources-watch", "resources-processes"):
            before = self.watchers.get(commandParts[0], 0)
            if commandParts[1]:
                keyDelta = 1
            else:
                keyDelta = -1
            after = max(0, before + keyDelta)
            self.watchers[commandParts[0]] = after
            if bool(before) == bool(after):
                return
        if commandParts and commandParts[0] in (
            "key",
            "ptr",
            "gravity-view",
            "gravity-preview",
            "resources-config",
        ):
            self.recordInput.emit(commandParts)
        self.pending.put(commandParts)
        self.wake.set()

    def stop(self):
        if not self.stopping:
            self.send("quit")
        self.stopping = True

    def upload(self, ssh):
        with ssh.open_sftp() as fileTransfer:
            publishHelper(fileTransfer, ROOT / "bridge.py", "engine/studio-bridge.py")
            publishHelper(fileTransfer, ROOT / "studio_nand.py", "engine/studio_nand.py")
            if self.action == "run":
                for helper in (
                    "studio_resources.py",
                    "studio_graphics.py",
                    "studio_gravity.py",
                    "studio_debug.py",
                ):
                    publishHelper(fileTransfer, ROOT / helper, "engine/" + helper)
                publishHelper(
                    fileTransfer, ROOT / "guest/studio_audio.py", "engine/studio_audio.py"
                )
                if self.bluetooth:
                    if self.model.legacy:
                        radio = "legacy_bluetooth"
                    elif self.model.boardCode == "RM-807":
                        radio = "bluetooth_808"
                    else:
                        radio = "bluetooth_eka2"
                    for helper in ("studio_bluetooth.py", "bt_object_push.py", radio + ".py"):
                        publishHelper(fileTransfer, ROOT / "guest" / helper, "engine/" + helper)
                if self.model.legacy and self.model.engine not in ("nokia6630", "nokian70"):
                    for helper in ("legacy_sound.py", "legacy_audio.h"):
                        publishHelper(fileTransfer, ROOT / "guest" / helper, "engine/" + helper)
                if self.online and self.model.legacy:
                    publishHelper(
                        fileTransfer, ROOT / "guest/legacy_network.py", "engine/legacy_network.py"
                    )
                if not self.model.legacy:
                    publishHelper(
                        fileTransfer, ROOT / "guest/access_point.py", "engine/access_point.py"
                    )
                    if self.model.boardCode == "RM-38":
                        publishHelper(
                            fileTransfer, ROOT / "guest/build3250.py", "engine/build3250.py"
                        )
                        lcd = "nokia-3250-rm38/lcd3250.cpp"
                        publishHelper(fileTransfer, ROOT / "guest" / lcd, "engine/models/" + lcd)
            if self.action == "build":
                publishHelper(fileTransfer, ROOT / "studio_product.py", "engine/studio_product.py")
                if not self.model.legacy:
                    publishHelper(
                        fileTransfer, ROOT / "studio_modern.py", "engine/studio_modern.py"
                    )
            if self.action == "run" and not self.model.legacy:
                publishHelper(fileTransfer, ROOT / "guest/studio_net.py", "engine/studio_net.py")
                publishHelper(
                    fileTransfer, ROOT / "guest/modern_operator.py", "engine/modern_operator.py"
                )
                publishHelper(fileTransfer, ROOT / "studio_touch.py", "engine/studio_touch.py")
                if self.model.boardCode == "RM-807":
                    from setup_engine import sendGraphics

                    for helper in ("mesa_runtime.py", "mesa_check.c"):
                        publishHelper(fileTransfer, ROOT / "guest" / helper, "engine/" + helper)
                    sendGraphics(fileTransfer)
                if self.model.boardCode in ("RM-346", "RM-530"):
                    publishHelper(
                        fileTransfer, ROOT / "guest/keyboard_e72.py", "engine/keyboard_e72.py"
                    )
                if self.model.boardCode == "RM-55":
                    publishHelper(fileTransfer, ROOT / "guest/hinge93.py", "engine/hinge93.py")
                for helper in ("rom_camera93.py", "camera93_sensor.py"):
                    publishHelper(fileTransfer, ROOT / "guest" / helper, "engine/" + helper)
            if self.action != "build":
                if self.model.legacy:
                    helper = "studio_card.py"
                else:
                    helper = "studio_storage.py"
                publishHelper(fileTransfer, ROOT / helper, "engine/" + helper)
            if self.action == "build" and self.model.boardCode in ("RM-38", "RM-132"):
                publishHelper(fileTransfer, ROOT / "guest/arm926.py", "engine/arm926.py")
            if self.model.legacy and self.action in ("build", "run"):
                publishHelper(
                    fileTransfer,
                    ROOT / "studio_variants_legacy.py",
                    "engine/studio_variants_legacy.py",
                )
                if self.action == "run":
                    for helper in ("camera_engine.py", "camera_frame.h"):
                        publishHelper(fileTransfer, ROOT / "guest" / helper, "engine/" + helper)
            elif self.action == "build" and self.model.boardCode in ("RM-38", "RM-55"):
                n93 = self.model.boardCode == "RM-55"
                if n93:
                    board = "nokia-n93-rm55"
                else:
                    board = "nokia-3250-rm38"
                base = "engine/models/" + board
                try:
                    fileTransfer.mkdir(base)
                except OSError:
                    if not stat.S_ISDIR(fileTransfer.stat(base).st_mode):
                        raise
                if n93:
                    extra = "runtimefeatures.txt"
                else:
                    extra = "lcd3250.cpp"
                for sourceName in (
                    "model.toml",
                    "ESTARTCOMP.TXT",
                    "isi-replies.txt",
                    "keymap.toml",
                    extra,
                ):
                    publishHelper(
                        fileTransfer, ROOT / "guest" / board / sourceName, base + "/" + sourceName
                    )
                if n93:
                    publishHelper(
                        fileTransfer,
                        ROOT / "guest" / board / "lcd_n93.mmp",
                        "engine/src/standins/lcd/lcd_n93.mmp",
                    )
                    for sourceName in ("thermal93.mmp", "thermal93.cpp"):
                        publishHelper(
                            fileTransfer,
                            ROOT / "guest" / board / sourceName,
                            "engine/src/standins/bootprops/" + sourceName,
                        )
                if n93:
                    helpers = ("build93.py", "xip93.py")
                else:
                    helpers = ("build3250.py", "xip3250.py")
                for sourceName in helpers:
                    publishHelper(fileTransfer, ROOT / "guest" / sourceName, "engine/" + sourceName)
            elif self.action == "build" and self.variant:
                if self.model.boardCode == "RM-807":
                    publishHelper(fileTransfer, ROOT / "guest/build_khr.sh", "engine/studio-khr.sh")
            omap = self.model.engine == "nokian70" or (
                self.online and self.model.engine == "nokia6630"
            )
            if self.action == "run" and (not self.model.legacy or omap):
                try:
                    fileTransfer.mkdir("engine/studio-guest")
                except OSError:
                    if not stat.S_ISDIR(fileTransfer.stat("engine/studio-guest").st_mode):
                        raise
                if omap:
                    publishHelper(
                        fileTransfer,
                        ROOT / "guest/build_n70.py",
                        "engine/studio-guest/build_n70.py",
                    )
                else:
                    if self.bluetooth:
                        if self.model.boardCode == "RM-807":
                            helpers = ("bluetooth_808_build.sh",)
                        else:
                            helpers = (
                                "bluetooth_eka2.sh",
                                "bluetooth_eka2.def",
                                "bluetooth_eka2.cpp",
                            )
                        for item in helpers:
                            publishHelper(
                                fileTransfer, ROOT / "guest" / item, "engine/studio-guest/" + item
                            )
                    if self.online:
                        publishHelper(
                            fileTransfer,
                            ROOT / "guest/build_ap.sh",
                            "engine/studio-guest/build_ap.sh",
                        )
                        publishHelper(
                            fileTransfer,
                            ROOT / "guest/access_point.cpp",
                            "engine/studio-guest/access_point.cpp",
                        )
                    if self.model.boardCode == "RM-55":
                        for item in ("video93.def", "video93.h", "video93_clip.h"):
                            publishHelper(
                                fileTransfer, ROOT / "guest" / item, "engine/studio-guest/" + item
                            )
                    if self.model.engine in CAMERA_BOARDS:
                        for helper in (
                            "build_camera93.sh",
                            "camera93.def",
                            "camera93.cpp",
                            "camera93_base.h",
                            "camera93_sensor.h",
                        ):
                            publishHelper(
                                fileTransfer,
                                ROOT / "guest" / helper,
                                "engine/studio-guest/" + helper,
                            )
                    for helper in ("icon_color.py", "icon_pixmap.py", "icon_raster.py"):
                        publishHelper(fileTransfer, ROOT / "guest" / helper, "engine/" + helper)
                    publishHelper(
                        fileTransfer, ROOT / "guest/build_icons.py", "engine/studio_icons.py"
                    )
                    publishHelper(
                        fileTransfer, ROOT / "guest/startup_rom.py", "engine/studio_startup.py"
                    )
                    for name in ("studio_live.py", "studio_memory.py", "studio_probe.py"):
                        publishHelper(fileTransfer, ROOT / name, "engine/" + name)
                    for name in (
                        "build.sh",
                        "open_package.cpp",
                        "resource_probe.cpp",
                        "gravity.cpp",
                    ):
                        publishHelper(
                            fileTransfer, ROOT / "guest" / name, "engine/studio-guest/" + name
                        )
            if not self.pairs:
                return
            if self.action == "build":
                stagingFolder = "incoming/"
            else:
                stagingFolder = "packages/"
            base = stagingFolder + self.instance
            for folder in (base.split("/")[0], base):
                try:
                    fileTransfer.mkdir(folder)
                except OSError:
                    if not stat.S_ISDIR(fileTransfer.stat(folder).st_mode):
                        raise
            for sourceName in fileTransfer.listdir_attr(base):
                if stat.S_ISREG(sourceName.st_mode):
                    fileTransfer.remove(base + "/" + sourceName.filename)
            for path, name in self.pairs:
                if Path(name).name != name or "/" in name or name in (".", ".."):
                    raise ValueError("Invalid name")
                self.message.emit("Local transfer   /   " + name)
                fileTransfer.put(str(path), base + "/" + name)

    def job(self, ssh):
        with ThreadPoolExecutor(max_workers=1) as pool:
            try:
                self.stream(ssh, pool)
            finally:
                self.stopping = True
                if self.gateway:
                    self.gateway.close()
                    self.gateway = None
                self.available = False
                self.cameraAvailable = False
                self._sensor = None

    def selectBuild(self):
        # Never route a different language or build into an existing phone's drives.
        self.componentHashes.clear()
        selection = variantId(self.model, self.version, self.pairs, self.componentHashes)
        try:
            original = self.model.stockMatch([sourcePath for sourcePath, _ in self.pairs])
        except ValueError:
            original = None
        # These boards need per-import files even for the example pack.
        if (
            self.model.template
            or self.model.boardCode in ("RM-38", "RM-55", "RM-807")
            or original != self.pairs
            or self.version != self.model.version
        ):
            self.variant = selection
        self.engine, self.instance = route(self.model, self.version, self.variant)

    def diagnosticHeader(self):
        lines = [
            f"Interfaz {__version__} | {self.action} | {self.model.code} | {self.version}",
            f"Profile: {self.engine}",
            *self.environmentChecks,
        ]
        if self.componentHashes:
            for (role, _), checksum in zip(roles(self.model), self.componentHashes):
                lines.append(f"{role} SHA256: {checksum}")
        return "\n".join(lines) + "\n"

    def stream(self, ssh, pool):
        if self.action == "build":
            self.selectBuild()
        self.upload(ssh)
        if self.stopping:
            return
        action = self.action
        model = self.model
        self.message.emit(
            {
                "run": "Starting Symbian...",
                "build": "Checking firmware and building the image...",
                "package": "Copying to the virtual memory card...",
                "photo": "Sending photo to the virtual memory card...",
            }[action]
        )
        channel = ssh.get_transport().open_session()
        args = ["python3", "-u", "studio-bridge.py", action, self.engine, self.instance]
        if action != "build":
            args.extend(map(str, (self.memory, *self.storage)))
        environment = []
        if action == "run" and self.online:
            args.append("--internet")
            if self.operator:
                environment.append("IFZ_OPERATOR=" + self.operator)
        if action == "run" and self.bluetooth and model.engine:
            args.append("--bluetooth")
        if action == "run" and resources.runtime(self.controls) != resources.runtime(
            resources.ORIGINAL
        ):
            environment.append(
                "IFZ_RESOURCES="
                + json.dumps(resources.runtime(self.controls), separators=(",", ":"))
            )
        if environment:
            args[:0] = ["env", *environment]
        if action == "build":
            files = {role: name for (role, _), (_, name) in zip(roles(model), self.pairs)}
            args.append(json.dumps(files, separators=(",", ":")))
            if model.template and not model.legacy:
                args.append(model.code)
        channel.exec_command("cd engine && " + shlex.join(args))
        bufferData = bytearray()
        diag = b""
        ending = None
        transfer = None
        while True:
            if action == "run":
                if transfer and transfer.done():
                    if not self.stopping:
                        try:
                            token = transfer.result()
                            self.send("install", token)
                        except Exception as errorDetails:
                            self.available = True
                            self.installReady.emit(True)
                            self.installError.emit("Could not send this file. " + str(errorDetails))
                    transfer = None
                while not self.pending.empty():
                    item = self.pending.get()
                    if item[0] in ("bt-receive", "bt-upload"):
                        if self.bluetooth and not self.stopping:
                            if item[0] == "bt-receive":
                                key = "download"
                            else:
                                key = "upload"
                            pool.submit(self.btExchange, ssh, **{key: item[1]})
                        continue
                    if item[0] == "stage":
                        if not self.stopping:
                            transfer = pool.submit(self.stage, ssh, item[1])
                        continue
                    channel.sendall((json.dumps(item) + "\n").encode())
                    if item[0] == "quit":
                        ending = time.monotonic() + 35
                        if self.gateway:
                            self.gateway.close()
                            self.gateway = None
                if self.cameraAvailable:
                    self._cameraUpdate(channel)
            if channel.recv_stderr_ready():
                data = channel.recv_stderr(32768)
                if action == "run":
                    self.readNotifications(data, ssh)
                diag = (diag + data)[-16384:]
            if channel.recv_ready():
                receivedChunk = channel.recv(131072)
                if action == "run":
                    bufferData.extend(receivedChunk)
                    latest = None
                    while len(bufferData) >= 8:
                        width, height, fileName = struct.unpack_from("!HHI", bufferData)
                        if width == height == 0:
                            if not 0 < fileName <= 32768 or fileName % 4:
                                raise RuntimeError("Invalid audio packet.")
                            if len(bufferData) < 8 + fileName:
                                break
                            self.audio.submit(bytes(bufferData[8 : fileName + 8]))
                            del bufferData[: 8 + fileName]
                            continue
                        if not (
                            0 < width <= 2048 and 0 < height <= 2048 and fileName <= 18_000_000
                        ):
                            raise RuntimeError("Invalid frame.")
                        if len(bufferData) < fileName + 8:
                            break
                        latest = width, height, bufferData[8 : fileName + 8]
                        del bufferData[: fileName + 8]
                    if latest:
                        width, height, data = latest
                        raw = zlib.decompress(data)
                        if len(raw) != 4 * width * height:
                            raise RuntimeError("Incomplete image.")
                        self.frame.emit(
                            QImage(raw, width, height, 4 * width, QImage.Format_RGB32).copy()
                        )
                else:
                    diag = (diag + receivedChunk)[-16384:]
                continue
            if channel.exit_status_ready() and not channel.recv_stderr_ready():
                break
            if ending and time.monotonic() > ending:
                raise TimeoutError("The phone took too long to stop.")
            if action == "run":
                # Dispatch keys immediately even while the screen is static.
                self.wake.wait(0.004)
                self.wake.clear()
            else:
                self.msleep(60)
        code = channel.recv_exit_status()
        if code != 0 or (action == "run" and not self.stopping):
            _, out, _ = ssh.exec_command("tail -n 25 " + self.instance + ".log", timeout=6)
            currentError = diag.decode(errors="replace")
            previousOutput = out.read().decode(errors="replace")
            lastLine = currentError.rstrip().rpartition("\n")[2]
            if action == "build" and lastLine.startswith("ValueError: "):
                # Input validation can fail before the first log write.
                previousOutput = ""
            detail = self.diagnosticHeader() + previousOutput + "\n" + currentError
            (DATA / "last-error.txt").write_text(detail, encoding="utf-8")
            latest = detail.rsplit(" python3 tools/sydb/sydb.py --instance ", 1)[-1]
            if action == "build":
                latest = latest.rsplit(" python3 tools/device.py build ", 1)[-1]
            if "No space left on device" in latest:
                raise RuntimeError(
                    "The local emulator disk is full. Free space in the emulator before retrying. See .local/last-error.txt for details."
                )
            if action == "build":
                cause = next(
                    (
                        detailLine
                        for detailLine in reversed(detail.split("Traceback")[0].splitlines())
                        if detailLine.strip()
                    ),
                    "",
                )
                if lastLine.startswith("ValueError: "):
                    cause = lastLine.removeprefix("ValueError: ")
                elif lastLine.startswith("studio_modern.CompositionFailure: "):
                    cause = lastLine.partition(": ")[2]
                    cause = "ROM composition failed. " + cause[:190]
                elif "ModuleNotFoundError:" in detail:
                    cause = detail.split("ModuleNotFoundError:")[-1].splitlines()[0]
                raise RuntimeError(
                    "Could not import "
                    + model.code
                    + ". "
                    + cause[:230]
                    + "\nSee .local/last-error.txt for details."
                )
            raise RuntimeError(
                "Operation failed. See .local/last-error.txt for details.\n" + detail.strip()[-580:]
            )
        if action == "build":
            saveJson(
                model.state,
                dict(
                    model=model.engine,
                    firmware=self.version,
                    variant=self.variant,
                    files=[fileName for _, fileName in self.pairs],
                ),
            )
        if action == "photo":
            self.success.emit(r"Photo saved to E:\Images. Open it in Symbian File manager.")
        elif action == "package":
            self.success.emit("Open the package in E:\\Install using Symbian File manager.")
        elif action == "build":
            self.success.emit(
                "Firmware " + self.version + " is ready for " + model.displayName + "."
            )

    def checkedJob(self):
        self.message.emit("Checking engine...")
        verified = False
        facts = {}
        stage = "local"
        try:
            self.environmentChecks = installation.verifyLocal(ROOT, machine.QEMU_DIRECTORY)
            facts["local"] = "Passed"
            required = sum(Path(path).stat().st_size for path, _ in self.pairs)
            stage = "space"
            with connect(required=required) as ssh:
                facts["space"] = "Passed"
                if self.action in ("build", "run"):
                    facts.update(
                        environment.hostFacts(ROOT, machine.QEMU_DIRECTORY, connected=True)
                    )
                    facts.update(environment.readGuestFacts(ssh))
                    stage = environment.requiredCheck(
                        legacy=self.model.legacy, building=self.action == "build"
                    )
                    checks = environment.verifyFamily(
                        ssh, facts, legacy=self.model.legacy, building=self.action == "build"
                    )
                    self.environmentChecks.extend(checks)
                    self.environmentChecks.append(
                        f"Acceleration: {facts['acceleration']}, APIC: {facts['apic']}"
                    )
                verified = True
                self.engineChecked.emit(facts, {})
                self.job(ssh)
        except Exception as error:
            if not verified:
                facts[stage] = "Failed"
                self.engineChecked.emit(facts, {stage: str(error)})
                try:
                    detail = self.diagnosticHeader() + "Engine check: " + str(error) + "\n"
                    (DATA / "last-error.txt").write_text(detail, encoding="utf-8")
                except OSError:
                    logging.exception("Cannot save the engine check report")
            raise

    def run(self):
        try:
            if self.action == "build" and not self.model.engine:
                from .rom_library import store

                store(self.model, self.version, self.pairs, self.message.emit)
                self.success.emit(
                    f"Firmware {self.version} imported. No emulated board for {self.model.code} yet."
                )
                return
            self.checkedJob()
        except Exception as error:
            logging.exception("Session")
            self.failed.emit(str(error))
