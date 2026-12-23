from io import StringIO
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock, patch
from tempfile import TemporaryDirectory
import json
from studio.devices import DEFAULT_PHONE
from studio.runner import Runner
import studio_live


class LiveInstaller(TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory()))
        self.sis = self.home/'ifz_0123456789abcdef0123.sisx'
        self.sis.write_bytes(b'package')
        self.client = Mock()
        self.stop = Mock()
        self.stop.is_set.return_value = False
        self.stop.wait.return_value = False
        self.notice = self.enterContext(patch('studio_live.notify'))

    def test_808_bluetooth_prevents_idle_lock_without_forcing_an_unlock(self):
        online = dict(ok=True, agent={'version': 7}, power='on', state='booting')
        for enabled in (True, False):
            with self.subTest(enabled=enabled):
                requests = []
                statuses = iter([online, online, dict(online, agent=None), online])
                def call(request, timeout):
                    if request['op'] == 'status':
                        return next(statuses)
                    requests.append(request)
                    return {'ok': True}
                self.client.call.side_effect = call
                self.stop.is_set.side_effect = [False] * 4 + [True]
                studio_live.service(self.client, self.home, Mock(), self.stop,
                                    StringIO(), bluetooth_808=enabled)
                self.assertEqual(requests, [{'op': 'agent', 'cmd': 'keepawake',
                                 'args': ['on']}] * (2 if enabled else 0))

    def test_interactive_flow(self):
        self.client.call.side_effect = [
            {'ok':True, 'items':[]},
            {'ok':True}, {'ok':True, 'last':0}, {'ok':True, 'pid':20},
            {'ok':True, 'last':2, 'events':[{'pid':2,'reason':-4},{'pid':20,'reason':0}]},
            {'ok':True, 'items':[{'name':'40|101F875A|Installer|'}]},
            {'ok':True, 'items':[]}, {'ok':True}]
        studio_live.install(self.client,self.sis,self.stop)
        calls = [c.args[0] for c in self.client.call.call_args_list]
        self.assertEqual([c['op'] for c in calls], ['agent','put','events','agent','events','agent','agent','agent'])
        self.assertEqual(calls[3]['args'],[studio_live.OPENER])
        self.assertEqual(calls[3]['raw'], 'E:\\Install\\'+self.sis.name)
        self.assertEqual(calls[-1]['args'],[calls[3]['raw']])
        self.assertEqual(calls[-1]['cmd'],'rm')
        self.assertFalse(self.sis.exists())

    def test_rejects_bad_token_and_conflicting_installer(self):
        for name in ['other.sis','test.exe','ifz_0123456789abcdef0123.jar']:
            file = self.home/name
            file.write_bytes(b'test')
            with self.assertRaises(ValueError):
                studio_live.install(self.client,file,self.stop)
            self.assertTrue(file.exists())
        self.client.call.assert_not_called()
        self.client.call.return_value={'ok':True,'items':[{'name':'40|101f875a|Installer|'}]}
        with self.assertRaisesRegex(RuntimeError,'Finish'):
            studio_live.install(self.client,self.sis,self.stop)
        self.assertFalse(self.sis.exists())
        self.assertEqual(self.client.call.call_count,1)

    def test_failed_transfer_does_not_open_file(self):
        self.client.call.side_effect=[{'ok':True,'items':[]},{'ok':False,'error':'Card is full'}]
        with self.assertRaisesRegex(RuntimeError,'Card is full'):
            studio_live.install(self.client,self.sis,self.stop)
        self.assertEqual(self.client.call.call_count,2)
        self.assertFalse(self.sis.exists())

    def test_stop_does_not_launch(self):
        self.client.call.side_effect=[{'ok':True,'items':[]},{'ok':True}]
        self.stop.is_set.return_value=True
        studio_live.install(self.client,self.sis,self.stop)
        self.assertNotIn('run',[c.args[0].get('cmd') for c in self.client.call.call_args_list])

    def test_ready_message_across_reads_and_double_send(self):
        runner=Runner(DEFAULT_PHONE)
        ready=[]
        runner.install_ready.connect(ready.append)
        self.assertFalse(runner.install(self.sis))
        runner.read_notifications(b'noise\nSTU')
        runner.read_notifications(b'DIO '+json.dumps(['ready',True]).encode()+b'\n')
        self.assertTrue(runner.install(self.sis))
        self.assertFalse(runner.install(self.sis))
        self.assertEqual(ready,[True,False])
        self.assertEqual(runner.pending.get_nowait(),('stage',self.sis))
        runner.stop()
        runner.read_notifications(b'STUDIO ["ready",true]\n')
        self.assertFalse(runner.install(self.sis))
        self.assertTrue(self.sis.is_file())
