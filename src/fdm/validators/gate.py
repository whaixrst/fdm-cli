"""Check completed stages, immutable artifact hashes, and final human review."""
import json
from ..core import common as C
from ..core.runtime import get, lock
from ..core.artifact import checked_artifacts, files, safe
from ..core.delivery_policy import ARCHIVE, MANUFACTURING, check_completion, validate_delivery_policy
from ..core.stage_transactions import pending_transactions
from .structure import check_stage
from .frozen_evidence import check_snapshots, verify_frozen_evidence
from ..core.v3 import is_v3, verify_saved_outputs
from ..slicing.evidence import verify_slice_evidence
from ..slicing.provenance import verify_bambu_receipts
from ..slicing.package_receipt import verify_package_handoff
from ..adapters.recolor import verify_recolor_evidence
from ..core.diagnostics import event
S=C.STAGES

def report(r,m):
    issues=[]
    checks={}
    def result(grade=ARCHIVE):
        return {'run': m['id'], 'ok': not issues, 'issues': issues, 'checks': checks,
                'validation_grade': grade if not issues else None, 'physical_print_verified': False,
                'limits': 'Evidence checks only; not a proof of watertightness, likeness, AMS mapping, or printability.'}
    try:
        check_snapshots(r, m)
        pipe=C.load(safe(r,'pipeline.snapshot.json'))
        verify_frozen_evidence(r, m, pipe)
    except (ValueError, OSError, KeyError, TypeError) as exc:
        issues.append(str(exc))
        return result()
    v3=is_v3(pipe)
    expected = set(pipe['stages']) if v3 else set(S)
    if set(m['stages']) != expected:
        issues.append('Run stage inventory does not match the frozen Pipeline')
        return result()
    try:
        pending = pending_transactions(r)
    except (ValueError, OSError) as exc:
        issues.append('Stage transaction state: ' + str(exc))
        return result()
    if pending:
        issues.append('Interrupted stage commit; resume or retry the import to recover: ' + ', '.join(pending))
        return result()
    grade = ARCHIVE
    if v3:
        try:
            grade = validate_delivery_policy(pipe)
        except (ValueError, KeyError, TypeError) as exc:
            issues.append('Delivery policy: ' + str(exc))
    packages = {}
    for s,v in m['stages'].items():
        config = pipe['stages'][s]
        if v['status']=='skipped':
            try:
                if config['kind'] != 'skip':
                    issues.append(s+': status skipped but Pipeline did not declare skip')
                if files(r/s):
                    issues.append(s+': skipped stage contains files')
            except (ValueError,OSError) as e:
                issues.append(s+': '+str(e))
            continue
        if v['status'] not in ('done','approved'):
            issues.append(s+': '+v['status'])
            continue
        try:
            check_completion(pipe, s, v)
            checked_artifacts(r,s,v['artifacts'])
            checks[s]=(verify_saved_outputs(r,s,config,v) if v3 else check_stage(r,s))
            if v3:
                handoff = verify_package_handoff(r, m, s, config)
                if handoff is not None:
                    if v['status'] != 'approved':
                        raise ValueError('Package handoff requires explicit human approval')
                    packages[s] = handoff
        except (ValueError,OSError,KeyError,TypeError) as e:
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
    if not issues and v3 and pipe['stages'].get('split', {}).get('kind') == 'assembly':
        from ..adapters.assembly import verify_assembly
        try:
            checks['assembly'] = verify_assembly(r)
        except (ValueError, OSError, TypeError, KeyError, RuntimeError) as exc:
            issues.append('Assembly verification failed: ' + str(exc))
    if not issues and v3 and pipe['stages'].get('measure', {}).get('kind') == 'cad':
        from ..adapters.cad import verify_dimensions
        try:
            checks['dimensions'] = verify_dimensions(r, m)
        except (ValueError, OSError, KeyError, TypeError, RuntimeError) as exc:
            issues.append('CAD measurement: ' + str(exc))
    if v3 and pipe.get('route') == 'recolor':
        try:
            checks['recolor_evidence'] = verify_recolor_evidence(r, m, pipe)
        except (ValueError, OSError, KeyError, TypeError) as exc:
            issues.append('Recolor provenance: ' + str(exc))
    if m.get('agent_design', {}).get('body_filament') and packages and checks.get('slice_evidence') and checks.get('bambu_execution'):
        from ..slicing.production import verify
        try:
            receipt = C.load(safe(r, 'package/package-receipt.json'))
            checks['plate_to_body'] = verify(r, m, safe(r, 'package/model.3mf'), receipt,
                                             sliced=safe(r, 'slice/sliced.3mf'))
        except (ValueError, OSError, KeyError, TypeError) as exc:
            issues.append('Production geometry: ' + str(exc))
    if m['stages']['review' if v3 else S[-1]]['status']!='approved':
        issues.append('Final human review missing')
    if packages:
        checks['package_handoffs'] = packages
    if grade == MANUFACTURING and not (checks.get('bambu_execution') and
            (checks.get('recolor_evidence') or (packages and checks.get('slice_evidence')))):
        issues.append('Manufacturing evidence is incomplete')
    if grade == MANUFACTURING and not issues:
        from ..core.delivery_policy import review_binding
        approval = m['stages']['review']['approval']
        # Older approvals remain subject to all existing provenance checks.
        if m.get('agent_design', {}).get('body_filament') and ('delivery_binding' not in approval or 'plate_to_body' not in checks):
            issues.append('Missing final Agent production binding')
        if 'delivery_binding' in approval:
            if approval['delivery_binding'] != review_binding(m):
                issues.append('Reviewed manufacturing artifacts or slice receipts changed')
            else:
                checks['delivery_binding'] = approval['delivery_binding']
    if not issues and m.get('status') != 'completed':
        issues.append('Run completion not committed; resume the Run before release')
    return result(grade)


def validate_run(workspace, args):
    """Read and verify the same revision that receives the validation report."""
    with lock(workspace):
        _, _, run, manifest, _ = get(args, verify_inputs=False, workspace=workspace)
        value = report(run, manifest)
        C.dump(safe(run, 'validation.json'), value)
        event('validation.finished', ok=value['ok'], issue_count=len(value['issues']),
              checked_stages=len(value['checks']))
        return value


def validate(a):
    value = validate_run(C.workspace(), a)
    print(json.dumps(value, ensure_ascii=False, indent=2))
    if not value['ok']:
        raise ValueError('Validation incomplete or failed')
