"""Immutable publication and run comparison."""
import argparse, json, re, shutil
from uuid import uuid4
from . import common as C
from .runtime import get, lock, now
from ..validators.gate import report
S=C.STAGES

def compare(a):
    w,p,r,m,_=get(a); other=argparse.Namespace(project=a.project,run=a.other); _,_,q,n,_=get(other)
    print(json.dumps({'left':m['id'],'right':n['id'],'design_equal':m['design_sha256']==n['design_sha256'],'pipeline_equal':m['pipeline_sha256']==n['pipeline_sha256'],'stages':{s:{'left_status':m['stages'][s]['status'],'right_status':n['stages'][s]['status'],'left_artifacts':m['stages'][s]['artifacts'],'right_artifacts':n['stages'][s]['artifacts'],'same':m['stages'][s]['artifacts']==n['stages'][s]['artifacts']} for s in S},'note':'Hash/size/status comparison; visual likeness not scored'},ensure_ascii=False,indent=2))
def release(a):
    w=C.workspace()
    with lock(w):
        w,p,r,m,_=get(a); d=report(r,m)
        if not d['ok']: raise ValueError('Release blocked: '+str(d['issues']))
        if not re.fullmatch(r'v\d+\.\d+(?:\.\d+)?',a.version): raise ValueError('Use version v1.0 or v1.0.0')
        dest=p/'releases'/a.version
        if dest.exists(): raise ValueError('Release exists; never overwrite')
        tmp=dest.with_name('.tmp-'+uuid4().hex); tmp.mkdir(parents=True)
        try:
            for s in S:
                if m['stages'][s]['status']!='skipped': shutil.copytree(r/s,tmp/s)
            for name in ('manifest.json','design.snapshot.json','pipeline.snapshot.json'): shutil.copy2(r/name,tmp/name)
            C.dump(tmp/'validation.json',d); C.dump(tmp/'release.json',{'version':a.version,'run':m['id'],'at':now(),'printer_submission':False}); tmp.rename(dest)
        finally:
            if tmp.exists(): shutil.rmtree(tmp)
        print('Released: '+str(dest))
