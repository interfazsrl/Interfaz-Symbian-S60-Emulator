"""Verify the guest helper using Qembian's own card builder and temporary files."""
from contextlib import chdir
from pathlib import Path
import runpy
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from studio_card import card_options, card_spec


BUILDER = Path(__file__).resolve().parents[1] / 'vendor/qembian/eka1/tools/ngage_card.py'
PHONES = Path('build/ngage/phones')
OFFSET = 63 * 512
ORIGINAL_RUN = subprocess.run


class Cards(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(chdir(root))
        self.folders = []
        self.calls = []
        self.runner = self.enterContext(patch('studio_card.subprocess.run', side_effect=self.tool))

    def tool(self, args, **kwargs):
        self.calls.append(args[0])
        if args[0] == sys.executable:
            self.assertEqual(args[1], 'eka1/tools/ngage_card.py')
            self.assertTrue(kwargs['check'])
            with patch.object(sys, 'argv', [str(arg) for arg in args[1:]]), \
                    patch('builtins.print'):
                runpy.run_path(str(BUILDER), run_name='__main__')
            return
        # Simulate just the mtools calls on hosts without those utilities.
        spec = args[2]
        self.assertTrue(spec.endswith('@@' + str(OFFSET)))
        if args[0] == 'mformat':
            with Path(spec.split('@@')[0]).open('r+b') as out:
                out.seek(OFFSET + 11)
                out.write(b'\x00\x02')
                out.seek(OFFSET + 510)
                out.write(b'\x55\xaa')
        elif args[0] == 'mmd':
            self.assertTrue(kwargs['check'])
            self.folders.append(args[3])
        else:
            self.assertEqual(args[0], 'mdir')

    def test_build_once_with_expected_mbr_and_folders(self):
        flag, filename = card_options('ngage', 'snem4')
        self.assertEqual(flag, '--mmc')
        image = Path(filename)
        self.assertTrue(image.is_absolute())
        self.assertEqual(image.stat().st_size, 64 << 20)
        self.assertEqual(self.folders, ['::/Music', '::/Sounds', '::/Sounds/Digital',
                                        '::/Images', '::/Install'])
        self.assertEqual(card_spec('ngage', 'snem4', 64), f'{image}@@{OFFSET}')
        self.assertEqual(self.calls.count('mformat'), 1)

    def test_custom_sizes_and_variants_do_not_share_or_replace_saved_data(self):
        name = 'srh29v123456789abc'
        first = Path(card_options('ngageqd', name, 17)[1])
        with first.open('r+b') as out:
            out.seek(-4, 2)
            out.write(b'kept')
        other = Path(card_options('ngageqd', name, 16)[1])
        stock = Path(card_options('ngageqd', 'srh29', 17)[1])
        self.assertEqual(len({first, other, stock}), 3)
        self.assertEqual(first.stat().st_size, 17 << 20)
        self.assertEqual(other.stat().st_size, 16 << 20)
        self.assertEqual(card_spec('ngageqd', name, 17), f'{first}@@{OFFSET}')
        with first.open('rb') as src:
            src.seek(-4, 2)
            self.assertEqual(src.read(), b'kept')
        self.assertEqual(self.calls.count('mformat'), 4)

    def test_stopped_transfer_can_create_a_6600_card_first(self):
        spec = card_spec('nokia6600', 'snhl10', 16)
        self.assertEqual(spec, card_options('nokia6600', 'snhl10', 16)[1] + '@@32256')
        formats = [call.args[0] for call in self.runner.call_args_list if call.args[0][0] == 'mformat']
        self.assertEqual(len(formats), 2)
        self.assertEqual(formats[-1][formats[-1].index('-c') + 1], '1')
        self.assertNotEqual(formats[-1][2], spec)

    def test_unsupported_boards_and_invalid_requests_never_write_files(self):
        self.assertEqual(card_options('nokian70', 'srm84'), [])
        with self.assertRaises(ValueError):
            card_spec('nokian70', 'srm84')
        for name in ['srh29', '../snem4', 'snem4v1']:
            with self.assertRaises(ValueError):
                card_spec('ngage', name)
        for mb in [1, 15, -16, 1025, 64.0, False, '16']:
            with self.assertRaises(ValueError):
                card_options('ngage', 'snem4', mb)
        self.assertFalse(PHONES.exists())
        self.assertEqual(self.calls, [])

    def test_incomplete_or_unrecognized_cards_are_preserved(self):
        PHONES.mkdir(parents=True)
        card = PHONES / 'snem4.mmc.img'
        card.write_bytes(b'old card')
        with self.assertRaises(ValueError):
            card_options('ngage', 'snem4')
        self.assertEqual(card.read_bytes(), b'old card')
        with card.open('r+b') as out:
            out.truncate(64 << 20)
            out.seek(0x1be + 4)
            out.write(struct.pack('<B3xII', 6, 63, 64 * 2048))
            out.seek(510)
            out.write(b'\x55\xaa')
        with self.assertRaisesRegex(ValueError, 'partition'):
            card_spec('ngage', 'snem4')
        self.assertEqual(self.calls, [])

    def test_failed_creation_leaves_no_partial_card(self):
        def fail_mmd(args, **kwargs):
            if args[0] == 'mmd':
                raise subprocess.CalledProcessError(1, args)
            return self.tool(args, **kwargs)

        self.runner.side_effect = fail_mmd
        with self.assertRaises(subprocess.CalledProcessError):
            card_options('ngage', 'snem4')
        self.assertEqual(list(PHONES.iterdir()), [])

    def test_creation_race_never_replaces_an_existing_image(self):
        def another_creator(source, target):
            target.write_bytes(b'other card')
            raise FileExistsError(target)

        with patch('studio_card.os.link', side_effect=another_creator):
            with self.assertRaisesRegex(ValueError, 'Invalid MMC'):
                card_options('ngage', 'snem4')
        self.assertEqual((PHONES / 'snem4.mmc.img').read_bytes(), b'other card')

    def test_maximum_size_is_passed_to_the_vendor_builder(self):
        # Stop just before allocating a GiB on Windows test machines.
        self.runner.side_effect = subprocess.CalledProcessError(1, 'builder')
        with self.assertRaises(subprocess.CalledProcessError):
            card_spec('ngageqd', 'srh29', 1024)
        self.assertEqual(self.runner.call_args.args[0][3:5], ('--mb', '1024'))

    @unittest.skipUnless(all(shutil.which(x) for x in ('mformat', 'mmd', 'mdir')),
                         'requires local mtools')
    def test_real_mtools(self):
        self.runner.side_effect = ORIGINAL_RUN
        builder = Path('eka1/tools/ngage_card.py')
        builder.parent.mkdir(parents=True)
        shutil.copyfile(BUILDER, builder)
        spec = card_spec('ngage', 'snem4', 16)
        with Path(spec.split('@@')[0]).open('rb') as image:
            image.seek(OFFSET)
            boot = image.read(512)
        self.assertEqual(boot[13], 1)
        self.assertEqual(boot[54:62], b'FAT16   ')
        for folder in ('Images', 'Install', 'Music', 'Sounds/Digital'):
            subprocess.run(['mdir', '-i', spec, '::/' + folder], check=True, capture_output=True)
