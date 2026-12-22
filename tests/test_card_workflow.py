"""Host-side memory card workflows with temporary files and in-memory SFTP."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from studio.card_transfer import CardJob, batch, host_name


class CardWorkflowTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.output = self.root / 'out'
        self.output.mkdir()
        self.job = CardJob(None, 'export', destination=self.output)
        self.decide = self.enterContext(patch.object(self.job, 'decide', return_value='cancel'))
        self.remote = {'stage/00000001': b'first', 'stage/00000002': b'second',
                       'stage/00000003': b'third'}
        self.sftp = Mock(spec=['get', 'stat'])
        self.sftp.get.side_effect = lambda key, dest: Path(dest).write_bytes(self.remote[key])
        self.sftp.stat.side_effect = lambda key: SimpleNamespace(st_size=len(self.remote[key]),
                                                                st_mtime=1700000000)

    def test_deep_round_trip_keeps_empty_folders_and_repeated_basenames(self):
        album = self.root / 'Music'
        deep = album.joinpath(*(['d'] * 40))
        (deep / 'Empty').mkdir(parents=True)
        (album / 'Empty').mkdir()
        sources = [self.root / 'track', album / 'track', deep / 'track']
        for n, file in enumerate(sources):
            file.write_bytes(bytes([n]) * n)
        records, files = batch('upload', [album, sources[0]])
        self.assertCountEqual(files.values(), sources)
        self.assertEqual(len(files), 3)
        expected = [sources[0], album, *album.rglob('*')]
        self.assertCountEqual([self.root.joinpath(*row['path']) for row in records], expected)
        for row in records:
            path = self.root.joinpath(*row['path'])
            if path.is_file():
                self.assertEqual(files[row['id']], path)
            else:
                self.assertTrue(path.is_dir())
                self.assertNotIn('id', row)
        self.remote = {'stage/' + token: source.read_bytes() for token, source in files.items()}
        self.job.export(self.sftp, 'stage', records)
        self.decide.assert_not_called()
        self.assertEqual(self.sftp.get.call_count, 3)
        for name in (album / 'Empty', deep / 'Empty'):
            self.assertEqual(list((self.output / name.relative_to(self.root)).iterdir()), [])
        for source in sources:
            dest = self.output / source.relative_to(self.root)
            self.assertEqual(dest.read_bytes(), source.read_bytes())
            self.assertEqual(int(dest.stat().st_mtime), 1700000000)

    def test_selection_records_do_not_flatten_folders_or_move_destinations(self):
        names = ['Photos', 'notes.txt']
        for action in ('export', 'delete'):
            self.assertEqual(batch(action, names), ([{'path': [name]} for name in names], {}))
        self.assertEqual(batch('rename', [('old', 'new')]), ([{'path': ['old'], 'new': 'new'}], {}))
        self.assertEqual(batch('move', [('Photos', ('Images', '2026'))]),
                         ([{'path': ['Photos'], 'destination': ['Images', '2026']}], {}))

    def link(self, name, target):
        try:
            name.symlink_to(target, target_is_directory=target.is_dir())
        except (OSError, NotImplementedError) as error:
            self.skipTest(f'Symlinks unavailable on this host: {error}')

    def test_upload_rejects_nested_links_and_missing_inputs(self):
        album = self.root / 'Album'
        album.mkdir()
        link = album / 'linked'
        with self.assertRaises(ValueError):
            batch('upload', [album / 'missing'])
        self.link(link, self.output)
        for path in (album, link):
            with self.subTest(path=path), self.assertRaises(ValueError):
                batch('upload', [path])

    def test_export_rejects_folder_and_file_links_before_downloading(self):
        target = self.root / 'outside'
        target.write_bytes(b'original')
        self.link(self.output / 'file', target)
        self.link(self.output / 'folder', self.root)
        for item in ({'path': ['file'], 'id': '00000002'}, {'path': ['folder']}):
            with self.subTest(item=item), self.assertRaises(ValueError):
                self.job.export(self.sftp, 'stage', [{'path': ['first'], 'id': '00000001'}, item])
        self.assertEqual(target.read_bytes(), b'original')
        self.assertFalse((self.output / 'first').exists())
        self.sftp.get.assert_not_called()
        self.decide.assert_not_called()

    def test_export_merges_folders_and_asks_once_for_all_conflicts(self):
        manifest = [
            {'path': ['Album']}, {'path': ['Album', 'track'], 'id': '00000001'},
            {'path': ['track'], 'id': '00000002'}, {'path': ['new'], 'id': '00000003'},
            {'path': ['Empty']},
        ]
        for policy in ('skip', 'replace', 'cancel'):
            with self.subTest(policy=policy):
                dest = self.output / policy
                (dest / 'Album').mkdir(parents=True)
                (dest / 'track').write_bytes(b'old')
                (dest / 'Album' / 'track').write_bytes(b'older')
                (dest / 'Album' / 'other').touch()
                job = CardJob(None, 'export', destination=dest)
                self.sftp.reset_mock()
                with patch.object(job, 'decide', return_value=policy) as decide:
                    job.export(self.sftp, 'stage', manifest)
                    decide.assert_called_once_with([['Album', 'track'], ['track']])
                self.assertEqual((dest / 'Album' / 'track').read_bytes(),
                                 b'first' if policy == 'replace' else b'older')
                self.assertEqual((dest / 'track').read_bytes(), b'second' if policy == 'replace' else b'old')
                self.assertTrue((dest / 'Album' / 'other').exists())
                expected = {'Album', 'track'}
                if policy == 'cancel':
                    self.assertTrue(job.stats['cancelled'])
                    self.sftp.get.assert_not_called()
                else:
                    expected.update(('Empty', 'new'))
                    self.assertTrue((dest / 'Empty').is_dir())
                    self.assertEqual((dest / 'new').read_bytes(), b'third')
                    self.assertEqual(job.stats.get('skipped', 0), 2 if policy == 'skip' else 0)
                    self.assertEqual(self.sftp.get.call_count, 1 if policy == 'skip' else 3)
                self.assertEqual({p.name for p in dest.iterdir()}, expected)

    def test_windows_basename_validation_also_applies_to_directory_components(self):
        for name in ('music', 'album [2].m4a', 'café.ogg', 'com10.txt', 'no extension'):
            self.assertEqual(host_name(name), name)
        for name in ('', '.', '..', 'a/b', r'a\b', 'C:tmp', 'a:b', 'a*', 'a?', 'a|b', 'a"b',
                     'a<b', 'a>b', 'a.', 'a ', 'a\n', 'con.txt', 'nul', 'COM1.mp3', 'LPT9'):
            with self.subTest(name=name):
                with self.assertRaises(ValueError):
                    host_name(name)
                with self.assertRaises(ValueError):
                    self.job.export(self.sftp, 'stage', [{'path': [name, 'file'], 'id': '00000001'}])
        self.sftp.get.assert_not_called()
        self.assertEqual(list(self.output.iterdir()), [])

    def test_manifest_validation_precedes_decisions_and_writes(self):
        (self.output / 'exists').touch()
        (self.output / 'folder').mkdir()
        first = {'path': ['exists'], 'id': '00000001'}
        for invalid in ({'path': []}, {'path': ['exists']}, {'path': ['folder'], 'id': '00000002'},
                        {'path': ['bad'], 'id': '../1'}, {'path': ['bad'], 'id': '00000a01'},
                        {'path': ['exists'], 'id': '00000002'}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.job.export(self.sftp, 'stage', [first, invalid])
        self.decide.assert_not_called()
        self.sftp.get.assert_not_called()

    def test_incomplete_replacement_preserves_original_and_cleans_temp_files(self):
        dest = self.output / 'track'
        dest.write_bytes(b'original')
        self.decide.return_value = 'replace'
        self.sftp.get.side_effect = lambda _, local: Path(local).write_bytes(b'x')
        with self.assertRaises(OSError):
            self.job.export(self.sftp, 'stage', [{'path': ['track'], 'id': '00000001'}])
        self.assertEqual(list(self.output.iterdir()), [dest])
        self.assertEqual(dest.read_bytes(), b'original')

    def test_file_appearing_during_download_is_not_overwritten(self):
        dest = self.output / 'track'
        def receive(remote, local):
            Path(local).write_bytes(self.remote[remote])
            dest.write_bytes(b'new local file')
        self.sftp.get.side_effect = receive
        with self.assertRaises(FileExistsError):
            self.job.export(self.sftp, 'stage', [{'path': ['track'], 'id': '00000001'}])
        self.decide.assert_not_called()
        self.assertEqual(dest.read_bytes(), b'new local file')
        self.assertEqual(list(self.output.iterdir()), [dest])
