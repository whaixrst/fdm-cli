"""Immutable publication and run comparison."""
import argparse
import json
import re
import shutil
from uuid import uuid4
from . import common as C
from .artifact import safe, sha, checked_artifacts, reject_link
from .runtime import get, lock, now
from .diagnostics import event
from ..validators.gate import report
S=C.STAGES


def compare(a):
    with lock(C.workspace()):
        w,p,r,m,_=get(a)
        other=argparse.Namespace(project=a.project,run=a.other)
        _,_,q,n,_=get(other)
        stages = list(dict.fromkeys((*m['stages'], *n['stages'])))
        comparisons = {}
        for stage in stages:
            left, right = m['stages'].get(stage), n['stages'].get(stage)
            comparisons[stage] = {
                'left_status': left['status'] if left else 'not_present',
                'right_status': right['status'] if right else 'not_present',
                'left_artifacts': left['artifacts'] if left else [],
                'right_artifacts': right['artifacts'] if right else [],
                'same': (left is not None and right is not None
                         and left['artifacts'] == right['artifacts']),
            }
        print(json.dumps({
            'left': m['id'], 'right': n['id'],
            'design_equal': m['design_sha256'] == n['design_sha256'],
            'pipeline_equal': m['pipeline_sha256'] == n['pipeline_sha256'],
            'stages': comparisons,
            'note': 'Hash/size/status comparison; visual likeness not scored',
        }, ensure_ascii=False, indent=2))


def release(a):
    w=C.workspace()
    with lock(w):
        w,p,r,m,_=get(a)
        d=report(r,m)
        event('release.validation',ok=d['ok'],issue_count=len(d['issues']))
        if not d['ok']:
            raise ValueError('Release blocked: '+str(d['issues']))
        if not re.fullmatch(r'v\d+\.\d+(?:\.\d+)?',a.version):
            raise ValueError('Use version v1.0 or v1.0.0')
        dest=safe(p,'releases/'+a.version)
        if dest.exists():
            raise ValueError('Release exists; never overwrite')
        tmp=dest.with_name('.tmp-'+uuid4().hex)
        tmp.mkdir(parents=True)
        try:
            for s in m['stages']:
                if m['stages'][s]['status']=='skipped':
                    continue
                values=m['stages'][s]['artifacts']
                checked_artifacts(r,s,values)
                for item in values:
                    src=safe(r,item['path'])
                    if not src.is_relative_to(r/s):
                        raise ValueError('Artifact path outside stage: '+item['path'])
                    target=safe(tmp,item['path'])
                    target.parent.mkdir(parents=True,exist_ok=True)
                    shutil.copy2(src,target)
                    if sha(target)!=item['sha256'] or target.stat().st_size!=item['bytes']:
                        raise ValueError('Artifact changed during release: '+item['path'])
                checked_artifacts(tmp,s,values)
            for name,key in (('design.snapshot.json','design_sha256'),('pipeline.snapshot.json','pipeline_sha256')):
                shutil.copy2(safe(r,name),tmp/name)
                if sha(tmp/name)!=m[key]:
                    raise ValueError('Snapshot changed during release: '+name)
            reject_link(r/'manifest.json')
            C.dump(tmp/'manifest.json',m)
            C.dump(tmp/'validation.json',d)
            C.dump(tmp/'release.json',{'version':a.version,'run':m['id'],'at':now(),'printer_submission':False})
            tmp.rename(dest)
        finally:
            if tmp.exists():
                shutil.rmtree(tmp)
        event('release.completed',version=a.version,artifact_count=sum(len(v['artifacts']) for v in m['stages'].values()))
        print('Released: '+str(dest))
