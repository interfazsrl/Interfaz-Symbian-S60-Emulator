"""Editable Nokia E71 and E72 front views, traced in original image coordinates."""

from hashlib import file_digest
from pathlib import Path

from .devices import Phone
from .templates import _box, _pad, _place


def _navigation():
    zones = _pad(511, 879, 86, 49)
    zones.update(
        {
            "f5": [
                (200, 777),
                (509, 777),
                (509, 787),
                (456, 787),
                (437, 792),
                (424, 807),
                (418, 828),
                (418, 877),
                (385, 877),
                (385, 862),
                (381, 850),
                (372, 842),
                (359, 838),
                (200, 838),
            ],
            "home": _box(203, 848, 285, 909),
            "calendar": [
                (288, 848),
                (357, 848),
                (370, 853),
                (376, 864),
                (376, 894),
                (370, 904),
                (357, 909),
                (288, 909),
            ],
        }
    )
    zones["f2"] = [(positionX, 1758 - positionY) for positionX, positionY in reversed(zones["f5"])]
    for left, right in (("f5", "f7"), ("f2", "f3"), ("home", "email"), ("calendar", "contacts")):
        zones[right] = [
            (1022 - positionX, positionY) for positionX, positionY in reversed(zones[left])
        ]
    return zones


def _keyboard():
    # Secondary legends (including the digits) share the physical letter keys.
    rows = (
        "qwertyuiop",
        (*"asdfghjkl", "backspace"),
        (*"zxcvbnm", "comma", "dot", "ret"),
        ("fn", "shift", "sym", "at", "spc", "question", "exclamation", "apostrophe", "ctrl"),
    )
    # Each row bows down slightly in the middle. The bottom corners taper in.
    seams = (
        ((200, 262, 325, 387, 449, 511, 574, 636, 699, 762, 824), (985,) * 11),
        (
            (200, 262, 325, 387, 449, 511, 574, 636, 699, 762, 824),
            (1066, 1068, 1069, 1070, 1071, 1071, 1071, 1070, 1069, 1068, 1066),
        ),
        (
            (200, 263, 325, 388, 449, 511, 574, 636, 699, 762, 824),
            (1147, 1149, 1151, 1153, 1154, 1154, 1154, 1153, 1151, 1149, 1147),
        ),
        (
            (201, 264, 327, 389, 451, 512, 574, 636, 698, 761, 823),
            (1226, 1230, 1232, 1234, 1236, 1236, 1236, 1234, 1232, 1230, 1226),
        ),
        (
            (207, 269, 330, 391, 453, 512, 574, 635, 697, 758, 816),
            (1307, 1311, 1314, 1316, 1318, 1318, 1318, 1316, 1314, 1311, 1307),
        ),
    )
    zones = {}
    for row, (top, upper), (bottom, lower) in zip(rows, seams, seams[1:]):
        index = 0
        for key in row:
            if key == "spc":
                keySpan = 2
            else:
                keySpan = 1
            columnIndex = index + keySpan
            zones[key] = [
                (top[index] + 2, upper[index] + 2),
                (top[columnIndex] - 2, upper[columnIndex] + 2),
                (bottom[columnIndex] - 2, lower[columnIndex] - 2),
                (bottom[index] + 2, lower[index] - 2),
            ]
            index = columnIndex
    return zones


def _illustration():
    return (
        _navigation()
        | _keyboard()
        | {
            "display": _box(218, 310, 802, 745),
            "f11": _box(837, 305, 863, 396),
            "voice": _box(837, 416, 863, 492),
            "f12": _box(837, 512, 863, 602),
        }
    )


def _photo():
    return _place(_navigation() | _keyboard(), 511, 879, 398, 685, 0.778) | {
        "display": _box(173, 247, 622, 581),
        "f11": _box(648, 244, 668, 313),
        "voice": _box(648, 329, 668, 388),
        "f12": _box(648, 404, 668, 473),
    }


def _e71Photo():
    zones = {
        key: [
            (positionX * 818 / 937 - 4, positionY * 1464 / 1678)
            for positionX, positionY in vertices
        ]
        for key, vertices in _e71().items()
    }
    zones["display"] = _box(96, 234, 714, 698)
    return zones


def _e71():
    # This D-pad has a wider than tall bezel. Its inner edge follows Select.
    top = [(378, 859), (389, 852), (404, 848), (533, 848), (548, 852), (559, 859)]
    inner = [(407, 887), (418, 882), (519, 882), (530, 887)]
    left = [(378, 859), (371, 870), (367, 886), (367, 996), (371, 1012), (378, 1023)]
    inside = [(407, 887), (401, 899), (401, 983), (407, 995)]
    zones = {
        "display": _box(109, 265, 828, 818),
        "up": top + inner[::-1],
        "left": left + inside[::-1],
        "f6": inner
        + [
            (536, 899),
            (536, 983),
            (530, 995),
            (519, 1000),
            (418, 1000),
            (407, 995),
            (401, 983),
            (401, 899),
        ],
        "f5": [
            (97, 847),
            (376, 847),
            (365, 862),
            (360, 883),
            (192, 883),
            (180, 886),
            (171, 894),
            (167, 906),
            (167, 938),
            (97, 938),
        ],
        "home": [
            (174, 910),
            (178, 899),
            (188, 892),
            (264, 892),
            (264, 989),
            (188, 989),
            (178, 981),
            (174, 971),
        ],
        "calendar": _box(270, 892, 358, 989),
        # Include the narrow right-hand button caps and a little of the rim.
        "f11": _box(874, 332, 897, 469),
        "voice": _box(874, 518, 897, 598),
        "f12": _box(874, 638, 897, 774),
    }
    for upper, lower in (("up", "down"), ("f5", "f2")):
        zones[lower] = [
            (positionX, 1882 - positionY) for positionX, positionY in reversed(zones[upper])
        ]
    for leftSide, rightSide in (
        ("left", "right"),
        ("f5", "f7"),
        ("f2", "f3"),
        ("home", "email"),
        ("calendar", "contacts"),
    ):
        zones[rightSide] = [
            (937 - positionX, positionY) for positionX, positionY in reversed(zones[leftSide])
        ]

    # The secondary digit and punctuation legends belong to the same physical
    # keys. Row four has a four-column spacebar and a combined Ctrl/Chr key.
    seams = (
        (
            (97, 171, 246, 320, 395, 470, 545, 620, 694, 769, 842),
            (1036, 1036, 1037, 1037, 1039, 1040, 1039, 1037, 1037, 1036, 1035),
        ),
        (
            (98, 172, 247, 321, 396, 470, 545, 620, 694, 769, 841),
            (1137, 1138, 1140, 1141, 1142, 1142, 1142, 1141, 1140, 1138, 1136),
        ),
        (
            (100, 174, 248, 322, 396, 470, 545, 619, 693, 768, 840),
            (1238, 1241, 1243, 1245, 1246, 1246, 1246, 1245, 1243, 1241, 1237),
        ),
        (
            (106, 178, 251, 324, 397, 471, 544, 618, 691, 763, 835),
            (1338, 1343, 1346, 1348, 1349, 1350, 1349, 1348, 1346, 1343, 1338),
        ),
        (
            (148, 188, 257, 329, 399, 471, 542, 612, 683, 753, 791),
            (1434, 1443, 1447, 1450, 1452, 1452, 1452, 1450, 1447, 1443, 1434),
        ),
    )
    rows = (
        "qwertyuiop",
        (*"asdfghjkl", "backspace"),
        (*"zxcvbnm", "comma", "dot", "ret"),
        ("fn", "shift", "at", "spc", "apostrophe", "question", "ctrl"),
    )
    for row, (top, upper), (bottom, lower) in zip(rows, seams, seams[1:]):
        index = 0
        for key in row:
            if key == "spc":
                keySpan = 4
            else:
                keySpan = 1
            columnIndex = index + keySpan
            zones[key] = [
                (top[index] + 3, upper[index] + 3),
                (top[columnIndex] - 3, upper[columnIndex] + 3),
                (bottom[columnIndex] - 3, lower[columnIndex] - 3),
                (bottom[index] + 3, lower[index] - 3),
            ]
            index = columnIndex
    # The two corner caps follow the curve of the handset.
    zones["fn"] = [
        (109, 1342),
        (175, 1346),
        (185, 1440),
        (157, 1437),
        (140, 1428),
        (126, 1408),
        (116, 1381),
    ]
    zones["ctrl"] = [
        (766, 1346),
        (832, 1342),
        (825, 1382),
        (815, 1409),
        (800, 1429),
        (783, 1437),
        (756, 1440),
    ]
    return zones


_E71_LAYOUTS = {
    "542de2a9cdac774b1d4f55acb6e4770114c087c0924d871f1612621fd88cbd80": (937, 1678, _e71),
    "eecd2aad6de282c37a3ab19a0d3c9f8f024e2fa6c4a9af67283b30e5d287893a": (818, 1464, _e71Photo),
    "c5997f379c057c526b6b7e864a355c94d3806f4e56ee6e105644cba32176c04a": (937, 1678, _e71),
}

_LAYOUTS = {
    "4c8e3032347fa58f5caa141b5a018a4a9df27f0e6e6c0a9240a087f8eb76c3e4": (1024, 1536, _illustration),
    "fb5d462b6b76a3d6e64b217437a2f7a44ba8917f31d558e3f41223d0d1e9575d": (1024, 1536, _illustration),
    "2e8abd775bbbf52b7a8343678211195eb4779301eceddacf1ec5629ad4dab097": (1024, 1536, _illustration),
    "f7297b8551cbf4cd23506924668c6a3a5807a2a644fb18e99c83e3bac6eade34": (800, 1200, _photo),
}


def keyboardTemplateFor(path: str | Path, phone: Phone) -> dict[str, list[list[float]]] | None:
    """Return a fresh layout only when the phone and image bytes match."""
    layouts = {"E71": _E71_LAYOUTS, "E72": _LAYOUTS}.get(phone.title)
    if layouts is None:
        return None
    path = Path(path)
    try:
        if path.stat().st_size > 4_000_000:
            return None
        with path.open("rb") as stream:
            layout = layouts.get(file_digest(stream, "sha256").hexdigest())
    except OSError:
        return None
    if layout is None:
        return None
    width, height, create = layout
    return {
        key: [[positionX / width, positionY / height] for positionX, positionY in points]
        for key, points in create().items()
    }
