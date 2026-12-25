"""Compile the custom N70 headers in isolation. Needs a C11 compiler, no phone."""

import shutil
import subprocess
import tempfile
from contextlib import chdir
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from guest.build_n70 import build, stageSources

ROOT = Path(__file__).resolve().parents[1]
VENDOR = ROOT / "vendor/qembian"
ARM = VENDOR / "src/qemu-ngage/hw/arm"


def originalFunction(header, name):
    source = (ARM / header).read_text(encoding="utf-8")
    start = source.index("static inline void " + name + "(")
    return source[start : source.index("\n}", start) + 2].replace(name, "reference_" + name)


class N70Engine(TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        stageSources(ARM / "nokia6630_soc.c", self.folder)

    def runC(self, contents):
        (self.folder / "test.c").write_text(contents, encoding="utf-8")
        compiler = shutil.which("cc") or shutil.which("gcc") or shutil.which("clang")
        if compiler:
            commandArguments = [compiler, "-std=c11", "-O2", "-Wall", "test.c", "-o", "test.exe"]
        elif shutil.which("cl"):
            commandArguments = ["cl", "/nologo", "/std:c11", "/O2", "/utf-8", "test.c"]
        else:
            self.skipTest("Needs cc, gcc, clang or the Visual Studio developer shell")
        for args in (commandArguments, [str(self.folder / "test.exe")]):
            result = subprocess.run(
                args, cwd=self.folder, capture_output=True, timeout=60, stdin=subprocess.DEVNULL
            )
            self.assertEqual(
                result.returncode, 0, (result.stdout + result.stderr).decode(errors="replace")
            )

    def testSocIncludesTheCustomHeaders(self):
        soc = (self.folder / "studio-soc.c").read_text(encoding="utf-8")
        for part in ("ssi", "nand", "lcd"):
            self.assertIn(f'#include "studio-{part}.h"', soc)
            self.assertNotIn(f'#include "nokia6630_{part}.h"', soc)

    def testBuildKeepsTheStockTargetAndUsesASeparatePlan(self):
        work = Path("build/qemu-ngage/build")
        source = self.folder / "source"
        source.mkdir()
        for ext in ("soc.c", "lcd.h", "nand.h", "ssi.h"):
            shutil.copyfile(ARM / f"nokia6630_{ext}", source / f"nokia6630_{ext}")
        obj = "libsystem_arm.a.p/hw_arm_nokia6630_soc.c.o"
        plan = (
            f"build {obj}: c_COMPILER ../../../source/nokia6630_soc.c || prepare\n"
            f" ARGS = -O2\nbuild qemu-system-arm: c_LINKER_RSP {obj}\n"
        )
        with chdir(self.folder), patch("guest.build_n70.subprocess.run") as run:
            work.mkdir(parents=True)
            (work / "build.ninja").write_text(plan)
            build()
            self.assertEqual((work / "build.ninja").read_text(), plan)
            generated = (work / "studio.ninja").read_text()
            self.assertIn("build studio-soc.o: c_COMPILER studio-soc.c ", generated)
            self.assertIn("build qemu-studio-n70: c_LINKER_RSP studio-soc.o", generated)
            self.assertTrue((work / "studio-soc.c").is_file())
            run.assert_called_once_with(
                ["ninja", "-f", "studio.ninja", "-j2", "qemu-studio-n70"],
                cwd=work,
                stdin=subprocess.DEVNULL,
                check=True,
            )

    def testVendorNandController(self):
        test = (VENDOR / "tests/nokia6630_nand_test.c").read_text(encoding="utf-8")
        self.runC(
            "#ifdef _MSC_VER\n#include <intrin.h>\n#define __builtin_popcount __popcnt\n#endif\n"
            + test.replace("../src/qemu-ngage/hw/arm/nokia6630_nand.h", "studio-nand.h")
        )

    def testVendorLcdAndDeferredModemRetry(self):
        test = (VENDOR / "tests/nokia6630_lcd_ssi_test.c").read_text(encoding="utf-8")
        for part in ("ssi", "lcd"):
            test = test.replace(f"../src/qemu-ngage/hw/arm/nokia6630_{part}.h", f"studio-{part}.h")
        # This build intentionally retries a rejected header on the next tick.
        nak = "rm1_ssi_from_phone(&s, RM1_SSI_NAK);"
        self.assertEqual(test.count(nak), 1)
        self.runC(
            test.replace(nak, nak + "\n    assert(!rm1_ssi_pop(&s, &w));\n    rm1_ssi_tick(&s);")
        )

    def testOriginalAndCustomTransfers(self):
        self.runC(
            "\n".join(
                [
                    "#include <assert.h>",
                    '#include "studio-lcd.h"',
                    '#include "studio-nand.h"',
                    originalFunction("nokia6630_nand.h", "rm1_ecc_byte"),
                    originalFunction("nokia6630_lcd.h", "rm1_lcd_dma_run"),
                    TRANSFERS,
                ]
            )
        )


TRANSFERS = r"""
static unsigned readCount;
static uint64_t addressSequence;

static void readPixels(Rm1Lcd* display, uint64_t address, void* destination, unsigned byteCount)
{
    uint8_t* pixelBytes = destination;
    readCount = readCount + 1;
    for (unsigned byteOffset = 0; byteOffset < byteCount; byteOffset = byteOffset + 1)
    {
        addressSequence = addressSequence * 33 + address + byteOffset;
        pixelBytes[byteOffset] = (uint8_t)((address + byteOffset) ^ ((address + byteOffset) >> 8));
    }
}

static void checkDisplayTransfer(uint32_t sourceAddress, unsigned width, unsigned height,
                                 unsigned pixelFormat, int elementIndex, int frameIndex,
                                 unsigned expectedReadCount)
{
    static Rm1Lcd referenceDisplay;
    static Rm1Lcd emulatedDisplay;
    memset(&referenceDisplay, 0, sizeof(referenceDisplay));
    rm1_lcd_reset(&referenceDisplay);
    referenceDisplay.mem_read = readPixels;
    referenceDisplay.writing = true;
    if (pixelFormat == 2)
    {
        referenceDisplay.reg[3] = 0x47;
    }
    else
    {
        referenceDisplay.reg[3] = 0x67;
    }
    RM1_D(&referenceDisplay, 0xbc0) = pixelFormat;
    if (elementIndex)
    {
        RM1_D(&referenceDisplay, 0xbc2) = 0x3080;
    }
    else
    {
        RM1_D(&referenceDisplay, 0xbc2) = 0x80;
    }
    RM1_D(&referenceDisplay, 0xbc8) = sourceAddress;
    RM1_D(&referenceDisplay, 0xbca) = sourceAddress >> 16;
    RM1_D(&referenceDisplay, 0xbd8) = elementIndex;
    RM1_D(&referenceDisplay, 0xbda) = frameIndex;
    RM1_D(&referenceDisplay, 0xbf4) = (uint32_t)frameIndex >> 16;
    RM1_D(&referenceDisplay, 0xbe0) = width;
    RM1_D(&referenceDisplay, 0xbe4) = height;
    memcpy(&emulatedDisplay, &referenceDisplay, sizeof(emulatedDisplay));

    readCount = 0;
    addressSequence = 0;
    reference_rm1_lcd_dma_run(&referenceDisplay);
    assert(readCount == width * height);
    uint64_t referenceAddresses = addressSequence;
    readCount = 0;
    addressSequence = 0;
    rm1_lcd_dma_run(&emulatedDisplay);
    assert(readCount == expectedReadCount);
    assert(addressSequence == referenceAddresses);
    assert(!memcmp(&emulatedDisplay, &referenceDisplay, sizeof(emulatedDisplay)));
}

int main(void)
{
    /* Exhaust every data byte at each main and spare offset, including wrap. */
    for (uint32_t pageOffset = 0; pageOffset < 528; pageOffset = pageOffset + 1)
    {
        for (unsigned byteValue = 0; byteValue < 256; byteValue = byteValue + 1)
        {
            uint32_t referenceOffset = pageOffset;
            uint32_t actualOffset = pageOffset;
            uint16_t referenceLow = 0x123;
            uint16_t referenceHigh = 0x456;
            uint16_t actualLow = referenceLow;
            uint16_t actualHigh = referenceHigh;
            reference_rm1_ecc_byte(&referenceLow, &referenceHigh, &referenceOffset, byteValue);
            rm1_ecc_byte(&actualLow, &actualHigh, &actualOffset, byteValue);
            assert(referenceOffset == actualOffset && actualLow == referenceLow &&
                   actualHigh == referenceHigh);
        }
    }
    checkDisplayTransfer(0x10100000, 176, 208, 1, 0, 0, 208);
    checkDisplayTransfer(0x10200000, 176, 208, 2, 1, 1, 208);
    checkDisplayTransfer(0x10300000, 3, 5, 1, 1, 347, 5); /* padded scanlines */
    checkDisplayTransfer(0x10300000, 3, 5, 2, 1, -32, 5); /* backwards frame step */
    checkDisplayTransfer(0x10300000, 3, 5, 2, 3, 5, 15);  /* strided elements */
    checkDisplayTransfer(0x10300000, 3, 5, 1, -3, 1, 15);
    checkDisplayTransfer(0x10300000, 3, 5, 0, 1, 1, 15); /* byte access */
    checkDisplayTransfer(0xfffbcc04, 4, 3, 2, 0, 0, 12); /* device register range */
    checkDisplayTransfer(0x140ffff8, 4, 1, 1, 1, 1, 1);  /* final bytes of RAM */
    checkDisplayTransfer(0x140ffffa, 4, 1, 1, 1, 1, 4);  /* crosses bank boundary */
    checkDisplayTransfer(0x100ffffc, 4, 1, 1, 1, 1, 4);
    checkDisplayTransfer(0x10300000, 800, 1, 2, 1, 1, 800); /* wider than scratch */
    checkDisplayTransfer(0x10300000, 0, 1, 1, 1, 1, 0);
    return 0;
}
"""
