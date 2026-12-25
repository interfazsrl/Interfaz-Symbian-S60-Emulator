"""Supply missing E71 and E72 keyboard mappings at boot."""

import tempfile
import tomllib
from pathlib import Path

# The twelve dual-use letter keys use the existing 0..9, star and hash
# entries. The RM-530 layout interprets those scan codes in the current mode.
E72_KEYS = {
    "f17": 0xEC,
    "f18": 0xE8,
    "f19": 0xE4,
    "f21": 0xF2,
    "alt_r": 0x19,
    "alt": 0x18,
    "ctrl_r": 0x17,
    "shift": 0x12,
    "bracket_right": 0x81,
    "minus": 0x82,
    "semicolon": 0x7D,
    "apostrophe": 0x7E,
    "kp_enter": 0x03,
    "spc": 0x05,
    "comma": 0x79,
    "dot": 0x7A,
}
# E71 keyguard expects EStdKeyRightFunc. The default PC map sends RightAlt.
KEYBOARDS = {
    "nokia-e71-rm346": ("RM-346", {"alt_r": 0x19}),
    "nokia-e72-rm530": ("RM-530", E72_KEYS),
}


def extend(base, modelId="nokia-e72-rm530"):
    boardCode, extraKeys = KEYBOARDS[modelId]
    keyPrefix = boardCode.lower().replace("-", "")
    profile = tomllib.loads(base)
    assigned = {key for row in profile["keys"] for key in row.get("host", [])}
    result = f"# Interfaz {boardCode} keyboard\n" + base.rstrip() + "\n"
    for host, scan in extraKeys.items():
        if host not in assigned:
            result = result + (
                f'\n[[keys]]\nkey = "{keyPrefix}-{host}"\nlabel = "{host}"\n'
                f'scancode = "0x{scan:02x}"\nhost = ["{host}"]\ngroup = "keyboard"\n'
            )
    return result


def configure(model):
    modelId = model.partition("@")[0]
    if modelId not in KEYBOARDS:
        return
    import device

    deviceProfile = device.load(model)
    root = Path(device.MODELS) / modelId
    firmware = root / "firmware" / deviceProfile["_firmware"]
    destinationPath = firmware / "keymap.toml"
    if not (firmware / "firmware.toml").is_file() or destinationPath.is_symlink():
        raise ValueError("Missing keyboard firmware overlay.")
    text = extend((root / "keymap.toml").read_text(encoding="utf-8"), modelId)
    if destinationPath.exists():
        old = destinationPath.read_text(encoding="utf-8")
        marker = text.partition("\n")[0] + "\n"
        if not old.startswith(marker) or old == text:
            return
    with tempfile.NamedTemporaryFile(dir=firmware, delete=False) as out:
        out.write(text.encode())
    Path(out.name).replace(destinationPath)
