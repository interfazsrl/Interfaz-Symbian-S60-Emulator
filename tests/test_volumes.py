"""Exercise real hard-link switches in temporary Qembian profiles without a VM or mtools."""
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import MagicMock, patch
import warnings

from studio.devices import ROOT
import studio_storage as storage

with patch.object(sys, 'path', [str(ROOT/'vendor/qembian/tools'), *sys.path]):
    import device
    import instance


MODEL = 'nokia-n95-8gb-rm320'
MIB = 1024 * 1024
C, E = 'nvmemory.img', 'nvmemory2.img'


class TestVolumes(TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, QEMBIAN_HOME=str(self.home),
                                     SYBORG_INSTANCE='', SYBORG_DEVICE=''))
        self.enterContext(warnings.catch_warnings())
        warnings.filterwarnings('ignore', category=ResourceWarning, module='instance')
        self.running = self.enterContext(patch.object(instance, 'running', return_value=False))
        self.run = self.enterContext(patch.object(storage.sp, 'run'))
        self.side = self.profile('phone1')
        self.drives = self.side/'drives'
        self.internal, self.external = self.drives/C, self.drives/E
        self.library = self.drives/'.volumes'

    def profile(self, name):
        inst = instance.new(name, MODEL, primary=False)
        instance.write(inst)
        side = Path(inst['_dir'])
        self.assertTrue(side.resolve().is_relative_to(self.home.resolve()))
        (side/'drives').mkdir(exist_ok=True)
        return side

    def select(self, internal=0, external=0, **kwargs):
        return storage.select_volumes(self.side, MODEL, internal, external, **kwargs)

    @staticmethod
    def mark(path, content):
        with path.open('r+b') as out:
            out.write(content)

    def assert_mark(self, path, content):
        with path.open('rb') as src:
            self.assertEqual(src.read(len(content)), content)

    def test_default_does_nothing_and_custom_capacities_round_trip(self):
        self.internal.write_bytes(b'original phone data')
        self.external.write_bytes(b'original card data')
        self.assertFalse(self.select())
        self.assertFalse(self.library.exists())
        self.assertTrue(self.select(32, 33))
        self.assertEqual(self.internal.stat().st_size, 32*MIB)
        self.assertEqual(self.external.stat().st_size, 33*MIB)
        self.assertTrue(self.internal.samefile(self.library/C/'32MB'))
        self.mark(self.internal, b'phone A')
        self.mark(self.external, b'card A')
        self.assertFalse(self.select(32, 33))
        self.assertTrue(self.select(34, 33))
        self.mark(self.internal, b'phone B')
        self.assert_mark(self.external, b'card A')
        self.assertFalse(self.select())
        self.assertEqual(self.internal.read_bytes(), b'original phone data')
        self.assertEqual(self.external.read_bytes(), b'original card data')
        self.assertFalse(self.select(32, 33))
        self.assert_mark(self.internal, b'phone A')
        self.assert_mark(self.external, b'card A')
        self.assertFalse(self.select(34))
        self.assert_mark(self.internal, b'phone B')
        self.assertEqual(self.external.read_bytes(), b'original card data')
        self.assertEqual(self.run.call_count, 6)

    def test_original_image_length_controls_default_and_matching_custom_size(self):
        self.external.touch()
        with self.internal.open('wb') as out:
            out.truncate(36*MIB)
        self.mark(self.internal, b'original')
        self.assertEqual(storage.defaults(self.side, 0, 0), [36,0])
        self.assertFalse(self.select(36))
        self.run.assert_not_called()
        self.assertTrue(self.select(32))
        self.assertEqual(storage.defaults(self.side, 32, 0), [36,0])
        self.assertFalse(self.select(36))
        self.assert_mark(self.internal, b'original')

    def test_custom_before_first_boot_leaves_default_initialization_to_qembian(self):
        self.external.touch()
        self.assertTrue(self.select(32))
        self.mark(self.internal, b'early custom')
        self.assertEqual(storage.defaults(self.side, 32, 0), [0,0])
        self.assertFalse(self.select())
        self.assertFalse(self.internal.exists())
        self.assert_mark(self.library/C/'32MB', b'early custom')
        self.internal.write_bytes(b'initialized by firmware')
        self.assertFalse(self.select(32))
        self.assert_mark(self.internal, b'early custom')
        self.select()
        self.assertEqual(self.internal.read_bytes(), b'initialized by firmware')

    def test_selecting_the_profile_size_initially_does_not_format_over_the_uda(self):
        with patch.object(device, 'uda_image', return_value='uda-e.img') as uda:
            self.assertFalse(self.select(64, 1024))
            self.assertFalse(self.select())
            self.assertEqual(uda.call_args.args[1], 'E')
        self.assertFalse(self.internal.exists())
        self.assertFalse(self.external.exists())
        self.run.assert_not_called()

    def test_new_card_preformatted_once_for_default_and_matching_custom_capacity(self):
        for index, first in enumerate((0, 1024)):
            with self.subTest(first=first):
                side = self.profile('fresh' + str(index))
                card = side/'drives'/E
                with patch.object(storage, '_format', side_effect=lambda image, mb: image.touch()) as fmt:
                    self.assertFalse(storage.select_volumes(side, MODEL, 0, first))
                    self.assertEqual(fmt.call_args.args[1], 1024)
                    self.assertTrue(card.samefile(side/'drives'/'.volumes'/E/'default'))
                    self.assertFalse((side/'drives'/C).exists())
                    self.mark(card, b'first')
                    self.assertFalse(storage.select_volumes(side, MODEL, 0, 0))
                    self.assert_mark(card, b'first')
                    self.assertEqual(fmt.call_count, 1)

    def test_card_default_and_custom_keep_separate_data_across_first_boot(self):
        with patch.object(device, 'drive_sizes', return_value={'nvmem2':'32M'}):
            self.select(external=33)
            self.mark(self.external, b'custom')
            self.select()
            self.mark(self.external, b'default')
            self.assertEqual(storage.defaults(self.side, 0, 0), [0,32])
            self.select(external=33)
            self.assert_mark(self.external, b'custom')
            self.select(external=32, external_only=True)
            self.assert_mark(self.external, b'default')
            self.assertTrue(self.external.samefile(self.library/E/'default'))
            self.assertFalse((self.library/E/'32MB').exists())
            self.assertEqual(self.run.call_count, 4)

    def test_failed_first_default_card_format_keeps_active_custom_card(self):
        self.select(external=33)
        self.mark(self.external, b'custom')
        with patch.object(storage, '_format', side_effect=OSError('format failed')):
            with self.assertRaisesRegex(OSError, 'format failed'):
                self.select()
        self.assert_mark(self.external, b'custom')
        self.assertTrue(self.external.samefile(self.library/E/'33MB'))
        self.assertFalse((self.library/E/'default').exists())

    def test_default_card_created_during_format_is_never_overwritten(self):
        def publish_elsewhere(image, mb):
            image.write_bytes(b'new')
            self.external.write_bytes(b'concurrent')

        with patch.object(storage, '_format', side_effect=publish_elsewhere):
            with self.assertRaises(FileExistsError):
                self.select()
        self.assertFalse((self.library/E/'default').exists())
        self.assertFalse(self.select())
        self.assertEqual(self.external.read_bytes(), b'concurrent')

    def test_zero_storage_overrides_restore_both_drives_after_a_partial_switch(self):
        self.internal.write_bytes(b'old phone')
        self.external.write_bytes(b'old card')
        original_replace = os.replace

        def interrupt_card(source, target):
            if Path(target) == self.external:
                raise OSError('card interrupted')
            original_replace(source, target)

        with patch.object(storage.os, 'replace', side_effect=interrupt_card):
            with self.assertRaisesRegex(OSError, 'card interrupted'):
                self.select(32, 33)
        self.assertEqual(self.external.read_bytes(), b'old card')
        self.select()
        self.assertEqual(self.internal.read_bytes(), b'old phone')
        self.assertEqual(self.external.read_bytes(), b'old card')

    def test_external_only_transfer_leaves_phone_drive_untouched(self):
        self.internal.write_bytes(b'phone')
        self.external.write_bytes(b'card')
        self.assertFalse(self.select(128, 32, external_only=True))
        self.assertFalse((self.library/C).exists())
        self.assertEqual(self.internal.read_bytes(), b'phone')
        self.assertTrue(self.external.samefile(self.library/E/'32MB'))
        self.assertFalse(self.select(external_only=True))
        self.assertEqual(self.external.read_bytes(), b'card')

    def test_failed_format_or_filesystem_check_keeps_original(self):
        for fail_at in (0,1):
            with self.subTest(fail_at=fail_at):
                self.internal.write_bytes(b'original')
                self.run.side_effect = [None]*fail_at + [subprocess.CalledProcessError(1, 'mtools')]
                with self.assertRaises(subprocess.CalledProcessError):
                    self.select(32)
                self.assertEqual(self.internal.read_bytes(), b'original')
                self.assertFalse((self.library/C/'32MB').exists())
                self.assertEqual(set(self.drives.iterdir()), {self.internal,self.library})
        self.run.side_effect = None
        self.external.touch()
        self.assertTrue(self.select(32))

    def test_interrupted_replace_can_retry_without_losing_either_image(self):
        self.internal.write_bytes(b'original')
        with patch.object(storage.os, 'replace', side_effect=OSError('interrupted')):
            with self.assertRaisesRegex(OSError, 'interrupted'):
                self.select(32)
        self.assertEqual(self.internal.read_bytes(), b'original')
        self.assertEqual(set(self.drives.iterdir()), {self.internal,self.library})
        self.external.touch()
        self.select(32)
        self.mark(self.internal, b'new')
        with patch.object(storage.os, 'replace', side_effect=OSError('interrupted')):
            with self.assertRaisesRegex(OSError, 'interrupted'):
                self.select()
        self.assert_mark(self.internal, b'new')
        self.select()
        self.assertEqual(self.internal.read_bytes(), b'original')
        self.select(32)
        self.assert_mark(self.internal, b'new')

    def test_unexpected_replacement_is_neither_erased_nor_mistaken_for_default(self):
        self.external.touch()
        self.internal.write_bytes(b'original')
        self.select(32)
        self.mark(self.internal, b'custom')
        unexpected = self.drives/'other.img'
        unexpected.write_bytes(b'unknown')
        os.replace(unexpected, self.internal)
        with self.assertRaises(ValueError):
            self.select()
        self.assertEqual(self.internal.read_bytes(), b'unknown')
        self.assertEqual((self.library/C/'default').read_bytes(), b'original')
        self.assert_mark(self.library/C/'32MB', b'custom')

    def test_incomplete_custom_image_is_rejected_without_reformatting(self):
        self.external.touch()
        self.internal.write_bytes(b'original')
        self.select(32)
        self.select()
        saved = self.library/C/'32MB'
        saved.write_bytes(b'incomplete')
        self.run.reset_mock()
        with self.assertRaises(ValueError):
            self.select(32)
        self.assertEqual(saved.read_bytes(), b'incomplete')
        self.assertEqual(self.internal.read_bytes(), b'original')
        self.run.assert_not_called()

    def test_truncated_active_custom_image_is_also_rejected(self):
        self.external.touch()
        self.internal.write_bytes(b'original')
        self.select(32)
        self.internal.write_bytes(b'incomplete')
        with self.assertRaises(ValueError):
            self.select(32)
        self.assertEqual(self.internal.read_bytes(), b'incomplete')
        self.assertEqual((self.library/C/'default').read_bytes(), b'original')

    def test_separate_instances_keep_different_files_at_the_same_capacity(self):
        other = self.profile('phone2')
        self.external.touch()
        (other/'drives'/E).touch()
        self.select(32)
        self.mark(self.internal, b'first')
        storage.select_volumes(other, MODEL, 32, 0)
        self.mark(other/'drives'/C, b'second')
        self.assertFalse(self.internal.samefile(other/'drives'/C))
        self.assert_mark(self.internal, b'first')

    def test_wrong_profile_location_or_running_phone_does_not_change_drives(self):
        self.internal.write_bytes(b'unchanged')
        with self.assertRaises(ValueError):
            storage.select_volumes(self.side, 'nokia-e71-rm346', 32, 0)
        with self.assertRaises(ValueError):
            storage.select_volumes(self.home / 'elsewhere' / self.side.name, MODEL, 32, 0)
        self.running.return_value = True
        with self.assertRaises(ValueError):
            self.select(32)
        self.assertFalse(self.library.exists())
        self.assertEqual(self.internal.read_bytes(), b'unchanged')
        self.run.assert_not_called()

    def test_range_validation_happens_before_writes(self):
        for bad in (True, False, None, '64', 32.0, -1, 1, 31, 4097, 2**65):
            for args in ((bad,0), (32,bad)):
                with self.subTest(args=args), self.assertRaises(ValueError):
                    self.select(*args)
        with self.assertRaises(ValueError):
            self.select(2049, 0)
        self.assertFalse(self.library.exists())
        self.run.assert_not_called()
        with patch.object(storage, '_select', return_value=False) as switch:
            self.select(2048, 4096)
            self.assertEqual([c.args[2:] for c in switch.call_args_list], [(2048,64),(4096,1024)])

    def test_device_marker_protects_external_only_transfers_too(self):
        self.external.write_bytes(b'card')
        marker = self.side/'device'
        marker.write_text(MODEL+'@other-firmware\n', encoding='utf-8')
        with self.assertRaises(ValueError):
            self.select(0, 32, external_only=True)
        self.assertEqual(self.external.read_bytes(), b'card')
        self.assertFalse(self.library.exists())
        marker.write_text(MODEL+'\n', encoding='utf-8')
        self.select(0, 32, external_only=True)
        self.assertTrue(self.external.samefile(self.library/E/'32MB'))

    def test_drive_missing_from_profile(self):
        self.internal.write_bytes(b'unchanged')
        with patch.object(device, 'drive_sizes', return_value={'nvmem':'64M'}):
            self.assertFalse(self.select())
            with self.assertRaises(ValueError):
                self.select(32, 32)
        self.run.assert_not_called()
        self.assertFalse(self.library.exists())
        self.assertEqual(self.internal.read_bytes(), b'unchanged')

    def test_saved_path_must_be_a_regular_file(self):
        self.internal.write_bytes(b'original')
        (self.library/C/'32MB').mkdir(parents=True)
        with self.assertRaises(ValueError):
            self.select(32)
        self.assertEqual(self.internal.read_bytes(), b'original')
        self.run.assert_not_called()

    @patch.object(storage, '_format', side_effect=lambda image, mb: image.touch())
    def test_large_default_card_is_formatted_once_even_on_first_boot(self, formatter):
        self.drives.rmdir()
        with patch.object(device, 'drive_sizes', return_value={'nvmem':'64M','nvmem2':'8G'}):
            self.assertFalse(self.select())
            self.assertFalse(self.internal.exists())
            self.assertEqual(formatter.call_args.args[1], 8192)
            self.mark(self.external, b'saved')
            self.select()
            self.assertEqual(formatter.call_count, 1)
            self.select(external=64)
            self.assertEqual(formatter.call_args.args[1], 64)
            self.select()
            self.assert_mark(self.external, b'saved')
            self.assertEqual(formatter.call_count, 2)

    def test_preformat_preserves_factory_card_and_never_publishes_partial_image(self):
        with patch.object(device, 'drive_sizes', return_value={'nvmem2':'8G'}):
            with patch.object(device, 'uda_image', return_value='uda-e.img'):
                self.select()
                self.assertFalse(self.external.exists())
                self.run.assert_not_called()
            with patch.object(storage, '_format', side_effect=subprocess.CalledProcessError(1, 'mformat')), \
                    self.assertRaises(subprocess.CalledProcessError):
                self.select()
            self.assertFalse(self.external.exists())
            self.external.write_bytes(b'existing card')
            self.select()
            self.assertEqual(self.external.read_bytes(), b'existing card')

    def test_format_uses_fat32_for_large_images_and_checks_the_file_system(self):
        for mb in (32,511,512,4096,8192):
            image = MagicMock()
            self.run.reset_mock()
            storage._format(image, mb)
            image.open.assert_called_once_with('xb')
            image.open.return_value.__enter__.return_value.truncate.assert_called_once_with(mb*MIB)
            first, second = self.run.call_args_list
            self.assertEqual(first.args[0][:3], ['mformat','-i',image])
            self.assertEqual('-F' in first.args[0], mb >= 512)
            self.assertEqual(second.args[0], ['mdir','-i',image,'::/'])
            self.assertTrue(first.kwargs['check'] and second.kwargs['check'])

    def test_symlinks_are_rejected_at_each_drive_path(self):
        for index, name in enumerate(('', C, '.volumes', '.volumes/'+C, '.volumes/'+C+'/32MB',
                                      '.volumes/'+C+'/default')):
            with self.subTest(name=name):
                self.run.reset_mock()
                side = self.profile('links'+str(index))
                folder = side/'drives'
                link = folder/name
                directory = name in ('', '.volumes', '.volumes/'+C)
                if link == folder:
                    folder.rmdir()
                link.parent.mkdir(parents=True, exist_ok=True)
                outside = self.home/('outside'+str(index))
                if directory:
                    outside.mkdir()
                else:
                    outside.write_bytes(b'unrelated')
                try:
                    link.symlink_to(outside, target_is_directory=directory)
                except OSError as exc:
                    if getattr(exc, 'winerror', None) != 1314:
                        raise
                    # Most Windows accounts cannot create links. Exercise the
                    # same detection branch without elevating the test process.
                    original = Path.is_symlink
                    self.enterContext(patch.object(Path, 'is_symlink',
                                      lambda path, key=link, check=original: path==key or check(path)))
                with self.assertRaises(ValueError):
                    storage.select_volumes(side, MODEL, 0 if name.endswith('/default') else 32, 0)
                if directory:
                    self.assertFalse(list(outside.iterdir()))
                else:
                    self.assertEqual(outside.read_bytes(), b'unrelated')
                self.run.assert_not_called()
