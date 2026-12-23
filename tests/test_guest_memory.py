"""Real Qembian profiles in temporary instances. No VM, firmware or user data."""
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import warnings

from studio.devices import PHONES, ROOT, model_folder
from studio_memory import DEFAULT_MB, MAX_MB, configure

with patch.object(sys, 'path', [str(ROOT / 'vendor/qembian/tools'), *sys.path]):
    import instance


MODEL = 'nokia-n95-8gb-rm320'


class GuestMemoryTests(unittest.TestCase):
    def setUp(self):
        home = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, QEMBIAN_HOME=home, SYBORG_INSTANCE='', SYBORG_DEVICE=''))
        self.enterContext(warnings.catch_warnings())
        # Vendor instance.write() uses a short-lived open().write() expression.
        warnings.filterwarnings('ignore', category=ResourceWarning, module='instance')
        self.usage = self.enterContext(patch('studio_memory.shutil.disk_usage'))
        self.usage.return_value = SimpleNamespace(free=MAX_MB * 1024 * 1024)

    def create(self, name='test', model=MODEL, **fields):
        inst = instance.new(name, model, primary=False)
        inst.update(fields)
        instance.write(inst)
        return Path(inst['_dir']) / 'instance.toml'

    def test_all_engine_profiles(self):
        self.assertEqual(set(DEFAULT_MB), {p.engine for p in PHONES if p.engine})
        for i, phone in enumerate(PHONES):
            model = phone.engine
            if not model:
                continue
            with self.subTest(model=model):
                name = f'phone{i}'
                if phone.legacy:
                    self.assertEqual(configure(name, model, 0), DEFAULT_MB[model])
                    with self.assertRaisesRegex(ValueError, 'fixed RAM'):
                        configure(name, model, MAX_MB)
                    continue
                if phone.code in ('RM-38', 'RM-55'):
                    # Locally staged board with a generated variant on import.
                    models = Path(os.environ['QEMBIAN_HOME']) / 'models'
                    fw = phone.version + '-ifz-012345abcdef'
                    overlay = models / model / 'firmware' / fw
                    overlay.mkdir(parents=True)
                    (models / model / 'model.toml').write_bytes((model_folder(model) / 'model.toml').read_bytes())
                    (overlay / 'firmware.toml').write_text(f'[firmware]\nversion="{phone.version}"\n')
                    with patch.multiple(instance.devmodel, MODELS=str(models), _INDEX=None):
                        self.check_ram(name, model + '@' + fw)
                else:
                    self.check_ram(name, model)

    def check_ram(self, name, model):
        self.create(name, model)
        original = instance.read(name)
        default = instance.profile(original)['board']['ram_mb']
        self.assertEqual(DEFAULT_MB[model.partition('@')[0]], default)
        if model.partition('@')[0] == 'nokia-n95-rm159':
            original['overrides'] = {'board': {'display': {'line_pitch_turned': 1280}}}
        for mb in (default, default + 1, MAX_MB):
            self.assertEqual(configure(name, model, mb), mb)
            saved = instance.read(name)
            self.assertEqual(saved['overrides']['board']['ram_mb'], mb)
            self.assertEqual(instance.profile(saved)['board']['ram_mb'], mb)
        self.assertEqual(configure(name, model, 0), default)
        self.assertEqual(instance.read(name), original)

    def test_n95_landscape_pitch_on_default_boot_and_ram_changes(self):
        model = 'nokia-n95-rm159'
        self.create(model=model, overrides={'board': {'display': {'line_pitch': 960}}})
        for mb in (0, 256, 0):
            configure('test', model, mb)
            settings = instance.profile(instance.read('test'))['board']['display']
            self.assertEqual(settings['line_pitch_turned'], 320 * 4)
            self.assertEqual(settings['line_pitch'], 240 * 4)
        with patch.object(instance, 'write', side_effect=AssertionError('rewrote default')):
            configure('test', model, 0)

    def test_n95_explicit_display_override_is_preserved(self):
        model = 'nokia-n95-rm159'
        file = self.create(model=model, overrides={'board': {'display': {'line_pitch_turned': 1296}}})
        original = file.read_bytes()
        configure('test', model, 0)
        self.assertEqual(file.read_bytes(), original)

    def test_preserve_other_settings_drives_and_snapshots(self):
        file = self.create(notes='Keep this', overrides={'board': {'vram_mb': 8},
                                                        'gl': {'host': {'enabled': False}}})
        original = instance.read('test')
        for path in ('snaps/manual/state.bin', 'drives/nvmemory.img'):
            payload = file.parent / path
            payload.parent.mkdir(parents=True)
            payload.write_bytes(b'unchanged')
        for mb in (512, 0):
            with self.assertWarnsRegex(RuntimeWarning, 'original RAM'):
                configure('test', MODEL, mb)
        self.assertEqual(instance.read('test'), original)
        for path in ('snaps/manual/state.bin', 'drives/nvmemory.img'):
            self.assertEqual((file.parent / path).read_bytes(), b'unchanged')

    def test_space_is_checked_on_every_custom_boot_only(self):
        file = self.create()
        configure('test', MODEL, 512)
        self.usage.assert_called_once_with('/dev/shm')
        existing = file.read_bytes()
        self.usage.return_value.free = 512 * 1024 * 1024 - 1
        for size in (512, 1024):
            with self.assertRaisesRegex(ValueError, '511 MiB'):
                configure('test', MODEL, size)
            self.assertEqual(file.read_bytes(), existing)
        self.usage.side_effect = OSError('unavailable')
        with self.assertRaisesRegex(ValueError, 'shared memory'):
            configure('test', MODEL, 512)
        self.assertEqual(configure('test', MODEL, 0), DEFAULT_MB[MODEL])
        with patch.object(instance, 'write', side_effect=AssertionError('rewrote default')):
            self.assertEqual(configure('test', MODEL, 0), DEFAULT_MB[MODEL])

    def test_reject_invalid_values_and_wrong_model(self):
        file = self.create()
        old = file.read_bytes()
        for value in (False, None, '256', 0.0, 256.0, -1, DEFAULT_MB[MODEL] - 1, MAX_MB + 1, 2**64):
            with self.subTest(value=value), self.assertRaises(ValueError):
                configure('test', MODEL, value)
        with self.assertRaisesRegex(ValueError, 'match'):
            configure('test', 'nokia-e71-rm346', 256)
        with self.assertRaisesRegex(ValueError, 'Unknown'):
            configure('test', 'missing', 0)
        with self.assertRaises(instance.InstanceError):
            configure('../test', MODEL, 256)
        (file.parent / 'device').write_text('nokia-e71-rm346\n', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'drives'):
            configure('test', MODEL, 256)
        self.assertEqual(file.read_bytes(), old)

    def test_live_or_starting_phone_is_untouched(self):
        file = self.create()
        old = file.read_bytes()
        for states in ([True], [False, True]):
            with patch.object(instance, 'running', side_effect=states), self.assertRaises(ValueError):
                configure('test', MODEL, 512)
            self.assertEqual(file.read_bytes(), old)

    def test_refuse_lossy_serialization(self):
        file = self.create()
        old = b'future_field = "retain"\n' + file.read_bytes()
        file.write_bytes(old)
        with self.assertRaisesRegex(ValueError, 'preserve'):
            configure('test', MODEL, 512)
        self.assertEqual(file.read_bytes(), old)
        self.assertEqual(list(file.parent.iterdir()), [file])

    def test_concurrent_settings_change_wins(self):
        file = self.create()
        original_write = instance.write

        def update_during_staging(staged):
            original_write(staged)
            newer = instance.read('test')
            newer['notes'] = 'Newer settings'
            original_write(newer)

        with patch.object(instance, 'write', side_effect=update_during_staging):
            with self.assertRaisesRegex(ValueError, 'settings changed'):
                configure('test', MODEL, 512)
        latest = instance.read('test')
        self.assertEqual(latest['notes'], 'Newer settings')
        self.assertNotIn('overrides', latest)
        self.assertEqual(list(file.parent.iterdir()), [file])
