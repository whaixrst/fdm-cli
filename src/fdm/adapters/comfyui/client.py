"""ComfyUI HTTP transport and multipart image upload."""
import json
import socket
import time
from ...core.diagnostics import event, error_fields
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen, build_opener, HTTPRedirectHandler
from uuid import uuid4


class NoPromptRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # A redirect after POST cannot prove the original submission did not happen.
        return None


def not_sent(error):
    if isinstance(error,HTTPError):
        return False
    reason=error.reason if isinstance(error,URLError) else error
    return isinstance(reason,(ConnectionRefusedError,socket.gaierror))


def req(base,path,data=None,headers=None):
    if isinstance(data,dict):
        data=json.dumps(data).encode()
        headers={'Content-Type':'application/json'}
    request=Request(base.rstrip('/')+path,data=data,headers=headers or {})
    open_request=build_opener(NoPromptRedirect()).open if path=='/prompt' else urlopen
    route=path.split('?',1)[0].split('/')[1]
    started=time.monotonic()
    event('comfy.http.request',level='DEBUG',route=route,method=request.get_method())
    try:
        with open_request(request,timeout=60) as res:
            result=res.read()
            event('comfy.http.response',level='DEBUG',route=route,http_status=getattr(res,'status',None),response_bytes=len(result),duration_ms=round((time.monotonic()-started)*1000))
            return result
    except Exception as exc:
        event('comfy.http.failed',level='ERROR',route=route,duration_ms=round((time.monotonic()-started)*1000),**error_fields(exc))
        raise


def jreq(*args,**kw):
    return json.loads(req(*args,**kw))


def upload(base,p):
    b='fdm'+uuid4().hex
    name=uuid4().hex+p.suffix.lower()
    data=(f'--{b}\r\nContent-Disposition: form-data; name="image"; filename="{name}"\r\nContent-Type: application/octet-stream\r\n\r\n').encode()+p.read_bytes()+f'\r\n--{b}--\r\n'.encode()
    o=jreq(base,'/upload/image',data,{'Content-Type':'multipart/form-data; boundary='+b})
    return '/'.join(filter(None,[o.get('subfolder'),o['name']]))
