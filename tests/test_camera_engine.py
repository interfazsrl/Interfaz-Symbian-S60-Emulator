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

int main(int argumentCount, char** arguments)
{
    static NgageCam camera;
    static uint8_t frameBuffer[640 * 482 * 2 + 1];
    unsigned frameSize = 160 * 120 * 2;
    uint8_t firstPixel[3];
    uint8_t secondPixel[3];

    ngage_cam_init(&camera);
    camera.ccp[CAM_CCP_CTRL / 4] = 6;
    frameBuffer[frameSize] = 42;
    assert(ngage_cam_fill(&camera, frameBuffer, frameSize) == frameSize &&
           frameBuffer[frameSize] == 42);
    if (argumentCount == 1)
    {
        assert(!cameraFrameAvailable && frameBuffer[0] == 0 && frameBuffer[1] == 0);
        return 0;
    }

    assert(cameraFrameAvailable);
    assert(frameBuffer[0] == 0 && frameBuffer[1] == 15); /* red top-left */
    assert(frameBuffer[frameSize - 2] == 15 &&
           frameBuffer[frameSize - 1] == 0); /* blue bottom-right */

    camera.ccp[CAM_CCP_CTRL / 4] = 0;
    frameSize = 176 * 132 * 2; /* N70 viewfinder */
    frameBuffer[frameSize] = 42;
    assert(ngage_cam_fill(&camera, frameBuffer, frameSize) == frameSize &&
           frameBuffer[frameSize] == 42);
    ngage_cam_yuv_to_rgb(frameBuffer, firstPixel, secondPixel);
    assert(firstPixel[0] >= 253 && firstPixel[1] < 4 && firstPixel[2] < 4);

    camera.reg16 = true;
    camera.regs[CAM_REG_JPEG] = 6; /* 3650 compressed still */
    frameSize = 640 * 482 * 2;
    frameBuffer[frameSize] = 42;
    assert(ngage_cam_fill(&camera, frameBuffer, frameSize) == frameSize &&
           frameBuffer[frameSize] == 42);
    assert(frameBuffer[3] == 0xff && frameBuffer[2] == 0xd8);

    frameBuffer[17] = 42;
    assert(ngage_cam_fill(&camera, frameBuffer, 17) == 17 && frameBuffer[17] == 42);
    assert(frameBuffer[3] == 0 && frameBuffer[2] == 0); /* no partial JPEG */

    assert(remove(getenv("IFZ_CAMERA_FRAME")) == 0);
    camera.ccp[CAM_CCP_CTRL / 4] = 6;
    ngage_cam_fill(&camera, frameBuffer, 160 * 120 * 2);
    assert(!cameraFrameAvailable && frameBuffer[0] == 0 && frameBuffer[1] == 0);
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
