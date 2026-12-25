"""Offline checks for the native EKA1 camera source and isolated engine builds."""

import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from guest.camera_engine import _inject, _plan, cameraEngine

ROOT = Path(__file__).resolve().parents[1]
ARM_HARDWARE_DIR = ROOT / "vendor/qembian/src/qemu-ngage/hw/arm"
OBJ = "libsystem_arm.a.p/hw_arm_ngage_cam.c.o"
PLAN = f"""
rule c_COMPILER
 command = python compiler.py $out $in
 description = Compiling

rule c_LINKER_RSP
 command = python linker.py $out @$out.rsp
 rspfile = $out.rsp
 rspfile_content = $in $LINK_ARGS
 pool = link_pool

build {OBJ}: c_COMPILER hw/arm/ngage_cam.c || generate
 DEPFILE = {OBJ}.d
 ARGS = -O2

build qemu-system-arm: c_LINKER_RSP soc.o {OBJ} | unneeded
 LINK_ARGS = -lm

build generate: phony
"""

PROGRAM = r"""
#include "camera.c"
#include <assert.h>

int main(int argc, char **argv)
{
    static NgageCam cam;
    static uint8_t dst[640 * 482 * 2 + 1];
    unsigned size = 160 * 120 * 2;
    uint8_t rgb[3], b[3];

    ngage_cam_init(&cam);
    cam.ccp[CAM_CCP_CTRL / 4] = 6;
    dst[size] = 42;
    assert(ngage_cam_fill(&cam, dst, size) == size && dst[size] == 42);
    if (argc == 1) {
        assert(!cameraFrameAvailable && dst[0] == 0 && dst[1] == 0);
        return 0;
    }
    assert(cameraFrameAvailable);
    assert(dst[0] == 0 && dst[1] == 15);              /* red top-left */
    assert(dst[size-2] == 15 && dst[size-1] == 0);    /* blue bottom-right */
    cam.ccp[CAM_CCP_CTRL / 4] = 0;
    size = 176 * 132 * 2;  /* N70 viewfinder */
    dst[size] = 42;
    assert(ngage_cam_fill(&cam, dst, size) == size && dst[size] == 42);
    ngage_cam_yuv_to_rgb(dst, rgb, b);
    assert(rgb[0] >= 253 && rgb[1] < 4 && rgb[2] < 4);
    cam.reg16 = true;
    cam.regs[CAM_REG_JPEG] = 6;                       /* 3650 compressed still */
    size = 640 * 482 * 2;
    dst[size] = 42;
    assert(ngage_cam_fill(&cam, dst, size) == size && dst[size] == 42);
    assert(dst[3] == 0xff && dst[2] == 0xd8);
    dst[17] = 42;
    assert(ngage_cam_fill(&cam, dst, 17) == 17 && dst[17] == 42);
    assert(dst[3] == 0 && dst[2] == 0);               /* no partial JPEG */
    assert(remove(getenv("IFZ_CAMERA_FRAME")) == 0);
    cam.ccp[CAM_CCP_CTRL / 4] = 6;
    ngage_cam_fill(&cam, dst, 160 * 120 * 2);
    assert(!cameraFrameAvailable && dst[0] == 0 && dst[1] == 0);
    return 0;
}
"""


class CameraEngineTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def testPatchOnlySamplesOnceAndRejectsUnknownSource(self):
        sourceFile = (ARM_HARDWARE_DIR / "ngage_cam.c").read_text(encoding="utf-8")
        staged = _inject(sourceFile)
        self.assertEqual(staged.count("readCameraFrame()"), 1)
        self.assertEqual(staged.count("sampleCameraPixel("), 1)
        self.assertIn("((n + 1) & ~1u) * 2 > bytes", staged)
        with self.assertRaises(RuntimeError):
            _inject(sourceFile.replace("cam_pixel(", "other_pixel("))

    def testRefusePlanWithoutN70Helpers(self):
        with self.assertRaises(RuntimeError):
            _plan(PLAN.replace("qemu-system-arm", "qemu-studio-n70"), "qemu-studio-n70", ".private")

    def testStockAndN70TwoEdgePlansKeepAllBaseFilesUntouched(self):
        sourceFile = self.root / "hw/arm"
        sourceFile.mkdir(parents=True)
        for suffix in (".c", ".h"):
            shutil.copy(ARM_HARDWARE_DIR / ("ngage_cam" + suffix), sourceFile)
        for name in ("soc.o", "studio-soc.o", "qemu-system-arm", "qemu-studio-n70"):
            (self.root / name).write_text(name)
        (self.root / "build.ninja").write_text(PLAN)
        (self.root / "studio.ninja").write_text(
            PLAN.replace("soc.o", "studio-soc.o").replace("qemu-system-arm", "qemu-studio-n70")
        )
        originals = {
            sourcePath: sourcePath.read_bytes()
            for sourcePath in self.root.iterdir()
            if sourcePath.is_file()
        }

        def build(args, *, cwd, **kwargs):
            temp = self.root / args[2]
            rules = temp.read_text()
            self.assertEqual(rules.count("\nbuild "), 2)
            self.assertNotIn(OBJ, rules)
            self.assertNotIn("generate", rules)
            self.assertNotIn("pool =", rules)
            self.assertIn("c_LINKER_RSP " + obj + " " + temp.parent.name + "/camera.o", rules)
            self.assertIn("readCameraFrame()", (temp.parent / "camera.c").read_text())
            result = self.root / args[3]
            result.write_text(obj)
            result.chmod(0o755)
            return subprocess.CompletedProcess(args, 0)

        with patch("guest.camera_engine.subprocess.run", side_effect=build) as run:
            for name, obj in [("qemu-system-arm", "soc.o"), ("qemu-studio-n70", "studio-soc.o")]:
                base = self.root / name
                target = Path(cameraEngine(base))
                self.assertTrue(target.is_absolute())
                self.assertEqual(target.read_text(), obj)
                self.assertEqual(cameraEngine(base), str(target))
            self.assertEqual(run.call_count, 2)
        for sourcePath, contents in originals.items():
            self.assertEqual(sourcePath.read_bytes(), contents)
        self.assertFalse(list(self.root.glob(".ifz-camera-*")))

    @unittest.skipUnless(
        sys.platform.startswith("linux") and shutil.which("cc"), "Native appliance C test"
    )
    def testNativeFreshStaleMissingAndMalformedFrames(self):
        sourceFile = (ARM_HARDWARE_DIR / "ngage_cam.c").read_text(encoding="utf-8")
        (self.root / "camera.c").write_text(_inject(sourceFile), encoding="utf-8")
        (self.root / "test.c").write_text(PROGRAM)
        subprocess.run(
            [
                "cc",
                "-std=gnu11",
                "-O2",
                "-I",
                ROOT / "guest",
                "-I",
                ARM_HARDWARE_DIR,
                "test.c",
                "-lm",
                "-o",
                "sample",
            ],
            cwd=self.root,
            check=True,
            timeout=30,
        )
        frame = self.root / "sensor.rgb"
        request = self.root / "request"
        environment = dict(os.environ, IFZ_CAMERA_FRAME=str(frame), IFZ_CAMERA_REQUEST=str(request))

        def run(*args):
            subprocess.run([self.root / "sample", *args], env=environment, check=True, timeout=10)

        run()
        self.assertTrue(request.is_file())
        payload = (b"\xff\x00\x00" * 320 + b"\x00\x00\xff" * 320) * 480
        for data in (payload[:-1], payload + b"!"):
            frame.write_bytes(data)
            run()
        frame.write_bytes(payload)
        os.utime(frame, (time.time(), time.time() - 3))
        run()
        os.utime(frame)
        run("live")
        environment.pop("IFZ_CAMERA_FRAME")
        run()
