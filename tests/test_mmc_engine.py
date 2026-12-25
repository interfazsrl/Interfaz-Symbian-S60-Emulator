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

typedef int MemoryRegion;
typedef int qemu_irq;
typedef int Error;
typedef uint64_t hwaddr;
#define ssize_t int

static uint64_t MIN(uint64_t left, uint64_t right)
{
    if (left < right)
    {
        return left;
    }
    return right;
}

#define qemu_set_irq(...) ((void)0)
#define qemu_log_mask(...) ((void)0)
#define CHECK(expression)                                                                          \
    do                                                                                             \
    {                                                                                              \
        if (!(expression))                                                                         \
        {                                                                                          \
            fprintf(stderr, "%d: %s\n", __LINE__, #expression);                                    \
            exit(1);                                                                               \
        }                                                                                          \
    } while (0)

static uint8_t cardStorage[8 * 512];
static uint8_t systemMemory[512];

#define pread(fileDescriptor, destination, byteCount, offset)                                      \
    (memcpy(destination, cardStorage + (offset), byteCount), (byteCount))
#define pwrite(fileDescriptor, source, byteCount, offset)                                          \
    (memcpy(cardStorage + (offset), source, byteCount), (byteCount))
#define address_space_access_valid(addressSpace, address, byteCount, ...)                          \
    ((address) + (byteCount) <= sizeof(systemMemory))
#define address_space_read(addressSpace, address, attributes, buffer, byteCount)                   \
    memcpy(buffer, systemMemory + (address), byteCount)
#define address_space_write(addressSpace, address, attributes, buffer, byteCount)                  \
    memcpy(systemMemory + (address), buffer, byteCount)

static uint32_t ldl_le_p(const uint8_t* buffer)
{
    uint32_t value;
    memcpy(&value, buffer, 4);
    return value;
}

static void stl_le_p(uint8_t* buffer, uint32_t value)
{
    memcpy(buffer, &value, 4);
}

#define ldl_be_p(buffer) ldl_le_p(buffer)
"""

TRANSFERS = r"""
static NgageMmc controller;

static void sendCommand(unsigned commandNumber, unsigned sectorNumber, unsigned controlFlags)
{
    mmc_write(&controller, 0x1c, commandNumber, 4);
    mmc_write(&controller, 0x20, sectorNumber * MMC_BLK, 4);
    mmc_write(&controller, 0x04, controlFlags, 4);
}

static void transferBlock(bool writeToCard, unsigned byteCount, uint8_t expectedByte,
                          bool expectResponse)
{
    const uint32_t fifoAddress = 0x10120624;
    if (writeToCard)
    {
        memset(systemMemory, expectedByte, sizeof(systemMemory));
        dma_write(&controller, 0x14, 0, 4);
        dma_write(&controller, 0x20, fifoAddress, 4);
    }
    else
    {
        memset(systemMemory, 0, sizeof(systemMemory));
        dma_write(&controller, 0x14, fifoAddress, 4);
        dma_write(&controller, 0x20, 0, 4);
    }
    dma_write(&controller, 0x2c, byteCount - 1, 4);
    dma_write(&controller, 0x08, 2, 4);
    CHECK(dma_read(&controller, 0x08, 4) == 0);
    dma_write(&controller, 0x08, 0, 4);

    uint32_t expectedStatus = 0;
    if (expectResponse)
    {
        expectedStatus = 0x100;
    }
    CHECK(mmc_read(&controller, 0x18, 4) == expectedStatus);
    if (expectResponse)
    {
        CHECK(mmc_read(&controller, 0x20, 4) == 0x900);
        CHECK(mmc_read(&controller, 0x18, 4) == 0);
    }
    if (!writeToCard)
    {
        for (unsigned byteIndex = 0; byteIndex < byteCount; byteIndex = byteIndex + 1)
        {
            CHECK(systemMemory[byteIndex] == expectedByte);
        }
    }
}

int main(void)
{
    controller.size = sizeof(cardStorage);
    mmc_write(&controller, 0x08, MMC_BLK, 4);

    /* 6600 File manager reads the MBR, then updates a directory using GO 15. */
    sendCommand(17, 0, 0x21);
    transferBlock(false, 512, 0, true);
    sendCommand(24, 6, 0x15);
    transferBlock(true, 512, 66, true);
    sendCommand(24, 1, 0x15);
    transferBlock(true, 512, 11, true);

    /* The first CMD25 needs R1. A GO-only middle block must not repeat it. */
    sendCommand(25, 2, 0x15);
    transferBlock(true, 512, 22, true);
    mmc_write(&controller, 0x04, 0x15, 4);
    transferBlock(true, 512, 33, false);
    sendCommand(12, 0, 0x19);
    transferBlock(true, 512, 44, true);
    CHECK(!controller.writing && !controller.multi);

    /* A fresh command replacing a partial CMD25 has a new byte address. */
    sendCommand(25, 0, 0x15);
    transferBlock(true, 256, 99, true);
    sendCommand(25, 5, 0x15);
    transferBlock(true, 512, 55, true);
    mmc_write(&controller, 0x04, 0x15, 4);
    transferBlock(true, 256, 99, false);
    mmc_write(&controller, 0x04, 2, 4); /* abort */
    sendCommand(24, 7, 0x11);           /* conventional phase zero */
    transferBlock(true, 512, 77, true);

    /* Check every byte after the abort, including neighboring sectors. */
    sendCommand(18, 0, 0x21);
    transferBlock(false, 512, 0, true);
    for (unsigned sectorIndex = 1; sectorIndex < 7; sectorIndex = sectorIndex + 1)
    {
        mmc_write(&controller, 0x04, 0x25, 4);
        transferBlock(false, 512, 11 * sectorIndex, false);
    }
    sendCommand(12, 0, 0x29);
    transferBlock(false, 512, 77, true);
    CHECK(!controller.reading && !controller.multi);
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
