"""N93 skins. Coordinates are measured on the artwork before any manual rotation."""

from hashlib import file_digest
from pathlib import Path

from .skins import rect


def _box(positionX, positionY, right, bottom):
    return rect(positionX, positionY, right - positionX, bottom - positionY)


def _pad(positionX, positionY, width, height, centre):
    # Split the metal rim along its diagonals, leaving the middle independent.
    halfWidth, halfHeight = width / 2, height / 2
    outer = [
        (positionX - halfWidth, positionY - halfHeight),
        (positionX + halfWidth, positionY - halfHeight),
        (positionX + halfWidth, positionY + halfHeight),
        (positionX - halfWidth, positionY + halfHeight),
    ]
    inner = _box(positionX - centre, positionY - centre, positionX + centre, positionY + centre)
    zones = {"f6": inner}
    for index, key in enumerate(("up", "right", "down", "left")):
        nextIndex = (index + 1) % 4
        zones[key] = [outer[index], outer[nextIndex], inner[nextIndex], inner[index]]
    return zones


def _grid(zones, columnEdges, rowEdges, rows):
    for row, topEdge, bottomEdge in zip(rows, rowEdges[:-1], rowEdges[1:], strict=True):
        for key, leftEdge, rightEdge in zip(row, columnEdges[:-1], columnEdges[1:], strict=True):
            zones[key] = _box(leftEdge + 1, topEdge + 1, rightEdge - 1, bottomEdge - 1)


def _open():
    zones = _pad(361, 1382, 163, 154, 32)
    zones.update(
        {
            "display": _box(139, 199, 585, 758),
            "display-right": _box(132, 103, 218, 156),
            "display-left": _box(506, 103, 593, 156),
            "f5": [(175, 1318), (192, 1305), (291, 1305), (276, 1332), (271, 1379), (175, 1379)],
            "f2": [(175, 1385), (271, 1385), (276, 1436), (290, 1459), (191, 1459), (175, 1440)],
            "f16": _box(650, 1017, 677, 1176),
            "camera-mode": _box(641, 1383, 661, 1439),
            "flash": _box(641, 1444, 661, 1493),
        }
    )
    for leftSide, rightSide in (("f5", "f7"), ("f2", "f3")):
        zones[rightSide] = [
            (722 - positionX, positionY) for positionX, positionY in reversed(zones[leftSide])
        ]
    # Bevels beside the D-pad do not belong to the call keys.
    for key in ("f5", "f2"):
        zones[key] = [(min(277, positionX), positionY) for positionX, positionY in zones[key]]
    for key in ("f7", "f3"):
        zones[key] = [(max(445, positionX), positionY) for positionX, positionY in zones[key]]
    _grid(
        zones, (172, 260, 362, 463, 552), (1490, 1554), [("edit", "f8", "multimedia", "backspace")]
    )
    _grid(
        zones,
        (170, 293, 430, 553),
        (1627, 1711, 1795, 1878, 1960),
        ["123", "456", "789", ("f9", "0", "f10")],
    )
    return zones


def _landscape():
    # The body turns sideways under the screen. Only the exposed parts of
    # the upper row are clickable. D-pad directions follow the visible LCD.
    zones = _pad(589, 681, 148, 143, 30)
    zones.update(
        {
            "display": _box(633, 93, 1175, 475),
            # In Landscape the top command is the right softkey (Exit).
            "display-right": _box(1215, 93, 1266, 161),
            "display-left": _box(1215, 411, 1266, 477),
            "f5": _box(515, 762, 587, 851),
            "f2": _box(592, 762, 665, 851),
            "f7": _box(515, 547, 587, 603),
            "f3": _box(592, 547, 665, 603),
            "f16": _box(217, 390, 387, 422),
        }
    )
    _grid(
        zones,
        (694, 759),
        (546, 592, 684, 776, 853),
        [("backspace",), ("multimedia",), ("f8",), ("edit",)],
    )
    _grid(
        zones,
        (834, 919, 1004, 1091, 1175),
        (546, 625, 744, 856),
        [("3", "6", "9", "f10"), "2580", ("1", "4", "7", "f9")],
    )
    return zones


def _camera():
    zones = _pad(1083, 398, 101, 103, 21)
    zones.update(
        {
            "display": _box(223, 89, 730, 462),
            "display-right": _box(128, 81, 181, 154),
            "display-left": _box(128, 393, 181, 467),
            "f16": rect(984, 121, 106, 106, True),
            "zoom-in": [
                (953, 128),
                (968, 101),
                (1000, 86),
                (1076, 86),
                (1104, 113),
                (1145, 152),
                (1145, 173),
                (1094, 173),
                (1084, 135),
                (1060, 116),
                (1010, 116),
                (980, 142),
                (978, 173),
                (948, 173),
            ],
            "camera-mode": _box(1048, 469, 1113, 517),
            "flash": _box(1048, 520, 1113, 567),
        }
    )
    zones["zoom-out"] = [
        (positionX, 348 - positionY) for positionX, positionY in reversed(zones["zoom-in"])
    ]
    return zones


def _place(zones, centerX, centerY, scaleX, scaleY, positionX, positionY):
    return {
        key: [
            [positionX + (pointX - centerX) * scaleX, positionY + (pointY - centerY) * scaleY]
            for pointX, pointY in vertices
        ]
        for key, vertices in zones.items()
    }


def _openPhoto():
    zones = _place(_open(), 361, 1382, 0.484, 0.527, 389, 743)
    zones.update(
        display=_box(291, 152, 496, 413),
        **{
            "display-right": _box(286, 103, 327, 131),
            "display-left": _box(461, 103, 498, 131),
            "f16": _box(527, 546, 541, 632),
        },
    )
    return zones


def _landscapePhoto():
    zones = _place(_landscape(), 589, 681, 0.481, 0.49, 380, 363)
    zones.update(
        display=_box(406, 73, 659, 261),
        **{
            "display-right": _box(681, 72, 708, 105),
            "display-left": _box(681, 230, 708, 263),
            "f16": _box(201, 218, 291, 237),
        },
    )
    return zones


def _cameraPhoto():
    zones = _place(_camera(), 1083, 398, 0.312, 0.312, 333, 243)
    zones.update(
        display=_box(71, 150, 222, 266),
        **{
            "display-right": _box(44, 147, 61, 169),
            "display-left": _box(44, 243, 61, 265),
            "camera-mode": _box(322, 264, 341, 279),
            "flash": _box(322, 281, 341, 296),
        },
    )
    return zones


_ART = {
    "5fd6a5c11e834ef3601892d3e984f101958ee14047070519ac8af565b7303cf1": ("Open", 724, 2172, _open),
    "d23f268d79d3b1bf432ca2e4e513e5189d09a331277b4f4d12fef3caba96689a": (
        "Landscape",
        1536,
        1024,
        _landscape,
    ),
    "5196cf543ca5e41b8cdde19f12f6da09f50fde603b31b2f1e71c72b5c96a67ab": (
        "Camera 90",
        1254,
        1254,
        _camera,
    ),
    "abf12c52df1b542a4f27a6027077e8ada0ad58417e13e317cde44ebe3c25041c": ("Open", 724, 2172, _open),
    "73dd65e52549d4965fd75da61bac3d01daa545af5893238279174f98b7972470": (
        "Landscape",
        1536,
        1024,
        _landscape,
    ),
    "5e5353ebcccc8d2852cfbc7bc9bacfa0158a3716cba14f0f4109f7d22f1c032b": (
        "Camera 90",
        1254,
        1254,
        _camera,
    ),
    "dd2e3aff09dfbaa6e25898b76530e060924e79fca77533fbff283a5a8df3e3d6": (
        "Open",
        800,
        1200,
        _openPhoto,
    ),
    "137a6af35ba86e75ec56e22ff3356bd68f8d68385e0b25d95ced70bb738c4e89": (
        "Landscape",
        900,
        600,
        _landscapePhoto,
    ),
    "1c9a8c28dde704477b334607bcb0b4da68746dc9008b0a8e66911ec4d75a731b": (
        "Camera 90",
        400,
        600,
        _cameraPhoto,
    ),
}


def _layout(path):
    path = Path(path)
    try:
        if path.stat().st_size <= 4_000_000:
            with path.open("rb") as imageFile:
                return _ART.get(file_digest(imageFile, "sha256").hexdigest())
    except OSError:
        return None


def foldView(path):
    layout = _layout(path)
    if layout:
        return layout[0]
    else:
        return None


def _normalized(layout):
    _, width, height, create = layout
    return {
        key: [[positionX / width, positionY / height] for positionX, positionY in vertices]
        for key, vertices in create().items()
    }


def foldTemplate(path):
    layout = _layout(path)
    if layout:
        return _normalized(layout)
    else:
        return None


def restoreFlipKeys(view, image, zones):
    """Correct the two old default regions on saved skins, preserving hand-drawn keys."""
    for layout in _ART.values():
        if layout[:3] != (view, image.width(), image.height()):
            continue
        defaults = _normalized(layout)
        if (
            zones.get("display-left") == defaults["display-right"]
            and zones.get("display-right") == defaults["display-left"]
        ):
            return {
                **zones,
                "display-right": zones["display-left"],
                "display-left": zones["display-right"],
            }
        break
    return zones
