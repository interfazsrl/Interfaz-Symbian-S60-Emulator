"""Synthetic validation of offline Open4All planning and patch dispatch."""
from pathlib import Path
import copy
import json
import os
import tempfile
import unittest
import tomllib
from unittest.mock import patch

import studio_rom_patches as rp


def concrete(pattern):
    return bytes(0x5a if part == "??" else int(part, 16)
                 for part in (pattern[i:i + 2] for i in range(0, len(pattern), 2)))


def fixture(base=0x80000000):
    efile = bytearray(b"\x33" * 32)
    for original, _replacement in rp.OPEN4ALL["lines"]:
        efile += concrete(original) + b"\x44" * 7
    address = base + 0x300
    flat = bytearray(0x1000)
    flat[address - base:address - base + len(efile)] = efile
    meta = {"base": base, "files": [
        {"path": "/Sys/Bin/efile.exe", "addr": address, "size": len(efile)},
    ]}
    return bytes(flat), meta, bytes(efile)


class RomPatchPlanTests(unittest.TestCase):
    def test_open4all_supports_every_mapped_edition(self):
        flat, meta, _efile = fixture()
        for edition, platform in (("S60 3rd", "s60v3"), ("S60 3rd FP1", "s60v3"),
                                  ("S60 3rd FP2", "s60v3"), ("S60 5th", "s60v5")):
            plan = rp.plan_patches(flat, meta, edition)
            self.assertEqual(plan["platform"], platform)
            self.assertEqual(plan["open4all"], "Open4All")
            self.assertEqual(plan["open4all_matched"], 1)
            self.assertEqual(len(plan["patches"]), 1)
        self.assertEqual(set(rp.EDITION_RULES),
                         {"S60 3rd", "S60 3rd FP1", "S60 3rd FP2", "S60 5th"})

    def test_patch_changes_only_efile_and_matches_the_runtime_expression(self):
        flat, meta, efile = fixture()
        plan = rp.plan_patches(flat, meta, "S60 3rd FP1")
        result = bytearray(flat)
        for address, before, after in plan["patches"]:
            offset = address - meta["base"]
            self.assertEqual(bytes(result[offset:offset + len(before)]), before)
            result[offset:offset + len(before)] = after
        changed = bytes(result[0x300:0x300 + len(efile)])
        self.assertIn(concrete(rp.OPEN4ALL["lines"][0][1]), changed)
        self.assertNotIn(concrete(rp.OPEN4ALL["lines"][0][0]), changed)
        self.assertEqual(bytes(result[:0x300]), flat[:0x300])
        candidate, edits, unmatched = rp.apply_lines(changed, rp.OPEN4ALL["lines"])
        self.assertFalse(edits)
        self.assertEqual(len(unmatched), 1)
        self.assertEqual(candidate, changed)
        self.assertEqual(len(plan["patches"][0][2]), 36)

    def test_unmatched_and_missing_targets_are_refused(self):
        flat, meta, _efile = fixture()
        no_efile = bytearray(flat)
        no_efile[0x300:] = b"\0" * (len(no_efile) - 0x300)
        with self.assertRaisesRegex(rp.UnsupportedFirmware, "Open4All"):
            rp.plan_patches(bytes(no_efile), meta, "S60 3rd")
        missing = {"base": 0x80000000, "files": []}
        with self.assertRaisesRegex(rp.UnsupportedFirmware, "Expected one"):
            rp.plan_patches(flat, missing, "S60 3rd")
        with self.assertRaisesRegex(rp.UnsupportedFirmware, "only"):
            rp.plan_patches(flat, meta, "S60 2nd")

    def test_generated_patch_file_is_accepted_shape(self):
        flat, meta, _efile = fixture()
        plan = rp.plan_patches(flat, meta, "S60 3rd FP2")
        text = rp.render_patch_file(plan["patches"])
        rows = [line.split() for line in text.splitlines() if line and not line.startswith("#")]
        self.assertEqual(len(rows), len(plan["patches"]))
        for address, before, after in rows:
            self.assertEqual(len(address), 8)
            self.assertEqual(len(before), len(after))
            self.assertEqual(len(before) % 2, 0)

    def test_variant_is_appended_once_to_overlay(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "firmware.toml").write_text('[firmware]\nversion = "1.0"\n', encoding="utf-8")
            original = (root / "firmware.toml").read_text(encoding="utf-8")
            rp._ensure_variant_file({"_dir": str(root)})
            first = (root / "firmware.toml").read_text(encoding="utf-8")
            rp._ensure_variant_file({"_dir": str(root)})
            self.assertEqual(first, (root / "firmware.toml").read_text(encoding="utf-8"))
            parsed = tomllib.loads(first)
            self.assertEqual(parsed["rom"]["variants"][rp.VARIANT]["image"], rp.VARIANT_IMAGE)
            self.assertEqual(parsed["firmware"], {"version": "1.0"})
            self.assertTrue(first.startswith(original))

    def test_installserver_mapping_uses_the_documented_binary_per_model(self):
        self.assertEqual(rp.INSTALLSERVER_MODELS, {
            "nokia-3250-rm38": "nokia3250",
            "nokia-n73-rm132": "sym91",
            "nokia-n93-rm55": "sym92",
            "nokia-n95-rm159": "sym92",
            "nokia-n95-8gb-rm320": "sym92",
            "nokia-e71-rm346": "sym92",
            "nokia-e72-rm530": "sym93_94",
            "nokia-5800-rm356": "sym93_94",
        })
        digests = {key: (value["size"], value["sha256"]) for key, value in rp.INSTALLSERVER_ASSETS.items()}
        self.assertEqual(digests["sym91"], (37332, "10b5255dfb439d9b5b254762cdecab01aefb4578364347fddde2e65129141e87"))
        self.assertEqual(digests["sym92"], (37413, "280b68c451c0c9c5c65e84fcaef78a6802f2c59b56fcbe95f00635c1ce807cf0"))
        self.assertEqual(digests["sym93_94"], (76816, "09dfd642176926e6bea1b392614e143c8aa38f661dc91e8f13687d25efb49c73"))
        self.assertEqual(digests["nokia3250"], (53780, "5dbb85bbfe48c544954b45c227463ede004513c22abe0532e5663fb472094a7f"))


class FakeDevice:
    def __init__(self, root, patched_image):
        self.root = Path(root)
        self.builds = []
        self.patched_image = patched_image

    def get(self, profile, key, default=None):
        value = profile
        for part in key.split("."):
            if not isinstance(value, dict) or part not in value:
                return default
            value = value[part]
        return value

    def paths(self, profile):
        return {"dir": str(self.root), "core_flat": str(self.root / "core-flat.img"),
                "core_json": str(self.root / "core.json")}

    def build(self, profile, variant=None):
        self.builds.append((copy.deepcopy(profile), variant))
        assert variant == rp.VARIANT
        assert self.get(profile, "rom.variants.%s" % variant) == {"image": rp.VARIANT_IMAGE}
        patch_file = Path(profile["_dirs"][0]) / rp.PATCH_FILE
        assert patch_file.is_file()
        flat = bytearray((self.root / "core-flat.img").read_bytes())
        for line in patch_file.read_text(encoding="ascii").splitlines():
            if not line or line.startswith("#"):
                continue
            address, before, after = line.split()
            before, after = bytes.fromhex(before), bytes.fromhex(after)
            offset = int(address, 16) - 0x80000000
            assert flat[offset:offset + len(before)] == before
            flat[offset:offset + len(before)] = after
        assert bytes(flat) == self.patched_image
        output = self.root / rp.VARIANT_IMAGE
        output.write_bytes(self.patched_image)
        return str(output)


class FakeInstance:
    def __init__(self, root, inst, profile):
        self.root = Path(root)
        self.inst = inst
        self.base = profile
        self.writes = []

    def read(self, name):
        assert name == "sdemo"
        return self.inst

    def device_id(self, inst):
        return "nokia-n95-8gb-rm320@35.0.001"

    def running(self, inst):
        return False

    def profile(self, inst):
        result = copy.deepcopy(self.base)
        data = tomllib.loads((self.root / "firmware.toml").read_text(encoding="utf-8"))
        result["rom"].update(data.get("rom", {}))
        result["_model"] = "nokia-n95-8gb-rm320"
        result["_dir"] = str(self.root)
        result["_dirs"] = [str(self.root)]
        return result

    def write(self, inst):
        self.writes.append(copy.deepcopy(inst))


class RomPatchDispatchTests(unittest.TestCase):
    def setUp(self):
        self.temp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(self.temp)
        old = os.getcwd()
        os.chdir(self.root)
        self.addCleanup(os.chdir, old)
        self.enterContext(patch.object(rp, "_is_stopped", return_value=None))
        self.enterContext(patch.object(rp, "_asset_bytes", return_value=b"VERIFIED INSTALLSERVER"))
        self.install_calls = []
        self.restore_calls = []

        def fake_install(side, payload):
            self.install_calls.append((Path(side), payload))
            return {"had_existing": False, "backup": "", "path": "C:\\sys\\bin\\installserver.exe",
                    "sha256": rp.sha256(payload).hexdigest(), "bytes": len(payload)}

        def fake_restore(side, installed):
            self.restore_calls.append((Path(side), dict(installed)))

        self.enterContext(patch.object(rp, "_install_binary", side_effect=fake_install))
        self.enterContext(patch.object(rp, "_restore_binary", side_effect=fake_restore))
        self.enterContext(patch.object(rp, "_require_mtools", return_value=None))
        self.enterContext(patch.object(rp, "_drive_c", return_value=self.root / "nvmemory.img"))
        flat, meta, _efile = fixture()
        plan = rp.plan_patches(flat, meta, "S60 3rd FP1")
        patched = bytearray(flat)
        for address, before, after in plan["patches"]:
            offset = address - meta["base"]
            assert bytes(patched[offset:offset + len(before)]) == before
            patched[offset:offset + len(before)] = after
        self.flat, self.meta, self.patched = flat, meta, bytes(patched)
        (self.root / "core-flat.img").write_bytes(flat)
        (self.root / "core.json").write_text(json.dumps(meta), encoding="utf-8")
        (self.root / "hybrid.img").write_bytes(b"ORIGINAL ROM")
        (self.root / "nvmemory.img").write_bytes(b"C DRIVE")
        (self.root / "firmware.toml").write_text(
            '[firmware]\nversion = "35.0.001"\n[rom]\ncode_patches = []\n', encoding="utf-8")
        profile = {"platform": {"ui": "s60-3.1"}, "rom": {"code_patches": []}}
        side = self.root / "build" / "instances" / "sdemo"
        (side / "drives").mkdir(parents=True)
        (side / "drives" / "nvmemory.img").write_bytes(b"C DRIVE")
        (side / "instance.toml").write_text("schema = 1\n", encoding="utf-8")
        self.side = side
        self.inst = {"name": "sdemo", "model": "nokia-n95-8gb-rm320",
                     "firmware": "35.0.001", "rom_variant": "", "_dir": str(side)}
        self.device = FakeDevice(self.root, self.patched)
        self.api = FakeInstance(self.root, self.inst, profile)
        self.enterContext(patch.object(rp, "_engine", return_value=(self.device, self.api)))
        self.request = {"engine": "nokia-n95-8gb-rm320@35.0.001", "instance": "sdemo",
                        "edition": "S60 3rd FP1"}

    def test_apply_then_restore_preserves_stock_image_and_c_is_reversible(self):
        before = rp.dispatch(dict(self.request, op="status"))
        self.assertTrue(before["eligible"])
        self.assertFalse(before["applied"])
        self.assertEqual(before["installserver"], rp.INSTALLSERVER_ASSETS["sym92"]["label"])
        applied = rp.dispatch(dict(self.request, op="apply"))
        self.assertTrue(applied["applied"])
        self.assertEqual(applied["installserver_asset"], "sym92")
        self.assertEqual(len(applied["patches"]), 2)
        self.assertEqual(self.inst["rom_variant"], rp.VARIANT)
        self.assertEqual(self.api.writes[-1]["rom_variant"], rp.VARIANT)
        self.assertEqual((self.root / "hybrid.img").read_bytes(), b"ORIGINAL ROM")
        self.assertEqual((self.root / rp.VARIANT_IMAGE).read_bytes(), self.patched)
        self.assertEqual(len(self.install_calls), 1)
        self.assertEqual(self.install_calls[0][1], b"VERIFIED INSTALLSERVER")
        state = json.loads((self.side / rp.STATE_FILE).read_text())
        self.assertTrue(state["applied"])
        self.assertEqual(state["installserver_asset"], "sym92")
        self.assertIn("installserver_install", state)
        builds = len(self.device.builds)
        again = rp.dispatch(dict(self.request, op="apply"))
        self.assertTrue(again["applied"])
        self.assertEqual(len(self.device.builds), builds)
        restored = rp.dispatch(dict(self.request, op="restore"))
        self.assertFalse(restored["applied"])
        self.assertTrue(restored["eligible"])
        self.assertEqual(self.inst["rom_variant"], "")
        self.assertEqual(self.api.writes[-1]["rom_variant"], "")
        self.assertEqual(len(self.restore_calls), 1)
        self.assertFalse(json.loads((self.side / rp.STATE_FILE).read_text())["applied"])

    def test_running_phone_and_foreign_variant_are_refused(self):
        with patch.object(rp, "_is_stopped", side_effect=ValueError("Stop the selected phone")):
            with self.assertRaisesRegex(ValueError, "Stop"):
                rp.dispatch(dict(self.request, op="apply"))
        self.assertFalse(self.device.builds)
        self.assertFalse(self.install_calls)
        self.inst["rom_variant"] = "clock-nitz"
        with self.assertRaisesRegex(ValueError, "Another ROM variant"):
            rp.dispatch(dict(self.request, op="apply"))
        self.assertFalse(self.device.builds)

    def test_unmatched_firmware_leaves_instance_and_drive_untouched(self):
        broken = bytearray(self.flat)
        broken[0x300:] = b"\0" * (len(broken) - 0x300)
        (self.root / "core-flat.img").write_bytes(broken)
        with self.assertRaisesRegex(rp.UnsupportedFirmware, "Open4All"):
            rp.dispatch(dict(self.request, op="apply"))
        self.assertEqual(self.inst["rom_variant"], "")
        self.assertFalse(self.device.builds)
        self.assertFalse(self.install_calls)
        self.assertEqual((self.root / "hybrid.img").read_bytes(), b"ORIGINAL ROM")


if __name__ == "__main__":
    unittest.main()
