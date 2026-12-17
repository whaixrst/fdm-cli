"""Immutable publication and run comparison."""
import argparse
import json
import re
import shutil
from pathlib import Path
from uuid import uuid4
from . import common as C
from .artifact import safe, sha, checked_artifacts, reject_link
from .runtime import get, lock, now
from .diagnostics import event
from .delivery_policy import ARCHIVE
from ..validators.gate import report
from ..validators.frozen_evidence import SNAPSHOTS, check_evidence_file, frozen_evidence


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


def _copy_verified(source, target, item):
    path = safe(target, item['path'])
    path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, path)
    return check_evidence_file(target, item)


def _verify_package(root):
    metadata = C.load(safe(root, 'release.json'))
    if (metadata.get('mode') != 'evidence' or metadata.get('independently_verifiable') is not True
            or metadata.get('omitted_evidence') != []):
        raise ValueError('Not a complete evidence release; create one with release --include-evidence')
    manifest = C.load(safe(root, 'manifest.json'))
    if metadata.get('run') != manifest['id']:
        raise ValueError('Release does not match the Run manifest')
    current = report(root, manifest)
    if not current['ok']:
        raise ValueError('Release validation failed: ' + '; '.join(current['issues']))
    if (metadata.get('validation_grade', ARCHIVE) != current['validation_grade']
            or metadata.get('physical_print_verified', False) is not False):
        raise ValueError('Release claims do not match the validated evidence')
    pipe = C.load(safe(root, 'pipeline.snapshot.json'))
    evidence = frozen_evidence(manifest, pipe)
    if metadata.get('included_evidence') != evidence:
        raise ValueError('Release evidence index does not match the Run manifest and Pipeline')
    saved = C.load(safe(root, 'validation.json'))
    if 'validation_grade' not in saved and current['validation_grade'] == ARCHIVE:
        # Pre-grade evidence packs verified the same stage data. Ignore only
        # the old presentation limits string; all saved checks must still match.
        expected = {k: current[k] for k in ('run', 'ok', 'issues', 'checks')}
        if {k: saved.get(k) for k in expected} != expected:
            raise ValueError('Saved Release validation does not match current evidence')
    elif saved != current:
        raise ValueError('Saved Release validation does not match current evidence')
    return current


def verify_release(a):
    root = Path(a.path).expanduser().absolute()
    result = _verify_package(root)
    print(json.dumps(result, ensure_ascii=False, indent=2))


def release(a):
    w=C.workspace()
    with lock(w):
        w,p,r,m,pipe=get(a, verify_inputs=False)
        include_evidence = getattr(a, 'include_evidence', False)
        d=report(r,m)
        event('release.validation',ok=d['ok'],issue_count=len(d['issues']))
        if not d['ok']:
            raise ValueError('Release blocked: '+str(d['issues']))
        evidence = frozen_evidence(m, pipe)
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
            for name, key in SNAPSHOTS:
                _copy_verified(safe(r, name), tmp, {'path': name, 'sha256': m[key]})
            if include_evidence:
                for item in evidence:
                    _copy_verified(check_evidence_file(r, item), tmp, item)
            reject_link(r/'manifest.json')
            C.dump(tmp/'manifest.json',m)
            C.dump(tmp/'validation.json',d)
            mode = 'evidence' if include_evidence else 'delivery'
            C.dump(tmp/'release.json', {'version': a.version, 'run': m['id'], 'at': now(),
                                      'printer_submission': False, 'mode': mode,
                                      'validation_grade': d['validation_grade'],
                                      'physical_print_verified': False,
                                      'independently_verifiable': include_evidence,
                                      'included_evidence': evidence if include_evidence else [],
                                      'omitted_evidence': [] if include_evidence else evidence})
            if include_evidence:
                _verify_package(tmp)
            tmp.rename(dest)
        finally:
            if tmp.exists():
                shutil.rmtree(tmp)
        event('release.completed',version=a.version,mode=mode,artifact_count=sum(len(v['artifacts']) for v in m['stages'].values()))
        print('Released: '+str(dest))
