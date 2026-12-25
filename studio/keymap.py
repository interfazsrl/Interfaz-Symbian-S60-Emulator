"""Stable skin IDs and their per-phone QEMU keyboard routes.

The same button can use different qcodes on different phones. Skin files store
the action ID, never a raw code supplied by a skin or a host keyboard event.
"""

import tomllib
from functools import lru_cache
from string import ascii_lowercase, digits

from .devices import Phone, modelFolder

# Keep IDs from the original JSON skin format, including f15 and f16. A region
# can be drawn and saved even when Qembian has no route for this phone yet.
_CATALOG = {
    "Screen and navigation": {
        "display": "Screen",
        "f5": "Left softkey",
        "f7": "Right softkey",
        "f6": "Select",
        "up": "Up",
        "down": "Down",
        "left": "Left",
        "right": "Right",
        "f2": "Call",
        "f3": "End call",
        "f8": "Menu",
        "backspace": "Clear",
        "edit": "Edit (pencil)",
    },
    "Keypad": {
        **{digit: digit for digit in "123456789"},
        "f9": "*",
        "0": "0",
        "f10": "#",
    },
    "Media": {
        "multimedia": "Multimedia",
        "music": "Music player",
        "radio": "Radio",
        "prev": "Previous track",
        "play": "Play / pause",
        "stop": "Stop",
        "next": "Next track",
        "media-open": "Open media slide",
        "media-close": "Close media slide",
    },
    "Camera": {
        "f15": "Camera focus (half press)",
        "f16": "Camera shutter",
        "camera-mode": "Photo / video mode",
        "flash": "Flash",
        "zoom-in": "Zoom in",
        "zoom-out": "Zoom out",
        "display-left": "Left screen key",
        "display-right": "Right screen key",
        "gallery": "Gallery",
    },
    "Side keys": {
        "f4": "Power",
        "lock": "Key lock",
        "f11": "Volume up",
        "f12": "Volume down",
        "voice": "Voice command",
        "ptt": "Push to talk",
        "slide": "Toggle keypad slide",
    },
    "Shortcuts": {
        "home": "Home",
        "contacts": "Contacts",
        "calendar": "Calendar",
        "email": "Email",
    },
    "Keyboard": {
        "spc": "Space",
        "shift": "Shift",
        "ret": "Enter",
        "ctrl": "Ctrl",
        "alt": "Alt",
        "fn": "Fn",
        "sym": "Symbols",
        "tab": "Tab",
        "comma": "Comma",
        "dot": "Period",
        "slash": "Slash",
        "minus": "Minus",
        "at": "@",
        "question": "?",
        "exclamation": "!",
        "apostrophe": "'",
        **{character: character.upper() for character in ascii_lowercase},
    },
    "Other device keys": {
        "app7": "Application 7",
        "app8": "Application 8",
        "app1d": "Application 1D",
        "variant-b": "Application 1B",
        "variant-c": "Application 1C",
        "key-aa": "Side key AA",
        "key-ba": "Side key BA",
    },
}
GROUPS = {name: tuple(labels) for name, labels in _CATALOG.items()}
KEYS = {key: title for labels in _CATALOG.values() for key, title in labels.items()}
# These represent physical hinge positions, not regions of the skin.
FLIP_KEYS = {"Open": "flip-open", "Landscape": "flip-landscape", "Camera 90": "flip-camera"}

# EKA1 boards map QEMU qcodes directly to keys on their own matrix. See
# eka1/tools/ngage_phone.py, hw/arm/ngage_keys.c and hw/arm/nokia6630_keys.h.
_EKA1 = {
    **{
        keyCode: keyCode for keyCode in (*digits, "up", "down", "left", "right", "backspace", "ret")
    },
    "f5": "f1",
    "f7": "f2",
    "f6": "ret",
    "f2": "f3",
    "f3": "f4",
    "f8": "f5",
    "f9": "kp_multiply",
}
# The DCT4 board explicitly drops F12 (power), so leave power unbound.
_DCT4 = {**_EKA1, "f10": "f10", "edit": "shift", "shift": "shift"}
_LEGACY = {
    "nokia6600": _DCT4,
    "nokia3650": _DCT4,
    "nokia7650": {**_DCT4, "voice": "f6", "slide": "f7"},
    "nokia6630": {**_EKA1, "f10": "f8", "edit": "f6", "key-aa": "f9"},
    "ngageqd": _DCT4,
    "ngage": {**_DCT4, "music": "f7", "radio": "f6"},
    "nokian70": {
        **_EKA1,
        "f10": "f8",
        "edit": "f6",
        "f16": "f10",
        # RM84 matrix code 0xBA (Application6), also exposed as Key BA.
        "multimedia": "f11",
        "key-aa": "f9",
        "key-ba": "f11",
    },
}

# EKA2's Syborg keyboard translates a device-specific key first, then uses
# the PC keyboard table for text input (platform/symbian/syborg-pc-keys.toml).
_TEXT = {
    keyCode: keyCode
    for keyCode in (
        *ascii_lowercase,
        *digits,
        "spc",
        "ret",
        "shift",
        "ctrl",
        "alt",
        "backspace",
        "left",
        "up",
        "right",
        "down",
        "tab",
        "comma",
        "dot",
        "slash",
        "minus",
    )
}
_ACTION_ID = {
    "lsk": "f5",
    "rsk": "f7",
    "ok": "f6",
    "menu": "f8",
    "call": "f2",
    "end": "f3",
    "clear": "backspace",
    "star": "f9",
    "hash": "f10",
    "power": "f4",
    "volup": "f11",
    "voldown": "f12",
    "camera-half": "f15",
    "camera": "f16",
}

# The RM-530 091.003 ekeyb.dll matrix uses the dial pad scan codes for these
# twelve letter keys. Symbian selects the glyph from the input mode and Fn
# state. The upstream E72 profile uses the N79 keypad and omits the bottom row.
_E72 = {
    "home": "f8",
    "calendar": "f17",
    "contacts": "f18",
    "email": "f19",
    "voice": "f21",
    "r": "1",
    "t": "2",
    "y": "3",
    "u": "f9",
    "f": "4",
    "g": "5",
    "h": "6",
    "j": "f10",
    "v": "7",
    "b": "8",
    "n": "9",
    "m": "0",
    "fn": "alt_r",
    "sym": "alt",
    "ctrl": "ctrl_r",
    "at": "bracket_right",
    "question": "minus",
    "exclamation": "semicolon",
    "apostrophe": "apostrophe",
    "ret": "kp_enter",
}


@lru_cache(maxsize=64)
def _routes(engine: str, version: str) -> dict[str, str]:
    if not engine:
        return {}
    if engine in _LEGACY:
        return _LEGACY[engine]
    base = modelFolder(engine)
    path = base / "firmware" / version / "keymap.toml"
    if not path.is_file():
        path = base / "keymap.toml"
    if not path.is_file():
        return {}
    with path.open("rb") as source:
        profile = tomllib.load(source)
    routes = _TEXT.copy()
    for entry in profile.get("keys", []):
        name = entry["key"]
        action = _ACTION_ID.get(name, name)
        host = entry.get("host")
        if host and (action in KEYS or action in FLIP_KEYS.values()):
            routes[action] = host[0]
    for switch in profile.get("switches", []):
        if switch["name"] == "media-slide":
            for state in ("open", "close"):
                host = switch.get(state, {}).get("host")
                if host:
                    routes["media-" + state] = host[0]
    if engine == "nokia-e71-rm346":
        routes["fn"] = "alt_r"
    if engine == "nokia-e72-rm530":
        routes.update(_E72)
    if engine == "nokia-n93-rm55":
        # The flip has a second pair of softkeys beside the screen.
        for alias, key in (("display-left", "f5"), ("display-right", "f7")):
            if key in routes:
                routes.setdefault(alias, routes[key])
    return routes


def qcode(phone: Phone, keyId: str) -> str | None:
    """Get the backend code, or None for a display or an unbound action."""
    return _routes(phone.engine, phone.version).get(keyId)


def supported(phone: Phone, keyId: str) -> bool:
    """A routable input does not guarantee that the guest app handles it."""
    return keyId == "display" or qcode(phone, keyId) is not None
