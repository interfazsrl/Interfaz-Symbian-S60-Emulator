"""Convert the phone pose into Syborg device axes, in milli-g."""

import math
import subprocess
import threading
import time

BOARDS = frozenset(("RM-159", "RM-320", "RM-356", "RM-807"))
N95 = frozenset(("nokia-n95-8gb-rm320", "nokia-n95-rm159"))
MODELS = N95 | {"nokia-808-rm807", "nokia-5800-rm356"}


def vector(angle, tilt):
    """Clockwise roll from portrait. Positive tilt puts the display face up."""
    roll, pitch = math.radians(angle), math.radians(tilt)
    projection = math.cos(pitch) * 1000
    return (
        round(-math.sin(roll) * projection),
        round(math.cos(roll) * projection),
        round(math.sin(pitch) * 1000),
    )


def acceleration(settings, pose):
    mode = settings.get("accelerometer", "auto")
    if mode == "off":
        return (0, 0, 0)
    if mode == "manual":
        angle, tilt = settings.get("angle"), settings.get("tilt")
        if type(angle) is int and type(tilt) is int and 0 <= angle < 360 and -90 <= tilt <= 90:
            return vector(angle, tilt)
    return vector(pose, 0)


def n95Sample(xyz):
    """N95 device-mode axes. The upright sample is (0, 54, 0), media is (-54, 0, 0)."""
    positionX, positionY, positionZ = xyz
    return bytes(
        round(axisValue * 54 / 1000) & 255 for axisValue in (-positionX, positionY, -positionZ)
    )


def n95Layout(xyz):
    """Keep the current layout near a diagonal, flat on a table or with the sensor off."""
    positionX, positionY, positionZ = xyz
    if abs(positionX) >= 800:
        return True
    if abs(positionY) >= 800:
        return False
    return None


class Gravity(threading.Thread):
    """Coalesce pose changes without stalling the UI, video or key events."""

    def __init__(self, client, model, done, notify):
        super().__init__(daemon=True, name="phone-gravity")
        self.client, self.done, self.notify = client, done, notify
        self.n95 = model.partition("@")[0] in N95
        self.changed = threading.Event()
        self.settings = {}
        self.pose = 0
        self.remote = None
        self.applied = None
        self.hardware = None
        self.landscape = None
        self.autoDisabled = False

    def keyReleased(self, code):
        if not self.n95:
            return
        # The user can turn Automatic back on while holding the same pose.
        # Retry after confirming a choice, without polling the settings DB.
        if code in ("f13", "f14") or (self.autoDisabled and code in ("f5", "f6", "ret")):
            self.changed.set()

    def configure(self, settings):
        self.settings = settings.copy()
        self.changed.set()

    def turn(self, pose):
        if type(pose) is int and pose in (0, 90, 180, 270):
            self.pose = pose
            self.changed.set()

    def _qom(self, command, **kwargs):
        args = dict(path="/machine/sensor", property="accel", **kwargs)
        reply = self.client.call({"op": "qmp", "cmd": command, "args": args}, 2)
        if not reply.get("ok"):
            raise RuntimeError("Sensor request rejected")
        return reply.get("return")

    def _readback(self, key, matches):
        from studio_live import agent

        # A successful launch does not mean the phone has published its reply yet.
        deadline = time.monotonic() + 3
        while not self.done.wait(0.08) and time.monotonic() < deadline:
            if self.changed.is_set():
                return None
            try:
                reply = agent(self.client, "pget", ["e0a70224", key], timeout=2)
            except RuntimeError as error:
                if str(error).startswith("pget: error -1 "):
                    continue
                raise
            data = reply.get("bytes", "").encode("latin-1")
            if matches(data):
                return data
        raise RuntimeError("Orientation sample timed out")

    def _publish(self, xyz):
        from studio_live import agent
        from studio_probe import deployGravity

        if not self.remote:
            self.remote = deployGravity(self.client)
        if self.done.is_set() or self.changed.is_set():
            return False
        sample = n95Sample(xyz)
        agent(self.client, "run", [self.remote], raw=sample[::-1].hex(), timeout=3)

        def matchesGravitySample(data):
            return data == sample

        return self._readback("0", matchesGravitySample) is not None

    def _automatic(self):
        from studio_live import agent

        reply = agent(self.client, "run", [self.remote], raw="mode", timeout=3)
        pid = int(str(reply["pid"]), 0)
        if not 0 < pid < 2**32:
            return False
        tag = pid.to_bytes(4, "little")

        def matchesAutomaticMode(responseData):
            return len(responseData) == 5 and responseData[:4] == tag

        data = self._readback("1", matchesAutomaticMode)
        return data is not None and data[4] == 1

    def reconcile(self, xyz):
        # A slide event can override the native sensor, even after SysAp
        # consumed the sample. Let the ROM settle before checking the LCD.
        target = n95Layout(xyz)
        if target is None or self.changed.wait(0.85) or self.done.is_set():
            return
        if self.landscape is None or self.landscape == target:
            return
        self.autoDisabled = not self._automatic()
        if (
            self.autoDisabled
            or self.changed.is_set()
            or self.done.is_set()
            or self.landscape == target
        ):
            return
        # Ask Avkon for a single layout change through the N95 slide keys.
        # Never loop on a portrait-only app or change the saved phone setting.
        if target:
            key = "f13"
        else:
            key = "f14"
        for down in (True, False):
            self.client.call({"op": "keyev", "keys": [key], "down": down}, 4)

    def apply(self, xyz):
        if self.applied == xyz and self.hardware == xyz:
            return True
        # A newer pose may arrive during deployment. Its request must still
        # restore both endpoints, even if it matches the last completed pose.
        self.applied = None
        value = ",".join(map(str, xyz))
        if self.hardware != xyz:
            self.hardware = None
            self._qom("qom-set", value=value)
            if self._qom("qom-get") != value:
                raise RuntimeError("Unexpected gravity vector")
            self.hardware = xyz
        if self.n95:
            # The legacy mode handler subscribes during SysAp startup.
            # Do not lose a saved angle by publishing before it subscribes.
            state = self.client.call({"op": "status"}, 3)
            if state.get("state") != "idle" or not state.get("agent"):
                return False
            if not self._publish(xyz):
                return False
        self.applied = xyz
        return True

    def run(self):
        while not self.done.is_set() and self.changed.wait():
            self.changed.clear()
            deadline = time.monotonic() + 180
            failures = 0
            while not self.done.is_set():
                try:
                    xyz = acceleration(self.settings, self.pose)
                    if self.apply(xyz):
                        if self.n95:
                            self.reconcile(xyz)
                        break
                    if time.monotonic() >= deadline:
                        raise RuntimeError("Timed out waiting for phone")
                except (
                    OSError,
                    RuntimeError,
                    ValueError,
                    AttributeError,
                    KeyError,
                    subprocess.SubprocessError,
                ):
                    self.applied = None
                    failures = failures + 1
                    # The control socket can come up just before QEMU exposes the sensor.
                    if self.done.is_set():
                        return
                    if failures >= 3 or time.monotonic() >= deadline:
                        self.notify("resource-message", "Could not verify the accelerometer.")
                        break
                if self.changed.wait(1):
                    break
