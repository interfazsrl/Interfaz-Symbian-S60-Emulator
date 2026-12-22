"""Package controls with a simulated worker and no connection to a phone."""
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock, patch

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

from app import Studio
from studio.devices import Phone, PHONES


class FakeRunner(QObject):
    camera_available = False
    camera_ready = Signal(bool)
    frame = Signal(QImage)
    message = Signal(str)
    failed = Signal(str)
    success = Signal(str)
    finished = Signal()
    install_ready = Signal(bool)
    install_error = Signal(str)

    def __init__(self, phone, action, pairs):
        super().__init__()
        self.action = action
        self.pairs = pairs
        self.stopping = False
        self.install = Mock(return_value=True)

    def start(self):
        pass

    def stop(self):
        self.stopping = True


class TestInstallUI(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.enterContext(patch('app.Runner', FakeRunner))
        self.enterContext(patch('app.poweroff'))
        self.enterContext(patch.object(Phone, 'state', Path(__file__)))
        self.enterContext(patch('studio.devices.DATA', Path(__file__).parent / 'unused'))
        self.picker = self.enterContext(patch.object(QFileDialog, 'getOpenFileName', return_value=('Game.SISX', '')))
        self.ask = self.enterContext(patch.object(QMessageBox, 'question', return_value=QMessageBox.Yes))
        self.warning = self.enterContext(patch.object(QMessageBox, 'warning'))
        self.w = Studio()
        self.addCleanup(self.w.close)
        self.addCleanup(setattr, self.w, 'worker', None)
        self.frame = QImage(240, 320, QImage.Format_RGB32)
        self.frame.fill(0)

    def ready(self):
        self.w.launch('run')
        session = self.w.worker
        session.frame.emit(self.frame)
        session.install_ready.emit(True)
        return session

    def test_requires_both_frame_and_connection_and_resets_each_run(self):
        self.w.launch('run')
        session = self.w.worker
        session.install_ready.emit(True)
        self.assertFalse(self.w.package.isEnabled())
        session.frame.emit(self.frame)
        self.assertTrue(self.w.package.isEnabled())
        self.w.activate()
        self.assertFalse(self.w.package.isEnabled())
        session.finished.emit()
        self.assertIsNone(self.w.worker)
        self.w.launch('run')
        self.w.worker.frame.emit(self.frame)
        self.assertFalse(self.w.package.isEnabled())
        self.assertIn('Waiting', self.w.package.toolTip())

    def test_confirms_one_package_and_keeps_phone_running(self):
        session = self.ready()
        self.w.package.trigger()
        self.assertIn('*.sis *.sisx', self.picker.call_args.args[3])
        prompt = self.ask.call_args.args[2]
        for text in ('Game.SISX', 'Nokia N95 8GB', 'RM-320', 'Symbian installer'):
            self.assertIn(text, prompt)
        self.assertEqual(self.ask.call_args.args[-1], QMessageBox.Cancel)
        self.assertIs(self.w.worker, session)
        self.assertFalse(session.stopping)
        self.assertFalse(self.w.package.isEnabled())
        self.w.state()
        self.w.package.trigger()
        session.install.assert_called_once_with(Path('Game.SISX'))
        session.install_ready.emit(True)
        self.assertTrue(self.w.package.isEnabled())

    def test_cancel_or_wrong_extension_sends_nothing(self):
        session = self.ready()
        self.ask.return_value = QMessageBox.Cancel
        self.w.package.trigger()
        self.picker.return_value = ('Other.jar', '')
        self.w.package.trigger()
        self.warning.assert_called_once()
        self.ask.assert_called_once()
        session.install.assert_not_called()
        self.assertTrue(self.w.package.isEnabled())

    def test_disconnected_during_confirmation(self):
        session = self.ready()

        def disconnect(*args):
            session.install_ready.emit(False)
            return QMessageBox.Yes

        self.ask.side_effect = disconnect
        self.w.package.trigger()
        session.install.assert_not_called()
        self.warning.assert_called_once()
        self.assertFalse(self.w.package.isEnabled())

    def test_phone_stopped_during_picker_does_not_trigger_an_offline_copy(self):
        session = self.ready()

        def finish(*args):
            session.finished.emit()
            return 'Game.sis', ''

        self.picker.side_effect = finish
        self.w.package.trigger()
        self.ask.assert_not_called()
        self.warning.assert_called_once()
        session.install.assert_not_called()
        self.assertIsNone(self.w.worker)

    def test_file_became_unavailable_before_transfer(self):
        session = self.ready()
        self.picker.return_value = ('App.sis', '')
        session.install.side_effect = FileNotFoundError('App.sis is missing.')
        self.w.package.trigger()
        self.assertIn('App.sis is missing.', self.warning.call_args.args)
        self.assertFalse(session.stopping)
        self.assertTrue(self.w.package.isEnabled())

    def test_error_is_reported_without_ending_the_run(self):
        session = self.ready()
        self.w.package.trigger()
        session.install_ready.emit(False)
        session.install_error.emit('Could not send file.')
        self.assertIn('Could not send file.', self.warning.call_args.args)
        self.assertIs(self.w.worker, session)
        self.assertIsNone(self.w.problem)
        self.assertFalse(self.w.package.isEnabled())
        session.install_ready.emit(True)
        self.assertTrue(self.w.package.isEnabled())

    def test_offline_picker_keeps_multiple_files_and_java(self):
        names = ['Game.sis', 'Game.sisx', 'App.jar', 'App.jad']
        with patch.object(QFileDialog, 'getOpenFileNames', return_value=(names, '')):
            self.w.package.trigger()
        self.assertEqual(self.w.worker.action, 'package')
        self.assertEqual(self.w.worker.pairs, [(Path(n), n) for n in names])
        self.assertFalse(self.w.package.isEnabled())
        self.ask.assert_not_called()

    def test_mmc_phone_allows_offline_package_transfer(self):
        self.w.list.setCurrentRow(next(i for i, phone in enumerate(PHONES) if phone.code == 'NHL-10'))
        self.assertTrue(self.w.package.isEnabled())
        self.ready()
        self.assertFalse(self.w.package.isEnabled())

    def test_live_package_support_does_not_enable_live_photo_copy(self):
        session = self.ready()
        with patch('studio.camera.CameraDialog') as dialog:
            dialog.return_value.transfer_path = None
            self.w.camera_dialog()
        dialog.assert_called_once_with(self.w, can_transfer=False)
        self.assertIs(self.w.worker, session)
        dialog.return_value.exec.assert_not_called()
        dialog.return_value.show.assert_called_once()

    def test_running_n93_preview_keeps_phone_interactive(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from studio.camera import CameraDialog
        w = self.w
        w.setAttribute(Qt.WA_DontShowOnScreen)
        w.show()
        w.list.setCurrentRow(next(i for i, phone in enumerate(PHONES) if phone.code == 'RM-55'))
        session = self.ready()
        def make(*args, **kwargs):
            d = CameraDialog(*args, **kwargs)
            d.setAttribute(Qt.WA_DontShowOnScreen)
            return d
        with patch('studio.camera.CameraDialog', side_effect=make), patch('studio.camera.QMediaDevices', None):
            w.camera.trigger()
            preview = w.camera_window
            self.assertTrue(preview.isVisible())
            self.assertFalse(preview.isModal())
            self.assertIsNone(self.app.activeModalWidget())
            self.assertFalse(preview.can_transfer)
            self.assertIs(preview.live_runner, session)
            w.camera.trigger()
            self.assertIs(w.camera_window, preview)
            QTest.mouseClick(w.start, Qt.LeftButton)
            self.assertTrue(session.stopping)
            session.finished.emit()
            self.assertIsNone(w.camera_window)
            self.assertFalse(preview.isVisible())

    def test_stopped_camera_transfer_is_bound_to_selected_phone(self):
        from PySide6.QtCore import Qt
        from studio.camera import CameraDialog
        w = self.w
        first = CameraDialog(w, True)
        second = CameraDialog(w, True)
        for dialog in (first, second):
            dialog.setAttribute(Qt.WA_DontShowOnScreen)
        with patch('studio.camera.CameraDialog', side_effect=[first, second]):
            w.camera_dialog()
            self.assertFalse(first.isModal())
            w.list.setCurrentRow(next(i for i, p in enumerate(PHONES) if p.code == 'RM-55'))
            self.assertIsNone(w.camera_window)
            self.assertIsNone(w.worker)
            w.camera_dialog()
            second.transfer_path = Path('photo.jpg')
            second.accept()
            self.assertIsNone(w.camera_window)
            self.assertEqual(w.worker.action, 'photo')
            self.assertEqual(w.worker.pairs, [(Path('photo.jpg'), 'photo.jpg')])
