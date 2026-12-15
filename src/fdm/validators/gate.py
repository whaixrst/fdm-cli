"""Check completed stages, immutable artifact hashes, and final human review."""
import json
from ..core import common as C
from ..core.runtime import get, lock
from ..core.artifact import checked_artifacts
from .structure import check_stage
S=C.STAGES

def report(r,m):
    issues=[]; checks={}
    for s,v in m['stages'].items():
        if v['status']=='skipped': continue
        if v['status'] not in ('done','approved'): issues.append(s+': '+v['status']); continue
        try: checked_artifacts(r,s,v['artifacts']); checks[s]=check_stage(r,s)
        except (ValueError,OSError) as e: issues.append(s+': '+str(e))
    if m['stages'][S[-1]]['status']!='approved': issues.append('Final human review missing')
    return {'run':m['id'],'ok':not issues,'issues':issues,'checks':checks,'limits':'Structural checks only; not a proof of watertightness, likeness, material mapping, or printability.'}
def validate(a):
    w=C.workspace()
    with lock(w):
        _,_,r,m,_=get(a); d=report(r,m); C.dump(r/'validation.json',d); print(json.dumps(d,ensure_ascii=False,indent=2))
        if not d['ok']: raise ValueError('Validation incomplete or failed')
