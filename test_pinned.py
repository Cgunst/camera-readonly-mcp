import hashlib
import unittest
from unittest.mock import patch,MagicMock
import pinned

class Pin(unittest.TestCase):
    def test_before_request(self):
        digest=hashlib.sha256(b'fixture').digest()
        with patch('http.client.HTTPSConnection.connect') as connect:
            def peer(c):
                c.sock=MagicMock()
                c.sock.getpeercert.return_value=b'other'
            with patch('http.client.HTTPSConnection.connect',peer):
                c=pinned.Link('example.invalid',digest)
                with self.assertRaises(pinned.Changed): c.request('POST','/',b'fixture')
                self.assertIsNone(c.sock)
    def test_logout(self):
        for exc in (ValueError,pinned.Changed):
            with patch('pinned.post',side_effect=[[dict(code=0,value={'Token':{'name':'fixture'}})],exc(),[dict(code=0)]]) as post:
                with self.assertRaises(exc):pinned.query('example.invalid','test','test',bytes(32),[dict(cmd='GetDevInfo')])
                self.assertEqual(post.call_count,1+1+(exc is ValueError))
                if exc is ValueError:self.assertEqual(post.call_args.args[2][0]['cmd'],'Logout')
    def test_refusal(self):
        with patch('pinned.post') as post:
            with self.assertRaises(ValueError):pinned.query('example.invalid','test','test',bytes(32),[dict(cmd='SetTime')])
            post.assert_not_called()
