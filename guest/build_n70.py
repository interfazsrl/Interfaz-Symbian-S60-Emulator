"""Build a separate N70 executable using generated sources in QEMU's build tree."""

import re
import subprocess
from pathlib import Path


def replaceOnce(text, old, new):
    if text.count(old) != 1:
        raise RuntimeError(f"Unexpected N70 source near {old.splitlines()[0]!r}")
    return text.replace(old, new)


def deferredSsi(header):
    # A synchronous NAK -> header -> NAK loop holds the simulated interrupt
    # asserted forever. Let the guest finish pending DMA work before retry.
    header = replaceOnce(header, "bool out_wait_ack;", "bool out_wait_ack;\n    bool retry;")
    header = replaceOnce(
        header, "s->out_wait_ack = false;", "s->retry = false;\n        s->out_wait_ack = false;"
    )
    header = replaceOnce(
        header,
        "rm1_ssi_push(s, s->out_header);\n        }\n        break;",
        "s->retry = true;\n        }\n        break;",
    )
    return replaceOnce(
        header,
        "if (s->greet) {",
        """if (s->retry && s->out_wait_ack && s->out_len && !s->rxn) {
        s->retry = false;
        rm1_ssi_push(s, s->out_header);
    }
    if (s->greet) {""",
    )


def fastNand(header):
    # Each set data bit toggles its 12 address bits in 'lo' and their
    # complement in 'hi'. An erased byte cancels all eight contributions.
    start = header.index("    for (int bit = 0;", header.index("void rm1_ecc_byte("))
    end = header.index("    (*idx)++;", start) + len("    (*idx)++;")
    return replaceOnce(
        header,
        header[start:end],
        """    uint32_t byteAddress = (*idx * 8u) & 0xfff;
    *idx = *idx + 1;

    if (b == 0 || b == 0xff) {
        return;
    }
    for (unsigned bit = 0; bit < 8; bit = bit + 1) {
        if (b & (1u << bit)) {
            uint16_t address = byteAddress | bit;
            *lo = *lo ^ address;
            *hi = *hi ^ address ^ 0xfff;
        }
    }""",
    )


def fastLcd(header):
    # The N70's 64 MiB SDRAM bank is fixed by the bootstrap (nokia9500.c).
    # Preserve the individual reads for device registers and indexed pixels.
    # The unmodified remainder of this upstream loop uses e and b directly.
    return replaceOnce(
        header,
        """        for (unsigned e = 0; e < en; e++) {
            uint8_t b[4] = { 0 };

            l->mem_read(l, src, b, esz);""",
        """        uint8_t row[RM1_LCD_MAX_W * 4];
        unsigned bytes = en * esz;
        bool batch = en > 1 && bytes <= sizeof(row) && esz >= 2 &&
                     (!dbl || ei == 1) &&
                     src >= 0x10100000 && src <= 0x14100000 - bytes;

        if (batch) {
            l->mem_read(l, src, row, bytes);
        }
        for (unsigned e = 0; e < en; e = e + 1) {
            uint8_t single[4] = { 0 };
            const uint8_t *b = single;

            if (batch) {
                b = row + e * esz;
            } else {
                l->mem_read(l, src, single, esz);
            }""",
    )


def stageSources(source, folder):
    soc = source.read_text(encoding="utf-8")
    for name, patch in [("ssi", deferredSsi), ("nand", fastNand), ("lcd", fastLcd)]:
        original = source.with_name(f"nokia6630_{name}.h")
        generated = folder / f"studio-{name}.h"
        generated.write_text(patch(original.read_text(encoding="utf-8")), encoding="utf-8")
        soc = replaceOnce(soc, f'#include "{original.name}"', f'#include "{generated.name}"')
    (folder / "studio-soc.c").write_text(soc, encoding="utf-8")


def build():
    folder = Path("build/qemu-ngage/build")
    plan = (folder / "build.ninja").read_text()
    obj = "libsystem_arm.a.p/hw_arm_nokia6630_soc.c.o"
    match = re.search("build " + re.escape(obj) + r": c_COMPILER (\S+/nokia6630_soc.c) ", plan)
    if not match:
        raise RuntimeError("No Nokia SoC build rule")
    source = Path(match.group(1))
    stageSources(folder / source, folder)
    plan = plan.replace(obj, "studio-soc.o").replace(match.group(1), "studio-soc.c")
    index = plan.index("\n ARGS = ", plan.index("build studio-soc.o:"))
    plan = plan[:index] + plan[index:].replace(" ARGS = ", f" ARGS = -I{source.parent} ", 1)
    plan = replaceOnce(
        plan, "build qemu-system-arm: c_LINKER_RSP ", "build qemu-studio-n70: c_LINKER_RSP "
    )
    (folder / "studio.ninja").write_text(plan)
    subprocess.run(
        ["ninja", "-f", "studio.ninja", "-j2", "qemu-studio-n70"],
        cwd=folder,
        stdin=subprocess.DEVNULL,
        check=True,
    )


if __name__ == "__main__":
    build()
