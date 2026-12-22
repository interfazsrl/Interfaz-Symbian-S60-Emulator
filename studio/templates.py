"""Editable hit maps traced in original photo coordinates, including padding."""
from hashlib import file_digest
from pathlib import Path

from .devices import Phone


def _box(x1, y1, x2, y2):
    return [(x1, y1), (x2, y1), (x2, y2), (x1, y2)]


def _pad(cx, cy, outer, inner, joystick=False):
    """The four directions share their inside edge with the Select button."""
    def edge(r):
        if joystick:
            return [(-.71*r, -.71*r), (-.38*r, -.92*r), (.38*r, -.92*r), (.71*r, -.71*r)]
        return [(-.9*r, -.9*r), (-.68*r, -r), (.68*r, -r), (.9*r, -.9*r)]

    outside, inside = edge(outer), edge(inner)
    result = {"f6": []}
    for key in ("up", "right", "down", "left"):
        result[key] = [(cx+x, cy+y) for x, y in outside + inside[::-1]]
        result["f6"].extend((cx+x, cy+y) for x, y in inside[:-1])
        outside = [(-y, x) for x, y in outside]
        inside = [(-y, x) for x, y in inside]
    return result


def _mirror_left(zones, center):
    for left, right in (("f5", "f7"), ("f2", "f3"), ("f8", "multimedia"),
                        ("edit", "backspace")):
        zones[right] = [(2*center - x, y) for x, y in reversed(zones[left])]


def _silver():
    # N95. The thin strip below the navigation pad is split between Edit and C.
    keys = _pad(399, 775, 54, 25)
    keys.update({
        "f5": [(233,779),(233,733),(238,720),(248,713),(260,710),(399,710),
               (399,718),(287,720),(274,725),(269,736),(269,779)],
        "f8": [(272,738),(277,727),(288,723),(348,723),(342,735),(342,811),
               (347,824),(286,821),(277,817),(272,809)],
        "f2": [(233,785),(269,785),(269,809),(275,819),(289,825),(288,849),
               (259,846),(246,842),(237,832),(233,819)],
        "edit": [(294,825),(343,829),(358,833),(398,833),(398,855),(294,852)],
    })
    _mirror_left(keys, 399)
    return keys


def _black():
    # N95 8GB. The dark keys are laid out differently around the pad.
    keys = _pad(400, 795, 57, 29)
    keys.update({
        "f5": [(204,780),(205,757),(213,745),(226,737),(349,737),(341,747),
               (336,761),(255,761),(247,767),(242,780)],
        "f8": [(246,778),(251,769),(260,766),(336,766),(336,821),(257,817),
               (249,813),(246,806)],
        "f2": [(204,785),(241,785),(242,805),(250,815),(262,819),(262,848),
               (221,843),(209,836),(204,825)],
        "edit": [(266,820),(336,824),(342,841),(349,852),(266,848)],
    })
    _mirror_left(keys, 400)
    return keys


def _place(zones, x0, y0, x1, y1, scale):
    return {key: [(x1+(x-x0)*scale, y1+(y-y0)*scale) for x, y in points]
            for key, points in zones.items()}


def _sides(left, right, rocker, gallery, camera):
    # Widen the thin side view into the bezel. A mouse has no half press, so
    # the top third of the shutter focuses and the rest takes the picture.
    mid = sum(rocker)/2
    focus = camera[0] + (camera[1]-camera[0])/3
    return {
        "f11": _box(left, rocker[0], right, mid),
        "f12": _box(left, mid, right, rocker[1]),
        "gallery": _box(left, gallery[0], right, gallery[1]),
        "f15": _box(left, camera[0], right, focus),
        "f16": _box(left, focus, right, camera[1]),
    }


def _slide(x1, x2, x3, x4, rows):
    """Each horizontal separator curves down towards the center of the phone."""
    zones = {}
    center = (x1+x4)/2
    for row, (left, middle, right) in enumerate((
        ("1", "2", "3"), ("4", "5", "6"), ("7", "8", "9"), ("f9", "0", "f10")
    )):
        top, bottom = rows[row], rows[row+1]
        points = [(x1,top+2),(x2,top+9),(x2,bottom+5)]
        if row == 3:
            points += [(x1+29,bottom),(x1+14,bottom-5),(x1+5,bottom-14),(x1,bottom-25)]
        else:
            points.append((x1,bottom-2))
        zones[left] = points
        zones[right] = [(2*center-x,y) for x,y in reversed(points)]
        zones[middle] = [(x3,top+9),(center,top+10),(2*center-x3,top+9),
                         (2*center-x3,bottom+5),(center,bottom+6),(x3,bottom+5)]
    return zones


def _n95_8gb_closed():
    return ({"display": _box(82, 95, 319, 410)}
            | _place(_black(), 400, 795, 201, 502, .63)
            | _sides(332, 347, (191,260), (368,415), (441,508)))


def _n95_8gb_open():
    return ({"display": _box(212, 150, 588, 648)} | _black()
            | _sides(605, 633, (565,675), (847,919), (963,1065))
            | _slide(234, 339, 344, 564, (915,970,1019,1069,1126)))


def _n95_closed():
    return ({"display": _box(217, 282, 574, 756)}
            | _place(_silver(), 399, 775, 397, 908, 1.09)
            | _sides(608, 633, (429,540), (704,786), (825,929)))


def _n95_open():
    return ({"display": _box(235, 200, 561, 635)} | _silver()
            | _sides(593, 617, (575,677), (828,903), (936,1033))
            | _slide(251, 349, 352, 554, (897,948,992,1037,1091)))


def _n95_media():
    return ({"display": _box(234, 375, 559, 805),
             "prev": [(247,280),(247,211),(251,202),(260,198),(325,195),(325,278)],
             "stop": _box(327,195,400,277),
             "play": _box(401,195,474,277),
             "next": [(476,278),(476,195),(539,199),(549,203),(554,212),(554,281)]}
            | _place(_silver(), 399, 775, 396, 945, .99)
            | _sides(591, 613, (414,516), (666,742), (776,872)))


def _nokia6600():
    # The outer columns taper inward. Use a separate outline for each row.
    zones = {
        "display": _box(232, 276, 570, 670),
        "f2": [(139,590),(145,586),(165,636),(181,700),(144,690)],
        "f8": [(145,711),(185,724),(196,821),(155,804)],
        "edit": [(159,827),(201,846),(212,897),(185,885),(168,866)],
        "backspace": [(615,723),(653,711),(649,750),(642,764),(630,775),(605,786)],
        "f5": [(205,731),(293,763),(307,772),(317,786),(324,822),(213,793)],
        "1": [(213,798),(325,826),(332,880),(222,850)],
        "4": [(223,854),(333,884),(339,937),(231,907)],
        "7": [(232,911),(339,941),(344,995),(243,965)],
        "f9": [(244,969),(344,999),(347,1052),(309,1044),(279,1034),
               (264,1025),(254,1010)],
        "2": [(329,826),(399,830),(468,826),(461,880),(399,884),(336,880)],
        "5": [(337,884),(399,888),(461,884),(455,938),(399,941),(343,938)],
        "8": [(343,942),(399,945),(455,942),(450,996),(399,999),(347,996)],
        "0": [(348,1000),(399,1003),(450,1000),(447,1053),(399,1056),(350,1053)],
    }
    for left, right in (("f2","f3"), ("f5","f7"), ("1","3"), ("4","6"),
                        ("7","9"), ("f9","f10")):
        zones[right] = [(798-x,y) for x,y in reversed(zones[left])]
    return zones | _pad(399, 782, 39, 17, joystick=True)


# Match the file contents, not a local filename or path. A renamed original
# still works. A cropped, rotated or re-encoded image needs a fresh mapping.
_TEMPLATES = {
    "5f67bf0e693bc7039e651cc4f475302b5dbf325479f327b54557ef9d0235b76c":
        ("RM-320", 400, 600, _n95_8gb_closed),
    "8b73572ce57cf2009d2a6a722e157bef0696e277efbd76fe0255ab581156d3fc":
        ("RM-320", 800, 1200, _n95_8gb_open),
    "8b1ee4fd7a0c6a1cb6eeca24cfa082860afe2bbb14e38bb18aa38bcfa432cc1b":
        ("NHL-10", 800, 1200, _nokia6600),
    "ea46a695f5d8b56835729ba4e208f7a356ff590687d74481d679eb3b2052a184":
        ("RM-159", 800, 1200, _n95_open),
    "49b4501acb10fe57e94f050ccf47222f83521376a188731d9a978ec0bf8a8072":
        ("RM-159", 800, 1200, _n95_media),
    "0f02f08c0a15e5546eb30080190581f0a16c537876c178eec94a77b638e83517":
        ("RM-159", 800, 1200, _n95_closed),
}


def template_for(path: str | Path, phone: Phone) -> dict[str, list[list[float]]] | None:
    """Return a fresh normalized template only for a matching image and model."""
    path = Path(path)
    try:
        if path.stat().st_size > 2_000_000:
            return None
        with path.open("rb") as stream:
            template = _TEMPLATES.get(file_digest(stream, "sha256").hexdigest())
    except OSError:
        return None
    if template is None or template[0] != phone.code:
        return None
    _, width, height, create = template
    return {key: [[x/width, y/height] for x, y in points] for key, points in create().items()}
