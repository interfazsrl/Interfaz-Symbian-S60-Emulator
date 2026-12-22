"""Portable N70 and 6630 NAND writer using the Qembian layout and spare bytes.

The build appliance may have no NumPy. Python's integer popcount can compute
the 12 NAND address parities over all 4096 bits of a page in one pass per bit.
"""
from pathlib import Path
import os
import sys
import tempfile


def _address_mask(k):
    block = 1 << k
    return ((1 << 4096) - 1) // ((1 << block) + 1) << block


_MASKS = tuple(_address_mask(i) for i in range(12))


def page_ecc(page):
    word = int.from_bytes(page, 'little')
    lo = sum(((word & mask).bit_count() & 1) << bit for bit, mask in enumerate(_MASKS))
    hi = lo ^ (0xfff if word.bit_count() & 1 else 0)
    return lo | (hi << 16)


def write_nand(nand, target, rofs, rofx, *, model='nokian70'):
    user_start = {'nokian70': 0x2600000, 'nokia6630': 0x1000000}[model]
    parts, _ = nand.layout(rofs, rofx, user_start)
    page = nand.PAGE
    assert page == 512
    blank = b'\xff' * page
    image = bytearray(b'\xff') * nand.SIZE
    for start, data in parts:
        if start % page or start + len(data) > nand.BLOCKS * nand.PPB * page:
            raise ValueError('Invalid NAND partition')
        for offset in range(0, len(data), page):
            block = data[offset:offset+page].ljust(page, b'\xff')
            if block == blank:
                continue
            at = ((start + offset) // page) * nand.RAW
            image[at:at+nand.RAW] = block + nand.spare_for_ecc(page_ecc(block))
    if len(image) != nand.SIZE:
        raise ValueError('Invalid NAND size')
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as out:
        scratch = Path(out.name)
        out.write(image)
    try:
        os.replace(scratch, target)
    finally:
        scratch.unlink(missing_ok=True)


if __name__ == '__main__':
    sys.path.insert(0, str(Path.cwd() / 'eka1/tools'))
    import rm1_nand
    target, core, variant = map(Path, sys.argv[1:4])
    model = sys.argv[4] if len(sys.argv) > 4 else 'nokian70'
    write_nand(rm1_nand, target, core.read_bytes(), variant.read_bytes(), model=model)
