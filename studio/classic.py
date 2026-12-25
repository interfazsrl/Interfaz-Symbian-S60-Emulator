"""Hit maps for Nokia 3650 and 6630 front views and illustrations."""

from hashlib import file_digest
from math import cos, sin, tau
from pathlib import Path

from .devices import Phone
from .templates import _box, _pad, _place


def _circle(centerX, centerY, radius):
    return [
        (centerX + radius * cos(index * tau / 16), centerY + radius * sin(index * tau / 16))
        for index in range(16)
    ]


def _ring():
    # The 3650 uses the outside ring for numbers. Star and hash sit inside it.
    zones = {
        "f5": [(266, 734), (276, 727), (351, 731), (359, 734), (371, 757), (334, 755), (295, 747)],
        "f2": _circle(253, 782, 23),
        "edit": _circle(235, 846, 15),
        "backspace": _circle(564, 848, 15),
        "1": [(271, 846), (285, 825), (307, 805), (334, 843), (314, 869)],
        "2": [(251, 917), (254, 891), (262, 864), (306, 884), (300, 917)],
        "3": [(251, 937), (301, 934), (309, 966), (269, 990), (258, 965)],
        "4": [(279, 1005), (319, 981), (343, 1002), (320, 1045), (296, 1026)],
        "5": [(335, 1053), (358, 1012), (390, 1020), (389, 1068), (365, 1065)],
        "f9": [
            (321, 894),
            (349, 908),
            (357, 917),
            (357, 931),
            (352, 938),
            (325, 955),
            (320, 951),
            (316, 936),
            (316, 912),
        ],
        "f8": [
            (368, 994),
            (385, 967),
            (391, 963),
            (400, 962),
            (410, 964),
            (417, 971),
            (430, 995),
            (427, 999),
            (411, 1003),
            (391, 1003),
            (371, 999),
        ],
    }
    for left, right in (
        ("f5", "f7"),
        ("f2", "f3"),
        ("1", "0"),
        ("2", "9"),
        ("3", "8"),
        ("4", "7"),
        ("5", "6"),
        ("f9", "f10"),
    ):
        zones[right] = [
            (800 - positionX, positionY) for positionX, positionY in reversed(zones[left])
        ]
    return zones | _pad(400, 835, 54, 30, joystick=True)


def _curved():
    # The sides of the 6630 buttons slope towards the center of the phone.
    zones = {
        "f2": [
            (162, 831),
            (165, 805),
            (177, 764),
            (184, 749),
            (190, 750),
            (203, 766),
            (207, 781),
            (211, 858),
        ],
        "f5": [(233, 762), (329, 762), (327, 853), (237, 812)],
        "f8": [
            (162, 838),
            (211, 866),
            (222, 1001),
            (211, 990),
            (194, 963),
            (178, 931),
            (166, 898),
            (162, 866),
        ],
        "edit": [(578, 929), (618, 929), (605, 958), (590, 983), (573, 1002)],
        "backspace": [(582, 867), (632, 838), (630, 877), (622, 923), (578, 923)],
        "1": [(238, 820), (329, 861), (332, 917), (241, 877)],
        "2": [
            (334, 865),
            (354, 876),
            (374, 882),
            (396, 884),
            (418, 882),
            (438, 876),
            (458, 865),
            (456, 918),
            (431, 925),
            (396, 928),
            (362, 925),
            (336, 918),
        ],
        "4": [(242, 885), (333, 923), (335, 970), (245, 936)],
        "5": [
            (337, 924),
            (365, 931),
            (396, 933),
            (427, 931),
            (455, 924),
            (453, 971),
            (426, 976),
            (396, 978),
            (366, 976),
            (339, 971),
        ],
        "7": [(246, 943), (335, 975), (338, 1021), (250, 990)],
        "8": [
            (340, 976),
            (366, 981),
            (396, 983),
            (426, 981),
            (452, 976),
            (450, 1023),
            (426, 1028),
            (396, 1030),
            (366, 1028),
            (342, 1023),
        ],
        "f9": [(251, 997), (338, 1027), (341, 1075), (313, 1066), (281, 1053), (253, 1034)],
        "0": [
            (343, 1029),
            (367, 1033),
            (396, 1034),
            (425, 1033),
            (449, 1029),
            (447, 1076),
            (425, 1080),
            (396, 1082),
            (367, 1080),
            (345, 1076),
        ],
    }
    for left, right in (
        ("f2", "f3"),
        ("f5", "f7"),
        ("1", "3"),
        ("4", "6"),
        ("7", "9"),
        ("f9", "f10"),
    ):
        zones[right] = [
            (792 - positionX, positionY) for positionX, positionY in reversed(zones[left])
        ]
    return zones | _pad(396, 816, 57, 25)


# Model, width, display rectangle, center of Select and scaling of the keys.
# All original and illustrated files have a 2:3 aspect ratio.
_VIEWS = {
    "1ae024d8a1bbbaf089539429fd1a287e65427653a79e2c25543dcadec8a0e805": (
        "3650",
        400,
        (134, 183, 266, 339),
        200,
        409,
        0.497,
    ),
    "8473f485805591de41668cd12128cf797bf15e79e3e40bb9d683c9aadd0eb101": (
        "3650",
        800,
        (271, 386, 534, 695),
        400,
        835,
        1.0,
    ),
    "72283a5c7644c148f1529625a7f29081792376821909a77673d0fb9c7b29832b": (
        "3650",
        1024,
        (328, 414, 696, 827),
        512,
        1026,
        1.39,
    ),
    "76d986254b079445c565433dbfc740fc3959cec61d3817456a9abd6b66647906": (
        "3650",
        1024,
        (326, 427, 698, 851),
        512,
        1052,
        1.40,
    ),
    "6f4800999d40c007dc0f8164c10cd8f38fb7072ff125f012fa1f236f1beebc25": (
        "6630",
        800,
        (243, 293, 562, 680),
        396,
        816,
        1.0,
    ),
    "b37f4a3080ac8534e742890427f69b5cd4304baa293381658226c0373b3a8712": (
        "6630",
        1024,
        (288, 378, 731, 876),
        508,
        1047,
        1.29,
    ),
}


def classicTemplateFor(path: str | Path, phone: Phone) -> dict[str, list[list[float]]] | None:
    if phone.title not in ("3650", "6630"):
        return None
    path = Path(path)
    try:
        if path.stat().st_size > 4_000_000:
            return None
        with path.open("rb") as stream:
            view = _VIEWS.get(file_digest(stream, "sha256").hexdigest())
    except OSError:
        return None
    if view is None or view[0] != phone.title:
        return None
    model, width, display, centerX, centerY, scale = view
    if model == "3650":
        keys = _place(_ring(), 400, 835, centerX, centerY, scale)
    else:
        keys = _place(_curved(), 396, 816, centerX, centerY, scale)
    zones = {"display": _box(*display)} | keys
    height = width * 3 // 2
    return {
        name: [[positionX / width, positionY / height] for positionX, positionY in points]
        for name, points in zones.items()
    }
