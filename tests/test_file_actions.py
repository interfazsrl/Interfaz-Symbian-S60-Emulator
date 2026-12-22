"""Stopped-card operations with simulated listings or a disposable FAT volume."""
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import call, patch

import studio_files as fat
from studio_file_actions import execute


def listing(*names, aliases=(), free=2048):
    entries = {}
    for value in names:
        name = value.rstrip('/')
        folder = value.endswith('/')
        entries[name.casefold()] = dict(name=name, dir=folder, size=None if folder else 5)
    return entries, set(entries).union(n.casefold() for n in aliases), free


class FileActions(TestCase):
    def setUp(self):
        self.stage = Path(self.enterContext(TemporaryDirectory()))
        self.drive = 'blank.img@@32256'

    def action(self, operation, records, *, parts=None, stats=None):
        return execute(self.drive, operation, parts or [], records, self.stage, stats=stats)

    def test_bad_requests_never_touch_the_image(self):
        invalid = [([], []), ('copy', [{'path': ['a']}]), ('delete', []), ('delete', [{}]),
                   ('delete', [{'path': []}]), ('delete', [{'path': ['a', 'b']}]),
                   ('delete', [{'path': ['a']}, {'path': ['A']}]),
                   ('rename', [{'path': ['a']}]), ('move', [{'path': ['a']}]),
                   ('move', [{'path': ['a'], 'destination': []},
                             {'path': ['b'], 'destination': ['Other']}])]
        for value in ('', '.', '..', 'a.', 'a ', 'a*', '?', r'..\x', 'a/b', 'C:x',
                      '\0', 'x' * 256, None, ['folder']):
            invalid.extend([('delete', [{'path': [value]}]),
                            ('rename', [{'path': ['a'], 'new': value}]),
                            ('move', [{'path': ['a'], 'destination': [value]}])])
        with patch.object(fat, '_run') as tool:
            for operation, records in invalid:
                with self.subTest(operation=operation, records=records), self.assertRaises(ValueError):
                    self.action(operation, records)
            with self.assertRaises(ValueError):
                self.action('delete', [{'path': ['a']}], parts=['..'])
            tool.assert_not_called()

    def test_entire_batch_validated_before_writes(self):
        before = listing('A', 'B', 'Long filename.txt', 'Photos long/', 'Straße',
                         aliases=('LONGFI~1.TXT', 'PHOTOS~1'))
        cases = [
            ('delete', [{'path': ['B']}, {'path': ['missing']}], FileNotFoundError),
            ('delete', [{'path': ['LONGFI~1.TXT']}], FileExistsError),
            ('delete', [{'path': ['STRASSE']}], FileExistsError),
            ('move', [{'path': ['A'], 'destination': []}], ValueError),
            ('move', [{'path': ['A'], 'destination': ['PHOTOS~1']}], FileExistsError),
            ('move', [{'path': ['A'], 'destination': ['B']}], NotADirectoryError),
            ('rename', [{'path': ['A'], 'new': 'Long Filename.txt'}], FileExistsError),
            ('rename', [{'path': ['A'], 'new': 'longfi~1.txt'}], FileExistsError),
            ('rename', [{'path': ['A'], 'new': 'target'},
                        {'path': ['B'], 'new': 'TARGET'}], FileExistsError)]
        with patch.object(fat, '_listing', return_value=before), patch.object(fat, '_run') as tool:
            for op, batch, error in cases:
                with self.subTest(op=op, batch=batch), self.assertRaises(error):
                    self.action(op, batch)
            with self.assertRaises(FileExistsError):
                self.action('delete', [{'path': ['A']}], parts=['photos~1'])
            tool.assert_not_called()

    def test_delete_uses_literal_targets_and_returns_remaining_children(self):
        parent = listing('Folder [1]/')
        before = listing('Old [2]/', 'Old 2/', 'abc', 'a[bc]', 'Other')
        after = listing('Old 2/', 'abc', 'Other', free=4096)
        stats = {}
        with patch.object(fat, '_listing', side_effect=[parent, before, parent, after]), \
                patch.object(fat, '_run') as tool:
            result = self.action('delete', [{'path': ['Old [2]']}, {'path': ['a[bc]']}],
                                 parts=['Folder [1]'], stats=stats)
            self.assertEqual(tool.call_args_list, [
                call(self.drive, 'mdeltree', '::/Folder [[]1]/Old [[]2]'),
                call(self.drive, 'mdel', '::/Folder [[]1]/a[[]bc]')])
        self.assertEqual(stats['free'], 4096)
        self.assertEqual([item['name'] for item in result], ['Old 2', 'abc', 'Other'])

    def test_rename_folder_and_case_only_file_preserves_existing_alias(self):
        before = listing('Old [2]/', 'Book.txt', 'Keep', aliases=('IFZ00000.TMP',))
        after = listing('New [4]/', 'BOOK.txt', 'Keep')
        after[0]['book.txt']['modified'] = '2026-12-24 13:15'
        with patch.object(fat, '_listing', side_effect=[before, after]), patch.object(fat, '_run') as tool:
            self.action('rename', [{'path': ['Old [2]'], 'new': 'New [4]'},
                                   {'path': ['Book.txt'], 'new': 'BOOK.txt'}])
            self.assertEqual(tool.call_args_list, [
                call(self.drive, 'mren', '-D', 's', '::/Old [[]2]', '::/New [4]'),
                call(self.drive, 'mren', '-D', 's', '::/Book.txt', '::/IFZ00001.TMP'),
                call(self.drive, 'mren', '-D', 's', '::/IFZ00001.TMP', '::/BOOK.txt')])

    def test_move_preserves_other_items_and_verifies_both_folders(self):
        root = listing('Inbox/', 'To [2]/')
        before = listing('Images/', 'x[1]', 'x1')
        dest = listing('keep')
        moved = listing('keep', 'Images/', 'x[1]')
        source = listing('x1')
        records = [dict(path=[name], destination=['To [2]']) for name in ('Images', 'x[1]')]
        with patch.object(fat, '_listing', side_effect=[root, before, dest, moved, root, source]), \
                patch.object(fat, '_run') as tool:
            result = self.action('move', records, parts=['Inbox'])
            self.assertEqual(result, list(source[0].values()))
            self.assertEqual(tool.call_args_list, [
                call(self.drive, 'mmove', '-D', 's', '::/Inbox/Images', '::/To [[]2]/Images'),
                call(self.drive, 'mmove', '-D', 's', '::/Inbox/x[[]1]', '::/To [[]2]/x[1]')])
        with patch.object(fat, '_listing', side_effect=[root, before, dest, dest]), \
                patch.object(fat, '_run'), self.assertRaises(OSError):
            self.action('move', records, parts=['Inbox'])

    def test_move_rejects_recursion_and_target_conflicts(self):
        root = listing('Photos/', 'Docs/', 'X')
        cases = [(['Photos'], [listing()], ValueError),
                 (['Photos', 'Child'], [listing('Child/'), listing()], ValueError),
                 (['Docs'], [listing('photos/')], FileExistsError),
                 (['Docs'], [listing('More photos/', aliases=['PHOTOS'])], FileExistsError)]
        for destination, folders, error in cases:
            with self.subTest(destination=destination), \
                    patch.object(fat, '_listing', side_effect=[root, *folders]), \
                    patch.object(fat, '_run') as tool:
                with self.assertRaises(error):
                    self.action('move', [{'path': ['Photos'], 'destination': destination}])
                tool.assert_not_called()

    def test_skipped_rename_or_unexpected_deletion_is_a_failure(self):
        before = listing('A', 'B')
        for after in (before, listing('new')):
            with patch.object(fat, '_listing', side_effect=[before, after]), \
                    patch.object(fat, '_run'), self.assertRaises(OSError):
                self.action('rename', [{'path': ['A'], 'new': 'new'}])

    @skipUnless(all(shutil.which(x) for x in
                    ('mformat', 'mcopy', 'mmd', 'mdir', 'mren', 'mmove', 'mdel', 'mdeltree')),
                'requires local mtools')
    def test_real_mtools_rename_move_delete(self):
        self.drive = self.stage / 'blank.img'
        with self.drive.open('wb') as stream:
            stream.truncate(16 << 20)
        subprocess.run(['mformat', '-i', self.drive, '::'], check=True)
        (self.stage / '00000001').write_bytes(b'hello')
        fat.execute(self.drive, 'upload', [], [
            {'path': ['Album [1]', 'Sub', 'Photo [1].dat'], 'id': '00000001'},
            {'path': ['Album 1']}, {'path': ['To [2]']},
        ], self.stage)
        self.action('rename', [{'path': ['Album [1]'], 'new': 'Images [1]'}])
        self.action('rename', [{'path': ['Photo [1].dat'], 'new': 'PHOTO [1].dat'}],
                    parts=['Images [1]', 'Sub'])
        self.action('move', [{'path': ['Images [1]'], 'destination': ['To [2]']}])
        path = ['To [2]', 'Images [1]', 'Sub']
        fat.execute(self.drive, 'download', path, [{'path': ['PHOTO [1].dat'], 'id': '00000002'}],
                    self.stage)
        self.assertEqual((self.stage / '00000002').read_bytes(), b'hello')
        self.action('move', [{'path': ['PHOTO [1].dat'], 'destination': []}], parts=path)
        result = self.action('delete', [{'path': ['To [2]']}, {'path': ['PHOTO [1].dat']}])
        self.assertEqual([i['name'] for i in result], ['Album 1'])
