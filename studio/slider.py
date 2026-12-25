"""Templates for the open grey slider and a black touch-screen face."""

from hashlib import file_digest
from pathlib import Path

from .templates import _box, _pad


def _slider():
    zones = {
        "display": _box(361, 406, 664, 752),
        "f5": [(370, 788), (509, 789), (509, 829), (390, 843)],
        "f7": [(518, 789), (657, 788), (636, 843), (518, 829)],
        "f8": [(331, 840), (363, 840), (395, 917), (350, 934)],
        "edit": [(343, 1074), (385, 1081), (410, 1123), (363, 1117)],
        "backspace": [(621, 1123), (635, 1084), (685, 1073), (665, 1114)],
        "f2": [(421, 1081), (511, 1083), (496, 1129), (452, 1127), (428, 1107)],
        "f3": [(518, 1083), (607, 1081), (599, 1108), (575, 1127), (532, 1129)],
    } | _pad(514, 875, 40, 17, joystick=True)
    for level, (leftKey, middleKey, rightKey) in enumerate(
        [("1", "2", "3"), ("4", "5", "6"), ("7", "8", "9"), ("f9", "0", "f10")]
    ):
        positionX = 349 + level * 10
        positionY = (1138, 1194, 1252, 1311)[level]
        zones[leftKey] = [
            (positionX, positionY),
            (positionX + 50, positionY + 5),
            (446 + level * 4, positionY + 24),
            (449 + level * 4, positionY + 48),
            (positionX + 12, positionY + 34),
            (positionX, positionY + 20),
        ]
        zones[rightKey] = [(1028 - leftX, leftY) for leftX, leftY in reversed(zones[leftKey])]
        zones[middleKey] = [
            (458 + level * 4, positionY + 9),
            (570 - level * 4, positionY + 9),
            (567 - level * 4, positionY + 23),
            (530, positionY + 43),
            (500, positionY + 43),
            (462 + level * 4, positionY + 24),
        ]
    return zones


def _touch():
    # The display boundary inside the dark glass is approximate.
    return {
        "display": _box(251, 309, 774, 1239),
        "f2": _box(280, 1278, 430, 1328),
        "f8": _box(431, 1278, 594, 1328),
        "f3": _box(595, 1278, 742, 1328),
        "f11": _box(793, 347, 831, 461),
        "f12": _box(793, 462, 831, 579),
        "lock": _box(793, 714, 831, 782),
        "f15": _box(793, 1065, 831, 1110),
        "f16": _box(793, 1111, 831, 1203),
    }


# Source names in the gallery may change, so only reuse regions when pixels are known.
_MAPS = {
    "27cb93ca5903185871ee8a316a328ec2415ed5eeccd47d5cbb296dd1e4cdfb1e": (
        "7650",
        _slider,
        1024,
        1536,
        1,
        1,
        0,
        0,
    ),
    "eea0061bd8313944ab13779db1b8d176f0f81615578892c45640cc0c32dbc14f": (
        "7650",
        _slider,
        800,
        1200,
        0.76,
        0.781,
        10,
        0,
    ),
    "ae710cadf011e0848c8aeec0ba754ed2b9e01097c30d2c0017874c45faa0de06": (
        "808 PureView",
        _touch,
        1024,
        1536,
        1,
        1,
        0,
        0,
    ),
    "a5552a684d73a172a545eb9e3b016db7647dee7812210c2e3dfe687206905e7d": (
        "808 PureView",
        _touch,
        800,
        1200,
        0.759,
        0.771,
        25,
        5,
    ),
}


def sliderTemplateFor(path, phone):
    path = Path(path)
    if not path.is_file() or path.stat().st_size > 4_000_000:
        return None
    with path.open("rb") as sourceFile:
        spec = _MAPS.get(file_digest(sourceFile, "sha256").hexdigest())
    if not spec or spec[0] != phone.title:
        return None
    _, layout, width, height, scaleX, scaleY, offsetX, offsetY = spec
    return {
        key: [
            [(positionX * scaleX + offsetX) / width, (positionY * scaleY + offsetY) / height]
            for positionX, positionY in vertices
        ]
        for key, vertices in layout().items()
    }
