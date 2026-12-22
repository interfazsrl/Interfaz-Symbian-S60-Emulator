"""Exercise the vendor ROM store and overlay generator with synthetic inputs."""
from contextlib import redirect_stdout
import io
import os
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import warnings

from studio.devices import ROOT
from studio_memory import configure
from studio_modern import build_modern

VENDOR = ROOT / 'vendor/qembian'
with patch.object(sys, 'path', [str(VENDOR / 'tools'), *sys.path]):
    import device
    import instance
    from fw import identify, store


MODEL = 'nokia-5800-rm356'
PROFILE = '60.0.003-ifz-012345abcdef'
FILES = {
    'core': 'RM-356_60.0.003_prd.core.C00',
    'rofs2': 'RM-356_60.0.003_prd.rofs2.V05',
    'rofs3': 'RM-356_60.0.003_C01_prd.rofs3.fpsx',
    'uda': 'RM-356_60.0.001_026_000_U01.uda.fpsx',
}


class ModernVariantTests(unittest.TestCase):
    def setUp(self):
        tmp = Path(self.enterContext(TemporaryDirectory()))
        self.inbox = tmp / 'incoming'
        self.inbox.mkdir()
        self.models = tmp / 'models'
        self.store = tmp / 'roms'
        self.calls = []
        self.enterContext(patch.dict(os.environ, QEMBIAN_HOME=str(tmp), SYBORG_INSTANCE='', SYBORG_DEVICE=''))
        self.enterContext(patch.multiple(device, MODELS=str(self.models), STORE=str(self.store),
                                         _INDEX=None, _STORE=None))
        self.enterContext(patch.multiple(store, STORE=str(self.store), idmod=identify))
        self.enterContext(patch.object(identify, 'read_flash', side_effect=self.read_flash))
        self.enterContext(warnings.catch_warnings())
        warnings.filterwarnings('ignore', category=ResourceWarning, module=r'(device|instance|fw.store)$')
        self.prepare(MODEL, PROFILE, FILES)

    def prepare(self, model, profile, files):
        self.model, self.profile, self.files = model, profile, files.copy()
        self.code = 'RM-' + model.split('-rm')[-1]
        self.version = profile.split('-ifz-')[0]
        self.sw = {'type_code': self.code, 'version': 'V ' + self.version}
        self.lang = {'version': self.version + '.05.01'}
        target = self.models / model
        if not target.is_dir():
            target.mkdir(parents=True)
            source = VENDOR / 'models' / model
            shutil.copyfile(source / 'model.toml', target / 'model.toml')
            shutil.copytree(source / 'firmware', target / 'firmware')
        for role, name in files.items():
            (self.inbox / name).write_bytes(b'\xb2' + role.encode() + b'0' * 80)

    def read_flash(self, path):
        name = Path(path).name
        role = next(k for k, v in self.files.items() if v == name)
        versions = {'core': {'sw': self.sw}, 'rofs2': {'langsw': self.lang}}
        return dict(role=role, path=path, name=name, versions=versions.get(role, {}))

    def guest_run(self, *args, check=True):
        self.assertTrue(check)
        self.calls.append(args)
        with redirect_stdout(io.StringIO()):
            if args[1] == 'tools/fw/store.py':
                with patch.object(sys, 'argv', [str(p) for p in args[1:]]):
                    self.assertEqual(store.main(), 0)
                device._STORE = None  # The guest uses a fresh process for each tool.
            elif args[2] == 'firmware-add':
                self.assertEqual(device.main(list(args[2:])), 0)
        # Inventory, cross-compilation and emulation are guest-only.

    def build(self):
        build_modern(self.model, self.profile, self.inbox, self.files, self.guest_run)

    def test_5800_real_overlay_and_isolated_instance(self):
        (self.inbox / 'unused.fpsx').write_bytes(b'\xb2' + b'1' * 80)
        original = device.load(MODEL)
        self.build()
        key = MODEL + '@' + PROFILE
        variant = device.load(key)
        self.assertEqual(variant['firmware']['store'], 'RM-356/60.0.003~ifz-012345abcdef')
        self.assertEqual({f['role']: f['glob'] for f in variant['firmware']['files']}, FILES)
        self.assertEqual(device.load(MODEL), original)
        self.assertNotEqual(device.paths(variant)['dir'], device.paths(original)['dir'])
        self.assertEqual(self.calls[-2], ('python3', 'tools/fw/inventory.py', '--device', key, '--no-abi'))
        self.assertEqual(self.calls[-1], ('python3', 'tools/device.py', 'build', key, '--kernel'))
        instance.write(instance.new('phone', key, primary=False))
        with patch('studio_memory.shutil.disk_usage', return_value=type('Usage', (), {'free': 1024**3})):
            self.assertEqual(configure('phone', key, 256), 256)
            with self.assertRaisesRegex(ValueError, 'match'):
                configure('phone', MODEL, 256)
            self.assertEqual(configure('phone', key, 0), 172)
        self.calls.clear()
        self.build()
        self.assertEqual(len(self.calls), 2)

    def test_same_version_different_language_and_no_uda(self):
        chosen = {k: v.replace('60.0.003', '31.0.101').replace('.V05', '.v10')
                  for k, v in FILES.items() if k != 'uda'}
        self.prepare(MODEL, '31.0.101-ifz-012345abcdef', chosen)
        self.build()
        stock = device.load(MODEL)
        variant = device.load(MODEL + '@' + self.profile)
        self.assertEqual(variant['firmware']['files'][1]['glob'], chosen['rofs2'])
        self.assertNotEqual(stock['firmware']['files'][1]['glob'], chosen['rofs2'])
        self.assertEqual(device.resolve(MODEL + '@31.0.101'), MODEL)

    def test_custom_product_identity_is_checked_and_overridden_only_in_its_overlay(self):
        original = device.load(MODEL)
        self.sw['type_code'] = 'RM-505'
        with self.assertRaisesRegex(ValueError, 'core'):
            self.build()
        for _ in range(2):
            build_modern(MODEL, PROFILE, self.inbox, self.files, self.guest_run, 'RM-505')
            target = device.load(MODEL + '@' + PROFILE)
            self.assertEqual(target['device']['type_code'], 'RM-505')
            self.assertEqual(target['firmware']['identity']['sw']['type_code'], 'RM-505')
            self.assertEqual(target['board'], original['board'])
            self.assertEqual(device.load(MODEL), original)

    def test_808_desktop_graphics_are_local_to_each_import(self):
        self.prepare('nokia-808-rm807', '113.010.1508-ifz-abc123def456', {
            'core': 'RM-807_113.010.1508_79u_prd.core.fpsx',
            'rofs2': 'RM-807_113.010.1508_03.01_Euro_3_79u_prd.rofs2.fpsx',
            'rofs3': 'RM-807_113.010.1508_C00.01_79u_prd.rofs3.fpsx',
            'uda': 'RM-807_113.010.1508_U01.01_79u.uda.fpsx',
        })
        target = self.model + '@' + self.profile
        board = device.load(self.model)
        relative = board['composition']['patches']
        shared = self.models / self.model / relative
        shared.parent.mkdir(exist_ok=True)
        shared.write_bytes(b'original')
        overlay = self.models / self.model / 'firmware' / self.profile
        for attempt in range(2):
            self.build()
            self.assertEqual(self.calls[-3:], [
                ('env', 'BLOB_NM=llvm-nm', 'bash', 'src/gcebe/build-clang.sh', '--device', target),
                ('bash', 'studio-khr.sh', '--device', target),
                ('python3', 'tools/device.py', 'build', target, '--kernel'),
            ])
            variant = device.load(target)
            self.assertEqual(Path(device.device_file(variant, relative)), overlay / relative)
            self.assertEqual(shared.read_bytes(), b'original')
            self.assertEqual(board, device.load(self.model))
            self.assertEqual({f['role']: f['glob'] for f in variant['firmware']['files']}, self.files)
            self.assertLessEqual(set(board['rom']['omit_patches']) | {'H-808-pixel-id',
                                 'H-808-allow-unsigned', 'H-power-hostbridge'},
                                 set(variant['rom']['omit_patches']))
            self.assertNotIn('H-khr', variant['rom']['omit_patches'])
            if attempt == 0:
                previous = (overlay / 'firmware.toml').read_bytes()
            else:
                self.assertEqual((overlay / 'firmware.toml').read_bytes(), previous)

    def test_wrong_version_type_pack_or_missing_part_never_imports(self):
        for bad in ({'version': '31.0.101'}, {'type_code': 'RM-320'}):
            with patch.dict(self.sw, bad), self.assertRaisesRegex(ValueError, 'core'):
                self.build()
        self.lang['version'] = '31.0.101.05.01'
        with self.assertRaisesRegex(ValueError, 'reports'):
            self.build()
        self.files.pop('rofs3')
        with self.assertRaisesRegex(ValueError, 'components'):
            self.build()
        self.assertFalse(self.calls)

    def test_refuse_mismatched_store_or_overlay(self):
        self.build()
        self.calls.clear()
        image = self.inbox / FILES['uda']
        old = image.read_bytes()
        image.write_bytes(old + b'1')
        with self.assertRaisesRegex(ValueError, 'checksum'):
            self.build()
        image.write_bytes(old)
        config = self.models / MODEL / 'firmware' / PROFILE / 'firmware.toml'
        config.write_bytes(config.read_bytes().replace(b'.V05', b'.V12'))
        with self.assertRaisesRegex(ValueError, 'profile'):
            self.build()
        self.assertFalse(self.calls)

    def test_no_paths_globs_or_untrusted_profile(self):
        for filename in ('../outside', 'rm*', 'a[1].v05', 'image.7z', FILES['core']):
            with patch.dict(self.files, rofs2=filename), self.assertRaises(ValueError):
                self.build()
        for profile in ('31.0.101', '../60.0.003', '60.0.003-ifz-123'):
            self.profile = profile
            with self.assertRaisesRegex(ValueError, 'profile'):
                self.build()
        self.assertFalse(self.calls)
