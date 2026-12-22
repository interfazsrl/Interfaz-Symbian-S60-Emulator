"""N95 graphics compatibility builds use generated sources and an instance cache."""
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
