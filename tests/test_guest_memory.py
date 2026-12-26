"""Real Qembian profiles in temporary instances. No VM, firmware or user data."""

import os
import sys
import unittest
import warnings
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from studio.devices import PHONES, ROOT, modelFolder
from studio_memory import DEFAULT_MB, MAX_MB, configure, maximumPhoneMb

with patch.object(sys, "path", [str(ROOT / "vendor/qembian/tools"), *sys.path]):
    import instance


MODEL = "nokia-n95-8gb-rm320"


class GuestMemoryTests(unittest.TestCase):
    def setUp(self):
        home = self.enterContext(TemporaryDirectory())
        self.enterContext(
            patch.dict(os.environ, QEMBIAN_HOME=home, SYBORG_INSTANCE="", SYBORG_DEVICE="")
        )
        self.enterContext(warnings.catch_warnings())
        # Vendor instance.write() uses a short-lived open().write() expression.
        warnings.filterwarnings("ignore", category=ResourceWarning, module="instance")
        self.usage = self.enterContext(patch("studio_memory.shutil.disk_usage"))
        self.usage.return_value = SimpleNamespace(free=MAX_MB * 1024 * 1024)

    def create(self, name="test", model=MODEL, **fields):
        inst = instance.new(name, model, primary=False)
        inst.update(fields)
        instance.write(inst)
        return Path(inst["_dir"]) / "instance.toml"

    def testAllEngineProfiles(self):
        self.assertEqual(
            set(DEFAULT_MB),
            {candidatePhone.engine for candidatePhone in PHONES if candidatePhone.engine},
        )
        for phoneIndex, phone in enumerate(PHONES):
            model = phone.engine
            if not model:
                continue
            with self.subTest(model=model):
                name = f"phone{phoneIndex}"
                if phone.legacy:
                    self.assertEqual(configure(name, model, 0), DEFAULT_MB[model])
                    with self.assertRaisesRegex(ValueError, "fixed RAM"):
                        configure(name, model, MAX_MB)
                    continue
                if phone.code in ("RM-38", "RM-55"):
                    # Locally staged board with a generated variant on import.
                    models = Path(os.environ["QEMBIAN_HOME"]) / "models"
                    firmwareVersion = phone.version + "-ifz-012345abcdef"
                    overlay = models / model / "firmware" / firmwareVersion
                    overlay.mkdir(parents=True)
                    (models / model / "model.toml").write_bytes(
                        (modelFolder(model) / "model.toml").read_bytes()
                    )
                    (overlay / "firmware.toml").write_text(
                        f'[firmware]\nversion="{phone.version}"\n'
                    )
                    with patch.multiple(instance.devmodel, MODELS=str(models), _INDEX=None):
                        self.checkRam(name, model + "@" + firmwareVersion)
                else:
                    self.checkRam(name, model)

    def checkRam(self, name, model):
        self.create(name, model)
        original = instance.read(name)
        default = instance.profile(original)["board"]["ram_mb"]
        self.assertEqual(DEFAULT_MB[model.partition("@")[0]], default)
        if model.partition("@")[0] == "nokia-n95-rm159":
            original["overrides"] = {"board": {"display": {"line_pitch_turned": 1280}}}
        for megabytes in (default, default + 1, maximumPhoneMb(model)):
            self.assertEqual(configure(name, model, megabytes), megabytes)
            saved = instance.read(name)
            self.assertEqual(saved["overrides"]["board"]["ram_mb"], megabytes)
            self.assertEqual(instance.profile(saved)["board"]["ram_mb"], megabytes)
        self.assertEqual(configure(name, model, 0), default)
        self.assertEqual(instance.read(name), original)

    def testOversizedN95RamIsRejectedAndDefaultRestoresTheBoard(self):
        file = self.create(overrides={"board": {"ram_mb": 1024, "vram_mb": 8}})
        original = file.read_bytes()
        for version in ("20.0.016", "35.0.001"):
            variant = MODEL + "@" + version + "-ifz-012345abcdef"
            self.assertEqual(maximumPhoneMb(variant), 896)
            for size in (897, 960, 1024):
                with self.assertRaisesRegex(ValueError, "168 to 896"):
                    configure("test", variant, size)
                self.assertEqual(file.read_bytes(), original)
        self.assertEqual(configure("test", MODEL, 0), 168)
        self.assertEqual(instance.read("test")["overrides"]["board"], {"vram_mb": 8})
        self.assertEqual(maximumPhoneMb("nokia-n95-rm159"), 1024)

    def testN95LandscapePitchOnDefaultBootAndRamChanges(self):
        model = "nokia-n95-rm159"
        self.create(model=model, overrides={"board": {"display": {"line_pitch": 960}}})
        for megabytes in (0, 256, 0):
            configure("test", model, megabytes)
            settings = instance.profile(instance.read("test"))["board"]["display"]
            self.assertEqual(settings["line_pitch_turned"], 320 * 4)
            self.assertEqual(settings["line_pitch"], 240 * 4)
        with patch.object(instance, "write", side_effect=AssertionError("rewrote default")):
            configure("test", model, 0)

    def testN95ExplicitDisplayOverrideIsPreserved(self):
        model = "nokia-n95-rm159"
        file = self.create(
            model=model, overrides={"board": {"display": {"line_pitch_turned": 1296}}}
        )
        original = file.read_bytes()
        configure("test", model, 0)
        self.assertEqual(file.read_bytes(), original)

    def testPreserveOtherSettingsDrivesAndSnapshots(self):
        file = self.create(
            notes="Keep this",
            overrides={"board": {"vram_mb": 8}, "gl": {"host": {"enabled": False}}},
        )
        original = instance.read("test")
        for path in ("snaps/manual/state.bin", "drives/nvmemory.img"):
            payload = file.parent / path
            payload.parent.mkdir(parents=True)
            payload.write_bytes(b"unchanged")
        for megabytes in (512, 0):
            with self.assertWarnsRegex(RuntimeWarning, "original RAM"):
                configure("test", MODEL, megabytes)
        self.assertEqual(instance.read("test"), original)
        for path in ("snaps/manual/state.bin", "drives/nvmemory.img"):
            self.assertEqual((file.parent / path).read_bytes(), b"unchanged")

    def testSpaceIsCheckedOnEveryCustomBootOnly(self):
        file = self.create()
        configure("test", MODEL, 512)
        self.usage.assert_called_once_with("/dev/shm")
        existing = file.read_bytes()
        self.usage.return_value.free = 512 * 1024 * 1024 - 1
        for size in (512, 896):
            with self.assertRaisesRegex(ValueError, "511 MiB"):
                configure("test", MODEL, size)
            self.assertEqual(file.read_bytes(), existing)
        self.usage.side_effect = OSError("unavailable")
        with self.assertRaisesRegex(ValueError, "shared memory"):
            configure("test", MODEL, 512)
        self.assertEqual(configure("test", MODEL, 0), DEFAULT_MB[MODEL])
        with patch.object(instance, "write", side_effect=AssertionError("rewrote default")):
            self.assertEqual(configure("test", MODEL, 0), DEFAULT_MB[MODEL])

    def testRejectInvalidValuesAndWrongModel(self):
        file = self.create()
        old = file.read_bytes()
        for value in (False, None, "256", 0.0, 256.0, -1, DEFAULT_MB[MODEL] - 1, MAX_MB + 1, 2**64):
            with self.subTest(value=value), self.assertRaises(ValueError):
                configure("test", MODEL, value)
        with self.assertRaisesRegex(ValueError, "match"):
            configure("test", "nokia-e71-rm346", 256)
        with self.assertRaisesRegex(ValueError, "Unknown"):
            configure("test", "missing", 0)
        with self.assertRaises(instance.InstanceError):
            configure("../test", MODEL, 256)
        (file.parent / "device").write_text("nokia-e71-rm346\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "drives"):
            configure("test", MODEL, 256)
        self.assertEqual(file.read_bytes(), old)

    def testLiveOrStartingPhoneIsUntouched(self):
        file = self.create()
        old = file.read_bytes()
        for states in ([True], [False, True]):
            with (
                patch.object(instance, "running", side_effect=states),
                self.assertRaises(ValueError),
            ):
                configure("test", MODEL, 512)
            self.assertEqual(file.read_bytes(), old)

    def testRefuseLossySerialization(self):
        file = self.create()
        old = b'future_field = "retain"\n' + file.read_bytes()
        file.write_bytes(old)
        with self.assertRaisesRegex(ValueError, "preserve"):
            configure("test", MODEL, 512)
        self.assertEqual(file.read_bytes(), old)
        self.assertEqual(list(file.parent.iterdir()), [file])

    def testConcurrentSettingsChangeWins(self):
        file = self.create()
        originalWrite = instance.write

        def updateDuringStaging(staged):
            originalWrite(staged)
            newer = instance.read("test")
            newer["notes"] = "Newer settings"
            originalWrite(newer)

        with patch.object(instance, "write", side_effect=updateDuringStaging):
            with self.assertRaisesRegex(ValueError, "settings changed"):
                configure("test", MODEL, 512)
        latest = instance.read("test")
        self.assertEqual(latest["notes"], "Newer settings")
        self.assertNotIn("overrides", latest)
        self.assertEqual(list(file.parent.iterdir()), [file])
