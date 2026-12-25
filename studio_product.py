"""Product code rules shared by the Windows profile editor and guest importer."""

import re

_NOKIA = r"(RM|RH|RA|RX|NHL|NEM)"


def nokiaCode(code):
    return bool(re.fullmatch(_NOKIA + r"-[1-9][0-9]{0,4}[A-Z]{0,3}", code))


def productCode(value):
    """Keep Nokia shortcuts and allow other model IDs without accepting paths."""
    invalid = "Enter a product code such as RM-505, NHL-8X or GT-I8910."
    if not isinstance(value, str) or not value.isascii():
        raise ValueError(invalid)
    code = value.strip().upper()
    match = re.fullmatch(_NOKIA + r"?[ _-]?([0-9]{1,5})([A-Z]{0,3})", code)
    if match:
        if int(match[2]) == 0:
            raise ValueError(invalid)
        return f"{match[1] or 'RM'}-{int(match[2])}{match[3]}"
    if (
        len(code) > 14
        or re.fullmatch(r"(?:COM|LPT)[0-9]", code)
        or not re.fullmatch(r"(?:[A-Z]{1,5}-[A-Z]{0,3}|[A-Z]{1,6})[0-9]{1,5}[A-Z]{0,3}", code)
    ):
        raise ValueError(invalid)
    return code
