"""Synthetic camera ROM layouts, with no imported firmware or live instance."""

import struct
import sys
from contextlib import chdir
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from guest.rom_camera93 import _client, _overlay, _xip, buildProvider, cameraRom

TOOLS = Path(__file__).resolve().parents[1] / "vendor/qembian/tools"
MODEL = "nokia-n93-rm55@11.0.034-ifz-012345abcdef"


def image(uid):
    raw = bytearray(256)
    struct.pack_into("<III", raw, 0, 0x10000079, 0x1000008D, uid)
    raw[16:20] = b"EPOC"
    struct.pack_into("<I", raw, 0x2C, 0x1200002B)
    struct.pack_into("<I", raw, 0x5C, 9)
    struct.pack_into("<I", raw, 0x64, 156)
    return raw


def flash(rofs):
    # The ROFx directory names a client in the preceding ROFS partition.
    client = image(0x101F8569)
    struct.pack_into("<I", client, 0x54, 1)
    struct.pack_into("<I", client, 0x6C, 164)
    struct.pack_into("<IIIIIII", client, 156, 2, 3, 64, 20, 2, 0, 4)
    link = b"ecam{000a0000}[101fb4c3].dll\0"
    client[184 : 184 + len(link)] = link
    data = bytearray(4096 + 48)
    data[48 : 48 + len(client)] = client
    lib = dict(name="CAEENGINE.DLL", addr=48, size=len(client), att=1, attx=255, uids=client[:16])
    node = dict(entry=None, dirs=[], files=[lib])
    for subdir in ("Bin", "Sys"):
        node["entry"] = dict(name=subdir, att=16, attx=255, uids=bytes(16))
        node = dict(entry=None, dirs=[node], files=[])
    directory, treeSize, filesSize = rofs.serialize_tree(node, len(data))
    data.extend(directory)
    data[:4] = b"ROFS"
    struct.pack_into("<I", data, 44, 4096)
    struct.pack_into("<4sB", data, 4096, b"ROFx", 48)
    struct.pack_into("<IIII", data, 4096 + 8, 4096 + 48, treeSize, 4096 + 48 + treeSize, filesSize)
    struct.pack_into("<I", data, 4096 + 36, len(data) - 4096)
    struct.pack_into("<I", data, 4096 + 44, 4096)
    header = bytearray(4096)
    struct.pack_into("<8sI", header, 0, b"SYBROFS\0", len(data))
    return header + data


class CameraProviderTests(TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(chdir(root))
        self.fp1 = root / "fp1"
        self.pdk = root / "build/epocroot/epoc32"
        (self.pdk / "include").mkdir(parents=True)
        (self.pdk / "include/ecam.h").write_bytes(b"pdk")
        self.archive = root / "cache/pdk4.0a/binaries_armv5_lib.7z.zip"
        self.sources = Path("studio-guest")
        self.sources.mkdir()
        for item in (
            "build_camera93.sh",
            "camera93.def",
            "camera93.cpp",
            "camera93_sensor.h",
            "camera93_base.h",
        ):
            (self.sources / item).write_text(item)

    def testN93RecorderIsScopedAndInvalidatesThePrivateProvider(self):
        self.archive.parent.mkdir(parents=True)
        self.archive.write_bytes(b"pdklibs")
        run = Mock()
        for item in ("video93.def", "video93.h", "video93_clip.h"):
            (self.sources / item).write_text(item)
        dll = buildProvider(self.fp1, run, MODEL)
        run.assert_called_once_with(
            "bash", self.sources / "build_camera93.sh", dll.parent, self.pdk, "rm55"
        )
        regular = buildProvider(self.fp1, run)
        self.assertNotEqual(dll, regular)
        (self.sources / "video93_clip.h").write_bytes(b"changed")
        self.assertNotEqual(buildProvider(self.fp1, run, MODEL), dll)
        self.assertEqual(buildProvider(self.fp1, run), regular)

    def testPdkWithoutSdkAndCacheInvalidation(self):
        self.archive.parent.mkdir(parents=True)
        self.archive.write_bytes(b"pdklibs")
        run = Mock()
        dll = buildProvider(self.fp1, run)
        run.assert_called_once_with(
            "bash", self.sources / "build_camera93.sh", dll.parent, self.pdk
        )
        dll.parent.mkdir(parents=True)
        dll.write_bytes(b"dll")
        self.assertEqual(buildProvider(self.fp1, run), dll)
        run.assert_called_once()
        self.archive.write_bytes(b"updated")
        rebuilt = buildProvider(self.fp1, run)
        self.assertNotEqual(rebuilt, dll)
        (self.sources / "camera93_base.h").write_bytes(b"changed")
        self.assertNotEqual(buildProvider(self.fp1, run), rebuilt)

    def testOlderEngineWithSeparateSdk(self):
        (self.fp1 / "include").mkdir(parents=True)
        (self.fp1 / "include/ecam.h").write_bytes(b"fp1")
        run = Mock()
        dll = buildProvider(self.fp1, run)
        run.assert_called_once_with(
            "bash", self.sources / "build_camera93.sh", dll.parent, self.fp1
        )

    def testBelleSurfaceProviderCachedSeparately(self):
        self.archive.parent.mkdir(parents=True)
        self.archive.write_bytes(b"pdklibs")
        run = Mock()
        regular = buildProvider(self.fp1, run, "nokia-5800-rm356")
        belle = buildProvider(self.fp1, run, "nokia-808-rm807@variant")
        self.assertNotEqual(regular, belle)
        run.assert_called_with(
            "bash", self.sources / "build_camera93.sh", belle.parent, self.pdk, "gce"
        )


class CameraRomTests(TestCase):
    def setUp(self):
        self.enterContext(patch.object(sys, "path", [str(TOOLS), *sys.path]))
        import rofs

        self.rofs = rofs
        root = Path(self.enterContext(TemporaryDirectory()))
        self.instance = Mock()
        self.instance.read.return_value = {"_dir": str(root / "instance"), "name": "phone"}
        self.instance.device_id.return_value = MODEL
        self.instance.running.return_value = False
        self.enterContext(patch.dict(sys.modules, instance=self.instance, device=Mock()))
        self.kernel = root / "hybrid.img"
        self.kernel.write_bytes(b"kernel")
        self.romFileSystem = root / "hybrid.img.rofs"
        self.romFileSystem.write_bytes(flash(rofs))
        self.provider = root / "ecam.dll"
        self.provider.write_bytes(image(0x101FB4C3))

    def generate(self):
        return Path(cameraRom("phone", MODEL, self.provider, self.kernel))

    def testRecorderIsBoundOnlyToTheKnownN93CameraClient(self):
        ordinals = (35, 36, 37, 38, 40, 44, 45, 49, 50, 51, 52, 53, 54, 58, 79, 80, 84, 91)
        raw = image(0x101F8569) + bytes(256)
        struct.pack_into("<I", raw, 0x54, 2)
        struct.pack_into("<I", raw, 0x6C, 240)
        struct.pack_into("<19I", raw, 156, 3, *ordinals)
        struct.pack_into("<6I", raw, 240, 200, 112, 1, 0, 148, 18)
        struct.pack_into("<18I", raw, 264, *range(4, 76, 4))
        raw[352:381] = b"ecam{000a0000}[101fb4c3].dll\0"
        name = b"mediaclientvideo{000a0000}[101f4569].dll\0"
        raw[388 : 388 + len(name)] = name
        self.assertIn(name, _client(raw, 32))
        converted = _client(raw, 32, video=True)
        self.assertNotIn(name, converted)
        self.assertEqual(struct.unpack_from("<18I", converted, 160), tuple(range(15, 33)))
        struct.pack_into("<I", raw, 160, 1)
        self.assertIn(name, _client(raw, 32, video=True))

    def testRofsMojaveSelectsRearLensFactoryOnly(self):
        provider = bytearray(self.provider.read_bytes())
        with self.assertRaisesRegex(ValueError, "ordinal"):
            _overlay(self.romFileSystem.read_bytes(), provider, mojave=True)
        struct.pack_into("<I", provider, 0x5C, 14)
        for enabled, factory in ((False, 3), (True, 14)):
            _, data = _overlay(self.romFileSystem.read_bytes(), provider, mojave=enabled)
            data[4:48] = data[4100:4144]
            _, offset = self.rofs.lookup(data, "sys/bin/caeengine.dll")
            self.assertEqual(struct.unpack_from("<II", data, offset + 156), (2, factory))

    def testIsolatedImageAndCache(self):
        original = self.romFileSystem.read_bytes()
        rom = self.generate()
        self.assertEqual(self.generate(), rom)
        self.assertEqual(rom.read_bytes(), self.kernel.read_bytes())
        self.assertEqual(self.romFileSystem.read_bytes(), original)
        output = rom.with_suffix(".img.rofs").read_bytes()
        self.assertEqual(output[4096:8192], original[4096:8192])
        self.assertEqual(struct.unpack_from("<I", output, 8)[0], len(output) - 4096)
        merged = bytearray(output[4096:])
        merged[4:48] = merged[4100:4144]
        size, offset = self.rofs.lookup(merged, "sys/bin/ifzc.dll")
        self.assertEqual(merged[offset : offset + size], self.provider.read_bytes())
        size, offset = self.rofs.lookup(merged, "sys/bin/caeengine.dll")
        self.assertIn(b"ifzc{000a0000}[101fb4c3].dll", merged[offset : offset + size])
        self.provider.write_bytes(self.provider.read_bytes() + b"new")
        self.assertNotEqual(self.generate(), rom)

    def testIncompatibleInputsAndLiveInstance(self):
        self.instance.running.return_value = True
        with self.assertRaisesRegex(ValueError, "Stop"):
            self.generate()
        self.instance.running.return_value = False
        self.provider.write_bytes(image(0x12345678))
        with self.assertRaisesRegex(ValueError, "provider"):
            self.generate()
        self.provider.write_bytes(image(0x101FB4C3))
        self.romFileSystem.write_bytes(self.romFileSystem.read_bytes().replace(b"ecam{", b"other"))
        with self.assertRaisesRegex(ValueError, "ECAM import"):
            self.generate()
        self.assertFalse((self.kernel.parent / "instance").exists())
        self.assertIsNone(cameraRom("phone", "unknown-board"))


class CameraXipTests(TestCase):
    def setUp(self):
        self.kernel = bytearray(4096)
        self.base = 0x80000000
        self.code = 0x10000
        self.provider = bytearray(256)
        self.rom = Mock(base=self.base, size=len(self.kernel), comptype=0)

        def readKernelWord(addr):
            return struct.unpack_from("<I", self.kernel, addr - self.base)[0]

        self.rom.u32.side_effect = readKernelWord
        self.modules = {
            "ecam.dll": dict(uid3=0x101FB4C3, expdir=self.base + 400, expcount=9),
            "caeengine.dll": dict(uid3=0x101F8569, code=self.base + 1024, codesize=256),
            "rrsensorapi.dll": dict(uid3=0x10273022, expdir=self.base + 512, expcount=4),
            "cammojave.exe": dict(uid3=0x101FFA86, code=self.base + 1536, codesize=256),
        }

        def listRomModules():
            return (dict(path="Sys/Bin/" + key, addr=key) for key in self.modules)

        self.rom.walk.side_effect = listRomModules
        self.rom.image.side_effect = self.modules.__getitem__
        loader = Mock()
        loader.parse_bytes.return_value = (
            dict(
                codeoff=64,
                codesize=192,
                codebase=self.code,
                expdircount=14,
                expdiroff=64,
                uid3=0x101FB4C3,
                datasize=0,
                bss=0,
                dllrefcount=0,
                importoff=0,
                codereloff=0,
            ),
            self.provider,
        )
        loader.relocs.return_value = [(8, 0x1000)]
        self.enterContext(
            patch.dict(sys.modules, romimg=Mock(Rom=Mock(return_value=self.rom)), e32load=loader)
        )
        for ordinalIndex in range(14):
            struct.pack_into(
                "<I", self.provider, 64 + ordinalIndex * 4, self.code + 80 + ordinalIndex * 4
            )
        for library, first, ordinals in (
            ("ecam.dll", 1024, (2, 3)),
            ("rrsensorapi.dll", 1536, (1, 2, 3, 4)),
        ):
            for ordinalIndex, ordinal in enumerate(ordinals):
                entry = self.modules[library]["expdir"] - self.base + (ordinal - 1) * 4
                address = self.base + 2800 + entry
                struct.pack_into("<I", self.kernel, entry, address)
                struct.pack_into("<II", self.kernel, first + ordinalIndex * 8, 0xE51FF004, address)

    def testOnlyTheTwoNativeClientsAreRebound(self):
        before = bytes(self.kernel)
        result = _xip(self.kernel, self.provider)
        self.assertEqual(self.kernel, before)
        self.assertEqual(len(result), 8192)
        self.assertEqual(result[400:540], before[400:540])
        for start, exports in ((1024, (2, 14)), (1536, (10, 11, 12, 13))):
            for ordinalIndex, ordinal in enumerate(exports):
                expected = self.base + 4096 + 80 + 4 * (ordinal - 1)
                self.assertEqual(
                    struct.unpack_from("<II", result, start + ordinalIndex * 8),
                    (0xE51FF004, expected),
                )
        self.assertEqual(struct.unpack_from("<I", result, 4096 + 8)[0], self.base + 4096 + 88)

    def addDeviceModePlugin(self):
        self.modules["devicemodehandlerplugin.dll"] = dict(
            uid3=0x10207133, code=self.base + 2048, codesize=256
        )
        # Identical sensor imports in a different client must remain untouched.
        self.modules["other.dll"] = dict(uid3=0x20000001, code=self.base + 2304, codesize=256)
        for offset in (2048, 2304):
            self.kernel[offset : offset + 32] = self.kernel[1536:1568]
            struct.pack_into("<I", self.kernel, offset + 64, 0x20000581)

    def testN95DeviceModeOnlyRebindsSensorDiscoveryAndCreation(self):
        self.addDeviceModePlugin()
        original = bytes(self.kernel)
        expected = bytearray(_xip(self.kernel, self.provider))
        self.assertEqual(expected[2048:2560], original[2048:2560])
        for ordinalIndex, index in enumerate((10, 11)):
            address = self.base + len(self.kernel) + 80 + 4 * (index - 1)
            struct.pack_into("<I", expected, 2048 + ordinalIndex * 8 + 4, address)
        struct.pack_into("<I", expected, 2048 + 64, 0xE0A70224)
        self.assertEqual(_xip(self.kernel, self.provider, n95=True), expected)
        self.assertEqual(self.kernel, original)

    def testN95DeviceModeIgnoresUnknownPluginUid(self):
        self.addDeviceModePlugin()
        self.modules["devicemodehandlerplugin.dll"]["uid3"] = (
            self.modules["devicemodehandlerplugin.dll"]["uid3"] + 1
        )
        self.assertEqual(
            _xip(self.kernel, self.provider, n95=True), _xip(self.kernel, self.provider)
        )

    def testN95DeviceModeIgnoresUnknownSensorUid(self):
        self.addDeviceModePlugin()
        # CamMojave independently rejects a sensor API it does not recognize.
        del self.modules["cammojave.exe"]
        self.modules["rrsensorapi.dll"]["uid3"] = self.modules["rrsensorapi.dll"]["uid3"] + 1
        self.assertEqual(
            _xip(self.kernel, self.provider, n95=True), _xip(self.kernel, self.provider)
        )

    def testMissingSensorAndAmbiguousImportAreRejected(self):
        del self.modules["rrsensorapi.dll"]
        with self.assertRaisesRegex(ValueError, "sensor"):
            _xip(self.kernel, self.provider)
        del self.modules["cammojave.exe"]
        self.kernel[1056:1064] = self.kernel[1024:1032]
        with self.assertRaisesRegex(ValueError, "import layout"):
            _xip(self.kernel, self.provider)

    def testModernFactoryHandlesDuplicateAndLegacyLenses(self):
        del self.modules["cammojave.exe"]
        self.modules["ecam.dll"]["expcount"] = 25
        struct.pack_into("<I", self.kernel, 464, self.base + 2800)
        struct.pack_into("<II", self.kernel, 1040, 0xE51FF004, self.base + 2800)
        original = bytes(self.kernel)
        result = _xip(self.kernel, self.provider, modern=True)
        for ordinal, index in ((2, 2), (3, 3), (15, 8), (17, 9)):
            expected = self.base + 4096 + 80 + 4 * (index - 1)
            self.assertEqual(struct.unpack_from("<I", result, 400 + 4 * (ordinal - 1))[0], expected)
        self.assertEqual(self.kernel, original)
        self.assertEqual(result[416:456], original[416:456])
