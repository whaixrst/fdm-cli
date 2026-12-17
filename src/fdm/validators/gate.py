"""Check completed stages, immutable artifact hashes, and final human review."""
import json
from ..core import common as C
from ..core.runtime import get, lock
from ..core.artifact import checked_artifacts, files
from .structure import check_stage
from ..core.v3 import is_v3, verify_saved_outputs
from ..slicing.evidence import verify_slice_evidence
from ..slicing.provenance import verify_bambu_receipts
from ..adapters.recolor import verify_recolor_evidence
from ..core.diagnostics import event
S=C.STAGES

def report(r,m):
    issues=[]
    checks={}
    pipe=C.load(r/'pipeline.snapshot.json')
    v3=is_v3(pipe)
    expected = set(pipe['stages']) if v3 else set(S)
    if set(m['stages']) != expected:
        return {'run': m['id'], 'ok': False,
                'issues': ['Run stage inventory does not match the frozen Pipeline'], 'checks': {}}
    for s,v in m['stages'].items():
        if v['status']=='skipped':
            try:
                if files(r/s):
                    issues.append(s+': skipped stage contains files')
            except (ValueError,OSError) as e:
                issues.append(s+': '+str(e))
            continue
        if v['status'] not in ('done','approved'):
            issues.append(s+': '+v['status'])
            continue
        if v['status']=='approved':
            a=v.get('approval')
            if (type(v.get('manual_override')) is not bool or not isinstance(a,dict)
                    or any(not isinstance(a.get(k),str) or not a[k].strip() for k in ('by','note'))
                    or v.get('error')):
                issues.append(s+': invalid approval provenance; create a new run')
        try:
            checked_artifacts(r,s,v['artifacts'])
            checks[s]=(verify_saved_outputs(r,s,pipe['stages'][s],v) if v3 else check_stage(r,s))
        except (ValueError,OSError) as e:
            issues.append(s+': '+str(e))
    if v3:
        try:
            checks['bambu_execution'] = verify_bambu_receipts(r, m, pipe)
        except (ValueError, OSError, KeyError, TypeError) as exc:
            issues.append('Bambu execution provenance: ' + str(exc))
        try:
            checks['slice_evidence'] = verify_slice_evidence(r, m, pipe)
        except (ValueError, OSError, KeyError, TypeError) as exc:
            issues.append('Slice audit provenance: ' + str(exc))
    if v3 and pipe.get('route') == 'recolor':
        try:
            checks['recolor_evidence'] = verify_recolor_evidence(r, m, pipe)
        except (ValueError, OSError, KeyError, TypeError) as exc:
            issues.append('Recolor provenance: ' + str(exc))
    if m['stages']['review' if v3 else S[-1]]['status']!='approved':
        issues.append('Final human review missing')
    return {'run':m['id'],'ok':not issues,'issues':issues,'checks':checks,'limits':'Structural checks only; not a proof of watertightness, likeness, material mapping, or printability.'}
def validate(a):
    w=C.workspace()
    with lock(w):
        _,_,r,m,_=get(a)
        d=report(r,m)
        C.dump(r/'validation.json',d)
        print(json.dumps(d,ensure_ascii=False,indent=2))
        event('validation.finished',ok=d['ok'],issue_count=len(d['issues']),checked_stages=len(d['checks']))
        if not d['ok']:
            raise ValueError('Validation incomplete or failed')
