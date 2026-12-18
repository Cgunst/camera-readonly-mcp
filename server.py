"""Read-only standard input/output camera tools. No secrets or network access here."""
import datetime
import json
import re
import subprocess
import sys

TOOLS = {
    'list_cameras': 'Identify the selected camera and its responding interface.',
    'device_info': 'Report device versions, uptime and the current account role where available.',
    'stream_settings': 'Read stream encoder settings without opening media.',
    'stream_capabilities': 'Read supported encoder options and bounds.',
    'time_settings': 'Read clock, time zone, synchronization settings and clock offset.',
    'day_night_state': 'Read day/night and illumination status or configuration.',
    'detection_state': 'Read current motion and classification states when available.',
    'performance': 'Read available processor and encoder load counters.',
}
STATUS = ('ok', 'partial', 'unavailable', 'busy', 'certificate_changed', 'authentication_failed', 'read_failed', 'launcher_failure')
PROTOCOLS = ('2025-11-25','2025-06-18','2025-03-26','2024-11-05')


def fetch(name,alias):
    p = subprocess.run(['/usr/bin/sudo','-n','/usr/local/bin/camera-v1',name,alias],
                       stdin=subprocess.DEVNULL,capture_output=True,timeout=65,
                       env={'PATH':'/usr/bin:/bin','LC_ALL':'C'})
    if len(p.stdout)>131072:
        raise RuntimeError()
    obj=json.loads(p.stdout)
    if (obj['operation']!=name or obj['alias']!=alias or obj['status'] not in STATUS
        or not isinstance(obj['data'],dict) or (p.returncode and obj['status'] in ('ok','partial'))):
        raise RuntimeError()
    return obj


def read(name,args,aliases):
    if name not in TOOLS or not isinstance(args,dict) or set(args)!={'camera'} or args['camera'] not in aliases:
        raise ValueError()
    alias=args['camera']
    try:
        obj=fetch(name,alias)
        status=obj['status']
        data=obj['data'] if status in ('ok','partial','unavailable') else {}
    except Exception:
        status,data='launcher_failure',{}
    result=dict(alias=alias,status=status,data=data,observed_at=datetime.datetime.now(datetime.UTC).isoformat())
    if status=='certificate_changed':
        result['error']=alias+' certificate changed'
    return result


def handle(msg,aliases):
    if 'id' not in msg:
        return None
    out={'jsonrpc':'2.0','id':msg['id']}
    method=msg.get('method')
    params=msg.get('params',{})
    if method=='initialize':
        version=params.get('protocolVersion')
        result={'protocolVersion':version if version in PROTOCOLS else PROTOCOLS[0],
                'capabilities':{'tools':{}},'serverInfo':{'name':'camera-readonly-mcp','version':'1.0.0'}}
    elif method=='ping':
        result={}
    elif method=='tools/list':
        schema={'type':'object','properties':{'camera':{'type':'string','enum':list(aliases)}},
                'additionalProperties':False,'required':['camera']}
        result={'tools':[dict(name=k,description=v,inputSchema=schema,annotations={'readOnlyHint':True,
                         'destructiveHint':False}) for k,v in TOOLS.items()]}
    elif method=='tools/call':
        try:
            obj=read(params.get('name'),params.get('arguments'),aliases)
        except (TypeError,ValueError):
            return out|{'error':{'code':-32602,'message':'Unsupported tool or argument'}}
        result={'content':[{'type':'text','text':json.dumps(obj)}], 'structuredContent':obj,
                'isError':obj['status'] not in ('ok','partial','unavailable')}
    else:
        return out|{'error':{'code':-32601,'message':'Unknown method'}}
    return out|{'result':result}


def main():
    aliases=sys.argv[2:]
    if sys.argv[1:2]!=['--live'] or not aliases or len(set(aliases))!=len(aliases) or not all(
            re.fullmatch('[a-z][a-z0-9_]{0,31}',x) for x in aliases):
        return 2
    for line in iter(lambda: sys.stdin.buffer.readline(65537), b''):
        if len(line)>65536:
            return 2
        try:
            response=handle(json.loads(line),aliases)
        except Exception:
            response={'jsonrpc':'2.0','id':None,'error':{'code':-32600,'message':'Invalid request'}}
        if response is not None:
            print(json.dumps(response,allow_nan=False),flush=True)
    return 0


if __name__=='__main__':
    sys.exit(main())