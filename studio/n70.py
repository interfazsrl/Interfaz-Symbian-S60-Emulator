"""Nokia N70 RM-84. Coordinates include the margin around each front photo."""

from hashlib import file_digest
from pathlib import Path

from .templates import _box, _pad


def _numbers(columns, heights):
    # The outer columns bend toward the edges on the actual keymat.
    result = {}
    for row, keys in enumerate(
        (("1", "2", "3"), ("4", "5", "6"), ("7", "8", "9"), ("f9", "0", "f10"))
    ):
        for column, key in enumerate(keys):
            left, right = columns[column : column + 2]
            topLeft, topRight = heights[row][column : column + 2]
            bottomLeft, bottomRight = heights[row + 1][column : column + 2]
            result[key] = [
                (left + 1, topLeft + 1),
                (right - 1, topRight + 1),
                (right - 1, bottomRight - 1),
                (left + 1, bottomLeft - 1),
            ]
    return result


def _original():
    keys = {
        "display": _box(135, 189, 362, 458),
        "f5": [(128, 537), (129, 520), (134, 511), (144, 504), (159, 502), (207, 501), (208, 538)],
        "f7": [(291, 502), (345, 503), (359, 506), (369, 520), (370, 536), (291, 538)],
        "f2": [(128, 540), (207, 541), (207, 576), (155, 573), (128, 570)],
        "f3": [(291, 541), (370, 538), (370, 569), (345, 573), (291, 576)],
        "f8": [(128, 572), (153, 575), (153, 637), (128, 633)],
        "edit": [(128, 635), (153, 639), (153, 696), (139, 692), (131, 684), (128, 674)],
        "multimedia": [(346, 575), (371, 571), (371, 632), (346, 636)],
        "backspace": [(346, 638), (371, 634), (371, 676), (366, 688), (357, 694), (346, 696)],
        "f16": _box(393, 512, 414, 563),
    }
    return (
        keys
        | _pad(249, 539, 39, 15)
        | _numbers(
            (155, 218, 281, 345),
            (
                (575, 580, 580, 575),
                (606, 610, 610, 606),
                (639, 643, 643, 639),
                (671, 676, 676, 671),
                (697, 705, 705, 697),
            ),
        )
    )


def _silver():
    keys = {
        "display": _box(226, 342, 746, 924),
        "f5": [
            (212, 1097),
            (213, 1069),
            (219, 1052),
            (233, 1036),
            (250, 1028),
            (270, 1025),
            (400, 1020),
            (384, 1047),
            (380, 1074),
            (380, 1102),
        ],
        "f7": [
            (572, 1020),
            (710, 1026),
            (727, 1030),
            (745, 1043),
            (755, 1059),
            (760, 1076),
            (760, 1096),
            (593, 1102),
            (590, 1064),
            (584, 1043),
        ],
        "f2": [
            (213, 1104),
            (380, 1109),
            (383, 1140),
            (389, 1164),
            (402, 1184),
            (278, 1178),
            (213, 1172),
        ],
        "f3": [
            (593, 1108),
            (759, 1102),
            (759, 1170),
            (696, 1177),
            (571, 1184),
            (584, 1164),
            (591, 1144),
        ],
        "f8": [(213, 1178), (269, 1184), (269, 1327), (213, 1321)],
        "edit": [
            (213, 1327),
            (269, 1333),
            (269, 1473),
            (250, 1470),
            (232, 1461),
            (219, 1446),
            (213, 1426),
        ],
        "multimedia": [(705, 1182), (759, 1176), (759, 1318), (705, 1324)],
        "backspace": [
            (705, 1330),
            (759, 1325),
            (760, 1423),
            (755, 1441),
            (743, 1457),
            (728, 1467),
            (705, 1472),
        ],
        "f16": _box(821, 1042, 865, 1160),
    }
    return (
        keys
        | _pad(486, 1102, 86, 37)
        | _numbers(
            (276, 418, 557, 699),
            (
                (1184, 1192, 1192, 1183),
                (1255, 1262, 1262, 1253),
                (1330, 1338, 1338, 1329),
                (1407, 1415, 1415, 1405),
                (1475, 1490, 1490, 1475),
            ),
        )
    )


_MAPS = {
    "a9b7a3042cb03dc27ab9ba7f5ef2da119432d963cd30f58654fd0ef332edda77": (481, 800, _original),
    "c447da62f8754481accbd582ed610f95975e954671add55954b6589bd963eaf0": (972, 1618, _silver),
}


def n70TemplateFor(path, phone):
    if phone.code != "RM-84":
        return None
    path = Path(path)
    try:
        if path.stat().st_size > 4_000_000:
            return None
        with path.open("rb") as sourceFile:
            spec = _MAPS.get(file_digest(sourceFile, "sha256").hexdigest())
    except OSError:
        return None
    if not spec:
        return None
    width, height, layout = spec
    return {
        key: [[positionX / width, positionY / height] for positionX, positionY in points]
        for key, points in layout().items()
    }
