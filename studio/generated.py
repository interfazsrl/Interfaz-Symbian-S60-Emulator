"""Hit maps for the 1024 by 1536 Interfaz front illustrations."""

from hashlib import file_digest
from pathlib import Path

from .devices import Phone
from .templates import _black, _box, _nokia6600, _pad, _place, _sides, _silver, _slide


def _silverAt(centerX, centerY, scaleX, scaleY):
    # The silver faceplates in these illustrations have slightly different
    # proportions. Keep both the outer chrome keys and the OK key aligned.
    return {
        key: [
            (centerX + (positionX - 399) * scaleX, centerY + (positionY - 775) * scaleY)
            for positionX, positionY in vertices
        ]
        for key, vertices in _silver().items()
    }


def _n958gbClosed():
    return (
        {"display": _box(208, 248, 813, 1046)}
        | _place(_black(), 400, 795, 512, 1282, 1.59)
        | _sides(843, 884, (491, 663), (944, 1061), (1132, 1292))
    )


def _n958gbKeypad():
    return (
        {"display": _box(263, 185, 761, 830)}
        | _place(_black(), 400, 795, 512, 1018, 1.32)
        | _sides(782, 818, (728, 867), (1093, 1185), (1243, 1367))
        | _slide(294, 434, 441, 730, (1174, 1243, 1309, 1374, 1447))
    )


def _n95Closed():
    return (
        {"display": _box(209, 288, 811, 990)}
        | _silverAt(510, 1242, 1.78, 1.74)
        | _sides(855, 893, (503, 677), (931, 1059), (1124, 1280))
    )


def _n95Keypad():
    return (
        {"display": _box(276, 217, 746, 792)}
        | _silverAt(511, 984, 1.44, 1.40)
        | _sides(791, 821, (706, 846), (1068, 1170), (1218, 1354))
        | _slide(288, 434, 438, 735, (1155, 1229, 1291, 1354, 1431))
    )


def _n95Media():
    return (
        {
            "display": _box(242, 395, 781, 1063),
            "prev": [(262, 246), (262, 141), (267, 124), (280, 114), (389, 112), (389, 244)],
            "stop": _box(391, 112, 511, 243),
            "play": _box(513, 112, 633, 243),
            "next": [(635, 244), (635, 112), (744, 114), (757, 124), (762, 141), (762, 246)],
        }
        | _silverAt(512, 1291, 1.62, 1.60)
        | _sides(825, 862, (454, 613), (857, 970), (1027, 1173))
    )


def _digits(columns, rows, radius=30):
    """Straight buttons with a curved outside edge at the bottom of the case."""
    zones = {}
    for (top, bottom), line in zip(rows, ("123", "456", "789", ("f9", "0", "f10"))):
        for (left, right), key in zip(columns, line):
            points = _box(left, top, right, bottom)
            if key == "f9":
                points[-1:] = [
                    (left + radius, bottom),
                    (left + radius * 0.3, bottom - radius * 0.3),
                    (left, bottom - radius),
                ]
            elif key == "f10":
                points[2:3] = [
                    (right, bottom - radius),
                    (right - radius * 0.3, bottom - radius * 0.3),
                    (right - radius, bottom),
                ]
            zones[key] = points
    return zones


def _n73():
    nav = {
        "display": _box(279, 231, 743, 829),
        "f5": [(289, 1019), (291, 991), (306, 966), (329, 958), (469, 958), (469, 1019)],
        "f2": [(289, 1026), (469, 1026), (469, 1088), (318, 1088), (299, 1077), (290, 1057)],
        "f8": [(271, 1055), (288, 1083), (313, 1094), (313, 1215), (271, 1213)],
        "edit": [
            (271, 1223),
            (313, 1224),
            (313, 1320),
            (322, 1341),
            (345, 1355),
            (365, 1358),
            (365, 1370),
            (322, 1368),
            (293, 1357),
            (276, 1338),
            (271, 1319),
        ],
    }
    for leftKey, rightKey in (
        ("f5", "f7"),
        ("f2", "f3"),
        ("f8", "multimedia"),
        ("edit", "backspace"),
    ):
        nav[rightKey] = [
            (1024 - positionX, positionY) for positionX, positionY in reversed(nav[leftKey])
        ]
    return (
        nav
        | _pad(512, 1022, 45, 21, joystick=True)
        | _digits(
            ((319, 444), (449, 573), (578, 704)),
            ((1094, 1155), (1160, 1220), (1224, 1284), (1289, 1352)),
        )
    )


def _twistKeys():
    nav = _pad(512, 916, 41, 20)
    nav.update(
        {
            "f8": [(247, 846), (316, 846), (316, 986), (283, 986), (261, 978), (247, 958)],
            "backspace": _box(710, 846, 777, 912),
            "edit": [(710, 921), (777, 921), (777, 956), (764, 977), (747, 986), (710, 986)],
            "f5": [(322, 846), (511, 846), (511, 872), (469, 872), (467, 913), (322, 913)],
        }
    )
    nav["f7"] = [(1024 - positionX, positionY) for positionX, positionY in reversed(nav["f5"])]
    nav["f2"] = [(positionX, 1832 - positionY) for positionX, positionY in reversed(nav["f5"])]
    nav["f3"] = [(positionX, 1832 - positionY) for positionX, positionY in reversed(nav["f7"])]
    return nav


def _3250Keypad():
    return (
        {"display": _box(274, 306, 749, 788)}
        | _twistKeys()
        | _digits(
            ((250, 422), (427, 599), (604, 776)),
            ((1070, 1139), (1144, 1210), (1215, 1283), (1289, 1356)),
            36,
        )
    )


def _3250Media():
    return {
        "display": _box(281, 318, 743, 852),
        "prev": [
            (263, 1194),
            (269, 1175),
            (289, 1161),
            (385, 1161),
            (385, 1230),
            (291, 1230),
            (272, 1217),
        ],
        "play": _box(392, 1161, 510, 1230),
        "stop": _box(517, 1161, 635, 1230),
        "next": [
            (642, 1161),
            (734, 1161),
            (754, 1173),
            (764, 1194),
            (757, 1215),
            (737, 1230),
            (642, 1230),
        ],
    } | _place(_twistKeys(), 512, 916, 512, 968, 0.97)


def _6600():
    keys = _place(_nokia6600(), 399, 782, 512, 1000, 1.28)
    keys["display"] = _box(293, 347, 730, 854)
    return keys


def _5800Burgundy():
    return {
        "display": _box(240, 307, 783, 1245),
        "multimedia": _box(707, 220, 758, 265),
        "f2": [
            (274, 1343),
            (279, 1331),
            (291, 1326),
            (414, 1326),
            (414, 1360),
            (291, 1360),
            (279, 1355),
        ],
        "f8": _box(421, 1326, 601, 1360),
        "f3": [
            (608, 1326),
            (732, 1326),
            (744, 1331),
            (749, 1343),
            (744, 1355),
            (732, 1360),
            (608, 1360),
        ],
    }


def _5800Silver():
    keys = _place(_5800Burgundy(), 512, 1343, 512, 1325, 0.97)
    keys["display"] = _box(249, 323, 776, 1228)
    keys["multimedia"] = _box(695, 242, 744, 285)
    return keys


def _n958gbMedia():
    return (
        {
            "display": _box(229, 315, 794, 1060),
            "prev": _box(270, 63, 389, 162),
            "stop": _box(391, 63, 509, 159),
            "play": _box(511, 63, 628, 159),
            "next": _box(630, 63, 748, 162),
        }
        | _place(_black(), 400, 795, 512, 1271, 1.51)
        | _sides(818, 857, (543, 699), (932, 1041), (1134, 1283))
    )


_LAYOUTS = {
    "4b05ed53d3eda426a63373aadb68b30de31d5785c9e3ab51fcaac86750d1e13f": (
        ("RM-320",),
        _n958gbMedia,
    ),
    "5fb6229fee90b8db5804c41f8082fc3521d8e57e2a5bdf7ae3fa944a47643b8b": (("NHL-10",), _6600),
    "72af300f7046a37ac22e16cf0246e873db5344f7d8265184a145b58a9014d1a4": (
        ("RM-356",),
        _5800Burgundy,
    ),
    "df06a50d03ffe42e6344e3ebd45da1a1bbfadf0cf6448702c20f1818bf073f08": (("RM-356",), _5800Silver),
    "8ad7674e5fcbc2e1d1bb83ed56af967775131c0935411c828e47c9e20d69f309": (
        ("RM-320",),
        _n958gbClosed,
    ),
    "00c30b7b6a3ab9230339733e94dccaa6c219a63700ea2ccfc9f59c7bd726dc56": (
        ("RM-320",),
        _n958gbKeypad,
    ),
    "8a30da734204c4da695770ebee625a36a78f706a1a31006624bdfa1447f588ad": (("RM-159",), _n95Closed),
    "ab68530579912a9ad332b5c5ae1fafb41be2f4bda99452c74e7ed19ff0321908": (("RM-159",), _n95Keypad),
    "797a4df648375a5efd1c3dc4f19991f2cafc993b917c865ecaad9c01fb4a05cd": (
        ("RM-159", "RM-320"),
        _n95Media,
    ),
    "f65e75933c4d1be1e3a59431d1cc956bf2f1adf01f018ad827d0cc5fabd5903a": (("RM-132",), _n73),
    "488447e79d6cef1f34dfff026c4ebcec96d7268abca2c85cc58b05e67584acd9": (("RM-38",), _3250Keypad),
    "78a278cf78c10fd8f9aa8b8ac79836dd907aa568f1633f61d4ea7877cb50624b": (("RM-38",), _3250Media),
}


def generatedTemplateFor(path: str | Path, phone: Phone) -> dict[str, list[list[float]]] | None:
    """Match exact image bytes so unrelated artwork keeps its own layout."""
    path = Path(path)
    try:
        if path.stat().st_size > 4_000_000:
            return None
        with path.open("rb") as stream:
            layout = _LAYOUTS.get(file_digest(stream, "sha256").hexdigest())
    except OSError:
        return None
    if layout is None or phone.code not in layout[0]:
        return None
    return {
        key: [[positionX / 1024, positionY / 1536] for positionX, positionY in points]
        for key, points in layout[1]().items()
    }
