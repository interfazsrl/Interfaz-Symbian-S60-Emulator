"""Exercise the local ROM library with tiny synthetic Phoenix containers."""

import json
import struct
import tempfile
import unittest
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

from studio import devices, rom_library

PHONES = {phone.code: phone for phone in devices.PHONES}
# Simulate sets saved by releases where these models could only store firmware.
E3250, E93 = PHONES["RM-38"], PHONES["RM-55"]
RM38 = replace(E3250, engine="", experimental=False)
RM55 = replace(E93, engine="", experimental=False)
FLASH_HEADER = b"\xb2" + bytes(4)


def partition(name):
    desc = bytes(20) + name.encode("ascii").ljust(12, b"\0") + bytes(5) + struct.pack(">II", 4, 0)
    return b"\x5d\x01\x27\x2d" + desc + b"\0head"


def data(payload, offset=0, size=None):
    if size is None:
        header = struct.pack(">II", len(payload), offset)
    else:
        header = struct.pack(">II", size, offset)
    return b"\x54\x01\x17\x0e" + bytes(6) + header + b"\0" + payload


class RomLibrary(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(devices, "DATA", self.root / "isolated"))
        self.source = self.root / "Phoenix"
        self.source.mkdir()
        self.progress = []

    def package(self, phone, *, content=True):
        if phone == RM38:
            core, language = ("SOS+CORE1", "SOS+EXT0")
        else:
            core, language = ("SOS*CORE", "SOS*ROFS")
        blobs = [
            FLASH_HEADER + partition(core) + data(b"aaa", 0x8100) + data(b"bb", 0x8000),
            FLASH_HEADER + partition(language) + data(b"language", 0x12000),
            FLASH_HEADER + data(b"userdata", 0x24000),
        ]
        paths = []
        for (name, optional), blob in zip(phone.files, blobs, strict=True):
            if optional and not content:
                continue
            image = self.source / name
            image.write_bytes(blob)
            paths.append(image)
        return phone.match(reversed(paths))

    def store(self, phone, pairs):
        return rom_library.store(phone, phone.version, pairs, self.progress.append)

    def testExisting3250ImportCanBeBuiltWithoutOriginals(self):
        pairs = self.package(RM38)
        saved = self.store(RM38, pairs)
        for path, _ in pairs:
            path.unlink()
        self.assertEqual(rom_library.current(E3250), saved)
        with self.assertRaisesRegex(ValueError, "emulation profile"):
            self.store(E3250, pairs)
        folder = rom_library.folder(E3250) / saved["id"]
        chosen, version = rom_library.savedSelection(E3250)
        self.assertEqual(version, "04.60")
        self.assertEqual(
            chosen, {role: folder / entry["name"] for role, entry in saved["images"].items()}
        )
        self.assertEqual(E3250.match(chosen.values()), [(folder / name, name) for _, name in pairs])
        self.assertFalse(E3250.state.exists())
        chosen["uda"].write_bytes(FLASH_HEADER + data(b"changed"))
        with self.assertRaisesRegex(ValueError, "has changed"):
            rom_library.savedSelection(E3250)
        saved["images"]["uda"]["name"] = "../other.fpsx"
        (folder / "manifest.json").write_text(json.dumps(saved), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "filename"):
            rom_library.savedSelection(E3250)

    def testImportDialogOffersExisting3250Firmware(self):
        from PySide6.QtWidgets import QApplication, QPushButton

        from studio.firmware import FirmwareDialog

        self.application = QApplication.instance() or QApplication([])
        pairs = self.package(RM38, content=False)
        saved = self.store(RM38, pairs)
        with patch("studio.firmware.phoenixFolder", return_value=""):
            dialog = FirmwareDialog(None, E3250)
        self.addCleanup(dialog.close)
        self.assertFalse(dialog.build.isEnabled())
        next(
            dialogButton
            for dialogButton in dialog.findChildren(QPushButton)
            if dialogButton.text() == "Use saved ROM"
        ).click()
        self.assertTrue(dialog.build.isEnabled(), dialog.note.text())
        self.assertEqual(dialog.version, "04.60")
        folder = rom_library.folder(E3250) / saved["id"]
        self.assertEqual(dialog.pairs, [(folder / name, name) for _, name in pairs])

    def testN93SavedRomNeedsABuildBeforeStart(self):
        from PySide6.QtWidgets import QApplication, QPushButton

        from app import Studio
        from studio.firmware import FirmwareDialog
        from studio.variants import variantId

        self.application = QApplication.instance() or QApplication([])
        with patch("studio.firmware.phoenixFolder", return_value=""):
            for content in (False, True):
                with self.subTest(content=content):
                    pairs = self.package(RM55, content=content)
                    saved = self.store(RM55, pairs)
                    for source, _ in pairs:
                        source.unlink()
                    window = Studio()
                    self.addCleanup(window.close)
                    window.list.setCurrentRow(devices.PHONES.index(E93))
                    self.assertFalse(window.start.isEnabled())
                    self.assertTrue(window.rom.isEnabled())
                    self.assertIn("Use saved ROM", window.info.text())
                    dialog = FirmwareDialog(window, E93)
                    self.addCleanup(dialog.close)
                    next(
                        dialogButton
                        for dialogButton in dialog.findChildren(QPushButton)
                        if dialogButton.text() == "Use saved ROM"
                    ).click()
                    self.assertTrue(dialog.build.isEnabled(), dialog.note.text())
                    self.assertEqual(dialog.version, "11.0.034")
                    folder = rom_library.folder(E93) / saved["id"]
                    self.assertEqual(dialog.pairs, [(folder / name, name) for _, name in pairs])
                    self.assertFalse(E93.state.exists())
                    tag = variantId(E93, dialog.version, dialog.pairs)
                    E93.state.parent.mkdir(exist_ok=True)
                    E93.state.write_text(
                        json.dumps(dict(model=E93.engine, firmware=dialog.version, variant=tag))
                    )
                    window.state()
                    self.assertTrue(window.start.isEnabled())
                    self.assertEqual(window.face.caption, "POWER OFF")
                    E93.state.unlink()

    def testInventoryPreservesOriginalsAndSeparatesModels(self):
        for phone, part in [(RM38, "SOS+CORE1"), (RM55, "SOS*CORE")]:
            with self.subTest(model=phone.code):
                self.assertIsNone(rom_library.current(phone))
                pairs = self.package(phone)
                originals = {sourcePath: sourcePath.read_bytes() for sourcePath, _ in pairs}
                manifest = self.store(phone, pairs)
                self.assertEqual(rom_library.current(phone), manifest)
                self.assertEqual(manifest["model"], phone.code)
                self.assertEqual(manifest["version"], phone.version)
                self.assertRegex(manifest["id"], "^[0-9a-f]{16}$")
                self.assertEqual(
                    manifest["images"]["core"]["partitions"][part],
                    {"first": 0x8000, "end": 0x8103, "size": 5},
                )
                self.assertIn("data", manifest["images"]["uda"]["partitions"])
                base = self.root / "isolated" / "firmware" / phone.profileId / manifest["id"]
                self.assertEqual(base.parent, rom_library.folder(phone))
                self.assertFalse(phone.state.exists())
                for role, (source, name) in zip(("core", "rofs2", "uda"), pairs, strict=True):
                    image = manifest["images"][role]
                    self.assertEqual(image["name"], name)
                    self.assertEqual(image["sha256"], sha256(originals[source]).hexdigest())
                    self.assertEqual((base / name).read_bytes(), originals[source])
                    self.assertEqual(source.read_bytes(), originals[source])
        self.assertEqual(len(self.progress), 6)
        self.assertEqual(rom_library.current(RM38)["model"], "RM-38")
        self.assertEqual(rom_library.current(RM55)["model"], "RM-55")

    def testReimportIsIdempotentAndChangedPackKeepsPriorCopy(self):
        pairs = self.package(RM38, content=False)
        first = self.store(RM38, pairs)
        self.assertEqual(set(first["images"]), {"core", "rofs2"})
        self.assertEqual(first, self.store(RM38, pairs))
        path, name = pairs[1]
        original = path.read_bytes()
        path.write_bytes(FLASH_HEADER + partition("SOS+EXT0") + data(b"new"))
        second = self.store(RM38, pairs)
        self.assertNotEqual(first["id"], second["id"])
        self.assertEqual(rom_library.current(RM38), second)
        folder = rom_library.folder(RM38)
        self.assertEqual((folder / first["id"] / name).read_bytes(), original)
        self.assertEqual((folder / second["id"] / name).read_bytes(), path.read_bytes())
        self.assertEqual(
            {sourcePath.name for sourcePath in folder.iterdir()},
            {first["id"], second["id"], "current.json"},
        )

    def testInvalidImagesDoNotReplaceCurrentOrLeavePartialImport(self):
        pairs = self.package(RM55)
        saved = self.store(RM55, pairs)
        source = pairs[1][0]
        for bad in [
            b"not a container",
            FLASH_HEADER + partition("SOS*ROFS"),
            FLASH_HEADER + partition("SOS*ROFS") + data(b"short", size=1000),
            FLASH_HEADER + partition("extra") + partition("SOS*CORE") + data(b"wrong role"),
        ]:
            with self.subTest(size=len(bad)):
                source.write_bytes(bad)
                with self.assertRaises(ValueError):
                    self.store(RM55, pairs)
                self.assertEqual(source.read_bytes(), bad)
                self.assertEqual(rom_library.current(RM55), saved)
                self.assertEqual(
                    {sourcePath.name for sourcePath in rom_library.folder(RM55).iterdir()},
                    {"current.json", saved["id"]},
                )

    def testDamagedSavedDataIsDetectedBeforeReselecting(self):
        pairs = self.package(RM38)
        first = self.store(RM38, pairs)
        second = self.store(RM38, pairs[:2])
        folder = rom_library.folder(RM38) / first["id"]
        stored = folder / pairs[0][1]
        stored.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "saved firmware has changed"):
            self.store(RM38, pairs)
        self.assertEqual(stored.read_bytes(), b"changed")
        self.assertEqual(rom_library.current(RM38), second)
        (folder / "manifest.json").write_text("{}", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "manifest has changed"):
            self.store(RM38, pairs)
        self.assertEqual(rom_library.current(RM38), second)

    def testForeignProfileAndChangedDestinationNamesAreRejected(self):
        pairs = self.package(RM38)
        with self.assertRaises(ValueError):
            self.store(PHONES["RM-1"], pairs)
        self.assertIsNone(rom_library.current(PHONES["RM-1"]))
        with self.assertRaises(ValueError):
            self.store(RM55, pairs)
        with self.assertRaises(ValueError):
            self.store(RM38, [(pairs[0][0], "../other.fpsx"), *pairs[1:]])
        self.assertFalse((self.root / "isolated").exists())

    def testPartitionNamesAreOnlyMetadata(self):
        pairs = self.package(RM38)
        pairs[2][0].write_bytes(FLASH_HEADER + partition("../example") + data(b"content"))
        saved = self.store(RM38, pairs)
        self.assertIn("../example", saved["images"]["uda"]["partitions"])
        self.assertFalse(list(self.root.rglob("example")))

    def testCurrentRejectsBadIndexAndMismatchedMetadata(self):
        saved = self.store(RM55, self.package(RM55))
        folder = rom_library.folder(RM55)
        manifest = folder / saved["id"] / "manifest.json"
        for bad in [dict(saved, model="RM-38"), dict(saved, id="another"), {}]:
            manifest.write_text(json.dumps(bad), encoding="utf-8")
            self.assertIsNone(rom_library.current(RM55))
        for invalid in ["not JSON", "{}", "[]", '{"set":"../other"}', '{"set":null}']:
            (folder / "current.json").write_text(invalid, encoding="utf-8")
            self.assertIsNone(rom_library.current(RM55))
