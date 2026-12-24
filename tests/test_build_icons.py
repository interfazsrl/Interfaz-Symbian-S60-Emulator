"""N95 graphics compatibility builds use generated sources and an instance cache."""
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from guest import build_icons as icons


class IconBuildTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory()))
        self.source = self.home / 'src/sygl'
        self.source.mkdir(parents=True)
        for name in ('egl.c', 'gl.c'):
            text = (Path(__file__).resolve().parents[1] / 'vendor/qembian/src/sygl' / name).read_bytes()
            (self.source / name).write_bytes(text)
        self.original = self.home / 'build/roms/selected'
        self.original.mkdir(parents=True)
        for name in ('hybrid.img', 'kernel-side.img'):
            (self.original / name).write_bytes(b'original')
        self.side = self.home / 'build/instances/example'
        self.side.mkdir(parents=True)
        self.device = Mock(ROOT=str(self.home))
        self.device.build_dir.return_value = str(self.original)
        self.instance = Mock()
        self.instance.read.return_value = {'_dir': str(self.side), 'name': 'example'}
        self.instance.device_id.return_value = icons.MODEL
        self.instance.running.return_value = False
        self.enterContext(patch.dict(sys.modules, device=self.device, instance=self.instance))
        self.enterContext(patch.object(sys, 'path', list(sys.path)))

    def test_change_only_the_unsafe_diagnostic_frame_in_vendor_sources(self):
        for name in ('egl.c', 'gl.c'):
            original = (self.source / name).read_text(encoding='utf-8')
            fixed = icons.fix_frame_logging(original)
            self.assertNotIn('__builtin_return_address(1)', fixed)
            self.assertEqual(len(fixed), len(original))
            self.assertEqual([(a, b) for a, b in zip(original, fixed) if a != b], [('1', '0')])
            with self.assertRaises(ValueError):
                icons.fix_frame_logging(fixed)

    def test_unrelated_boards_do_not_build(self):
        run = Mock()
        for model in ('nokia-n95-rm159', 'nokia-n95-rm159@35.0.002', 'nokia-808-rm807'):
            self.assertIsNone(icons.icon_rom('example', model, run))
        self.instance.read.assert_not_called()
        run.assert_not_called()

    def install_pdk(self):
        sdk = self.home / 'build/epocroot/epoc32'
        archive = self.home / 'cache/pdk4.0a/binaries_armv5_lib.7z.zip'
        for path in (sdk / 'include/variant/Symbian_OS.hrh', archive):
            path.parent.mkdir(parents=True)
            path.write_bytes(b'local engine')
        return sdk

    def test_graphics_imports_come_from_offline_engine(self):
        sdk = self.install_pdk()
        upstream = Path(__file__).resolve().parents[1] / 'vendor/qembian'
        script = (upstream / 'src/sygl/build-clang.sh').read_text(encoding='utf-8')
        self.assertEqual(script.count(icons._FP1), 1)
        imports = (upstream / 'models' / icons.MODEL / 'gl/n95imports.txt').read_text(encoding='utf-8')
        modules = {Path(row.split()[1]).stem.lower() for row in imports.splitlines()
                   if row.partition('#')[0].strip()}
        self.assertEqual(set(icons._IMPORTS), modules)
        for tool in (None, '7z'):
            stage = Path(self.enterContext(TemporaryDirectory()))
            def extract(args, **kw):
                self.assertTrue(kw['check'])
                if not tool:
                    self.assertEqual(args[0], 'podman')
                    self.assertIn('--network=none', args)
                    self.assertIn('--pull=never', args)
                for module in modules:
                    self.assertIn(f'epoc32/release/armv5/lib/{module}.dso', args)
                    (stage / 'sygl-imports' / (module + '.dso')).write_bytes(b'import')
            with patch.object(icons.shutil, 'which', return_value=tool), patch.object(icons.subprocess, 'run', extract):
                actual, lib, flags = icons._graphics_sdk(self.home, stage)
            self.assertEqual(actual, sdk)
            self.assertEqual(lib.parent, stage)
            self.assertIn('Symbian_OS.hrh', flags)

    def test_no_sdk_and_incomplete_archive_report_the_missing_input(self):
        with patch.dict(os.environ, S60SDK=str(self.home / 'missing')):
            with self.assertRaisesRegex(RuntimeError, 'Missing graphics development files'):
                icons._graphics_sdk(self.home, self.side)
        self.install_pdk()
        with patch.object(icons.subprocess, 'run'), self.assertRaisesRegex(RuntimeError, 'euser.dso'):
            icons._graphics_sdk(self.home, self.side)

    def test_setup_installs_graphics_libraries_for_first_link(self):
        sdk = self.install_pdk()
        imports = self.home / 'models' / icons.MODEL / 'gl/n95imports.txt'
        imports.parent.mkdir(parents=True)
        imports.write_text('Symbol EUser.dll expected_export\n')
        reader = Mock()
        reader.from_dso.return_value = {1: ('expected_export', False)}

        def compile_or_extract(args, **kw):
            if args[0] == '7z':
                out = Path(args[4][2:])
                for module in icons._IMPORTS:
                    (out / (module + '.dso')).write_bytes(b'import')

        with patch.dict(sys.modules, dso_ordinals=reader), \
                patch.object(icons.shutil, 'which', return_value='7z'), \
                patch.object(icons.subprocess, 'run', side_effect=compile_or_extract) as run:
            icons.check(self.home)
            actual, lib, _ = icons._graphics_sdk(self.home, self.side)
            self.assertEqual(run.call_count, 2)
            self.assertEqual(actual, sdk)
            self.assertEqual(lib, icons._library_cache(self.home))

    def test_setup_rejects_missing_graphics_symbol_before_import(self):
        imports = self.home / 'models' / icons.MODEL / 'gl/n95imports.txt'
        imports.parent.mkdir(parents=True)
        imports.write_text('Symbol EUser.dll expected_export\n')
        lib = self.home / 'lib'
        lib.mkdir()
        for name in icons._IMPORTS:
            (lib / (name + '.dso')).touch()
        reader = Mock()
        reader.from_dso.return_value = {1: ('not_the_export', False)}
        with patch.dict(sys.modules, dso_ordinals=reader), \
                patch.object(icons, '_graphics_sdk', return_value=(self.home, lib, icons._PDK)), \
                self.assertRaisesRegex(RuntimeError, 'expected_export'):
            icons.check(self.home)
        self.assertFalse((self.original / 'symindex.json').exists())

    def test_reuse_cache_until_base_rom_changes(self):
        model = icons.MODEL + '@35.0.001-ifz-abc123def456'
        self.instance.device_id.return_value = model

        def compose(root, original, stage, target):
            self.assertEqual(target, model)
            self.assertEqual(original, self.original)
            self.assertTrue(stage.is_relative_to(self.side))
            for filename in ('icons.img', 'icons.img.rofs'):
                (stage / 'result' / filename).write_bytes(b'new')

        with patch.object(icons, '_compose', side_effect=compose) as build:
            run = Mock(side_effect=lambda *cmd: icons.build(*cmd[-2:]))
            first = icons.icon_rom('example', model, run)
            self.assertTrue(first.is_relative_to(self.side))
            self.assertEqual(first.read_bytes(), b'new')
            self.assertEqual((self.original / 'hybrid.img').read_bytes(), b'original')
            self.assertEqual(icons.icon_rom('example', model, run), first)
            self.assertEqual(build.call_count, 1)
            (self.original / 'hybrid.img').write_bytes(b'rebuilt base image')
            self.assertNotEqual(icons.icon_rom('example', model, run), first)
            self.assertEqual(build.call_count, 2)

    def test_incomplete_output_is_not_published(self):
        with patch.object(icons, '_compose'), self.assertRaisesRegex(RuntimeError, 'incomplete'):
            icons.build('example', icons.MODEL)
        self.assertEqual(list((self.side / 'icons').iterdir()), [])
        self.assertEqual((self.original / 'hybrid.img').read_bytes(), b'original')

    def test_reject_live_and_wrong_firmware(self):
        self.instance.running.return_value = True
        with self.assertRaisesRegex(ValueError, 'Stop'):
            icons.build('example', icons.MODEL)
        self.instance.device_id.return_value = icons.MODEL + '@35.0.001-ifz-abc123def456'
        with self.assertRaisesRegex(ValueError, 'match'):
            icons.build('example', icons.MODEL)
        self.assertFalse((self.side / 'icons').exists())
