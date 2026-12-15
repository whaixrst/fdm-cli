"""ComfyUI HTTP transport and multipart image upload."""
import json
from urllib.request import Request, urlopen
from uuid import uuid4

def req(base,path,data=None,headers=None):
    if isinstance(data,dict): data=json.dumps(data).encode(); headers={'Content-Type':'application/json'}
    with urlopen(Request(base.rstrip('/')+path,data=data,headers=headers or {}),timeout=60) as res: return res.read()
def jreq(*args,**kw): return json.loads(req(*args,**kw))
def upload(base,p):
    b='fdm'+uuid4().hex; name=uuid4().hex+p.suffix.lower(); data=(f'--{b}\r\nContent-Disposition: form-data; name="image"; filename="{name}"\r\nContent-Type: application/octet-stream\r\n\r\n').encode()+p.read_bytes()+f'\r\n--{b}--\r\n'.encode()
    o=jreq(base,'/upload/image',data,{'Content-Type':'multipart/form-data; boundary='+b}); return '/'.join(filter(None,[o.get('subfolder'),o['name']]))
