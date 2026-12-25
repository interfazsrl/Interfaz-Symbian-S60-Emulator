"""Use the ARM926 bootstrap's own control register on moving-model boards."""

import tempfile
from pathlib import Path


def configure(root=Path("build/epocroot")):
    # Generated from the ARM1136 template, syborgmv can inherit its ARMv6
    # access flags. That prevents instruction fetch at the first MMU switch.
    config = root / "sf/adapt/qemu/baseport/syborgmv/config.inc"
    data = config.read_bytes()
    lines = data.splitlines(keepends=True)
    if not any(line.split() == [b"GBLL", b"CFG_CPU_ARM926J"] for line in lines):
        raise ValueError("Expected an ARM926 moving-model baseport.")
    filtered = [
        line
        for line in lines
        if line.split()
        != [
            b"INIT_NUMERIC_CONSTANT",
            b"InitialMMUCR,",
            b"MMUCR_W+MMUCR_SBO+MMUCR_I+MMUCR_IT+MMUCR_DT+MMUCR_U",
        ]
    ]
    if lines != filtered:
        # Keep the original generated configuration for inspection.
        backup = config.with_suffix(".inc.before-arm926")
        if not backup.exists():
            with backup.open("xb") as original:
                original.write(data)
        with tempfile.NamedTemporaryFile(dir=config.parent, delete=False) as out:
            out.write(b"".join(filtered))
        path = Path(out.name)
        path.chmod(config.stat().st_mode & 0o777)
        path.replace(config)


if __name__ == "__main__":
    configure()
