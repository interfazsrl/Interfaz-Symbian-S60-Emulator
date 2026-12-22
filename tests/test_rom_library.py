"""Exercise the local ROM library with tiny synthetic Phoenix containers."""
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

from studio import devices, rom_library


PHONES = {phone.code: phone for phone in devices.PHONES}
# Simulate sets saved by releases where these models could only store firmware.
E3250, E93 = PHONES['RM-38'], PHONES['RM-55']
RM38 = replace(E3250, engine='', experimental=False)
RM55 = replace(E93, engine='', experimental=False)
B2 = b'\xb2' + bytes(4)


def partition(name):
    desc = bytes(20) + name.encode('ascii').ljust(12, b'\0') + bytes(5) + struct.pack('>II', 4, 0)
    return b'\x5d\x01\x27\x2d' + desc + b'\0head'


def data(payload, offset=0, size=None):
    header = struct.pack('>II', len(payload) if size is None else size, offset)
    return b'\x54\x01\x17\x0e' + bytes(6) + header + b'\0' + payload


class RomLibrary(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(devices, 'DATA', self.root / 'isolated'))
        self.source = self.root / 'Phoenix'
        self.source.mkdir()
        self.progress = []

    def package(self, phone, *, content=True):
        core, language = ('SOS+CORE1', 'SOS+EXT0') if phone == RM38 else ('SOS*CORE', 'SOS*ROFS')
        blobs = [
            B2 + partition(core) + data(b'aaa', 0x8100) + data(b'bb', 0x8000),
            B2 + partition(language) + data(b'language', 0x12000),
            B2 + data(b'userdata', 0x24000),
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

    def test_existing_3250_import_can_be_built_without_originals(self):
        pairs = self.package(RM38)
        saved = self.store(RM38, pairs)
        for path, _ in pairs:
            path.unlink()
        self.assertEqual(rom_library.current(E3250), saved)
        with self.assertRaisesRegex(ValueError, 'emulation profile'):
            self.store(E3250, pairs)
        folder = rom_library.folder(E3250) / saved['id']
        chosen, version = rom_library.saved_selection(E3250)
        self.assertEqual(version, '04.60')
        self.assertEqual(chosen, {role: folder / entry['name'] for role, entry in saved['images'].items()})
        self.assertEqual(E3250.match(chosen.values()), [(folder / name, name) for _, name in pairs])
        self.assertFalse(E3250.state.exists())
        chosen['uda'].write_bytes(B2 + data(b'changed'))
        with self.assertRaisesRegex(ValueError, 'has changed'):
            rom_library.saved_selection(E3250)
        saved['images']['uda']['name'] = '../other.fpsx'
        (folder / 'manifest.json').write_text(json.dumps(saved), encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'filename'):
            rom_library.saved_selection(E3250)

    def test_import_dialog_offers_existing_3250_firmware(self):
        from PySide6.QtWidgets import QApplication, QPushButton
        from studio.firmware import FirmwareDialog
        app = QApplication.instance() or QApplication([])
        pairs = self.package(RM38, content=False)
        saved = self.store(RM38, pairs)
        with patch('studio.firmware.phoenix_folder', return_value=''):
            dialog = FirmwareDialog(None, E3250)
        self.addCleanup(dialog.close)
        self.assertFalse(dialog.build.isEnabled())
        next(b for b in dialog.findChildren(QPushButton) if b.text() == 'Use saved ROM').click()
        self.assertTrue(dialog.build.isEnabled(), dialog.note.text())
        self.assertEqual(dialog.version, '04.60')
        folder = rom_library.folder(E3250) / saved['id']
        self.assertEqual(dialog.pairs, [(folder / name, name) for _, name in pairs])

    def test_n93_saved_rom_needs_a_build_before_start(self):
        from PySide6.QtWidgets import QApplication, QPushButton
        from app import Studio
        from studio.firmware import FirmwareDialog
        from studio.variants import variant_id
        app = QApplication.instance() or QApplication([])
        with patch('studio.firmware.phoenix_folder', return_value=''):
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
                    self.assertIn('Use saved ROM', window.info.text())
                    dialog = FirmwareDialog(window, E93)
                    self.addCleanup(dialog.close)
                    next(b for b in dialog.findChildren(QPushButton) if b.text() == 'Use saved ROM').click()
                    self.assertTrue(dialog.build.isEnabled(), dialog.note.text())
                    self.assertEqual(dialog.version, '11.0.034')
                    folder = rom_library.folder(E93) / saved['id']
                    self.assertEqual(dialog.pairs, [(folder / name, name) for _, name in pairs])
                    self.assertFalse(E93.state.exists())
                    tag = variant_id(E93, dialog.version, dialog.pairs)
                    E93.state.parent.mkdir(exist_ok=True)
                    E93.state.write_text(json.dumps(dict(model=E93.engine, firmware=dialog.version, variant=tag)))
                    window.state()
                    self.assertTrue(window.start.isEnabled())
                    self.assertEqual(window.face.caption, 'POWER OFF')
                    E93.state.unlink()

    def test_inventory_preserves_originals_and_separates_models(self):
        for phone, part in [(RM38, 'SOS+CORE1'), (RM55, 'SOS*CORE')]:
            with self.subTest(model=phone.code):
                self.assertIsNone(rom_library.current(phone))
                pairs = self.package(phone)
                originals = {p: p.read_bytes() for p, _ in pairs}
                manifest = self.store(phone, pairs)
                self.assertEqual(rom_library.current(phone), manifest)
                self.assertEqual(manifest['model'], phone.code)
                self.assertEqual(manifest['version'], phone.version)
                self.assertRegex(manifest['id'], '^[0-9a-f]{16}$')
                self.assertEqual(manifest['images']['core']['partitions'][part],
                                 {'first': 0x8000, 'end': 0x8103, 'size': 5})
                self.assertIn('data', manifest['images']['uda']['partitions'])
                base = self.root / 'isolated' / 'firmware' / phone.id / manifest['id']
                self.assertEqual(base.parent, rom_library.folder(phone))
                self.assertFalse(phone.state.exists())
                for role, (source, name) in zip(('core', 'rofs2', 'uda'), pairs, strict=True):
                    image = manifest['images'][role]
                    self.assertEqual(image['name'], name)
                    self.assertEqual(image['sha256'], sha256(originals[source]).hexdigest())
                    self.assertEqual((base / name).read_bytes(), originals[source])
                    self.assertEqual(source.read_bytes(), originals[source])
        self.assertEqual(len(self.progress), 6)
        self.assertEqual(rom_library.current(RM38)['model'], 'RM-38')
        self.assertEqual(rom_library.current(RM55)['model'], 'RM-55')

    def test_reimport_is_idempotent_and_changed_pack_keeps_prior_copy(self):
        pairs = self.package(RM38, content=False)
        first = self.store(RM38, pairs)
        self.assertEqual(set(first['images']), {'core', 'rofs2'})
        self.assertEqual(first, self.store(RM38, pairs))
        path, name = pairs[1]
        original = path.read_bytes()
        path.write_bytes(B2 + partition('SOS+EXT0') + data(b'new'))
        second = self.store(RM38, pairs)
        self.assertNotEqual(first['id'], second['id'])
        self.assertEqual(rom_library.current(RM38), second)
        folder = rom_library.folder(RM38)
        self.assertEqual((folder / first['id'] / name).read_bytes(), original)
        self.assertEqual((folder / second['id'] / name).read_bytes(), path.read_bytes())
        self.assertEqual({p.name for p in folder.iterdir()}, {first['id'], second['id'], 'current.json'})

    def test_invalid_images_do_not_replace_current_or_leave_partial_import(self):
        pairs = self.package(RM55)
        saved = self.store(RM55, pairs)
        source = pairs[1][0]
        for bad in [b'not a container', B2 + partition('SOS*ROFS'),
                    B2 + partition('SOS*ROFS') + data(b'short', size=1000),
                    B2 + partition('extra') + partition('SOS*CORE') + data(b'wrong role')]:
            with self.subTest(size=len(bad)):
                source.write_bytes(bad)
                with self.assertRaises(ValueError):
                    self.store(RM55, pairs)
                self.assertEqual(source.read_bytes(), bad)
                self.assertEqual(rom_library.current(RM55), saved)
                self.assertEqual({p.name for p in rom_library.folder(RM55).iterdir()},
                                 {'current.json', saved['id']})

    def test_damaged_saved_data_is_detected_before_reselecting(self):
        pairs = self.package(RM38)
        first = self.store(RM38, pairs)
        second = self.store(RM38, pairs[:2])
        folder = rom_library.folder(RM38) / first['id']
        stored = folder / pairs[0][1]
        stored.write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, 'saved firmware has changed'):
            self.store(RM38, pairs)
        self.assertEqual(stored.read_bytes(), b'changed')
        self.assertEqual(rom_library.current(RM38), second)
        (folder / 'manifest.json').write_text('{}', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'manifest has changed'):
            self.store(RM38, pairs)
        self.assertEqual(rom_library.current(RM38), second)

    def test_foreign_profile_and_changed_destination_names_are_rejected(self):
        pairs = self.package(RM38)
        with self.assertRaises(ValueError):
            self.store(PHONES['RM-1'], pairs)
        self.assertIsNone(rom_library.current(PHONES['RM-1']))
        with self.assertRaises(ValueError):
            self.store(RM55, pairs)
        with self.assertRaises(ValueError):
            self.store(RM38, [(pairs[0][0], '../other.fpsx'), *pairs[1:]])
        self.assertFalse((self.root / 'isolated').exists())

    def test_partition_names_are_only_metadata(self):
        pairs = self.package(RM38)
        pairs[2][0].write_bytes(B2 + partition('../example') + data(b'content'))
        saved = self.store(RM38, pairs)
        self.assertIn('../example', saved['images']['uda']['partitions'])
        self.assertFalse(list(self.root.rglob('example')))

    def test_current_rejects_bad_index_and_mismatched_metadata(self):
        saved = self.store(RM55, self.package(RM55))
        folder = rom_library.folder(RM55)
        manifest = folder / saved['id'] / 'manifest.json'
        for bad in [dict(saved, model='RM-38'), dict(saved, id='another'), {}]:
            manifest.write_text(json.dumps(bad), encoding='utf-8')
            self.assertIsNone(rom_library.current(RM55))
        for invalid in ['not JSON', '{}', '[]', '{"set":"../other"}', '{"set":null}']:
            (folder / 'current.json').write_text(invalid, encoding='utf-8')
            self.assertIsNone(rom_library.current(RM55))
