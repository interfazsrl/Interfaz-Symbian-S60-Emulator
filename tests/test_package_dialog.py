"""Synthetic package fixtures. Never start an engine or read local firmware."""
import json
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import MagicMock, Mock, patch
import zlib

from PySide6.QtCore import QObject, QTimer, Qt, Signal
from PySide6.QtGui import QAction
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QListWidget, QWidget

from studio.devices import PHONES
from studio.package_dialog import InstallJob, open_installer
import studio_packages as helper


def phone(code):
    return next(p for p in PHONES if p.code == code)


def sample(path, uid=0xe0001234):
    name = r'!:\Sys\Bin\Game.exe'.encode('utf-16le')
    controller = struct.pack('<II', 1, len(name)) + name
    body = struct.pack('<IQ', 1, len(controller)) + zlib.compress(controller)
    fields = struct.pack('<IIHHII', 33, 2, 0, 0, 3, len(body)) + body
    path.write_bytes(struct.pack('<6I', 0x10201A7A, 0, uid, 0, 12, len(fields)) + fields)
    return path


class TestIdentification(TestCase):
    def setUp(self):
        self.path = sample(Path(self.enterContext(TemporaryDirectory()))/'game.sisx')
        self.client = Mock()
        self.done = Mock()
        self.done.wait.return_value = False
        self.api = self.enterContext(patch.object(helper, 'agent'))
        self.install = self.enterContext(patch.object(helper, 'install'))

    def test_uid_and_target_read_from_compressed_controller(self):
        self.assertEqual(helper.package_info(self.path), (0xe0001234, {'game.exe'}))
        self.path.write_bytes(self.path.read_bytes()[:-2])
        self.assertEqual(helper.package_info(self.path), (0xe0001234, set()))
        self.path.write_bytes(b'bad')
        self.assertEqual(helper.package_info(self.path), (None, set()))

    def test_launch_registered_target_even_if_package_and_app_uids_differ(self):
        items = [{'uid': '0xE0001235', 'path': r'E:\sys\bin\Game.exe'},
                 {'uid': 'abcd', 'path': r'C:\sys\bin\Unrelated.exe'}]
        self.api.side_effect = [{'items': []}, RuntimeError('ls: error -12 GetDir failed'),
                                {'items': [{'name': '0000.reg', 'type': 'file'}]},
                                {'items': items}, {'uid': 'e0001235'}]
        self.assertEqual(helper.perform(self.client, self.path, True, self.done), 'Launched')
        self.install.assert_called_once_with(self.client, self.path, self.done)
        self.api.assert_called_with(self.client, 'launch', ['e0001235'], timeout=12)

    def test_cancellation_reinstall_or_unrelated_app_does_not_trigger_launch(self):
        apps = {0xe0001234: r'e:\sys\bin\game.exe'}
        self.assertIsNone(helper.choose_app(helper.package_info(self.path), None, apps, False))
        self.assertIsNone(helper.choose_app(helper.package_info(self.path), {},
                                           {5: r'e:\sys\bin\unexpected.exe'}, False))
        with patch.object(helper, 'registry', return_value=('old',)), \
             patch.object(helper, 'applications', return_value=apps):
            self.assertEqual(helper.perform(self.client, self.path, True, self.done),
                             'Installation not confirmed')
            self.api.assert_not_called()

    def test_unavailable_registry_does_not_block_install(self):
        self.api.side_effect = RuntimeError('Services busy')
        self.assertEqual(helper.perform(self.client, self.path, True, self.done),
                         'Installation not confirmed')
        self.install.assert_called_once_with(self.client, self.path, self.done)

    def test_transport_stages_and_cleans_up_even_on_error(self):
        ssh = MagicMock()
        sftp = ssh.open_sftp.return_value.__enter__.return_value
        channel = ssh.get_transport.return_value.open_session.return_value
        channel.makefile.return_value = [b'STUDIO ["message", "Check the phone"]\n',
                                         b'{"error":"Access denied"}\n']
        token = 'ifz_' + '1'*20 + '.sisx'
        session = SimpleNamespace(stopping=False, instance='srm320', stage=Mock(return_value=token))
        with patch('studio.package_dialog.connect') as connect, patch('studio.package_dialog.publish_helper'):
            connect.return_value.__enter__.return_value = ssh
            job = InstallJob(None, session, self.path, True)
            job.run()
            self.assertEqual(job.result, 'Failed: Access denied')
            channel.exec_command.assert_called_once_with(
                'cd engine && python3 -B -u studio_packages.py srm320 '+token+' 1')
            sftp.remove.assert_called_once_with('engine/build/instances/srm320/'+token)


class FakeWindow(QWidget):
    windows = set()
    open_companions = set()
    profile_error = None

    def __init__(self, _error=None, *, auxiliary=False):
        super().__init__()
        self.windows.add(self)
        self.auxiliary = auxiliary
        self.list = QListWidget(self)
        self.list.addItems([p.title for p in PHONES])
        self.list.setCurrentRow(PHONES.index(phone('RM-320')))
        self.package = QAction(self)
        self.record = Mock()
        self.package_state = Mock()
        self.face = SimpleNamespace(frame=Mock())
        self.face.frame.isNull.return_value = False
        self.worker = None
        self.live_ready = self.sending_package = False

    @property
    def phone(self):
        return PHONES[self.list.currentRow()]

    def activate(self):
        self.worker = SimpleNamespace(action='run', stopping=False, model=self.phone)
        self.live_ready = True


class FakeJob(QObject):
    progress = Signal(str)
    finished = Signal()
    calls = []

    def __init__(self, parent, session, path, launch):
        super().__init__(parent)
        self.calls.append((session.model.code, path.name, launch))
        self.result = 'Launched' if launch else 'Installed'

    def start(self):
        QTimer.singleShot(0, self.finished.emit)


class TestPackageDialog(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.data = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch('studio.devices.DATA', self.data))
        self.enterContext(patch('studio.package_dialog.InstallJob', FakeJob))
        for code in ('RM-320', 'RM-55', 'NHL-10', 'RM-84'):
            model = phone(code)
            model.state.parent.mkdir(exist_ok=True, parents=True)
            model.state.write_text(json.dumps({'model': model.engine, 'firmware': model.version}))
        self.studio = FakeWindow()
        self.file = sample(self.data/'Game.SISX')
        self.d = open_installer(self.studio)
        self.d.set_package(self.file)

    def tearDown(self):
        self.d.close()
        for window in list(FakeWindow.windows):
            window.close()
            window.deleteLater()
        FakeWindow.windows.clear()
        FakeWindow.open_companions.clear()
        FakeJob.calls.clear()
        QTest.qWait(1)

    def test_eligible_profiles_and_exact_labels(self):
        d = self.d
        self.assertFalse(d.isModal())
        self.assertTrue(d.devices.isHidden())
        self.assertEqual(d.more.text(), 'Also install this package on more devices')
        self.assertEqual(d.run_after.text(), 'Run the package')
        d.more.setChecked(True)
        self.assertFalse(d.devices.isHidden())
        self.assertEqual({p.code for p in d.options}, {'RM-55', 'NHL-10', 'RM-84'})
        self.assertTrue(d.options[phone('RM-84')].isDisabled())
        d.options[phone('RM-55')].setCheckState(0, Qt.Checked)
        self.assertEqual(d.run_after.text(), 'Run the package after install on all the devices')
        d.run_after.setChecked(True)
        self.assertFalse(d.copy.isEnabled())
        d.more.setChecked(False)
        self.assertEqual(d.selected(), [self.studio.phone])
        d.set_package(self.data/'App.jar')
        self.assertFalse(d.run_after.isEnabled())
        self.assertFalse(d.run_after.isChecked())
        self.assertEqual(d.install.text(), r'Copy to E:\Install')

    def test_device_action_opens_installer_bound_to_current_phone(self):
        from app import Studio
        with patch('app.poweroff'), patch('app.Runner') as runner:
            window = Studio()
            try:
                window.list.setCurrentRow(PHONES.index(phone('RM-320')))
                window.package.trigger()
                dialog = window.package_dialog
                self.assertIsNotNone(dialog)
                self.assertEqual(dialog.phone.code, 'RM-320')
                self.assertFalse(dialog.isModal())
                window.list.setCurrentRow(PHONES.index(phone('RM-55')))
                self.assertIsNone(window.package_dialog)
                runner.assert_not_called()
            finally:
                window.close()

    def test_queue_reuses_running_phone_and_starts_one_auxiliary_window(self):
        self.studio.activate()
        session = self.studio.worker
        d = self.d
        d.more.setChecked(True)
        d.options[phone('RM-55')].setCheckState(0, Qt.Checked)
        d.run_after.setChecked(True)
        d.install.click()
        self.assertIs(open_installer(self.studio), d)
        self.assertTrue(d.busy)
        self.assertEqual(len(FakeJob.calls), 1)
        QTest.qWait(50)
        self.assertFalse(d.busy)
        self.assertIs(self.studio.worker, session)
        self.assertEqual(FakeJob.calls, [('RM-320', 'Game.SISX', True), ('RM-55', 'Game.SISX', True)])
        self.assertEqual([row.text(1) for row in d.rows.values()], ['Launched', 'Launched'])
        self.assertTrue(next(iter(self.studio.open_companions)).auxiliary)

    def test_cancel_remaining_never_starts_extra_device(self):
        d = self.d
        d.more.setChecked(True)
        d.options[phone('RM-55')].setCheckState(0, Qt.Checked)
        d.install.click()
        self.assertFalse(self.studio.close())
        d.reject()
        QTest.qWait(50)
        self.assertEqual(FakeJob.calls, [('RM-320', 'Game.SISX', False)])
        self.assertEqual(d.rows[phone('RM-55')].text(1), 'Skipped')
        self.assertFalse(d.busy)
