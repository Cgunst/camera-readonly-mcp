import json,subprocess,sys,unittest
from unittest.mock import patch
import server

class Bridge(unittest.TestCase):
    def test_all(self):
        def fake(argv,**kw):
            self.assertEqual(argv[:3],['/usr/bin/sudo','-n','/usr/local/bin/camera-v1'])
            self.assertEqual(len(argv),5)
            op,alias=argv[-2:]
            return subprocess.CompletedProcess(argv,0,json.dumps(dict(operation=op,alias=alias,status='partial',data={'example':None})).encode())
        with patch('server.subprocess.run',side_effect=fake) as proc:
            for name in server.TOOLS:
                for alias in ['sample',]:
                    request=dict(id=1,method='tools/call',params=dict(name=name,arguments={'camera':alias}))
                    out=server.handle(request,['sample',])['result']
                    self.assertFalse(out['isError'])
                    self.assertEqual(out['structuredContent']['alias'],alias)
            self.assertEqual(proc.call_count,len(server.TOOLS))

    def test_changed(self):
        obj=dict(operation='device_info',alias='sample',status='certificate_changed',data={})
        p=subprocess.CompletedProcess([],1,json.dumps(obj).encode())
        with patch('server.subprocess.run',return_value=p):
            out=server.handle(dict(id=1,method='tools/call',params={'name':'device_info','arguments':{'camera':'sample'}}),['sample',])['result']
            self.assertTrue(out['isError'])
            self.assertEqual(out['structuredContent']['error'],'sample certificate changed')