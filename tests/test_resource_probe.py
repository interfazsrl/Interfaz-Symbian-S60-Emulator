"""Synthetic devagent responses. No phone, SDK, helper installation or VM."""
import base64
from contextlib import chdir
from pathlib import Path
import struct
import subprocess
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

import studio_probe as probe


def binary():
    data = bytearray(160)
    data[16:20] = b'EPOC'
    for offset in (8, 0x80):
        struct.pack_into('<I', data, offset, 0xe0a70223)
    return bytes(data)


def header(pid=42, count=0):
    return struct.pack('<4s6I', b'IFZ1', pid, count, 40000, 30000, 8*1024*1024, 0).decode('latin-1')


class ResourceProbe(TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(chdir(root))
        probe._EXE.parent.mkdir(parents=True)
        source = Path('studio-guest')
        source.mkdir()
        (source / 'build.sh').write_bytes(b'test build')
        (source / 'resource_probe.cpp').write_bytes(b'test source')
        self.client = Mock()
        self.enterContext(patch('studio_probe.time.sleep'))

    def test_build_cached_and_source_change_rebuilds(self):
        with patch.object(subprocess, 'run', side_effect=lambda *a, **k: probe._EXE.write_bytes(binary())) as run:
            probe._build()
            probe._build()
            self.assertEqual(run.call_count, 1)
            self.assertEqual(run.call_args.args[0][-3:], ['bash', 'studio-guest/build.sh', 'probe'])
            self.assertLessEqual(run.call_args.kwargs['timeout'], 45)
            Path('studio-guest/resource_probe.cpp').write_bytes(b'changed')
            probe._build()
            self.assertEqual(run.call_count, 2)

    def test_build_failure_is_optional_and_not_retried_on_every_poll(self):
        with patch.object(probe, '_build', side_effect=OSError('no compiler')) as run:
            monitor = probe.Probe()
            run.assert_not_called()
            self.assertEqual(monitor(self.client), {})
            monitor.compiler.join(2)
            self.assertEqual(monitor(self.client), {})
            self.client.call.assert_not_called()
            run.assert_called_once()

    def test_existing_identical_executable_is_reused_and_other_files_are_preserved(self):
        probe._EXE.write_bytes(binary())
        for data in (binary(), b'unrelated'):
            self.client.call.side_effect = [
                dict(ok=True, items=[dict(name='ifzstats.exe', size=len(data))]),
                dict(ok=True, b64=base64.b64encode(data).decode())]
            if data == binary():
                probe._deploy(self.client)
            else:
                with self.assertRaises(RuntimeError):
                    probe._deploy(self.client)
        self.assertNotIn('put', [c.args[0]['op'] for c in self.client.call.call_args_list])

    def test_one_upload_and_volatile_samples_with_unsupported_cpu_and_full_disk(self):
        probe._EXE.write_bytes(binary())
        self.client.call.side_effect = [
            dict(ok=False, error='ls: error -12 GetDir failed'), dict(ok=True),
            dict(ok=True, pid='0x2a'), dict(ok=False, error='pget: error -1 RProperty::Get failed'),
            dict(ok=True, bytes=header(42)),
            dict(ok=True, pid='0x2b'), dict(ok=True, bytes=header(42)), dict(ok=True, bytes=header(43))]
        monitor = probe.Probe()
        monitor.compiler = Mock()
        monitor.built = True
        for _ in range(2):
            self.assertEqual(monitor(self.client), dict(c_free_kb=30000, c_total_kb=40000,
                                                     e_free_kb=0, e_total_kb=8*1024*1024))
        calls = [c.args[0] for c in self.client.call.call_args_list]
        self.assertEqual([c['op'] for c in calls].count('put'), 1)
        self.assertEqual([c['args'] for c in calls if c.get('cmd') == 'pget'], [['e0a70223', '0']]*4)

    def test_multipage_cpu_snapshot_rejects_mixed_generations(self):
        rows = [struct.pack('<IQ', i+1, 2**34 + i) for i in range(21)]
        for last in (42, 41):
            first = struct.pack('<4sI', b'IFZ1', 42) + b''.join(rows[:20])
            second = struct.pack('<4sI', b'IFZ1', last) + rows[20]
            self.client.call.side_effect = [dict(ok=True, pid='0x2a'), dict(ok=True, bytes=header(42, 21)),
                                            dict(ok=True, bytes=first.decode('latin-1')),
                                            dict(ok=True, bytes=second.decode('latin-1'))]
            sample = probe._sample(self.client)
            self.assertEqual(sample['c_total_kb'], 40000)
            if last == 42:
                self.assertEqual(len(sample['processes']), 21)
                self.assertEqual(sample['processes'][21], dict(cpu_us=2**34+20))
            else:
                self.assertNotIn('processes', sample)

    def test_count_is_bounded_and_invalid_header_does_not_trigger_bulk_reads(self):
        self.client.call.side_effect = [dict(ok=True, pid='0x2a'), dict(ok=True, bytes=header(42, 321))]
        with self.assertRaises(ValueError):
            probe._sample(self.client)
        self.assertEqual(self.client.call.call_count, 2)
