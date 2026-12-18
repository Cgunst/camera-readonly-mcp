import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch
import server

DATA=json.loads(Path('tests/discovery.json').read_text())


class TestCamera(unittest.TestCase):
    def test_recorded(self):
        for row in [DATA]:
            fields={k:v for k,v in row['onvif'].items() if k in ('manufacturer','model','firmware')}
            with patch('server.fetch',return_value=dict(status='ok',data=fields)):
                result=server.read('device_info',{'camera':'sample'},('sample',))
                self.assertEqual(result['data'],fields)

    def test_fixed(self):
        for name in server.TOOLS:
            for alias in ['sample',]:
                out=dict(operation=name,alias=alias,status='ok',data={'uptime':12})
                with patch('server.subprocess.run',return_value=subprocess.CompletedProcess([],0,json.dumps(out).encode())) as proc:
                    self.assertEqual(server.read(name,{'camera':alias},('sample',))['data'],out['data'])
                    self.assertEqual(proc.call_args.args[0],['/usr/bin/sudo','-n','/usr/local/bin/camera-v1',name,alias])

    def test_policy(self):
        with patch('server.fetch') as fetch:
            for name,args in [('set_time',{'camera':'sample'}),('device_info',{'camera':'other'}),
                              ('device_info',{'camera':'sample','path':'extra'}),('device_info',{})]:
                with self.assertRaises(ValueError):server.read(name,args,('sample',))
            fetch.assert_not_called()

    def test_hidden(self):
        with patch('server.fetch',side_effect=RuntimeError('private')):
            self.assertNotIn('private',str(server.read('list_cameras',{'camera':'sample'},('sample',))))

    def test_stdio(self):
        messages=[dict(jsonrpc='2.0',method='initialize',id=1,params={'protocolVersion':'2025-06-18'}),
                  dict(jsonrpc='2.0',method='notifications/initialized'),dict(jsonrpc='2.0',method='tools/list',id=2),
                  dict(jsonrpc='2.0',method='tools/call',id=3,params={'name':'reboot','arguments':{}}),
                  dict(jsonrpc='2.0',method='ping',id=4)]
        out=subprocess.run([sys.executable,'-I','-S','-B','server.py','--live','sample',],
            input=''.join(json.dumps(m)+'\n' for m in messages),capture_output=True,text=True,timeout=4,check=True)
        init,listed,blocked,pong=map(json.loads,out.stdout.splitlines())
        self.assertEqual(init['result']['protocolVersion'],'2025-06-18')
        self.assertEqual({x['name'] for x in listed['result']['tools']},set(['list_cameras', 'device_info', 'stream_settings', 'stream_capabilities', 'time_settings', 'day_night_state', 'detection_state', 'performance']))
        self.assertIn('error',blocked)
        self.assertEqual(pong['result'],{})