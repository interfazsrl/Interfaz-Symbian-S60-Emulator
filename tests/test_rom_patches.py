"""Synthetic validation of offline Open4All planning and patch dispatch."""

import copy
import json
import os
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest.mock import patch

import studio_rom_patches as romPatches


def samplePatternBytes(pattern):
    sample = bytearray()
    for characterIndex in range(0, len(pattern), 2):
        part = pattern[characterIndex : characterIndex + 2]
        if part == "??":
            sample.append(0x5A)
        else:
            sample.append(int(part, 16))
    return bytes(sample)


def createFixture(base=0x80000000):
    fileServerImage = bytearray(b"\x33" * 32)
    for original, _unusedReplacement in romPatches.OPEN4ALL["lines"]:
        fileServerImage = fileServerImage + samplePatternBytes(original) + b"\x44" * 7
    address = base + 0x300
    flatImage = bytearray(0x1000)
    flatImage[address - base : address - base + len(fileServerImage)] = fileServerImage
    metadata = {
        "base": base,
        "files": [
            {"path": "/Sys/Bin/efile.exe", "addr": address, "size": len(fileServerImage)},
        ],
    }
    return bytes(flatImage), metadata, bytes(fileServerImage)


class RomPatchPlanTests(unittest.TestCase):
    def testOpen4allSupportsEveryMappedEdition(self):
        flatImage, metadata, _unusedFileServerImage = createFixture()
        for edition, platform in (
            ("S60 3rd", "s60v3"),
            ("S60 3rd FP1", "s60v3"),
            ("S60 3rd FP2", "s60v3"),
            ("S60 5th", "s60v5"),
        ):
            plan = romPatches.planPatches(flatImage, metadata, edition)
            self.assertEqual(plan["platform"], platform)
            self.assertEqual(plan["open4all"], "Open4All")
            self.assertEqual(plan["open4all_matched"], 1)
            self.assertEqual(len(plan["patches"]), 1)
        self.assertEqual(
            set(romPatches.EDITION_RULES), {"S60 3rd", "S60 3rd FP1", "S60 3rd FP2", "S60 5th"}
        )

    def testPatchChangesOnlyEfileAndMatchesTheRuntimeExpression(self):
        flatImage, metadata, fileServerImage = createFixture()
        plan = romPatches.planPatches(flatImage, metadata, "S60 3rd FP1")
        result = bytearray(flatImage)
        for address, before, after in plan["patches"]:
            offset = address - metadata["base"]
            self.assertEqual(bytes(result[offset : offset + len(before)]), before)
            result[offset : offset + len(before)] = after
        changed = bytes(result[0x300 : 0x300 + len(fileServerImage)])
        self.assertIn(samplePatternBytes(romPatches.OPEN4ALL["lines"][0][1]), changed)
        self.assertNotIn(samplePatternBytes(romPatches.OPEN4ALL["lines"][0][0]), changed)
        self.assertEqual(bytes(result[:0x300]), flatImage[:0x300])
        candidate, edits, unmatched = romPatches.applyLines(changed, romPatches.OPEN4ALL["lines"])
        self.assertFalse(edits)
        self.assertEqual(len(unmatched), 1)
        self.assertEqual(candidate, changed)
        self.assertEqual(len(plan["patches"][0][2]), 36)

    def testUnmatchedAndMissingTargetsAreRefused(self):
        flatImage, metadata, _unusedFileServerImage = createFixture()
        imageWithoutFileServer = bytearray(flatImage)
        imageWithoutFileServer[0x300:] = b"\0" * (len(imageWithoutFileServer) - 0x300)
        with self.assertRaisesRegex(romPatches.UnsupportedFirmware, "Open4All"):
            romPatches.planPatches(bytes(imageWithoutFileServer), metadata, "S60 3rd")
        missing = {"base": 0x80000000, "files": []}
        with self.assertRaisesRegex(romPatches.UnsupportedFirmware, "Expected one"):
            romPatches.planPatches(flatImage, missing, "S60 3rd")
        with self.assertRaisesRegex(romPatches.UnsupportedFirmware, "only"):
            romPatches.planPatches(flatImage, metadata, "S60 2nd")

    def testGeneratedPatchFileIsAcceptedShape(self):
        flatImage, metadata, _unusedFileServerImage = createFixture()
        plan = romPatches.planPatches(flatImage, metadata, "S60 3rd FP2")
        text = romPatches.renderPatchFile(plan["patches"])
        rows = []
        for line in text.splitlines():
            if line and not line.startswith("#"):
                rows.append(line.split())
        self.assertEqual(len(rows), len(plan["patches"]))
        for address, before, after in rows:
            self.assertEqual(len(address), 8)
            self.assertEqual(len(before), len(after))
            self.assertEqual(len(before) % 2, 0)

    def testVariantIsAppendedOnceToOverlay(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "firmware.toml").write_text('[firmware]\nversion = "1.0"\n', encoding="utf-8")
            original = (root / "firmware.toml").read_text(encoding="utf-8")
            romPatches._ensureVariantFile({"_dir": str(root)})
            first = (root / "firmware.toml").read_text(encoding="utf-8")
            romPatches._ensureVariantFile({"_dir": str(root)})
            self.assertEqual(first, (root / "firmware.toml").read_text(encoding="utf-8"))
            parsed = tomllib.loads(first)
            self.assertEqual(
                parsed["rom"]["variants"][romPatches.VARIANT]["image"], romPatches.VARIANT_IMAGE
            )
            self.assertEqual(parsed["firmware"], {"version": "1.0"})
            self.assertTrue(first.startswith(original))

    def testInstallserverMappingUsesTheDocumentedBinaryPerModel(self):
        self.assertEqual(
            romPatches.INSTALLSERVER_MODELS,
            {
                "nokia-3250-rm38": "nokia3250",
                "nokia-n73-rm132": "sym91",
                "nokia-n93-rm55": "sym92",
                "nokia-n95-rm159": "sym92",
                "nokia-n95-8gb-rm320": "sym92",
                "nokia-e71-rm346": "sym92",
                "nokia-e72-rm530": "sym93_94",
                "nokia-5800-rm356": "sym93_94",
            },
        )
        digests = {}
        for assetKey, asset in romPatches.INSTALLSERVER_ASSETS.items():
            digests[assetKey] = (asset["size"], asset["sha256"])
        self.assertEqual(
            digests["sym91"],
            (37332, "10b5255dfb439d9b5b254762cdecab01aefb4578364347fddde2e65129141e87"),
        )
        self.assertEqual(
            digests["sym92"],
            (37413, "280b68c451c0c9c5c65e84fcaef78a6802f2c59b56fcbe95f00635c1ce807cf0"),
        )
        self.assertEqual(
            digests["sym93_94"],
            (76816, "09dfd642176926e6bea1b392614e143c8aa38f661dc91e8f13687d25efb49c73"),
        )
        self.assertEqual(
            digests["nokia3250"],
            (53780, "5dbb85bbfe48c544954b45c227463ede004513c22abe0532e5663fb472094a7f"),
        )


class FakeDevice:
    def __init__(self, root, patchedImage):
        self.root = Path(root)
        self.builds = []
        self.patchedImage = patchedImage

    def get(self, profile, key, default=None):
        value = profile
        for part in key.split("."):
            if not isinstance(value, dict) or part not in value:
                return default
            value = value[part]
        return value

    def paths(self, profile):
        return {
            "dir": str(self.root),
            "core_flat": str(self.root / "core-flat.img"),
            "core_json": str(self.root / "core.json"),
        }

    def build(self, profile, variant=None):
        self.builds.append((copy.deepcopy(profile), variant))
        assert variant == romPatches.VARIANT
        assert self.get(profile, "rom.variants.%s" % variant) == {"image": romPatches.VARIANT_IMAGE}
        patchFile = Path(profile["_dirs"][0]) / romPatches.PATCH_FILE
        assert patchFile.is_file()
        flatImage = bytearray((self.root / "core-flat.img").read_bytes())
        for line in patchFile.read_text(encoding="ascii").splitlines():
            if not line or line.startswith("#"):
                continue
            address, before, after = line.split()
            before = bytes.fromhex(before)
            after = bytes.fromhex(after)
            offset = int(address, 16) - 0x80000000
            assert flatImage[offset : offset + len(before)] == before
            flatImage[offset : offset + len(before)] = after
        assert bytes(flatImage) == self.patchedImage
        output = self.root / romPatches.VARIANT_IMAGE
        output.write_bytes(self.patchedImage)
        return str(output)


class FakeInstance:
    def __init__(self, root, instanceState, profile):
        self.root = Path(root)
        self.instanceState = instanceState
        self.base = profile
        self.writes = []

    def read(self, name):
        assert name == "sdemo"
        return self.instanceState

    def device_id(self, instanceState):
        return "nokia-n95-8gb-rm320@35.0.001"

    def running(self, instanceState):
        return False

    def profile(self, instanceState):
        result = copy.deepcopy(self.base)
        data = tomllib.loads((self.root / "firmware.toml").read_text(encoding="utf-8"))
        result["rom"].update(data.get("rom", {}))
        result["_model"] = "nokia-n95-8gb-rm320"
        result["_dir"] = str(self.root)
        result["_dirs"] = [str(self.root)]
        return result

    def write(self, instanceState):
        self.writes.append(copy.deepcopy(instanceState))


class RomPatchDispatchTests(unittest.TestCase):
    def setUp(self):
        self.temporaryDirectory = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(self.temporaryDirectory)
        previousDirectory = os.getcwd()
        os.chdir(self.root)
        self.addCleanup(os.chdir, previousDirectory)
        self.enterContext(patch.object(romPatches, "_isStopped", return_value=None))
        self.enterContext(
            patch.object(romPatches, "_readAssetBytes", return_value=b"VERIFIED INSTALLSERVER")
        )
        self.installCalls = []
        self.restoreCalls = []

        def simulateInstall(instanceDirectory, payload):
            self.installCalls.append((Path(instanceDirectory), payload))
            return {
                "had_existing": False,
                "backup": "",
                "path": "C:\\sys\\bin\\installserver.exe",
                "sha256": romPatches.sha256(payload).hexdigest(),
                "bytes": len(payload),
            }

        def simulateRestore(instanceDirectory, installed):
            self.restoreCalls.append((Path(instanceDirectory), dict(installed)))

        self.enterContext(patch.object(romPatches, "_installBinary", side_effect=simulateInstall))
        self.enterContext(patch.object(romPatches, "_restoreBinary", side_effect=simulateRestore))
        self.enterContext(patch.object(romPatches, "_requireMtools", return_value=None))
        self.enterContext(
            patch.object(romPatches, "_systemDriveImage", return_value=self.root / "nvmemory.img")
        )
        flatImage, metadata, _unusedFileServerImage = createFixture()
        plan = romPatches.planPatches(flatImage, metadata, "S60 3rd FP1")
        patched = bytearray(flatImage)
        for address, before, after in plan["patches"]:
            offset = address - metadata["base"]
            assert bytes(patched[offset : offset + len(before)]) == before
            patched[offset : offset + len(before)] = after
        self.flatImage = flatImage
        self.metadata = metadata
        self.patched = bytes(patched)
        (self.root / "core-flat.img").write_bytes(flatImage)
        (self.root / "core.json").write_text(json.dumps(metadata), encoding="utf-8")
        (self.root / "hybrid.img").write_bytes(b"ORIGINAL ROM")
        (self.root / "nvmemory.img").write_bytes(b"C DRIVE")
        (self.root / "firmware.toml").write_text(
            '[firmware]\nversion = "35.0.001"\n[rom]\ncode_patches = []\n', encoding="utf-8"
        )
        profile = {"platform": {"ui": "s60-3.1"}, "rom": {"code_patches": []}}
        instanceDirectory = self.root / "build" / "instances" / "sdemo"
        (instanceDirectory / "drives").mkdir(parents=True)
        (instanceDirectory / "drives" / "nvmemory.img").write_bytes(b"C DRIVE")
        (instanceDirectory / "instance.toml").write_text("schema = 1\n", encoding="utf-8")
        self.instanceDirectory = instanceDirectory
        self.instanceState = {
            "name": "sdemo",
            "model": "nokia-n95-8gb-rm320",
            "firmware": "35.0.001",
            "rom_variant": "",
            "_dir": str(instanceDirectory),
        }
        self.device = FakeDevice(self.root, self.patched)
        self.instanceApi = FakeInstance(self.root, self.instanceState, profile)
        self.enterContext(
            patch.object(
                romPatches, "_loadEngineModules", return_value=(self.device, self.instanceApi)
            )
        )
        self.request = {
            "engine": "nokia-n95-8gb-rm320@35.0.001",
            "instance": "sdemo",
            "edition": "S60 3rd FP1",
        }

    def testApplyThenRestorePreservesStockImageAndCIsReversible(self):
        before = romPatches.dispatch(dict(self.request, op="status"))
        self.assertTrue(before["eligible"])
        self.assertFalse(before["applied"])
        self.assertEqual(before["installserver"], romPatches.INSTALLSERVER_ASSETS["sym92"]["label"])
        applied = romPatches.dispatch(dict(self.request, op="apply"))
        self.assertTrue(applied["applied"])
        self.assertEqual(applied["installserver_asset"], "sym92")
        self.assertEqual(len(applied["patches"]), 2)
        self.assertEqual(self.instanceState["rom_variant"], romPatches.VARIANT)
        self.assertEqual(self.instanceApi.writes[-1]["rom_variant"], romPatches.VARIANT)
        self.assertEqual((self.root / "hybrid.img").read_bytes(), b"ORIGINAL ROM")
        self.assertEqual((self.root / romPatches.VARIANT_IMAGE).read_bytes(), self.patched)
        self.assertEqual(len(self.installCalls), 1)
        self.assertEqual(self.installCalls[0][1], b"VERIFIED INSTALLSERVER")
        state = json.loads((self.instanceDirectory / romPatches.STATE_FILE).read_text())
        self.assertTrue(state["applied"])
        self.assertEqual(state["installserver_asset"], "sym92")
        self.assertIn("installserver_install", state)
        builds = len(self.device.builds)
        secondResult = romPatches.dispatch(dict(self.request, op="apply"))
        self.assertTrue(secondResult["applied"])
        self.assertEqual(len(self.device.builds), builds)
        restored = romPatches.dispatch(dict(self.request, op="restore"))
        self.assertFalse(restored["applied"])
        self.assertTrue(restored["eligible"])
        self.assertEqual(self.instanceState["rom_variant"], "")
        self.assertEqual(self.instanceApi.writes[-1]["rom_variant"], "")
        self.assertEqual(len(self.restoreCalls), 1)
        self.assertFalse(
            json.loads((self.instanceDirectory / romPatches.STATE_FILE).read_text())["applied"]
        )

    def testRunningPhoneAndForeignVariantAreRefused(self):
        with patch.object(
            romPatches, "_isStopped", side_effect=ValueError("Stop the selected phone")
        ):
            with self.assertRaisesRegex(ValueError, "Stop"):
                romPatches.dispatch(dict(self.request, op="apply"))
        self.assertFalse(self.device.builds)
        self.assertFalse(self.installCalls)
        self.instanceState["rom_variant"] = "clock-nitz"
        with self.assertRaisesRegex(ValueError, "Another ROM variant"):
            romPatches.dispatch(dict(self.request, op="apply"))
        self.assertFalse(self.device.builds)

    def testOpen4allCanBeAppliedAndRestoredWithoutInstallServerAsset(self):
        missing = FileNotFoundError("InstallServer asset is not included in this copy: installserver-sym92.exe")
        with patch.object(romPatches, "_readAssetBytes", side_effect=missing):
            before = romPatches.dispatch(dict(self.request, op="status"))
            self.assertTrue(before["eligible"])
            self.assertFalse(before["applied"])
            self.assertFalse(before["installserver_available"])
            self.assertEqual(before["open4all"], "Open4All")
            applied = romPatches.dispatch(dict(self.request, op="apply"))
            self.assertTrue(applied["applied"])
            self.assertEqual(len(applied["patches"]), 2)
            self.assertEqual(applied["patches"][0]["state"], "Unavailable")
            self.assertEqual(applied["patches"][1]["state"], "Applied")
            self.assertEqual(self.instanceState["rom_variant"], romPatches.VARIANT)
            self.assertEqual((self.root / romPatches.VARIANT_IMAGE).read_bytes(), self.patched)
            self.assertEqual((self.root / "hybrid.img").read_bytes(), b"ORIGINAL ROM")
            self.assertFalse(self.installCalls)
            state = json.loads((self.instanceDirectory / romPatches.STATE_FILE).read_text())
            self.assertEqual(state["schema"], 2)
            self.assertTrue(state["applied"])
            self.assertIsNone(state["installserver_install"])
            self.assertFalse(state["installserver_available"])
            restored = romPatches.dispatch(dict(self.request, op="restore"))
            self.assertFalse(restored["applied"])
            self.assertEqual(self.instanceState["rom_variant"], "")
            self.assertFalse(self.restoreCalls)

    def testInstallServerCanBeAddedLaterWithoutRebuildingOpen4all(self):
        missing = FileNotFoundError("InstallServer asset is not included in this copy: installserver-sym92.exe")
        with patch.object(romPatches, "_readAssetBytes", side_effect=missing):
            openOnly = romPatches.dispatch(dict(self.request, op="apply"))
            self.assertTrue(openOnly["applied"])
            self.assertEqual(len(self.device.builds), 1)
        upgraded = romPatches.dispatch(dict(self.request, op="apply"))
        self.assertTrue(upgraded["applied"])
        self.assertEqual(len(self.device.builds), 1)
        self.assertEqual(len(self.installCalls), 1)
        self.assertEqual(upgraded["patches"][0]["state"], "Applied")
        self.assertEqual(upgraded["patches"][1]["state"], "Applied")
        state = json.loads((self.instanceDirectory / romPatches.STATE_FILE).read_text())
        self.assertTrue(state["installserver_available"])
        self.assertIsInstance(state["installserver_install"], dict)
        self.assertTrue(state["applied"])
        restored = romPatches.dispatch(dict(self.request, op="restore"))
        self.assertFalse(restored["applied"])
        self.assertEqual(len(self.restoreCalls), 1)

    def testUnmatchedFirmwareLeavesInstanceAndDriveUntouched(self):
        broken = bytearray(self.flatImage)
        broken[0x300:] = b"\0" * (len(broken) - 0x300)
        (self.root / "core-flat.img").write_bytes(broken)
        with self.assertRaisesRegex(romPatches.UnsupportedFirmware, "Open4All"):
            romPatches.dispatch(dict(self.request, op="apply"))
        self.assertEqual(self.instanceState["rom_variant"], "")
        self.assertFalse(self.device.builds)
        self.assertFalse(self.installCalls)
        self.assertEqual((self.root / "hybrid.img").read_bytes(), b"ORIGINAL ROM")


if __name__ == "__main__":
    unittest.main()
