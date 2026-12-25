"""Replay MMC register and DMA transfers against the staged EKA1 controller."""

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from guest.camera_engine import _patchMmc, _plan

ARM_HARDWARE_DIR = Path(__file__).resolve().parents[1] / "vendor/qembian/src/qemu-ngage/hw/arm"
PLAN = """
rule c_COMPILER
 command = cc $in -o $out
rule c_LINKER_RSP
 command = cc $in -o $out
build hw_arm_ngage_mmc.c.o: c_COMPILER hw/arm/ngage_mmc.c || generate
build hw_arm_ngage_cam.c.o: c_COMPILER hw/arm/ngage_cam.c
build qemu-system-arm: c_LINKER_RSP soc.o hw_arm_ngage_mmc.c.o hw_arm_ngage_cam.c.o
"""

# Back the real FIFO and DMA logic with a synthetic eight-sector card and RAM.
STUBS = r"""
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <errno.h>
typedef int MemoryRegion, qemu_irq, Error;
typedef uint64_t hwaddr;
#define ssize_t int
#define MIN(a,b) ((a) < (b) ? (a) : (b))
#define qemu_set_irq(...) ((void)0)
#define qemu_log_mask(...) ((void)0)
#define CHECK(expr) do { if (!(expr)) { fprintf(stderr, "%d: %s\n", __LINE__, #expr); exit(1); } } while (0)
static uint8_t card[8 * 512], ram[512];
#define pread(fd,p,n,at) (memcpy(p, card+(at), n), (n))
#define pwrite(fd,p,n,at) (memcpy(card+(at), p, n), (n))
#define address_space_access_valid(as,addr,n,...) ((addr)+(n) <= sizeof(ram))
#define address_space_read(as,addr,attrs,p,n) memcpy(p, ram+(addr), n)
#define address_space_write(as,addr,attrs,p,n) memcpy(ram+(addr), p, n)
static uint32_t ldl_le_p(const uint8_t *p) { uint32_t v; memcpy(&v, p, 4); return v; }
static void stl_le_p(uint8_t *p, uint32_t v) { memcpy(p, &v, 4); }
#define ldl_be_p(p) ldl_le_p(p)
"""

TRANSFERS = r"""
static NgageMmc s;
static void command(unsigned cmd, unsigned sector, unsigned go)
{
    mmc_write(&s, 0x1c, cmd, 4);
    mmc_write(&s, 0x20, sector * MMC_BLK, 4);
    mmc_write(&s, 0x04, go, 4);
}

static void move_block(bool write, unsigned bytes, uint8_t fill, bool response)
{
    const uint32_t fifo = 0x10120624;
    memset(ram, write ? fill : 0, sizeof(ram));
    dma_write(&s, 0x14, write ? 0 : fifo, 4);
    dma_write(&s, 0x20, write ? fifo : 0, 4);
    dma_write(&s, 0x2c, bytes - 1, 4);
    dma_write(&s, 0x08, 2, 4);
    CHECK(dma_read(&s, 0x08, 4) == 0);
    dma_write(&s, 0x08, 0, 4);
    CHECK(mmc_read(&s, 0x18, 4) == (response ? 0x100 : 0));
    if (response) {
        CHECK(mmc_read(&s, 0x20, 4) == 0x900);
        CHECK(mmc_read(&s, 0x18, 4) == 0);
    }
    if (!write) {
        for (unsigned i = 0; i < bytes; ++i) CHECK(ram[i] == fill);
    }
}

int main(void)
{
    s.size = sizeof(card);
    mmc_write(&s, 0x08, MMC_BLK, 4);

    /* 6600 File manager reads the MBR, then updates a directory using GO 15. */
    command(17, 0, 0x21);
    move_block(false, 512, 0, true);
    command(24, 6, 0x15);
    move_block(true, 512, 66, true);
    command(24, 1, 0x15);
    move_block(true, 512, 11, true);

    /* The first CMD25 needs R1. A GO-only middle block must not repeat it. */
    command(25, 2, 0x15);
    move_block(true, 512, 22, true);
    mmc_write(&s, 0x04, 0x15, 4);
    move_block(true, 512, 33, false);
    command(12, 0, 0x19);
    move_block(true, 512, 44, true);
    CHECK(!s.writing && !s.multi);

    /* A fresh command replacing a partial CMD25 has a new byte address. */
    command(25, 0, 0x15);
    move_block(true, 256, 99, true);
    command(25, 5, 0x15);
    move_block(true, 512, 55, true);
    mmc_write(&s, 0x04, 0x15, 4);
    move_block(true, 256, 99, false);
    mmc_write(&s, 0x04, 2, 4);  /* abort */
    command(24, 7, 0x11);     /* conventional phase zero */
    move_block(true, 512, 77, true);

    /* Check every byte after the abort, including neighboring sectors. */
    command(18, 0, 0x21);
    move_block(false, 512, 0, true);
    for (unsigned i = 1; i < 7; ++i) {
        mmc_write(&s, 0x04, 0x25, 4);
        move_block(false, 512, 11 * i, false);
    }
    command(12, 0, 0x29);
    move_block(false, 512, 77, true);
    CHECK(!s.reading && !s.multi);
    return 0;
}
"""


class MmcEngineTests(unittest.TestCase):
    def testMmcOnlyReplacesTheSelectedLinkInput(self):
        for camera in (False, True):
            sources, rules = _plan(PLAN, "qemu-system-arm", "tmp", camera=camera, mmc=True)
            self.assertEqual(sources["mmc"], "hw/arm/ngage_mmc.c")
            self.assertIn("build tmp/mmc.o: c_COMPILER tmp/mmc.c", rules)
            self.assertNotIn("hw_arm_ngage_mmc.c.o", rules)
            if camera:
                cam = "tmp/camera.o"
            else:
                cam = "hw_arm_ngage_cam.c.o"
            self.assertIn("build tmp/engine: c_LINKER_RSP soc.o tmp/mmc.o " + cam, rules)
        sources, rules = _plan(PLAN, "qemu-system-arm", "tmp")
        self.assertNotIn("mmc", sources)
        self.assertIn("hw_arm_ngage_mmc.c.o", rules)
        with self.assertRaises(RuntimeError):
            _plan(PLAN.replace("ngage_mmc", "unknown"), "qemu-system-arm", "tmp", mmc=True)

    def testPatchRejectsAnUnknownController(self):
        source = (ARM_HARDWARE_DIR / "ngage_mmc.c").read_text(encoding="utf-8")
        self.assertNotEqual(_patchMmc(source), source)
        with self.assertRaises(RuntimeError):
            _patchMmc("/* missing controller */")

    def testDmaRoundTrip(self):
        compiler = shutil.which("cc") or shutil.which("clang") or shutil.which("gcc")
        if not compiler and not shutil.which("cl"):
            self.skipTest("Needs a C11 compiler")
        header = (
            (ARM_HARDWARE_DIR / "ngage_mmc.h")
            .read_text(encoding="utf-8")
            .replace('#include "system/memory.h"', "")
        )
        source = _patchMmc((ARM_HARDWARE_DIR / "ngage_mmc.c").read_text(encoding="utf-8"))
        registers = source[
            source.index("#define MMC_BLK") : source.index("static const MemoryRegionOps mmc_ops")
        ]
        dma = source[
            source.index("static bool dma_is_fifo") : source.index(
                "static const MemoryRegionOps dma_ops"
            )
        ]
        with tempfile.TemporaryDirectory() as temp:
            program = Path(temp) / "controller.exe"
            (Path(temp) / "test.c").write_text(
                "\n".join([STUBS, header, registers, dma, TRANSFERS]), encoding="utf-8"
            )
            if compiler:
                args = [compiler, "-std=c11", "test.c", "-o", program.name]
            else:
                args = ["cl", "/nologo", "test.c", "/Fe:" + program.name]
            subprocess.run(args, cwd=temp, check=True, timeout=30)
            subprocess.run([program], cwd=temp, check=True, timeout=10)
