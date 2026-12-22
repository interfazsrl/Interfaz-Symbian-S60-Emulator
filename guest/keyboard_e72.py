"""Add the E72 physical keyboard to the selected firmware overlay at boot."""
from pathlib import Path
import tempfile
import tomllib

# The twelve dual-use letter keys use the existing 0..9, star and hash
# entries. The RM-530 layout interprets those scan codes in the current mode.
EXTRA = {
    'f17': 0xec, 'f18': 0xe8, 'f19': 0xe4, 'f21': 0xf2,
    'alt_r': 0x19, 'alt': 0x18, 'ctrl_r': 0x17, 'shift': 0x12,
    'bracket_right': 0x81, 'minus': 0x82, 'semicolon': 0x7d, 'apostrophe': 0x7e,
    'kp_enter': 0x03, 'spc': 0x05, 'comma': 0x79, 'dot': 0x7a,
}
MARK = '# Interfaz RM-530 keyboard\n'


def extend(base):
    profile = tomllib.loads(base)
    assigned = {key for row in profile['keys'] for key in row.get('host', [])}
    result = MARK + base.rstrip() + '\n'
    for host, scan in EXTRA.items():
        if host not in assigned:
            result += (f'\n[[keys]]\nkey = "rm530-{host}"\nlabel = "{host}"\n'
                       f'scancode = "0x{scan:02x}"\nhost = ["{host}"]\ngroup = "keyboard"\n')
    return result


def configure(model):
    if model.partition('@')[0] != 'nokia-e72-rm530':
        return
    import device
    p = device.load(model)
    root = Path(device.MODELS) / 'nokia-e72-rm530'
    firmware = root / 'firmware' / p['_firmware']
    dst = firmware / 'keymap.toml'
    if not (firmware/'firmware.toml').is_file() or dst.is_symlink():
        raise ValueError('Missing E72 firmware overlay.')
    text = extend((root / 'keymap.toml').read_text(encoding='utf-8'))
    if dst.exists():
        old = dst.read_text(encoding='utf-8')
        if not old.startswith(MARK) or old == text:
            return
    with tempfile.NamedTemporaryFile(dir=firmware, delete=False) as out:
        out.write(text.encode())
    Path(out.name).replace(dst)
