"""Leaf-certificate authentication for fixed read batches. No ambient trust or redirects."""
import hashlib
import hmac
import http.client
import json
import ssl
import time
from urllib.parse import quote

READS = frozenset('GetDevInfo GetUser GetEnc GetTime GetNtp GetIsp GetIrLights GetWhiteLed GetMdState GetAiState GetPerformance'.split())

class Changed(Exception):
    pass


class Link(http.client.HTTPSConnection):
    def __init__(self, host, digest):
        if type(digest) is not bytes or len(digest)!=32:
            raise ValueError()
        self.digest=digest
        ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.minimum_version=ssl.TLSVersion.TLSv1_2
        ctx.check_hostname=False
        # Exact leaf matching replaces PKI. No HTTP bytes may leave connect before the check.
        ctx.verify_mode=ssl.CERT_NONE
        super().__init__(host,443,timeout=5,context=ctx)

    def connect(self):
        try:
            super().connect()
            cert=self.sock.getpeercert(binary_form=True)
            if not cert or not hmac.compare_digest(hashlib.sha256(cert).digest(),self.digest):
                raise Changed()
        except BaseException:
            self.close()
            raise


def post(host,digest,commands,session=''):
    link=Link(host,digest)
    try:
        path='/cgi-bin/api.cgi?cmd='+commands[0]['cmd']
        if session:
            path+='&token='+quote(session,safe='')
        link.request('POST',path,json.dumps(commands).encode(),{'Content-Type':'application/json'})
        response=link.getresponse()
        if response.status!=200:
            raise ValueError()
        body=response.read(524289)
        if len(body)>524288:
            raise ValueError()
        rows=json.loads(body)
        if not isinstance(rows,list) or not rows or not all(isinstance(r,dict) for r in rows):
            raise ValueError()
        return rows
    finally:
        link.close()


def query(host,user,password,digest,commands):
    if not commands or any(c['cmd'] not in READS for c in commands):
        raise ValueError()
    login=dict(cmd='Login',action=0,param={'User':dict(userName=user,password=password)})
    reply=post(host,digest,[login])[0]
    if reply.get('code')!=0:
        raise PermissionError()
    session=reply['value']['Token']['name']
    if not isinstance(session,str) or not 0<len(session)<=256:
        raise ValueError()
    try:
        start=time.time()
        rows=post(host,digest,commands,session)
        midpoint=(start+time.time())/2
        if not any(r.get('code')==0 for r in rows):
            raise LookupError()
        return rows,midpoint
    except Changed:
        session=None  # No further contact with a changed peer, even for logout.
        raise
    finally:
        if session:
            out=post(host,digest,[dict(cmd='Logout',action=0,param={})],session)
            if out[0].get('code')!=0:
                raise RuntimeError()
