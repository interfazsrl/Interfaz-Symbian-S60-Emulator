"""Front controls traced on the original 800 x 1200 photographs."""

from hashlib import file_digest
from pathlib import Path

from .devices import Phone
from .generated import _digits
from .templates import _box, _mirrorLeft, _pad, _place


def _n73():
    keys = {
        "display": _box(219, 178, 579, 650),
        "f5": [
            (225, 795),
            (226, 771),
            (230, 758),
            (241, 748),
            (254, 745),
            (398, 745),
            (398, 761),
            (366, 761),
            (360, 775),
            (360, 795),
        ],
        "f2": [
            (225, 800),
            (360, 800),
            (360, 817),
            (367, 833),
            (398, 833),
            (398, 849),
            (251, 849),
            (238, 845),
            (228, 834),
            (225, 823),
        ],
        "f8": [(211, 822), (219, 840), (232, 849), (245, 853), (245, 947), (211, 945)],
        "edit": [
            (211, 953),
            (245, 954),
            (245, 1030),
            (251, 1045),
            (263, 1055),
            (290, 1059),
            (290, 1069),
            (247, 1065),
            (228, 1057),
            (217, 1046),
            (211, 1027),
        ],
    }
    _mirrorLeft(keys, 400)
    return (
        keys
        | _pad(400, 797, 35, 18, joystick=True)
        | _digits(
            ((250, 348), (351, 448), (451, 549)),
            ((854, 901), (905, 952), (956, 1002), (1006, 1054)),
            24,
        )
    )


def _twist():
    # The upper half is the same on both 3250 photos, offset by a few pixels.
    keys = {
        "display": _box(255, 300, 563, 664),
        "f8": [(238, 699), (281, 699), (281, 792), (260, 792), (246, 786), (238, 773)],
        "backspace": _box(536, 699, 580, 743),
        "edit": [(536, 748), (580, 748), (580, 772), (574, 785), (561, 791), (536, 792)],
        "f5": [(286, 699), (408, 699), (408, 715), (380, 715), (379, 743), (286, 743)],
    }
    keys["f7"] = [(818 - positionX, positionY) for positionX, positionY in reversed(keys["f5"])]
    for upper, lower in (("f5", "f2"), ("f7", "f3")):
        keys[lower] = [
            (positionX, 1490 - positionY) for positionX, positionY in reversed(keys[upper])
        ]
    return keys | _pad(409, 745, 28, 12)


def _3250Keypad():
    return _twist() | _digits(
        ((240, 351), (354, 465), (469, 580)), ((846, 889), (894, 936), (940, 983), (987, 1030)), 23
    )


def _3250Media():
    # Play and Stop are reversed relative to the N95.
    return _place(_twist(), 409, 745, 406, 740, 1) | {
        "prev": [
            (239, 894),
            (243, 881),
            (256, 871),
            (320, 870),
            (320, 918),
            (257, 918),
            (244, 909),
        ],
        "play": _box(325, 870, 403, 918),
        "stop": _box(408, 871, 487, 919),
        "next": [
            (492, 872),
            (554, 872),
            (567, 879),
            (575, 895),
            (569, 910),
            (556, 919),
            (492, 919),
        ],
    }


def _5800Burgundy():
    return {
        "display": _box(237, 328, 572, 917),
        "multimedia": _box(522, 272, 553, 300),
        "f2": [(258, 977), (261, 970), (267, 967), (344, 967), (344, 987), (267, 987), (261, 984)],
        "f8": _box(348, 967, 459, 987),
        "f3": [(463, 967), (539, 967), (546, 970), (550, 977), (546, 984), (539, 987), (463, 987)],
    }


def _5800Silver():
    keys = _place(_5800Burgundy(), 404, 977, 404, 985, 1.03)
    keys["display"] = _box(235, 310, 581, 921)
    keys["multimedia"] = _box(529, 253, 561, 282)
    return keys


# Keys correspond to the library's ORIGINALS entries. Match image contents
# so that renamed photos still work, while edits need a new alignment.
_LAYOUTS = {
    "3250-keypad": (
        "RM-38",
        _3250Keypad,
        "d7b7e350769ac1bd4728192af76c447d8527421b211fd991cdbcc77fa89d68ef",
    ),
    "3250-media": (
        "RM-38",
        _3250Media,
        "a213c6e64ce1eae52bc467ff70d1dd4ac8ba03ef35cd443464f1a080c5660150",
    ),
    "N73": ("RM-132", _n73, "2f890ba81e12e1237341b5f5f22a7412f25568269c794f5f310f25d57b30f14a"),
    "5800-burgundy": (
        "RM-356",
        _5800Burgundy,
        "91eeea3b0f35fd8e6828aac2f24bead65e6d07821c9fd7c4ed43c4b0622e7a52",
    ),
    "5800-silver": (
        "RM-356",
        _5800Silver,
        "6ba1795628becc273bfab5d746e0b70c77c8ad0db7119df1b205b73a481a161c",
    ),
}


def originalsTemplateFor(path: str | Path, phone: Phone) -> dict[str, list[list[float]]] | None:
    candidates = {
        digest: create for code, create, digest in _LAYOUTS.values() if code == phone.code
    }
    if not candidates:
        return None
    path = Path(path)
    try:
        if path.stat().st_size > 2_000_000:
            return None
        with path.open("rb") as stream:
            create = candidates.get(file_digest(stream, "sha256").hexdigest())
    except OSError:
        return None
    if create is None:
        return None
    return {
        key: [[positionX / 800, positionY / 1200] for positionX, positionY in points]
        for key, points in create().items()
    }
