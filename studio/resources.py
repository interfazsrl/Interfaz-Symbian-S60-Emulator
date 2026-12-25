"""Validated, per-instance resource preferences shared by the UI and runner."""

import studio_gravity

from . import memory

ORIGINAL = dict(
    cpu=0, priority="normal", fps=0, graphics="auto", msaa=4, filter="auto", buffer_ms=100
)
BUFFERS = (40, 60, 80, 100, 120, 160, 200)
SENSOR_DEFAULTS = dict(accelerometer="auto", angle=0, tilt=0)


def hasAccelerometer(phone):
    return phone.boardCode in studio_gravity.BOARDS


def preset(phone, name):
    settings = dict(ORIGINAL)
    if name == "Performance":
        settings.update(priority="high", buffer_ms=60)
        if phone.boardCode == "RM-320":
            settings["graphics"] = "host"
        elif phone.boardCode == "RM-807":
            settings["msaa"] = 0
    return settings


def normalize(phone, data):
    if not isinstance(data, dict):
        data = {}
    name = data.get("profile")
    if name not in ("Original", "Performance", "Custom"):
        name = "Original"
    out = preset(phone, name)
    out["profile"] = name
    volume = data.get("volume")
    if type(volume) is int and 0 <= volume <= 100:
        out["volume"] = volume
    else:
        out["volume"] = 100
    out.update(SENSOR_DEFAULTS)
    if hasAccelerometer(phone):
        if data.get("accelerometer") in ("auto", "manual", "off"):
            out["accelerometer"] = data["accelerometer"]
        for key, low, high in (("angle", 0, 359), ("tilt", -90, 90)):
            value = data.get(key)
            if type(value) is int and low <= value <= high:
                out[key] = value
    if name == "Custom":
        for key, options in [
            ("priority", ("normal", "low", "high")),
            ("buffer_ms", BUFFERS),
            ("cpu", range(10, 101)),
            ("fps", range(10, 61)),
            ("graphics", ("auto", "host", "soft")),
            ("msaa", (0, 2, 4)),
            ("filter", ("auto", "nearest", "linear")),
        ]:
            value = data.get(key)
            if type(value) is type(ORIGINAL[key]) and value in options:
                out[key] = value
        if phone.boardCode != "RM-320":
            out["graphics"] = "auto"
        if phone.boardCode != "RM-807":
            out.update(msaa=4, filter="auto")
    return out


def load(phone, data=None):
    if data is None:
        data = memory.load()
    return normalize(phone, data.get(phone.profileId + ".resources"))


def runtime(settings):
    values = {
        key: settings[key] for key in ("cpu", "priority", "fps", "graphics", "msaa", "filter")
    }
    values.update({key: settings.get(key, default) for key, default in SENSOR_DEFAULTS.items()})
    return values
