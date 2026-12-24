"""Package controls with a simulated worker and no connection to a phone."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from PySide6.QtCore import QObject, Signal, Qt
from PySide6.QtTest import QTest
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

from app import Studio
from studio.devices import Phone, PHONES


class FakeRunner(QObject):
    activity = Signal(str,str)
    n95_landscape = Signal(bool)
    bt_state = Signal(int)
    bt_file = Signal(str,bytes)
    bt_message = Signal(str)
    bt_scan = 0
    camera_available = False
    camera_ready = Signal(bool)
    viewfinder = Signal()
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
        self.set_pose = Mock()
        self.send = Mock()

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
        self.enterContext(patch('studio.devices.DATA', Path(self.enterContext(TemporaryDirectory()))))
        self.picker = self.enterContext(patch.object(QFileDialog, 'getOpenFileName', return_value=('Game.SISX', '')))
        self.ask = self.enterContext(patch.object(QMessageBox, 'question', return_value=QMessageBox.Yes))
        self.warning = self.enterContext(patch.object(QMessageBox, 'warning'))
        self.w = Studio()
        self.w.list.setCurrentRow(next(i for i, phone in enumerate(PHONES) if phone.code == 'RM-320'))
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

    def test_file_explorer_replaces_card_action_across_profiles(self):
        window = self.w
        cards = {'NHL-10', 'NHL-8', 'NEM-4', 'RH-29'}
        for index, phone in enumerate(PHONES):
            with self.subTest(phone=phone.code):
                window.list.setCurrentRow(index)
                self.assertEqual(window.explorer.isEnabled(),
                                 bool(phone.engine and (not phone.legacy or phone.code in cards)))
        for code, enabled in [('NHL-10', False), ('RM-807', True)]:
            window.list.setCurrentRow(next(i for i, phone in enumerate(PHONES) if phone.code == code))
            session = self.ready()
            self.assertEqual(window.explorer.isEnabled(), enabled)
            session.finished.emit()

    def test_n95_pose_and_native_panel_are_independent(self):
        w = self.w
        w.list.setCurrentRow(next(i for i, phone in enumerate(PHONES) if phone.code == 'RM-320'))
        session = self.ready()
        session.set_pose.assert_called_with(0)
        w.rotate_left.trigger()
        session.set_pose.assert_called_with(270)
        self.assertEqual(w.face.quarters(lcd=True), 3)
        session.n95_landscape.emit(True)
        self.assertEqual(w.face.quarters(lcd=True), 1)
        self.assertEqual(w.face.quarters(), 3)
        w.reset_rotation.trigger()
        session.set_pose.assert_called_with(0)
        w.view.setCurrentText('Media')
        session.set_pose.assert_called_with(270)
        self.assertEqual(w.face.quarters(lcd=True), 1)
        with patch.object(w, 'key') as route:
            QTest.keyClick(w.face, Qt.Key_Up)
            route.assert_called_with('right', False)
            w.rotate_right.trigger()
            session.set_pose.assert_called_with(0)
            session.n95_landscape.emit(False)
            self.assertEqual(w.face.quarters(), 0)
            self.assertEqual(w.face.quarters(lcd=True), 0)
            QTest.keyClick(w.face, Qt.Key_Up)
            route.assert_called_with('up', False)
        session.finished.emit()
        self.assertIsNone(w.face.n95_landscape)

    def test_n95_arrows_track_native_landscape_in_both_directions(self):
        w = self.w
        w.list.setCurrentRow(next(i for i, phone in enumerate(PHONES) if phone.code == 'RM-159'))
        session = self.ready()
        w.view.setCurrentText('Closed')
        session.n95_landscape.emit(False)
        w.rotate_right.trigger()
        QTest.keyPress(w.face, Qt.Key_Up)
        session.send.assert_called_with('key', 'left', True)
        session.n95_landscape.emit(True)
        session.send.assert_called_with('key', 'left', False)
        QTest.keyRelease(w.face, Qt.Key_Up)
        self.assertFalse(w.face.down)
        for side, top in (('right', 'left'), ('left', 'right')):
            with self.subTest(side=side):
                for key, code in ((Qt.Key_Up, 'right'), (Qt.Key_Right, 'down'),
                                  (Qt.Key_Down, 'left'), (Qt.Key_Left, 'up')):
                    QTest.keyClick(w.face, key)
                    session.send.assert_called_with('key', code, False)
                w.face.key.emit(top, True)
                session.send.assert_called_with('key', 'right', True)
                w.face.key.emit(top, False)
                session.send.assert_called_with('key', 'right', False)
                w.rotate_left.trigger()
                w.rotate_left.trigger()

    def test_internet_is_opt_in_and_only_changes_on_a_stopped_phone(self):
        w = self.w
        self.assertFalse(w.internet.isChecked())
        self.assertTrue(w.internet.isEnabled())
        w.internet.trigger()
        self.assertTrue(w.layout_settings.value('virtualSIM', type=bool))
        w.list.setCurrentRow(next(i for i, phone in enumerate(PHONES) if phone.code == 'RM-356'))
        self.assertTrue(w.internet.isChecked())
        session = self.ready()
        self.assertTrue(session.online)
        self.assertFalse(w.internet.isEnabled())
        session.finished.emit()
        w.internet.trigger()
        self.assertFalse(w.layout_settings.value('virtualSIM', type=bool))

    def test_operator_is_shared_and_independent_of_internet_permission(self):
        from studio.operator_dialog import DEFAULT_OPERATOR, OperatorDialog, operator_name
        w = self.w
        self.assertEqual(operator_name(w.layout_settings), 'Interfaz NET')
        dialog = OperatorDialog(w, w.layout_settings)
        dialog.name.setText("L'été 4G")
        dialog.accept()
        for i, phone in enumerate(PHONES):
            w.list.setCurrentRow(i)
            self.assertTrue(w.operator_action.isEnabled(), phone.code)
            self.assertFalse(w.internet.isChecked())
        w.internet.trigger()
        session = self.ready()
        self.assertEqual(session.operator, "L'été 4G")
        self.assertFalse(w.operator_action.isEnabled())
        session.finished.emit()
        dialog = OperatorDialog(w, w.layout_settings)
        self.assertEqual(dialog.name.text(), "L'été 4G")
        dialog.reset_name()
        dialog.reject()
        self.assertEqual(operator_name(w.layout_settings), "L'été 4G")
        dialog.name.clear()
        dialog.accept()
        self.assertEqual(operator_name(w.layout_settings), DEFAULT_OPERATOR)

    def test_808_lock_switch_and_touch_after_two_bluetooth_receipts(self):
        w = self.w
        w.list.setCurrentRow(next(i for i, phone in enumerate(PHONES) if phone.code == 'RM-807'))
        self.assertFalse(w.screen_lock.isVisible())
        w.bluetooth.trigger()
        session = self.ready()
        self.assertTrue(w.screen_lock.isVisible())
        self.assertEqual(w.screen_lock.shortcut().toString(), 'Ctrl+L')
        w.bluetooth_dialog()
        for _ in range(2):
            session.bt_message.emit('Bluetooth file accepted by the phone.')
            session.send.reset_mock()
            w.face.touch.emit(25000, 21000, True)
            w.face.touch.emit(25000, 21000, False)
            self.assertEqual([x.args for x in session.send.call_args_list],
                             [('ptr', 25000, 21000, True), ('ptr', 25000, 21000, False)])
        session.send.reset_mock()
        QTest.keyClick(w.face, Qt.Key_F13)
        w.screen_lock.trigger()
        QTest.qWait(250)
        self.assertEqual([x.args for x in session.send.call_args_list],
                         [('key', 'f13', True), ('key', 'f13', False)] * 2)
        session.finished.emit()
        self.assertFalse(w.screen_lock.isVisible())
        w.bluetooth.trigger()

    def test_bluetooth_available_for_every_bundled_phone(self):
        w=self.w
        for i,p in enumerate(PHONES):
            w.list.setCurrentRow(i)
            self.assertTrue(w.bluetooth.isEnabled(),p.code)
            self.assertFalse(w.bluetooth.isChecked(),p.code)
            w.bluetooth.trigger()
            self.assertTrue(w.bluetooth.isChecked(),p.code)
            w.bluetooth.trigger()

    def test_running_phone_logs_events_without_a_sidebar_clock_or_scan_banner(self):
        w=self.w
        w.bluetooth.trigger()
        session=self.ready()
        self.assertTrue(w.fps_timer.isActive())
        self.assertFalse(w.activity.isVisible())
        w.fps_timer.timeout.emit()
        self.assertFalse(hasattr(w,'note'))
        session.bt_state.emit(3)
        session.activity.emit('Bluetooth','Host scan completed (1 device)')
        session.bt_message.emit('Transfer cancelled.')
        self.assertEqual(w.info.text(),'')
        w.log_action.trigger()
        self.assertTrue(w.activity.isVisible())
        self.assertFalse(w.activity.isModal())
        history=w.activity.log.toPlainText()
        self.assertIn('First frame',history)
        self.assertIn('Host scan completed (1 device)',history)
        self.assertIn('Transfer cancelled.',history)
        w.activity.close()
        session.finished.emit()
        self.assertFalse(w.fps_timer.isActive())
        self.assertIn('Stopped',w.activity.log.toPlainText())

    def test_bluetooth_follows_profile_and_second_phone_uses_separate_drives(self):
        w=self.w
        self.assertFalse(w.bluetooth.isChecked())
        w.bluetooth.trigger()
        try:
            session=self.ready()
            self.assertTrue(session.bluetooth)
            self.assertFalse(w.bluetooth.isEnabled())
            session.bt_scan=3
            session.bt_state.emit(3)
            dialog=w.bluetooth_dialog()
            self.assertEqual(dialog.peer.text(),'Open another virtual phone')
            self.assertEqual(dialog.receive.text(),'Receive on host')
            self.assertTrue(dialog.note.isHidden())
            self.assertTrue(dialog.upload.isEnabled())
            self.assertTrue(dialog.peer.isEnabled())
            dialog.peer.click()
            other=w.companion
            self.assertIsNotNone(other)
            self.addCleanup(other.close)
            self.assertFalse(other.bluetooth.isChecked())
            other.list.setCurrentRow(w.list.currentRow())
            self.assertFalse(other.start.isEnabled())
            self.assertFalse(other.explorer.isEnabled())
            other.close()
            self.assertIsNone(w.companion)
            self.assertTrue(w.ram.isEnabled())
            session.bt_file.emit('test.txt',b'hello')
            self.assertEqual(dialog.pending,[('test.txt',b'hello')])
            dialog.discard()
            session.finished.emit()
            self.assertFalse(dialog.upload.isEnabled())
        finally:
            w.layout_settings.remove('bluetooth/'+w.phone.id)
            w.layout_settings.sync()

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
        self.w.send_package()
        self.assertIn('*.sis *.sisx', self.picker.call_args.args[3])
        prompt = self.ask.call_args.args[2]
        for text in ('Game.SISX', 'Nokia N95 8GB', 'RM-320', 'Symbian installer'):
            self.assertIn(text, prompt)
        self.assertEqual(self.ask.call_args.args[-1], QMessageBox.Cancel)
        self.assertIs(self.w.worker, session)
        self.assertFalse(session.stopping)
        self.assertFalse(self.w.package.isEnabled())
        self.w.state()
        self.w.send_package()
        session.install.assert_called_once_with(Path('Game.SISX'))
        session.install_ready.emit(True)
        self.assertTrue(self.w.package.isEnabled())

    def test_cancel_or_wrong_extension_sends_nothing(self):
        session = self.ready()
        self.ask.return_value = QMessageBox.Cancel
        self.w.send_package()
        self.picker.return_value = ('Other.jar', '')
        self.w.send_package()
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
        self.w.send_package()
        session.install.assert_not_called()
        self.warning.assert_called_once()
        self.assertFalse(self.w.package.isEnabled())

    def test_phone_stopped_during_picker_does_not_trigger_an_offline_copy(self):
        session = self.ready()

        def finish(*args):
            session.finished.emit()
            return 'Game.sis', ''

        self.picker.side_effect = finish
        self.w.send_package()
        self.ask.assert_not_called()
        self.warning.assert_called_once()
        session.install.assert_not_called()
        self.assertIsNone(self.w.worker)

    def test_file_became_unavailable_before_transfer(self):
        session = self.ready()
        self.picker.return_value = ('App.sis', '')
        session.install.side_effect = FileNotFoundError('App.sis is missing.')
        self.w.send_package()
        self.assertIn('App.sis is missing.', self.warning.call_args.args)
        self.assertFalse(session.stopping)
        self.assertTrue(self.w.package.isEnabled())

    def test_error_is_reported_without_ending_the_run(self):
        session = self.ready()
        self.w.send_package()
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
            self.w.send_package()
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
        dialog.assert_called_once_with(self.w, can_transfer=False, live_runner=session)
        self.assertIs(self.w.worker, session)
        dialog.return_value.exec.assert_not_called()
        dialog.return_value.show.assert_called_once()

    def test_camera_follows_viewfinder_without_opening_a_dialog_or_restarting_after_stop(self):
        w = self.w
        session = self.ready()
        with patch('studio.camera.CameraDialog') as factory:
            session.viewfinder.emit()
            factory.assert_not_called()
            session.viewfinder.emit()
            session.viewfinder.emit()
            dialog = factory.return_value
            dialog.start_automatic.assert_called_once()
            dialog.show.assert_not_called()
            w.stop_camera()
            dialog.reject.assert_called_once()
            session.viewfinder.emit()
            dialog.start_automatic.assert_called_once()
            w.viewfinder_closed()
            dialog.end_automatic.assert_called_once()
            session.viewfinder.emit()
            session.viewfinder.emit()
            self.assertEqual(dialog.start_automatic.call_count, 2)
            w.auto_camera.setChecked(False)
            try:
                session.viewfinder.emit()
                session.viewfinder.emit()
                self.assertEqual(dialog.start_automatic.call_count, 2)
            finally:
                w.auto_camera.setChecked(True)
                w.camera_window=None

    def test_n95_shutter_closes_both_contacts_and_preserves_a_manual_half_press(self):
        from unittest.mock import call
        w = self.w
        for model in ('RM-159', 'RM-320'):
            w.list.setCurrentRow(next(i for i, phone in enumerate(PHONES) if phone.code == model))
            session = self.ready()
            session.send = Mock()
            expected = [call('key', 'f15', True), call('key', 'f16', True),
                        call('key', 'f16', False), call('key', 'f15', False)]
            for inputs in (['f16'], ['f15', 'f16'], ['f16', 'f15']):
                session.send.reset_mock()
                for key in inputs:
                    w.key(key, True)
                for key in reversed(inputs):
                    w.key(key, False)
                self.assertEqual(session.send.call_args_list, expected)
            session.finished.emit()

    def test_n95_phone_shutter_is_enabled_by_the_native_viewfinder(self):
        from PySide6.QtTest import QTest
        from studio.camera import CameraDialog
        session = self.ready()
        session.camera_available = True
        session.camera_frame = Mock(return_value=True)
        session.send = Mock()
        with patch('studio.camera.QMediaDevices', None):
            dialog = CameraDialog(self.w, can_transfer=False, live_runner=session)
        self.addCleanup(dialog.close)
        self.assertFalse(dialog.shutter.isEnabled())
        dialog.sharing = True
        dialog._received()
        self.assertTrue(dialog.shutter.isEnabled())
        dialog.shutter.click()
        self.assertIn('f16', self.w.face.down)
        QTest.qWait(260)
        self.assertNotIn('f16', self.w.face.down)
        self.assertEqual(session.send.call_count, 4)
        dialog.share.click()
        self.assertFalse(dialog.shutter.isEnabled())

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
